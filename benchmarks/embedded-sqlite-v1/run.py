"""Capture one cold, registered FetchCore backend/corpus cell in a fresh state directory."""

from __future__ import annotations

import argparse
from functools import cache
import gzip
import hashlib
from importlib.metadata import distributions
import json
import os
from pathlib import Path
import platform
import resource
import sqlite3
import subprocess
from time import perf_counter_ns

from fetchcore.application.indexing import RepositoryIndexApplicationService
from fetchcore.application.navigation import FindSymbolRequest, GetRelatedRequest
from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.application.repository_serving import RepositoryRetrievalApplicationService
from fetchcore.application.runtime_config import FetchCoreRuntimeConfig, load_runtime_config
from fetchcore.application.service import SearchRequest, SourceReadRequest
from fetchcore.baseline import BaselineSuite, evaluate_line_budgeted_evidence, evaluate_retrieval
from fetchcore.retrieval.config import RetrievalConfig
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.retrieval.source_ref import format_source_ref

TOP_K = 5
REPETITIONS = 10
BUDGETS = (100, 250, 500, 1000)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(workspace, *args, env=None):
    return subprocess.check_output(["git", "-C", str(workspace), *args], env=env)


def timed(operation, *args):
    start = perf_counter_ns()
    result = operation(*args)
    return result, round((perf_counter_ns() - start) / 1e6, 3)


def outcome(operation, request):
    try:
        result, elapsed = timed(operation, request)
    except KnowledgeSearchError as exc:
        return {"error": exc.category}
    return {"response": result.to_mapping(), "ms": elapsed}


