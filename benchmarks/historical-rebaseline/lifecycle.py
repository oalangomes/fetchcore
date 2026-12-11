"""Run the frozen embedded one-file delta and structural probes on BENCH snapshots."""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import subprocess
from time import perf_counter_ns

from fetchcore.adapters.retrieval.solr.index_contract import bind_indexing_contract_store
from fetchcore.application.indexing import build_index_context
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.application.service import RepositoryBinding, RetrievalApplicationService
from fetchcore.retrieval.config import RetrievalConfig

from capture import BENCHMARKS, TRUTH, current_producer, digest, elapsed, git, json_get, module, snapshot_attestation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("fetchcore", "retrievalgate"))
    parser.add_argument("workspace", type=Path)
    parser.add_argument("sqlite_data", type=Path)
    parser.add_argument("delta_clone", type=Path)
    parser.add_argument("--solr-port", type=int, required=True)
    parser.add_argument("--solr-core", required=True)
    parser.add_argument("--prepare-fresh", action="store_true")
    options = parser.parse_args()
    producer = current_producer()
    truth_path = BENCHMARKS / TRUTH[options.profile]
    truth = json.loads(truth_path.read_bytes())
    repository, revision = (truth["corpus"][key] for key in ("repository", "revision"))
    original = options.workspace.resolve(strict=True)
    clone = options.delta_clone.resolve()
    sqlite_path = options.sqlite_data.resolve()
    if options.prepare_fresh:
        assert sqlite_path.is_relative_to("/tmp")
        sqlite_path.mkdir(mode=0o700)
    else:
        assert sqlite_path.is_dir()
    assert all(path.is_relative_to("/tmp") for path in (original, clone, sqlite_path)) and not clone.exists()
    assert git(original, "rev-parse", "HEAD").decode().strip() == revision and not git(original, "status", "--porcelain")
    assert options.solr_port > 40000 and re.fullmatch(r"fc-rebaseline-[a-z-]+", options.solr_core)
    url = f"http://127.0.0.1:{options.solr_port}/solr"
    inventory = json_get(url + "/admin/cores?action=STATUS&wt=json")["status"]
    assert all(name.startswith("fc-rebaseline-") for name in inventory)
    assert Path(inventory[options.solr_core]["instanceDir"]).is_relative_to("/tmp")

    def checksum(path):
        return digest(git(original, "show", f"{revision}:{path}"))

    settings = {
        "sqlite": {"data_dir": str(sqlite_path)},
        "solr": {"url": url, "collection": options.solr_core},
    }
    frozen_runner = module("rebaseline_embedded", BENCHMARKS / "embedded-sqlite-v1/run.py")

    def context(backend, workspace, commit):
        result = build_index_context(
            workspace=workspace, repository=repository, branch=None, revision=commit,
            backend=backend, backend_settings=settings[backend], retrieval=RetrievalConfig(),
            source_scope=str(original),
        )
        if backend == "solr":
            result = replace(result, store=bind_indexing_contract_store(result.store, result.runtime.indexer))
        return result

    if options.prepare_fresh:
        assert json_get(f"{url}/{options.solr_core}/select?q=*:*&rows=0")["response"]["numFound"] == 0
        indexer = prepare_repository_index_runtime(original, repository=repository, branch=None, revision=revision)
        indexed = indexer.indexer.index(original)
        for backend in settings:
            current = context(backend, original, revision)
            current.store.full_rebuild(indexed)

    structure = {}
    for backend, backend_settings in settings.items():
        runtime = context(backend, original, revision)
        binding = RepositoryBinding(repository, original, backend, revision=revision, settings=backend_settings)
        reader = RetrievalApplicationService({repository: binding}, navigation_store=lambda _, store=runtime.store: store)
        independent = checksum(truth["structural"]["source_path"])
        assert independent == digest((original / truth["structural"]["source_path"]).read_bytes())
        structure[backend] = frozen_runner.check_structure(reader, truth["structural"], revision, checksum)

    subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", str(original), str(clone)], check=True)
    git(clone, "checkout", "--quiet", "--detach", revision)
    git(clone, "remote", "set-url", "origin", f"https://github.com/{repository}.git")
    probe = clone / truth["structural"]["source_path"]
    with probe.open("ab") as stream:
        stream.write(b"\n# Qualification delta marker.\n")
    git(clone, "add", str(probe.relative_to(clone)))
    subprocess.run(
        ["git", "-C", str(clone), "-c", "user.name=Qualification", "-c",
         "user.email=qualification@example.invalid", "-c", "commit.gpgsign=false", "commit",
         "-qm", "Qualification delta"],
        env={**os.environ, "GIT_AUTHOR_DATE": "2026-12-10T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-10T00:00:00Z"},
        check=True,
    )
    changed = git(clone, "rev-parse", "HEAD").decode().strip()
    canonical = prepare_repository_index_runtime(clone, repository=repository, branch=None, revision=changed)
    expected = canonical.indexer.index(clone)
    sync = {}
    for backend in settings:
        runtime = context(backend, clone, changed)
        start = perf_counter_ns()
        result = runtime.legacy("sync")
        duration = elapsed(start)
        assert result["mode"] in {"incremental", "git-delta"} and not result.get("noop", False), result["mode"]
        start = perf_counter_ns()
        noop = runtime.legacy("sync")
        noop_duration = elapsed(start)
        assert noop.get("noop") is True if backend == "solr" else noop["mode"] == "noop"
        snapshot = snapshot_attestation(runtime.store, repository, changed, runtime.runtime.fingerprint,
                                        expected.documents, solr=backend == "solr")
        sync[backend] = {"sync_ms": duration, "noop_ms": noop_duration, "result": result, "snapshot": snapshot}
    stable_keys = ("corpus_checksum", "semantic_corpus_digest", "indexing_fingerprint", "projection_fingerprint")
    assert all(sync["sqlite"]["snapshot"][key] == sync["solr"]["snapshot"][key] for key in stable_keys)
    result = {"schema_version": 1, "corpus": truth["corpus"], "delta_revision": changed,
              "producer": producer, "structure": structure, "sync": sync}
    print(json.dumps(result, indent=2, sort_keys=True).replace(str(clone), "<delta-clone>").replace(str(original), "<corpus>"))


if __name__ == "__main__":
    main()
