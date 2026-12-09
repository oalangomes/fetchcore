"""Capture a bounded, revision-pinned SolrCloud evaluation using only read paths."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
from functools import cache, partial
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess
from time import perf_counter_ns
from unittest.mock import patch

from fetchcore.adapters.retrieval.solr.backend import (
    PersistentSolrTransport,
    SolrSettings,
    UrllibSolrTransport,
)
from fetchcore.adapters.retrieval.solr.cloud_lifecycle import UrllibSolrCloudCollectionsApi
from fetchcore.adapters.retrieval.solr.index_contract import IndexContractSolrIndexStore
from fetchcore.application.graph_navigation import NavigateGraphRequest
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.application.navigation import FindSymbolRequest, GetRelatedRequest
from fetchcore.application.runtime_config import load_runtime_config, service_from_runtime_config
from fetchcore.application.service import SearchRequest, SourceReadRequest
from fetchcore.baseline import (
    BASELINE_CONTEXT_YIELD_METRICS_SPEC,
    BASELINE_LINE_BUDGETS,
    BASELINE_V1_METRICS_SPEC,
    BaselineSuite,
    evaluate_line_budgeted_evidence,
    evaluate_retrieval,
    mapping_fingerprint,
    percentile,
)
from fetchcore.repository.index_fingerprint import (
    INDEXING_CONTRACT_VERSION,
    extraction_runtime_manifest,
)
from fetchcore.retrieval.fusion import FusionInput, FusionKernel, FusionRequest
from fetchcore.retrieval.source_ref import format_source_ref

TOP_K = 5
REPETITIONS = 10
MODES = ("lexical", "dense", "hybrid")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def checksum(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def observe_solr(transport_class, calls):
    request = transport_class._request

    def measured(transport, method, path, *args, **kwargs):
        require(
            (method, path) in {("GET", "select"), ("GET", "get"), ("GET", "schema"), ("POST", "select")},
            f"unexpected Solr operation: {method} {path}",
        )
        started = perf_counter_ns()
        try:
            return request(transport, method, path, *args, **kwargs)
        finally:
            calls.append((f"{method} {path}", perf_counter_ns() - started))

    return patch.object(transport_class, "_request", measured)


def observe_collections(calls):
    request = UrllibSolrCloudCollectionsApi._request

    def measured(api, action, **params):
        require(action in {"LISTALIASES", "LIST", "CLUSTERSTATUS"}, f"unexpected action: {action}")
        started = perf_counter_ns()
        try:
            return request(api, action, **params)
        finally:
            calls.append((action, perf_counter_ns() - started))

    return patch.object(UrllibSolrCloudCollectionsApi, "_request", measured)


def capture_search(response, case, revision, git_checksum):
    require(response.metadata["snapshot_revision"] == revision, "search revision drift")
    require(response.telemetry is not None, "missing retrieval telemetry")
    quality = evaluate_retrieval(response, case.truth, iteration=1, k=TOP_K)
    spans = []
    for span, hit in zip(quality.result_spans, response.results, strict=True):
        source_checksum = hit.metadata["source_checksum"]
        require(source_checksum == git_checksum(hit.source), f"checksum mismatch: {hit.source}")
        require(hit.revision == revision, f"hit revision mismatch: {hit.source}")
        spans.append({
            **span.to_mapping(), "path": hit.source, "revision": hit.revision,
            "source_checksum": source_checksum, "checksum": hit.checksum,
            "observations": len(hit.observations), "relationships": len(hit.relationships),
            "lexical_rank": hit.metadata.get("lexical_rank"),
            "dense_rank": hit.metadata.get("dense_rank"),
        })

    meta = response.metadata
    fusion = meta.get("fusion_input")
    if fusion is not None:
        replay = FusionKernel().fuse(FusionRequest(
            input=FusionInput.from_mapping(fusion), strategy="rrf",
            parameters=meta["fusion_parameters"],
        ))
        require(replay.input_fingerprint == meta["fusion_input_fingerprint"], "fusion input drift")
        require(replay.output_fingerprint == meta["fusion_output_fingerprint"], "fusion replay drift")
    fields = quality.to_mapping()
    for key in ("iteration", "duration_ms", "result_spans", "telemetry"):
        del fields[key]
    coords = {
        (span.source_ref, line)
        for span in quality.result_spans
        for line in range(span.line_start, span.line_end + 1)
    }
    return {
        **fields, "ranked_spans": spans,
        "repeated_source_lines": quality.returned_line_count - len(coords),
        "line_budgets": [
            row.to_mapping() for row in evaluate_line_budgeted_evidence(case.truth, quality.result_spans)
        ],
        "targeted": meta.get("targeted", {}).get("outcome"),
        "telemetry_mode": response.telemetry.mode,
        "fingerprints": response.telemetry.fingerprints,
        "query_vector_sha256": meta.get("query_vector_sha256"),
        "ann_top_k_requested": meta.get("ann_top_k_requested"),
        "candidate_order_before_cutoff": meta.get("candidate_order_before_cutoff"),
        "fusion_input": fusion,
        "fusion_parameters": meta.get("fusion_parameters"),
    }


def capture_structure(name, row, truth, revision, git_checksum):
    repo = truth["repository"]
    require((row["repository"], row["revision"]) == (repo, revision), "navigation scope drift")
    source_ref = format_source_ref(repo, truth["source_path"])
    source_checksum = git_checksum(truth["source_path"])
    target_checksum = git_checksum(truth["target_path"])
    seed, target, line = truth["source_identity"], truth["target_identity"], truth["line"]
    output = {"status": row.get("status"), "count": None, "matched": None, "expected": 1}
    if name == "find_symbol":
        matches = sum(
            item["identity"] == seed and item["source_ref"] == source_ref
            and item["checksum"] == source_checksum and item["line_start"] <= line <= item["line_end"]
            for item in row["results"]
        )
        output.update(unit="entities", matched=matches, count=len(row["results"]),
                      scan_complete=row["scan_complete"])
    elif name == "get_related":
        matches = sum(
            item.get("target_identity") == target and item["source_identity"] == seed
            and item["status"] == "resolved" and item["kind"] == "calls" and item["line"] == line
            and item["source_ref"] == source_ref and item["checksum"] == source_checksum
            and item["target_checksum"] == target_checksum and item["target_revision"] == revision
            for item in row["results"]
        )
        output.update(unit="relations", matched=matches, count=len(row["results"]),
                      scan_complete=row["scan_complete"])
    elif name == "navigate_graph":
        edge, = [item for item in row["edges"] if item["id"] == truth["graph_edge"]]
        matches = sum(path["edge_ids"] == [edge["id"]] for path in row["paths"])
        require(
            row["target_reached"] and row["seed"] == seed and row["target"] == target
            and edge["source_identity"] == seed and edge["target_identity"] == target
            and edge["source_ref"] == source_ref and edge["line"] == line
            and edge["source_checksum"] == source_checksum
            and edge["target_checksum"] == target_checksum,
            "graph proof drift",
        )
        output.update(unit="paths", matched=matches, count=len(row["paths"]),
                      edges=len(row["edges"]),
                      generation=row["generation"], diagnostics=row["diagnostics"])
    else:
        matches = int(
            row["source_ref"] == source_ref and row["line_start"] == row["line_end"] == line
            and "SourceReadRequest(request.source)" in row["content"]
        )
        output.update(unit="exact source line", matched=matches, count=1,
                      returned_lines=row["line_end"] - row["line_start"] + 1,
                      returned_chars=len(row["content"]))
    require(matches == 1, f"adjudicated {name} evidence missing or ambiguous")
    return output


def measure(operation, inspect, solr_calls):
    solr_calls.clear()
    started = perf_counter_ns()
    response = operation()
    acquisition_ns = perf_counter_ns() - started
    stages = (
        {stage.name: stage.duration_ms for stage in response.telemetry.stages}
        if getattr(response, "telemetry", None) else {}
    )
    started = perf_counter_ns()
    row = response.to_mapping()
    payload = compact_json(row)
    serialization_ns = perf_counter_ns() - started
    calls = Counter(method for method, _ in solr_calls)
    return inspect(response, row), {
        "sdk_acquisition_us": round(acquisition_ns / 1000),
        "mapping_and_json_us": round(serialization_ns / 1000),
        "sdk_json_bytes": len(payload.encode("utf-8")),
        "sdk_json_chars": len(payload),
        "solr_requests": dict(calls),
        "solr_transport_us": round(sum(ns for _, ns in solr_calls) / 1000),
        "stage_ms": stages,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--ground-truth", type=Path, required=True)
    args = parser.parse_args()
    truth_bytes = args.ground_truth.read_bytes()
    truth = json.loads(truth_bytes)
    suite = BaselineSuite.from_mapping(truth)
    config = load_runtime_config(path=args.config)
    repo, revision = config.repository, config.revision
    require(platform.python_implementation() == "CPython" and platform.python_version() == "3.15.3",
            "CPython 3.15.3 required for this run")
    require(INDEXING_CONTRACT_VERSION == "31", "indexing contract v31 required")
    require((repo, revision) == (suite.corpus["repository"], suite.corpus["revision"]),
            "runtime binding differs from frozen Ground Truth")
    require(config.backend == "solr" and config.retrieval.mode == "hybrid"
            and not config.retrieval.reranking.enabled, "expected the homologated hybrid config")
    constraints = (config.workspace / "infra/operational-extraction-constraints.txt").read_bytes()
    packages = dict(line.split("==") for line in constraints.decode().splitlines()
                    if line and not line.startswith("#"))
    require(all(version(name) == pin for name, pin in packages.items()), "constraint drift")
    git_head = subprocess.check_output(
        ["git", "-C", str(config.workspace), "rev-parse", "HEAD"], text=True,
    ).strip()
    require(git_head == revision, "materialized revision mismatch")
    suite.validate_workspace_regions(config.workspace)

    @cache
    def git_checksum(path):
        blob = subprocess.check_output(["git", "-C", str(config.workspace), "show", f"{revision}:{path}"])
        require((config.workspace / path).read_bytes() == blob, f"source differs from Git: {path}")
        return checksum(blob)

    runtime = prepare_repository_index_runtime(
        config.workspace, repository=repo, revision=None, branch=None,
    )
    settings = SolrSettings.from_mapping(config.backend_settings)
    require(settings.deployment_mode == "solrcloud", "expected SolrCloud")
    cloud = UrllibSolrCloudCollectionsApi(settings)
    store = IndexContractSolrIndexStore(PersistentSolrTransport(settings), settings)

    def binding():
        aliases = cloud.list_aliases()
        snapshot = store.load_snapshot(repo)
        require(snapshot.revision == revision and snapshot.indexing_fingerprint == runtime.fingerprint,
                "active snapshot revision or producer mismatch")
        return {
            "knowledge_collection": aliases[settings.collection],
            "graph_collection": aliases[f"{settings.collection}_graph"],
            "snapshot": {key: value for key, value in vars(snapshot).items()
                         if key != "structural_coverage"},
        }

    arms = {
        mode: replace(config.retrieval,
                      dense=replace(config.retrieval.dense, enabled=mode != "lexical"),
                      hybrid=replace(config.retrieval.hybrid, enabled=mode == "hybrid"))
        for mode in MODES
    }
    services = {mode: service_from_runtime_config(replace(config, retrieval=arm))
                for mode, arm in arms.items()}
    hybrid = services["hybrid"]
    structural = truth["structural"]
    source_path = structural["source_path"]
    source_ref = format_source_ref(repo, source_path)
    common = {"repository": repo, "revision": revision}
    operations = {
        "find_symbol": lambda: hybrid.find_symbol(FindSymbolRequest(
            structural["symbol_name"], path=source_path, limit=1, **common,
        )),
        "get_related": lambda: hybrid.get_related(GetRelatedRequest(
            structural["source_identity"], relation_types=("calls",), limit=20,
            require_resolution=True, **common,
        )),
        "navigate_graph": lambda: hybrid.navigate_graph(NavigateGraphRequest(
            repository=repo, revision=revision, seed=structural["source_identity"],
            target=structural["target_identity"], relation_types=("calls",), depth=1,
        )),
        "get_source": lambda: hybrid.get_source(SourceReadRequest(
            source_ref, line_start=structural["line"], line_end=structural["line"],
            checksum=git_checksum(source_path), **common,
        )),
    }

    cells = {}
    calls = []
    with observe_solr(PersistentSolrTransport, calls), observe_solr(UrllibSolrTransport, calls),             observe_collections(calls):
        before = binding()
        for case in suite.cases:
            is_exact = bool(case.intent.anchors)
            modes = ("targeted",) if is_exact else MODES
            scores = {mode: {} for mode in modes}
            timings = {mode: [] for mode in modes}
            for index in range(REPETITIONS + 1):
                offset = index % len(modes)
                for mode in modes[offset:] + modes[:offset]:
                    service = hybrid if is_exact else services[mode]
                    request = SearchRequest(repository=repo, intent=case.intent, limit=TOP_K)
                    quality, sample = measure(
                        partial(service.search, request),
                        lambda response, _, case=case: capture_search(
                            response, case, revision, git_checksum,
                        ),
                        calls,
                    )
                    if index:
                        fingerprint = mapping_fingerprint(quality)
                        scores[mode][fingerprint] = quality
                        timings[mode].append({"result": fingerprint, **sample})
            for mode in modes:
                cells[f"{case.query_id}/{mode}"] = (scores[mode], timings[mode])

        for name, operation in operations.items():
            scores, samples = {}, []
            for index in range(REPETITIONS + 1):
                quality, sample = measure(
                    operation,
                    lambda _, row, name=name: capture_structure(
                        name, row, structural, revision, git_checksum,
                    ),
                    calls,
                )
                if index:
                    fingerprint = mapping_fingerprint(quality)
                    scores[fingerprint] = quality
                    samples.append({"result": fingerprint, **sample})
            cells[name] = (scores, samples)
        require(binding() == before, "active aliases or snapshot changed during capture")

    results = {}
    for name, (scores, samples) in cells.items():
        results[name] = {
            "results": scores, "samples": samples,
            "nearest_rank_us": {
                field: {f"p{q}": percentile([sample[field] for sample in samples], q / 100)
                        for q in (50, 95, 99)}
                for field in ("sdk_acquisition_us", "mapping_and_json_us", "solr_transport_us")
            },
        }
    print(json.dumps({
        "protocol": "fetchcore.evidence-context-yield", "schema_version": 1,
        "scope": suite.corpus, "publication_before_and_after": before,
        "config": {mode: arm.to_mapping() for mode, arm in arms.items()},
        "runner_sha256": checksum(Path(__file__).read_bytes()),
        "ground_truth_file_sha256": checksum(truth_bytes),
        "ground_truth_fingerprint": suite.fingerprint,
        "producer": extraction_runtime_manifest(runtime.indexer),
        "constraints_sha256": checksum(constraints), "dependencies": packages,
        "metric_fingerprints": {
            "ranked": mapping_fingerprint(BASELINE_V1_METRICS_SPEC),
            "context_yield": mapping_fingerprint(BASELINE_CONTEXT_YIELD_METRICS_SPEC),
            "line_budgets": mapping_fingerprint({
                "unit": "lines", "budgets": list(BASELINE_LINE_BUDGETS),
                "packing": "ranked-prefix-whole-result-stop-on-overflow",
            }),
        },
        "k": TOP_K, "warmups_per_cell": 1, "repetitions_per_cell": REPETITIONS,
        "observations": results,
    }, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
