"""Replay payload variants on pinned mappings without acquiring or reordering candidates."""

from __future__ import annotations

import argparse
from collections import Counter
from functools import cache
import gzip
import hashlib
import json
import lzma
from pathlib import Path
import re
from statistics import median
import subprocess
from time import perf_counter_ns

from mcp.types import CallToolResult, TextContent
from pydantic_core import to_json

from fetchcore.baseline import (
    BaselineSuite,
    evaluate_line_budgeted_evidence,
    evaluate_retrieval,
    percentile,
)
from fetchcore.retrieval.contracts import KnowledgeSearchResponse, SearchResult

HERE = Path(__file__).resolve().parent
DIAGNOSTICS = {
    "candidate_order_before_cutoff",
    "candidate_sources_before_cutoff",
    "fusion_input",
    "normalized_score_distribution",
    "raw_score_distribution",
    "solr_query",
    "solr_lexical_query",
    "solr_dense_query",
    "typed_query_mapping",
}
HIT_DIAGNOSTICS = {"raw_solr_score", "raw_solr_vector_score", "provider_relevance_score"}
PROVENANCE_FIELDS = (
    "source_ref",
    "slice_ref",
    "revision",
    "checksum",
    "line_start",
    "line_end",
    "provenance",
)
TOKEN = re.compile(r"\w+")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def size(text):
    return {"bytes": len(text.encode()), "chars": len(text)}


def payload_size(value):
    return size(compact(value))


def measure(encode):
    started = perf_counter_ns()
    result = encode()
    return result, round((perf_counter_ns() - started) / 1000)


def mcp_result(payload, *, graph=False):
    text = compact(payload) if graph else to_json(payload, fallback=str, indent=2).decode()
    return CallToolResult(content=[TextContent(type="text", text=text)], structuredContent=payload)


def choose_fields(payload):
    metadata = payload["metadata"]
    omitted = sorted(DIAGNOSTICS & metadata.keys())
    results = []
    for hit in payload["results"]:
        keys = sorted(HIT_DIAGNOSTICS & hit["metadata"].keys())
        results.append(
            {
                **hit,
                "metadata": {
                    key: value for key, value in hit["metadata"].items() if key not in keys
                },
                **({"omitted_diagnostics": keys} if keys else {}),
            }
        )
    return {
        **payload,
        "results": results,
        "metadata": {key: value for key, value in metadata.items() if key not in omitted},
        "payload_selection": {"mode": "diagnostics_opt_out", "omitted_diagnostics": omitted},
    }


def choose_observations(payload, intent):
    terms = set(TOKEN.findall(intent.get("canonical_query", "").casefold()))
    terms.update(anchor["value"].casefold() for anchor in intent.get("anchors", []))
    results = []
    for hit in payload["results"]:
        values = terms | {signal["value"].casefold() for signal in hit.get("matched_signals", [])}
        values.update(
            value.casefold()
            for match in hit.get("query_matches", [])
            for value in match["matched_values"]
        )
        original = hit.get("observations", [])
        selected = [obs for obs in original if not values or obs["value"].casefold() in values]
        results.append(
            {
                **hit,
                "observations": selected,
                "observation_selection": {
                    "available": len(original),
                    "omitted": len(original) - len(selected),
                },
            }
        )
    return {**payload, "results": results, "payload_selection": {"mode": "query_signal_values"}}


def progressive(payload, repository):
    results = []
    for hit in payload["results"]:
        results.append(
            {
                **{key: value for key, value in hit.items() if key != "content"},
                "source_follow_up": {
                    "repository": repository,
                    "source_ref": hit["source_ref"],
                    "revision": hit["revision"],
                    "checksum": hit["metadata"]["source_checksum"],
                    "line_start": hit["line_start"],
                    "line_end": hit["line_end"],
                },
            }
        )
    return {**payload, "results": results, "payload_selection": {"mode": "content_deferred"}}


def coordinates(payload):
    return [
        (
            h["id"],
            h["source_ref"],
            h["revision"],
            h["checksum"],
            h["line_start"],
            h["line_end"],
            h["knowledge_type"],
            h["metadata"]["source_checksum"],
            h["metadata"]["chunk_ref"],
        )
        for h in payload["results"]
    ]


