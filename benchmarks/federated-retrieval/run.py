#!/usr/bin/env python3
"""Read the fixed SQLite snapshots and replay three fusions over the same local ranks."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hashlib import sha256
from itertools import zip_longest
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

from fetchcore.adapters.retrieval.sqlite.backend import SQLiteBackend
from fetchcore.application import (
    FederatedHit, FederatedSearchRequest, FederationBudget, SearchRequest, SourceReadRequest,
    federation_from_profiles, load_runtime_config,
)
from fetchcore.application.federation import rank_reciprocal
from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.application.repository_serving import RepositoryRetrievalApplicationService
from fetchcore.retrieval.contracts import KnowledgeSearchError, SearchIntent, SearchScope

TRUTH = Path(__file__).with_name("ground-truth.json")
LOCAL_K = 6
TOP_K = 10


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_snapshots(registry, profiles, frozen):
    snapshots = {}
    for repository, profile in profiles.items():
        record = registry.inspect(repository)
        workspace = Path(record.workspace)
        runtime = load_runtime_config(path=profile)
        # Use the same runtime and path validation as SQLite serving.
        with RepositoryRetrievalApplicationService(registry, runtime, bind_repository=record).bound_runtime() as current:
            scope = SearchScope(
                workspace=workspace, revision=current.revision, repository=repository,
                settings={**runtime.backend_settings, "_source_scope": record.source},
                knowledge_types=runtime.knowledge_types, max_results=LOCAL_K, retrieval=runtime.retrieval,
                branch=current.branch,
            )
            snapshot = asdict(SQLiteBackend._store(scope, repository).load_snapshot(repository))
        snapshot.update(
            profile_sha256=sha256(profile.read_bytes()).hexdigest(),
            mode=runtime.retrieval.mode if runtime.retrieval else "lexical",
        )
        snapshots[repository] = {key: snapshot[key] for key in frozen[repository]}
        check(snapshots[repository] == frozen[repository], f"snapshot/profile drift: {repository}")
    return snapshots


def verify_blobs(registry, sources):
    spans = {}
    for source in sources:
        workspace = registry.inspect(source["repository"]).workspace
        blob = subprocess.check_output(
            ["git", "show", f"{source['revision']}:{source['path']}"], cwd=workspace,
        )
        check("sha256:" + sha256(blob).hexdigest() == source["source_checksum"], source["id"])
        check(len(blob.splitlines()) >= source["line_end"], source["id"])
        span = "\n".join(blob.decode().splitlines()[source["line_start"] - 1:source["line_end"]])
        spans[source["id"]] = sha256(span.encode()).hexdigest()
    return spans


def acquire(local, query, workers):
    started = time.perf_counter()
    def search(repository):
        before = time.perf_counter()
        try:
            response = local[repository].search(SearchRequest(
                **query, repository=repository, limit=LOCAL_K,
            ))
        except KnowledgeSearchError as exc:
            return repository, (), {
                "status": "failed", "category": exc.category, "candidates": 0,
                "duration_ms": (time.perf_counter() - before) * 1000,
            }
        check(response.status in ("success", "found", "not_found") and len(response.results) <= LOCAL_K, repository)
        hits = tuple(FederatedHit(repository, rank, hit) for rank, hit in enumerate(response.results, 1))
        return repository, hits, {
            "status": "searched" if hits else "empty",
            "duration_ms": (time.perf_counter() - before) * 1000,
            "candidates": len(hits),
            "backend_candidates_examined": response.telemetry.candidates_examined,
            "snapshot_revision": response.metadata["snapshot_revision"],
            "corpus_checksum": response.metadata["snapshot_corpus_checksum"],
        }

    if workers == 1:
        responses = list(map(search, local))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            responses = list(pool.map(search, local))
    wall_ms = (time.perf_counter() - started) * 1000
    return wall_ms, {repo: (hits, diagnostic) for repo, hits, diagnostic in responses}


def order_arms(lists):
    candidates = tuple(hit for group in lists for hit in group)
    return {
        "concatenation": lambda: candidates,
        "round_robin": lambda: tuple(hit for row in zip_longest(*lists) for hit in row if hit is not None),
        "reciprocal_rank": lambda: rank_reciprocal(candidates),
    }


def label(hit, expected):
    result = hit.result
    labels = []
    for source in expected:
        if (hit.repository, result.source_ref, result.revision, result.metadata.get("source_checksum")) != (
            source["repository"], source["source_ref"], source["revision"], source["source_checksum"],
        ):
            continue
        if result.line_start is not None and result.line_end is not None:
            overlap = min(result.line_end, source["line_end"]) - max(result.line_start, source["line_start"]) + 1
            if overlap * 2 >= source["line_end"] - source["line_start"] + 1:
                labels.append(source["id"])
    return sorted(labels)


def coordinates(hit, expected):
    item = hit.result
    return {
        "identity": [hit.repository, item.id],
        "local_rank": hit.local_rank,
        "source_ref": item.source_ref,
        "revision": item.revision,
        "span": [item.line_start, item.line_end],
        "checksum": item.checksum,
        "source_checksum": item.metadata.get("source_checksum"),
        "labels": label(hit, expected),
    }


def measure(candidates, groups, expected):
    top = candidates[:TOP_K]
    matches = [label(hit, expected) for hit in top]
    known = {identifier for labels in matches for identifier in labels}
    gains = [1 / math.log2(rank + 1) for rank, labels in enumerate(matches, 1) if labels]
    ideal_relevant = sum(bool(label(hit, expected)) for hit in candidates)
    ideal_gain = sum(1 / math.log2(rank + 1) for rank in range(1, min(TOP_K, ideal_relevant) + 1))
    return {
        "evidence_group_recall_at_10": sum(bool(set(group) & known) for group in groups) / len(groups) if groups else None,
        "recall_at_10": len(known) / len(expected) if expected else None,
        "judged_precision_at_10": len(gains) / TOP_K,
        "judged_ndcg_at_10": sum(gains) / ideal_gain if ideal_gain else None,
        "missing_labels": sorted({x["id"] for x in expected} - known),
        "payload_hits_bytes": len(json.dumps(
            [hit.to_mapping(rank) for rank, hit in enumerate(top, 1)], ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        ).encode()),
        "ranked": [coordinates(hit, expected) for hit in top],
    }


def percentiles(samples):
    values = sorted(samples)
    return {f"p{p}": round(values[math.ceil(len(values) * p / 100) - 1], 3) for p in (50, 95)}


def evaluate(scenario, sources, local, snapshots, repetitions):
    groups = scenario["groups"]
    expected = [sources[key] for key in sorted({item for group in groups for item in group})]
    query = ({"intent": SearchIntent.from_mapping(scenario["intent"])}
             if "intent" in scenario else {"query": scenario["question"]})
    timings = {"serial": [], "two_workers": []}
    frozen = None
    frozen_status = None
    per_repo_samples = {repo: [] for repo in local}
    for repetition in range(repetitions):
        schedule = (1, 2) if repetition % 2 == 0 else (2, 1)
        for workers in schedule:
            latency, captured = acquire(local, query, workers)
            timings["serial" if workers == 1 else "two_workers"].append(latency)
            current = {repo: hits for repo, (hits, _) in captured.items()}
            status = [(repo, diagnostic["status"], diagnostic.get("category"))
                      for repo, (_, diagnostic) in captured.items()]
            for repo, (_, diagnostic) in captured.items():
                if diagnostic["status"] != "failed":
                    check(diagnostic["snapshot_revision"] == snapshots[repo]["revision"], f"revision drift: {repo}")
                    check(diagnostic["corpus_checksum"] == snapshots[repo]["corpus_checksum"], f"corpus drift: {repo}")
                if workers == 2:
                    per_repo_samples[repo].append(diagnostic)
            if frozen is None:
                frozen = current
                frozen_status = status
            check(current == frozen and status == frozen_status, f"local candidate drift: {scenario['id']}")
    check(any(item[1] != "failed" for item in frozen_status), f"all acquisitions failed: {scenario['id']}")
    if scenario["kind"] == "distributed":
        check(all(item[1] != "failed" for item in frozen_status), f"distributed coverage failed: {scenario['id']}")

    lists = list(frozen.values())
    arms = {}
    for name, rank in order_arms(lists).items():
        samples = []
        for _ in range(200):
            started = time.perf_counter_ns()
            ranked = rank()
            samples.append((time.perf_counter_ns() - started) / 1000)
        arms[name] = {
            **measure(ranked, groups, expected),
            "fusion_us": percentiles(samples),
            "input_order_equal": (
                ranked[:TOP_K] == order_arms(list(reversed(lists)))[name]()[:TOP_K]
            ),
        }
    return {
        "acquisition_ms": {key: percentiles(values) for key, values in timings.items()},
        "acquisition_samples_ms": timings,
        "by_repository": {
            repo: {
                "samples": per_repo_samples[repo],
                "candidates": [coordinates(hit, expected) for hit in hits],
            } for repo, hits in frozen.items()
        },
        "arms": arms,
    }


def controls(profiles, cache_root, allowed_roots, truth, reference, spans):
    options = {"cache_root": cache_root, "allowed_roots": allowed_roots}
    service = federation_from_profiles(profiles.items(), **options)
    repos = tuple(profiles)
    exact = next(source for source in truth["sources"] if source["id"] == "alan-safe")
    request = FederatedSearchRequest(
        repos, SearchRequest(intent=SearchIntent.from_mapping({
            "schema_version": 2, "anchors": [{"type": "anchor", "kind": "source_ref", "value": exact["source_ref"]}],
        })), FederationBudget(),
    )
    focused = service.search(request)
    check(focused.status == "success" and all(hit.repository == exact["repository"] for hit in focused.results),
          "exact route failed")
    q1 = truth["scenarios"][0]
    broad = FederatedSearchRequest(repos, SearchRequest(query=q1["question"]))
    answer = service.search(broad)
    inverse = service.search(FederatedSearchRequest(tuple(reversed(repos)), broad.search))
    check(answer.results == inverse.results, "caller order changed production rank")
    expected_ranks = [item["identity"] for item in reference["Q1"]["arms"]["reciprocal_rank"]["ranked"]]
    check([[hit.repository, hit.result.id] for hit in answer.results] == expected_ranks, "replay differs from service")
    reread = []
    for source in truth["sources"]:
        binding = source["repository"]
        try:
            result = service.get_source(SourceReadRequest(
                source_ref=source["source_ref"], repository=binding,
                revision=source["revision"], checksum=source["source_checksum"],
                line_start=source["line_start"], line_end=source["line_end"],
            ))
        except KnowledgeSearchError as exc:
            registry = RepositoryApplicationService(**options)
            source_path = Path(registry.inspect(binding).workspace) / source["path"]
            working_checksum = "sha256:" + sha256(source_path.read_bytes()).hexdigest()
            check(exc.category == "source_revision_mismatch" and working_checksum != source["source_checksum"],
                  f"unexpected source read failure: {source['id']} ({exc.category})")
            reread.append({"label": source["id"], "status": "working_tree_drift_rejected", "category": exc.category})
            continue
        check(result.repository == source["repository"] and result.revision == source["revision"]
              and result.line_start == source["line_start"] and result.line_end == source["line_end"]
              and sha256(result.content.encode()).hexdigest() == spans[source["id"]],
              f"source read contract: {source['id']}")
        reread.append({"label": source["id"], "status": "verified"})
    try:
        service.search(FederatedSearchRequest((repos[0], "out-of-scope"), broad.search))
    except KnowledgeSearchError as exc:
        check(exc.category == "unauthorized_repository", "out-of-scope classification")
    else:
        raise RuntimeError("scope was broadened")

    with TemporaryDirectory(prefix="fetchcore-federation-missing-") as temp:
        missing = Path(temp) / "profile.yml"
        data_dir = Path(temp) / "empty"
        data_dir.mkdir(mode=0o700)
        missing.write_text(json.dumps({
            "version": 1, "runtime": {"backend": "sqlite"},
            "backends": {"sqlite": {"data_dir": str(data_dir)}},
        }))
        failed_repo, available_repo = repos[:2]
        reduced = federation_from_profiles(((failed_repo, missing), (available_repo, profiles[available_repo])), **options)
        failure_request = FederatedSearchRequest((failed_repo, available_repo), broad.search)
        partial = reduced.search(failure_request)
        check(partial.status == "partial" and {d.category for d in partial.repositories} == {None, "snapshot_missing"},
              "missing snapshot control")
        total = federation_from_profiles(((failed_repo, missing), (available_repo, missing)), **options)
        try:
            total.search(failure_request)
        except KnowledgeSearchError as exc:
            check(exc.category == "federation_all_failed", "total failure control")
            total_failure = exc.metadata
        else:
            raise RuntimeError("total failure returned success")

    payload = answer.to_mapping()
    return {
        "q1_reversed_rank_identical": True,
        "q1_federation_duration_ms": [answer.duration_ms, inverse.duration_ms],
        "q1_full_payload_bytes": len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()),
        "exact_route": [asdict(item) for item in focused.repositories],
        "source_rereads": reread,
        "out_of_scope": "unauthorized_repository",
        "partial": [asdict(item) for item in partial.repositories],
        "total_failure": total_failure,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", action="append", nargs=2, required=True, metavar=("REPOSITORY", "YAML"))
    parser.add_argument("--allowed-root", type=Path, action="append", required=True)
    parser.add_argument("--cache-root", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    check(args.samples > 0, "samples must be positive")
    profiles = dict(sorted((repo, Path(path)) for repo, path in args.profile))
    truth = json.loads(TRUTH.read_bytes())
    check(profiles.keys() == truth["snapshots"].keys(), "expected exactly the pinned four repositories")
    roots = tuple(args.allowed_root)
    registry = RepositoryApplicationService(cache_root=args.cache_root, allowed_roots=roots)
    snapshots = verify_snapshots(registry, profiles, truth["snapshots"])
    spans = verify_blobs(registry, truth["sources"])
    local = {
        repo: RepositoryRetrievalApplicationService(registry, load_runtime_config(path=path), bind_repository=repo)
        for repo, path in profiles.items()
    }
    sources = {item["id"]: item for item in truth["sources"]}
    scenarios = {}
    for scenario in truth["scenarios"]:
        print(f"Evaluating {scenario['id']}", flush=True)
        scenarios[scenario["id"]] = evaluate(scenario, sources, local, snapshots, args.samples)
    evidence = {
        "schema_version": 1,
        "protocol": "fetchcore.federated-retrieval-v1",
        "ground_truth_sha256": sha256(TRUTH.read_bytes()).hexdigest(),
        "local_k": LOCAL_K,
        "global_k": TOP_K,
        "snapshots": snapshots,
        "scenarios": scenarios,
        "controls": controls(profiles, args.cache_root, roots, truth, scenarios, spans),
    }
    verify_snapshots(registry, profiles, truth["snapshots"])
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(evidence, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
