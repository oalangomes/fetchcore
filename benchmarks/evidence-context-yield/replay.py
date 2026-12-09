"""Re-evaluate preserved targeted and Solr fusion spans without a backend."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from fetchcore.baseline import (
    BASELINE_CONTEXT_YIELD_METRICS_SPEC,
    BASELINE_LINE_BUDGETS,
    BASELINE_V1_METRICS_SPEC,
    RetrievalResultSpan,
    evaluate_line_budgeted_evidence,
    load_baseline_suite,
    mapping_fingerprint,
)

BENCHMARKS = Path(__file__).resolve().parents[1]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def ranked_spans(rows):
    spans = tuple(RetrievalResultSpan(**row) for row in rows)
    if not spans or any(
        span.rank != rank or span.line_start < 1 or span.line_end < span.line_start
        for rank, span in enumerate(spans, 1)
    ):
        raise ValueError("missing or invalid ranked spans")
    return spans


def targeted(suite, ground_truth):
    artifacts = BENCHMARKS / "targeted-exact" / "artifacts"
    published = json.loads((artifacts / "comparison.json").read_bytes())
    output = {}
    for representation, identity in published["representations"].items():
        payload = (artifacts / identity["artifact"]).read_bytes()
        raw = gzip.decompress(payload)
        if sha256(raw) != identity["uncompressed_sha256"]:
            raise ValueError("targeted artifact checksum mismatch")
        arm = json.loads(raw)
        if (arm["ground_truth_fingerprint"] != suite.fingerprint
                or arm["corpus"] != suite.corpus
                or arm["runner_sha256"] != identity["runner_sha256"]):
            raise ValueError("targeted evidence identity mismatch")
        results = defaultdict(list)
        rejected = defaultdict(int)
        for row in arm["observations"]:
            key = f'{row["query_id"]}/{row["signal_kind"]}/{row["policy"]}'
            if row["status"] == "rejected":
                rejected[key + "/" + row["error_category"]] += 1
                continue
            if row["status"] != "success":
                raise ValueError("unknown targeted observation status")
            spans = ranked_spans(row["result_spans"])
            if sum(span.line_count for span in spans) != row["returned_line_count"]:
                raise ValueError("targeted recorded line cost mismatch")
            results[key].append([
                item.to_mapping()
                for item in evaluate_line_budgeted_evidence(ground_truth[row["query_id"]], spans)
            ])
        output[representation] = {
            "source": {
                **{field: arm[field] for field in (
                    "measured_runtime_commit", "runtime_source_sha256", "base_revision", "runner_sha256",
                    "query_set_sha256", "python", "projection", "settings", "k",
                )},
                "sha256": sha256(payload), "uncompressed_sha256": sha256(raw),
            },
            "rejected": dict(rejected),
            "cells": {key: {"observations": len(rows), "line_budgets": rows[0]}
                      for key, rows in results.items() if all(row == rows[0] for row in rows)},
        }
        if len(output[representation]["cells"]) != len(results):
            raise ValueError("targeted cells have varying budget observations")
    return output


def fusion(path, suite, ground_truth):
    raw = path.read_bytes()
    data = json.loads(raw)
    identity = data["identity"]
    if (
        identity["ground_truth_fingerprint"] != suite.fingerprint
        or identity["metrics_fingerprint"] != mapping_fingerprint(BASELINE_V1_METRICS_SPEC)
        or identity["context_yield_metrics_fingerprint"] != mapping_fingerprint(
            BASELINE_CONTEXT_YIELD_METRICS_SPEC
        )
        or any(identity["corpus"][key] != suite.corpus[key] for key in ("repository", "revision"))
        or data["status"] != "complete"
    ):
        raise ValueError("fusion producer data is incompatible with the frozen rubric")
    rows = {}
    for query, row in data["queries"]["solr"].items():
        metrics = {}
        candidates = row["candidates"]
        prefixes = {
            "dense": sorted((c for c in candidates if c["dense"]), key=lambda c: c["dense"]["rank"])[:20],
            "hybrid": sorted(
                (c for c in candidates if c["fusion"] and c["fusion"]["returned"]),
                key=lambda c: c["fusion"]["fused_rank"],
            ),
        }
        for arm, prefix in prefixes.items():
            spans = ranked_spans([
                {"rank": rank, "id": c["id"], "source_ref": c["source_ref"],
                 "line_start": c["span"][0], "line_end": c["span"][1]}
                for rank, c in enumerate(prefix, 1)
                if c["revision"] == suite.corpus["revision"] and c["checksum"]
            ])
            if len(spans) != len(prefix) or sum(s.line_count for s in spans) != row[arm]["returned_line_count"]:
                raise ValueError(f"fusion span or provenance drift: {query}/{arm}")
            budgets = evaluate_line_budgeted_evidence(ground_truth[query], spans)
            if {str(b.line_budget): b.context_yield for b in budgets} != row[arm]["context_yield"]:
                raise ValueError(f"frozen ContextYield mismatch: {query}/{arm}")
            metrics[arm] = {**row[arm], "line_budgets": [b.to_mapping() for b in budgets]}
        rows[query] = {**metrics, "mrr_direction": row["mrr_direction"],
                       "fusion_output_fingerprint": row["fusion_output_fingerprint"]}
    if set(rows) != set(ground_truth):
        raise ValueError("fusion query coverage incomplete")
    return {"source_sha256": sha256(raw), "identity": identity, "queries": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fusion-channel-analysis", type=Path, required=True)
    args = parser.parse_args()
    suite = load_baseline_suite(BENCHMARKS / "baseline-v1" / "ground-truth.json")
    truth = {case.query_id: case.truth for case in suite.cases}
    print(json.dumps({
        "schema_version": 1,
        "corpus": suite.corpus, "ground_truth_fingerprint": suite.fingerprint,
        "line_budgets": BASELINE_LINE_BUDGETS,
        "metrics_fingerprint": mapping_fingerprint(BASELINE_CONTEXT_YIELD_METRICS_SPEC),
        "targeted": targeted(suite, truth),
        "frozen_solr_fusion": fusion(args.fusion_channel_analysis, suite, truth),
    }, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