def evidence(payload, case, rubric, source_reads=()):
    """Count reviewed facts by delivered source coverage and typed proof by identity."""
    # JSON input key ordering is irrelevant to source identity.
    by_ref = {frozenset(row["request"].items()): row["payload"] for row in source_reads}
    results = []
    for hit in payload["results"]:
        start, end, content = hit["line_start"], hit["line_end"], hit.get("content")
        if content is None and source_reads:
            source = by_ref[frozenset(hit["source_follow_up"].items())]
            start, end, content = source["line_start"], source["line_end"], source["content"]
        if content is not None:
            results.append(
                SearchResult(
                    id=hit["id"],
                    source=hit["source"],
                    source_ref=hit["source_ref"],
                    line_start=start,
                    line_end=end,
                    content=content,
                    score=0,
                    knowledge_type=hit["knowledge_type"],
                )
            )

    quality = evaluate_retrieval(
        KnowledgeSearchResponse("replay", "success", tuple(results)),
        case.truth,
        iteration=1,
        k=5,
    )
    proof = {}
    for group, fields in (
        ("observations", ("category", "subtype", "value")),
        ("relationships", ("type", "target")),
    ):
        matched = []
        for expected in rubric.get(group, []):
            if any(
                h["source"] == expected["path"]
                and h["line_start"] <= expected["line"] <= h["line_end"]
                and any(
                    all(item.get(field) == expected[field] for field in fields)
                    for item in h.get(group, [])
                )
                for h in payload["results"]
            ):
                matched.append("/".join(expected[field] for field in fields))
        proof[group] = matched

    return {
        **proof,
        "evidence": quality.evidence_ground_truth_recovered,
        "evidence_recall": quality.evidence_recall_at_k,
        "span_coverage": quality.span_coverage_at_k,
        "context_yield": {
            row.line_budget: row.context_yield
            for row in evaluate_line_budgeted_evidence(case.truth, quality.result_spans)
        },
        "source_lines": quality.returned_line_count,
        "source_chars": quality.returned_chars,
        "code_lines": sum(
            h.line_end - h.line_start + 1 for h in results if h.knowledge_type == "code"
        ),
    }


def field_volume(payload):
    fields = Counter()
    for hit in payload["results"]:
        for key, value in hit.items():
            fields[f"result.{key}"] += payload_size({key: value})["bytes"] - 2
        seen = set()
        for obs in hit.get("observations", []):
            for key in PROVENANCE_FIELDS:
                if key in obs:
                    pair = (key, obs[key])
                    if pair in seen:
                        fields["observation.repeated_provenance"] += (
                            payload_size({key: obs[key]})["bytes"] - 2
                        )
                    seen.add(pair)
    fields["response.metadata"] = payload_size(payload["metadata"])["bytes"]
    fields["response.telemetry"] = payload_size(payload.get("telemetry", {}))["bytes"]
    return fields


def size_medians(records):
    return {key: median(row[key] for row in records) for key in records[0]}


def timings(values):
    return {f"p{q}_us": percentile(values, q / 100) for q in (50, 95, 99)}


def scope_of_rank(row):
    return [
        (
            v["id"],
            v["source_ref"],
            v["revision"],
            v["checksum"],
            v["source_checksum"],
            v["line_start"],
            v["line_end"],
        )
        for v in row["ranked_spans"]
    ]