def check_structure(reader, truth, revision, digest):
    path = truth["source_path"]
    ref = format_source_ref(truth["repository"], path)
    line = truth["line"]
    symbol = outcome(reader.find_symbol, FindSymbolRequest(
        truth["symbol_name"], path=path, revision=revision, limit=1,
    ))
    source = outcome(reader.get_source, SourceReadRequest(
        ref, line_start=line, line_end=line, revision=revision, checksum=digest(path),
    ))
    if "response" in source:
        expected = truth.get("source_text", "SourceReadRequest(request.source)")
        observed = source["response"]
        assert observed["revision"] == revision and observed["line_start"] == observed["line_end"] == line
        assert observed["source_ref"] == ref and expected in observed["content"]
        source["response"].pop("content")
    relation = {"error": "symbol_unavailable"}
    if "response" in symbol:
        hit, = symbol["response"]["results"]
        assert hit["line_start"] <= line <= hit["line_end"] and hit["checksum"] == digest(path)
        identity = truth.get("source_identity", hit["identity"])
        assert hit["identity"] == identity and hit["revision"] == revision and hit["path"] == path
        relation = outcome(reader.get_related, GetRelatedRequest(
            identity, relation_types=("calls",), require_resolution=True, revision=revision, limit=20,
        ))
        if "response" in relation:
            expected_name = truth.get("target_name")
            expected_identity = truth.get("target_identity")
            matches = [
                edge for edge in relation["response"]["results"]
                if edge["status"] == "resolved" and edge["kind"] == "calls" and edge["line"] == line
                and edge["target_path"] == truth["target_path"] and edge["target_revision"] == revision
                and edge["target_checksum"] == digest(truth["target_path"])
                and edge["checksum"] == digest(path) and edge["source_identity"] == identity
                and (expected_identity is None or edge["target_identity"] == expected_identity)
                and (expected_name is None or edge["target"].split(".")[-1] == expected_name)
            ]
            relation["matched"] = len(matches)
    return {"symbol": symbol, "relation": relation, "source": source}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=("local-semantic", "sqlite", "solr"))
    parser.add_argument("corpus", type=Path)
    parser.add_argument("ground_truth", type=Path)
    parser.add_argument("state", type=Path, help="New directory outside both repositories")
    parser.add_argument("--solr-config", type=Path, help="Operator config for a fresh owned lexical core")
    parser.add_argument("--solr-data", type=Path, help="Dedicated core data directory for disk measurement")
    args = parser.parse_args()
    retrieval = RetrievalConfig()
    config = FetchCoreRuntimeConfig(backend="local-semantic", retrieval=retrieval)
    if args.backend == "solr":
        if args.solr_config is None:
            parser.error("Solr requires --solr-config")
        config = load_runtime_config(path=args.solr_config)
        if config.backend != "solr" or (config.retrieval or retrieval) != retrieval:
            parser.error("Solr must use the default lexical acquisition configuration")

    truth_data = args.ground_truth.read_bytes()
    truth = json.loads(truth_data)
    suite = BaselineSuite.from_mapping(truth)
    repository, revision = suite.corpus["repository"], suite.corpus["revision"]
    state = args.state.resolve()
    if state.is_relative_to(args.corpus.resolve()):
        parser.error("state must be outside the corpus")
    state.mkdir(mode=0o700)
    workspace = state / "worktree"
    subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", args.corpus, workspace], check=True)
    git(workspace, "checkout", "--quiet", "--detach", revision)
    git(workspace, "remote", "set-url", "origin", f"https://github.com/{repository}.git")
    assert not git(workspace, "status", "--porcelain")
    suite.validate_workspace_regions(workspace)

    @cache
    def digest(path):
        pinned = git(workspace, "show", f"{revision}:{path}")
        assert (workspace / path).read_bytes() == pinned, path
        return "sha256:" + sha(pinned)

    data = None
    if args.backend == "sqlite":
        data = state / "db"
        data.mkdir(mode=0o700)
        config = FetchCoreRuntimeConfig(
            backend="sqlite", retrieval=retrieval, backend_settings={"data_dir": str(data)},
        )
    elif args.backend == "solr":
        data = args.solr_data
    repos = RepositoryApplicationService(cache_root=state / "registry", allowed_roots=(workspace,))
    start = perf_counter_ns()
    assert repos.add(str(workspace)).repository == repository
    reader = RepositoryRetrievalApplicationService(repos, config, bind_repository=repository)
    writer = None
    rebuild = None
    if args.backend != "local-semantic":
        writer = RepositoryIndexApplicationService(
            repos, backend=args.backend, backend_settings=config.backend_settings, retrieval=config.retrieval,
        )
        assert writer.run("plan", repository)["mode"] == "initial", "fresh index required"
        rebuild = dict(zip(("result", "ms"), timed(writer.run, "rebuild", repository), strict=True))

    rows = {}
    first_evidence_ms = None
    cold_path_ms = (perf_counter_ns() - start) / 1e6
    for case in suite.cases:
        request = SearchRequest(intent=case.intent, limit=TOP_K)
        warmup, warm_ms = timed(reader.search, request)
        observation = evaluate_retrieval(warmup, case.truth, iteration=1, k=TOP_K)
        cold_path_ms += warm_ms
        if first_evidence_ms is None and observation.evidence_ground_truth_recovered:
            first_evidence_ms = round(cold_path_ms, 3)
        spans = []
        for span, hit in zip(observation.result_spans, warmup.results, strict=True):
            actual = digest(hit.source)
            published = hit.metadata.get("source_checksum") or hit.metadata.get("document_checksum")
            assert hit.revision == revision and published == actual, (hit.source, hit.revision)
            spans.append({**span.to_mapping(), "path": hit.source, "source_checksum": actual})
        ordered_ids = [hit.id for hit in warmup.results]
        samples = []
        for _ in range(REPETITIONS):
            result, elapsed = timed(reader.search, request)
            assert [hit.id for hit in result.results] == ordered_ids, "ranked IDs changed between repeats"
            samples.append(elapsed)
        rows[case.query_id] = {
            "warmup_ms": warm_ms, "warm_ms": samples,
            "source_recall": observation.source_recall_at_k,
            "recovered": observation.evidence_ground_truth_recovered,
            "requirements": observation.evidence_ground_truth_total,
            "spans": spans,
            "line_budgets": [row.to_mapping() for row in evaluate_line_budgeted_evidence(
                case.truth, observation.result_spans, budgets=BUDGETS,
            )],
        }
    structure = check_structure(reader, truth["structural"], revision, digest)

    disk_bytes = (
        sum(path.stat().st_size for path in data.rglob("*") if path.is_file())
        if data is not None else 0 if args.backend == "local-semantic" else None
    )
    sync = None
    if writer is not None:
        probe_file = workspace / truth["structural"]["source_path"]
        with probe_file.open("ab") as stream:
            stream.write(b"\n# Qualification delta marker.\n")
        git(workspace, "add", str(probe_file))
        git(workspace, "-c", "user.name=Qualification", "-c", "user.email=qualification@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-qm", "Qualification delta",
            env={**os.environ, "GIT_AUTHOR_DATE": "2026-12-10T00:00:00Z",
                 "GIT_COMMITTER_DATE": "2026-12-10T00:00:00Z"})
        delta, delta_ms = timed(writer.run, "sync", repository)
        noop = writer.run("sync", repository)
        assert noop["mode"] == "noop"
        sync = {"result": delta, "ms": delta_ms}
    payload = {
        "backend": args.backend, "corpus": suite.corpus, "tree": git(workspace, "rev-parse", f"{revision}^{{tree}}").decode().strip(),
        "ground_truth_sha256": sha(truth_data), "runner_sha256": sha(Path(__file__).read_bytes()),
        "python": platform.python_version(), "machine": platform.machine(), "sqlite": sqlite3.sqlite_version,
        "packages": dict(sorted((dist.metadata["Name"], dist.version) for dist in distributions())),
        "retrieval": retrieval.to_mapping(), "top_k": TOP_K, "line_budgets": BUDGETS,
        "rebuild": rebuild, "first_evidence_ms": first_evidence_ms, "sync": sync, "index_bytes_after_queries": disk_bytes,
        "process_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "queries": rows, "structure": structure,
    }
    # Execution responses can contain absolute paths. Keep reconstruction inputs
    # and replace task-local paths in the raw results before publication.
    encoded = json.dumps(payload, sort_keys=True).replace(str(state), "<state>").encode()
    (state / "results.json.gz").write_bytes(gzip.compress(encoded, mtime=0))


if __name__ == "__main__":
    main()