def run_cell(name, cell, original, case=None, rubric=None, intent=None, repository=None):
    ranked = case is not None
    sizes = {arm: [] for arm in "ABCDE" if ranked or arm in "AB"}
    encode_times = {arm: [] for arm in sizes}
    both_visible = []
    scopes = [scope_of_rank(row) for row in original["results"].values()] if ranked else []
    outcomes = {}
    reads = []
    fields = Counter()
    for sample in cell["samples"]:
        row = cell["results"][sample["result"]]
        payload = row["payload"]
        encoded, elapsed = measure(
            lambda payload=payload: mcp_result(
                payload, graph=name == "navigate_graph"
            ).model_dump_json(by_alias=True, exclude_none=True)
        )
        wire = json.loads(encoded)
        require(
            json.loads(wire["content"][0]["text"]) == wire["structuredContent"] == payload,
            f"{name}: MCP representations differ",
        )
        sizes["A"].append(size(encoded))
        encode_times["A"].append(elapsed)
        body, elapsed = measure(lambda payload=payload: compact(payload))
        visible_text = size(wire["content"][0]["text"])
        both_visible.append({key: visible_text[key] + value for key, value in size(body).items()})
        sizes["B"].append(size(body))
        encode_times["B"].append(elapsed)
        require(
            size(body) == {"bytes": sample["sdk_json_bytes"], "chars": sample["sdk_json_chars"]},
            f"{name}: frozen SDK size drift",
        )
        if not ranked:
            require(
                {k: v for k, v in row.items() if k != "payload"} in original["results"].values(),
                f"{name}: structured adjudication drift",
            )
            continue

        require(scope_of_rank(row) in scopes, f"{name}: ordered candidates differ from #76")
        fields.update(field_volume(payload))
        source_reads = sample["source_reads"]
        variants = {"B": payload}
        for arm, transform in (
            ("C", lambda payload=payload: choose_fields(payload)),
            ("D", lambda payload=payload: choose_observations(payload, intent)),
            ("E", lambda payload=payload: progressive(payload, repository)),
        ):

            def render(transform=transform):
                selected = transform()
                return selected, compact(selected)

            (variant, encoded), elapsed = measure(render)
            require(
                coordinates(payload) == coordinates(variant), f"{name}/{arm}: hit identity drift"
            )
            require(
                all(
                    original.get("query_matches") == hit.get("query_matches")
                    and original.get("relationships") == hit.get("relationships")
                    for original, hit in zip(payload["results"], variant["results"], strict=True)
                ),
                f"{name}/{arm}: typed matches or relations changed",
            )
            sizes[arm].append(size(encoded))
            encode_times[arm].append(elapsed)
            variants[arm] = variant

        proof = {arm: evidence(variant, case, rubric) for arm, variant in variants.items()}
        proof["E_after_source_reads"] = evidence(variants["E"], case, rubric, source_reads)
        for key, value in proof["B"].items():
            expected_key = {
                "evidence": "evidence_ground_truth_recovered",
                "evidence_recall": "evidence_recall_at_k",
                "span_coverage": "span_coverage_at_k",
                "source_lines": "returned_line_count",
            }.get(key)
            if expected_key is not None:
                require(value == row[expected_key], f"{name}: baseline proof drift for {key}")
        for k in ("B", "C", "D"):
            require(
                proof[k]["span_coverage"] == proof["B"]["span_coverage"],
                f"{name}/{k}: source span coverage drift",
            )
        for arm, variant in variants.items():
            proof[arm]["observations_delivered"] = sum(
                len(h.get("observations", [])) for h in variant["results"]
            )
        first_text = sum(len(hit["content"].encode()) for hit in payload["results"])
        returned_text = sum(len(read["payload"]["content"].encode()) for read in source_reads)
        recovered = {frozenset(read["request"].items()): read["payload"] for read in source_reads}
        checks = Counter()
        for before, reference in zip(payload["results"], variants["E"]["results"], strict=True):
            after = recovered[frozenset(reference["source_follow_up"].items())]
            if before["line_end"] != after["line_end"]:
                checks["range_shortened"] += 1
            elif before["content"].removesuffix("\n") == after["content"]:
                checks["same_after_one_final_lf"] += 1
            else:
                checks["other_content_difference"] += 1
        proof["E_after_source_reads"]["content_comparison"] = dict(checks)

        serialized = [payload_size(read["payload"]) for read in source_reads]
        reads.append(
            {
                "calls": len(source_reads),
                "source_bytes": returned_text,
                "ranked_source_bytes": first_text,
                "response_bytes": sum(entry["bytes"] for entry in serialized),
                "response_chars": sum(entry["chars"] for entry in serialized),
                "acquisition_us": sum(read["sdk_acquisition_us"] for read in source_reads),
                "mapping_and_json_us": sum(read["mapping_and_json_us"] for read in source_reads),
                "solr_calls": sum(sum(read["solr_requests"].values()) for read in source_reads),
            }
        )
        outcomes[compact(proof)] = proof

    result = {
        "first_response_median": {arm: size_medians(values) for arm, values in sizes.items()},
        "both_representations_visible_median": size_medians(both_visible),
        "replay_serialization": {arm: timings(samples) for arm, samples in encode_times.items()},
        "initial_acquisition": timings([s["sdk_acquisition_us"] for s in cell["samples"]]),
        "live_sdk_mapping_and_json": timings([s["mapping_and_json_us"] for s in cell["samples"]]),
    }
    if ranked:
        result.update(
            proof=list(outcomes.values()),
            field_bytes_average={
                key: round(value / len(reads)) for key, value in fields.most_common()
            },
            source_follow_up_median=size_medians(reads),
            total_response_median={
                arm: size_medians(
                    [
                        {key: initial[key] + extra[key] for key in initial}
                        for initial, extra in zip(values, additions, strict=True)
                    ]
                )
                for arm, values, additions in (
                    ("C_full_replay", sizes["C"], sizes["B"]),
                    ("D_full_replay", sizes["D"], sizes["B"]),
                    (
                        "E_all_source_reads",
                        sizes["E"],
                        [
                            {"bytes": r["response_bytes"], "chars": r["response_chars"]}
                            for r in reads
                        ],
                    ),
                )
            },
        )
    else:
        result["proof"] = [
            {k: v for k, v in row.items() if k != "payload"} for row in cell["results"].values()
        ]
    return result


@cache
def git_lines(revision, path):
    return subprocess.check_output(["git", "show", f"{revision}:{path}"], text=True).splitlines()


def replay(bundle, original, gt, rubric):
    require(
        bundle["publication_before_and_after"] == original["publication_before_and_after"]
        and bundle["config"] == original["config"]
        and bundle["producer"] == original["producer"],
        "capture binding, profile or producer differs from #76",
    )
    require(
        bundle["scope"] == original["scope"] == gt["corpus"]
        and gt["corpus"]["revision"] == rubric["revision"],
        "rubric and corpus revision mismatch",
    )
    cases = {case.query_id: case for case in BaselineSuite.from_mapping(gt).cases}
    intents = {row["id"]: row["intent"] for row in gt["queries"]}
    for case in rubric["cases"].values():
        for fact in case.get("observations", []) + case.get("relationships", []):
            require(
                fact["anchor"] in git_lines(rubric["revision"], fact["path"])[fact["line"] - 1],
                f"invalid reviewed fact: {fact}",
            )
    output = {}
    require(
        bundle["observations"].keys() == original["observations"].keys(), "missing baseline cells"
    )
    for name, cell in bundle["observations"].items():
        case = name.split("/")[0]
        require(len(cell["samples"]) == bundle["repetitions_per_cell"], "missing repetitions")
        output[name] = run_cell(
            name,
            cell,
            original["observations"][name],
            cases.get(case),
            rubric["cases"].get(case),
            intents.get(case),
            bundle["scope"]["repository"],
        )
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("full_capture", type=Path)
    args = parser.parse_args()
    with lzma.open(args.full_capture, "rt") as stream:
        bundle = json.load(stream)
    with gzip.open(HERE / "artifacts/solrcloud-v31.json.gz", "rt") as stream:
        baseline = json.load(stream)
    rubric = json.loads((HERE / "payload-ground-truth.json").read_bytes())
    ground_truth = json.loads((HERE / "ground-truth.json").read_bytes())
    print(
        json.dumps(
            {
                "full_capture_sha256": hashlib.sha256(args.full_capture.read_bytes()).hexdigest(),
                "samples_per_cell": bundle["repetitions_per_cell"],
                "scope": bundle["scope"],
                "cells": replay(bundle, baseline, ground_truth, rubric),
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
