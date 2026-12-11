"""Aggregate the frozen observations and BENCH captures without querying services."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
import gzip
import json
from pathlib import Path
from statistics import fmean
import sys

from fetchcore.baseline import BaselineSuite, RetrievalResultSpan, percentile
from fetchcore.retrieval.fusion import FusionInput, FusionKernel, FusionRequest

from capture import BENCHMARKS, MASTER, TRUTH, classify, digest, requirements_hit

MODES = ("solr-lexical", "solr-dense", "solr-hybrid")
SCORES = (
    "source_recall_at_k", "evidence_recall_at_k", "span_coverage_at_k",
    "evidence_reciprocal_rank", "evidence_ndcg_at_k", "useful_context_line_ratio",
    "evidence_ground_truth_recovered", "evidence_ground_truth_total",
    "returned_line_count", "returned_chars", "candidates_examined",
)


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def mean(values):
    values = [value for value in values if value is not None]
    return round(fmean(values), 6) if values else None


def latency(values):
    if not values:
        return None
    samples = [round(value * 1_000) for value in values]
    return {f"p{quantile}": percentile(samples, quantile / 100) / 1_000 for quantile in (50, 95, 99)}


def row_summary(samples, timings, *, membership=(), budgets=(), payload=(), candidate_basis=None):
    result = {key: mean(row.get(key) for row in samples) for key in SCORES}
    result.update({
        "latency_ms": latency(timings), "latency_samples_ms": timings, "repetitions": len(samples),
        "sdk_json_bytes": mean(payload), "candidate_basis": candidate_basis,
        "requirement_hits_by_repetition": membership,
        "context_yield": {
            str(budget): mean(item["context_yield"] for items in budgets for item in items
                              if item["line_budget"] == budget)
            for budget in (100, 250, 500, 1000)
        },
    })
    return result


def hit_requirements(case, rows):
    spans = tuple(RetrievalResultSpan(
        item["rank"], item["id"], item["source_ref"], item["line_start"], item["line_end"],
    ) for item in rows)
    return requirements_hit(case, spans)


def hit_sets(rows, cases, span_key):
    return [hit_requirements(cases[row["query_id"]], row[span_key]) for row in rows]


def typed_metrics(metrics):
    renamed = dict(metrics)
    renamed["evidence_ground_truth_recovered"] = metrics["evidence_recall_at_k"]
    renamed["evidence_ground_truth_total"] = 1
    renamed["evidence_reciprocal_rank"] = metrics["evidence_mrr"]
    return renamed


def grouped(rows):
    output = defaultdict(list)
    for row in rows:
        output[row["query_id"]].append(row)
    return output


def historical(remember, cases):
    out = {}
    for version in ("V0.1", "V0.2", "V0.3", "V0.4"):
        base = f"baseline-v1/artifacts/{version}"
        cy = {a["arm"]["id"]: grouped(a["observations"])
              for a in remember(f"{base}/context-yield.json")["arms"]}
        run = remember(f"{base}/run.json")
        index = remember(f"{base}/indexing.json") if version in {"V0.1", "V0.4"} else None
        entry = out[f"baseline-v1/{version}"] = {"metadata": run, "indexing": index, "arms": {}}
        for arm in MODES:
            artifact = remember(f"{base}/{arm}.json")
            entry["arms"][arm] = {
                key: row_summary(rows, [r["duration_ms"] for r in rows], candidate_basis="historical backend telemetry",
                                 membership=hit_sets(rows, cases["neurotrack"], "result_spans"),
                                 budgets=[r["budgets"] for r in cy[arm][key]])
                for key, rows in grouped(artifact["observations"]).items()
            }

    for version in ("V0.1", "V0.2"):
        base = f"search-intent-v2/artifacts/evidence/{version}"
        run = remember(f"{base}/run.json")
        paired = remember(f"{base}/comparison.json")
        arms = ("local-lexical",) if version == "V0.1" else MODES
        for representation in ("legacy", "canonical"):
            entry = out[f"search-intent-v2/{representation}/{version}"] = {
                "metadata": run, "arms": {},
            }
            for arm in arms:
                artifact = remember(f"{base}/{arm}-{representation}.json.gz")
                budgets = grouped(artifact["line_budget_observations"])
                entry["arms"][arm] = {
                    key: row_summary(rows, [r["duration_ms"] for r in rows],
                                     candidate_basis="historical backend telemetry",
                                     membership=hit_sets(rows, cases["neurotrack"], "result_spans"),
                                     budgets=[r["metrics"] for r in budgets[key]])
                    for key, rows in grouped(artifact["observations"]).items()
                }
            entry["paired_artifact_sha256"] = digest(
                (BENCHMARKS / base / "comparison.json").read_bytes(),
            )
        out[f"search-intent-v2/paired/{version}"] = paired
    remember("search-intent-v2/artifacts/evidence-smoke/V0.2/run.json")
    remember("search-intent-v2/artifacts/corrective-smoke.json.gz")

    frozen = remember("evidence-context-yield/artifacts/solrcloud-v31.json.gz")
    entry = out["evidence-context-yield/SolrCloud-v31"] = {
        "metadata": {k: v for k, v in frozen.items() if k != "observations"}, "arms": defaultdict(dict),
    }
    for name, cell in frozen["observations"].items():
        if "/" not in name:
            continue
        key, mode = name.split("/")
        samples = cell["samples"]
        records = [cell["results"][sample["result"]] for sample in samples]
        entry["arms"]["solr-" + mode][key] = row_summary(
            records, [sample["sdk_acquisition_us"] / 1_000 for sample in samples],
            membership=hit_sets(records, cases["fetchcore"], "ranked_spans"),
            budgets=[record["line_budgets"] for record in records],
            payload=[sample["sdk_json_bytes"] for sample in samples],
            candidate_basis="historical Solr telemetry",
        )
    entry["structural"] = {name: cell for name, cell in frozen["observations"].items() if "/" not in name}
    out["evidence-context-yield/digest-history"] = remember("evidence-context-yield/artifacts/digest-history.json.gz")
    replay = remember("evidence-context-yield/artifacts/frozen-replay.json")
    out["evidence-context-yield/frozen-replay"] = replay

    for variant in ("r3", "r4", "r4-quiescent"):
        artifact = remember(f"typed-knowledge-retrieval/artifacts/backend-measurement-projection-{variant}.json.gz")
        entry = out[f"typed-knowledge-retrieval/{variant}"] = {
            "metadata": {key: artifact[key] for key in (
                "canonical", "embedding", "ground_truth_sha256", "indexing_fingerprint", "incremental",
                "performance_comparable", "product_revision", "snapshot_attestation", "projection_fingerprint",
            )},
            "arms": {},
        }
        for arm in (*MODES, "solr-targeted"):
            data = artifact["retrieval"][arm]
            entry["arms"][arm] = {
                key: row_summary(
                    [typed_metrics(r["metrics"]) for r in rows], [],
                    candidate_basis="historical Solr telemetry",
                    membership=[[key] if r["metrics"]["evidence_recall_at_k"] else [] for r in rows],
                    budgets=[list((r["metrics"]["context_yield_by_line_budget"] or {}).values()) for r in rows],
                )
                for key, rows in grouped(data["observations"]).items()
            }
            entry.setdefault("arm_latency_ms", {})[arm] = data["latency_ms"]

    for variant in ("results", "paired-results"):
        artifact = remember(f"embedded-sqlite-v1/{variant}.json.gz")
        for name, cell in artifact["cells"].items():
            arm, _, profile = name.rpartition("-")
            entry = out.setdefault(f"embedded-sqlite-v1/{profile}/{variant}", {"metadata": {}, "arms": {}})
            entry["metadata"][arm] = {key: value for key, value in cell.items() if key not in {"queries", "structure"}}
            entry["arms"][arm] = {
                key: row_summary(
                    [{"source_recall_at_k": row["source_recall"],
                      "evidence_recall_at_k": row["recovered"] / row["requirements"],
                      "evidence_ground_truth_recovered": row["recovered"],
                      "evidence_ground_truth_total": row["requirements"],
                      "returned_line_count": sum(span["line_end"] - span["line_start"] + 1 for span in row["spans"])}],
                    row["warm_ms"], budgets=[row["line_budgets"]],
                    membership=[hit_requirements(cases[profile][key], row["spans"])],
                )
                for key, row in cell["queries"].items()
            }
    out["targeted-exact"] = remember("targeted-exact/artifacts/comparison.json")
    out["targeted-exact/equivalence"] = remember("targeted-exact/artifacts/broad-equivalence.json")
    out["knowledge-mapping"] = remember("knowledge-mapping/observed.json")
    out["knowledge-mapping/registration"] = remember("knowledge-mapping/registration-revalidation.json")
    return out


def current(captures):
    out = {}
    for path in sorted(captures):
        data = read(path)
        assert data["producer_commit"] == MASTER and data["producer"]["python"] == "3.15.3"
        label = path.name.removesuffix(".json.gz")
        entries = out[label] = {
            "identity": {key: value for key, value in data.items() if key != "queries"},
            "capture_file_sha256": digest(path.read_bytes()),
            "suites": {},
        }
        for suite, rows in data["queries"].items():
            entry = entries["suites"][suite] = {"arms": defaultdict(dict), "classes": {}}
            for key, row in rows.items():
                entry["classes"][key] = row["intent_class"]
                for arm, cell in row["arms"].items():
                    if cell["error"]:
                        entry["arms"][arm][key] = {"error": cell["error"]}
                        continue
                    results = [cell["outcomes"][sample["outcome"]] for sample in cell["samples"]]
                    metrics = [typed_metrics(result["metrics"]) if suite == "typed-knowledge-retrieval"
                               else result["metrics"] for result in results]
                    budgets = [
                        result["metrics"].get("line_budgets") or
                        list((result["metrics"].get("context_yield_by_line_budget") or {}).values())
                        for result in results
                    ]
                    summary = row_summary(
                        metrics, cell["sdk_ms"], budgets=budgets,
                        membership=[result["requirements_hit"] for result in results],
                        payload=[sample["sdk_json_bytes"] for sample in cell["samples"]],
                        candidate_basis=("SQLite SQL rows materialized, not FTS postings" if arm == "sqlite"
                                         else "Solr retriever telemetry; not index postings or ANN visits"),
                    )
                    summary["warmup_ms"] = cell["warmup_ms"]
                    summary["outcome_count"] = len(cell["outcomes"])
                    summary["fusion_replays_verified"] = sum(check_fusion(outcome) for outcome in cell["outcomes"].values())
                    summary["ranked_ids_sha256"] = sorted({
                        digest(json.dumps([hit["id"] for hit in outcome["hits"]]).encode())
                        for outcome in cell["outcomes"].values()
                    })
                    entry["arms"][arm][key] = summary
    return out


INTENT_CLASSES = {
    "medication-update-owner-service": "code-behavior",
    "medication-create-controller-validation": "code-behavior",
    "medication-controller-tests": "tests",
    "mfa-totp-service": "code-behavior",
    "mfa-http-routes": "code-behavior",
    "mfa-controller-errors": "code-behavior",
    "mfa-route-tests": "tests",
    "health-resource-collection": "code-behavior",
    "health-controller": "code-behavior",
    "health-controller-tests": "tests",
    "home-active-subject-data": "code-behavior",
    "home-prompt-controller": "code-behavior",
    "ai-controller-queue": "code-behavior",
    "ai-queue-subject-context": "code-behavior",
    "ai-worker-processing": "code-behavior",
    "runtime-config-queue-concurrency": "runtime-configuration",
    "docker-local-runtime": "runtime-configuration",
    "architecture-overview": "architecture-and-guidance",
    "ai-component-architecture": "architecture-and-guidance",
    "agent-development-rules": "architecture-and-guidance",
}


def aggregate(arms, classes):
    result = {}
    for arm, rows in arms.items():
        by_class = defaultdict(list)
        for key, row in rows.items():
            if "error" not in row:
                by_class["all"].append(row)
                by_class[classes[key]].append(row)
        result[arm] = {}
        for group, values in by_class.items():
            summary = {key: mean(v[key] for v in values) for key in SCORES}
            summary["query_count"] = len(values)
            summary["latency_ms"] = latency([ms for row in values for ms in row["latency_samples_ms"]])
            summary["queries_with_candidate_count"] = sum(row["candidates_examined"] is not None for row in values)
            summary["queries_with_line_budget"] = sum(row["context_yield"]["100"] is not None for row in values)
            summary["mean_sdk_json_bytes"] = mean(v["sdk_json_bytes"] for v in values)
            summary["queries_with_sdk_json_sizes"] = sum(row["sdk_json_bytes"] is not None for row in values)
            summary["context_yield"] = {k: mean(v["context_yield"][k] for v in values)
                                        for k in ("100", "250", "500", "1000")}
            total = summary["evidence_ground_truth_total"]
            recovered = summary["evidence_ground_truth_recovered"]
            lines = summary["returned_line_count"]
            summary["evidence_recall_micro"] = round(recovered / total, 6) if total else None
            summary["requirements_per_1000_returned_lines"] = round(1000 * recovered / lines, 6) if lines else None
            times = [mean(row["latency_samples_ms"]) for row in values]
            total_time = sum(timing for timing in times if timing is not None)
            summary["requirements_per_sdk_second"] = (
                round(1000 * recovered * len(values) / total_time, 6)
                if total_time and all(timing is not None for timing in times) else None
            )
            result[arm][group] = summary
    return result


def check_fusion(outcome):
    fields = outcome["fusion"]
    if not fields.get("fusion_input"):
        return False
    replay = FusionKernel().fuse(FusionRequest(
        input=FusionInput.from_mapping(fields["fusion_input"]), strategy="rrf",
        parameters=fields["fusion_parameters"],
    ))
    assert replay.input_fingerprint == fields["fusion_input_fingerprint"]
    assert replay.output_fingerprint == fields["fusion_output_fingerprint"]
    return True


def stable_membership(row):
    samples = row.get("requirement_hits_by_repetition", ())
    sets = {frozenset(sample) for sample in samples}
    return next(iter(sets)) if len(sets) == 1 else None


def marginal(arms, truth):
    report = {}
    for key, required in truth.items():
        hits = {}
        measured = set()
        for arm, rows in arms.items():
            if key not in rows or "error" in rows[key]:
                continue
            measured.add(arm)
            if (membership := stable_membership(rows[key])) is not None:
                hits[arm] = membership
        if len(hits) < 2:
            continue
        row = {
            "covered_by_all_measured_arms": sorted(set.intersection(*(set(value) for value in hits.values()))),
            "missed_by_all_measured_arms": sorted(required.difference(*hits.values())),
            "arms_with_stable_observations": sorted(hits),
            "arms_with_unstable_observations": sorted(measured - hits.keys()),
        }
        sqlite, lexical, dense, hybrid = (hits.get(arm) for arm in ("sqlite", *MODES))
        if lexical is not None and dense is not None:
            row["dense_only_vs_lexical"] = sorted(dense - lexical)
            row["lexical_only_vs_dense"] = sorted(lexical - dense)
        if all(value is not None for value in (lexical, dense, hybrid)):
            row["rrf_dropped_from_channel_union"] = sorted((lexical | dense) - hybrid)
            row["rrf_added_beyond_channel_top_k"] = sorted(hybrid - (lexical | dense))
            row["hybrid_minus_lexical_recovered"] = len(hybrid) - len(lexical)
        if sqlite is not None and lexical is not None:
            row["sqlite_only_vs_lexical"] = sorted(sqlite - lexical)
            row["lexical_only_vs_sqlite"] = sorted(lexical - sqlite)
        if sqlite is not None and hybrid is not None:
            row["sqlite_minus_hybrid_recovered"] = len(sqlite) - len(hybrid)
        report[key] = row
    return report


def paired(current_data, truth_sets):
    result = {}
    for profile, truth in truth_sets.items():
        lexical = current_data.get(f"current-{profile}-lexical")
        vector = current_data.get(f"current-{profile}-vectors")
        if lexical is None and vector is None:
            continue
        if lexical and vector:
            assert lexical["identity"]["corpus"] == vector["identity"]["corpus"]
            for key in ("ground_truth_sha256", "extraction"):
                assert lexical["identity"][key] == vector["identity"][key]
            for key in ("semantic_corpus_digest", "corpus_checksum"):
                assert lexical["identity"]["canonical"][key] == vector["identity"]["canonical"][key]
            for key in ("projection_fingerprint", "indexing_fingerprint", "revision"):
                assert lexical["identity"]["snapshots"]["solr"][key] == vector["identity"]["snapshots"]["solr"][key]
        suites = (lexical or vector)["suites"]
        for name in suites:
            lexical_arms = lexical["suites"][name]["arms"] if lexical else {}
            vector_arms = vector["suites"][name]["arms"] if vector else {}
            common = lexical_arms.get("solr-lexical", {}).keys() & vector_arms.get("solr-lexical", {}).keys()
            changed_orders = [
                key for key in sorted(common)
                if lexical_arms["solr-lexical"][key].get("ranked_ids_sha256")
                != vector_arms["solr-lexical"][key].get("ranked_ids_sha256")
            ]
            rows = {**lexical_arms, **vector_arms}
            result[name] = {
                "lexical_only_vs_vector_snapshot_order_mismatches": changed_orders,
                "queries": marginal(rows, truth),
            }
    return result


def historical_deltas(history, live):
    comparisons = (
        ("baseline-v1/V0.4", "neurotrack", "baseline-v1", {}),
        ("search-intent-v2/legacy/V0.2", "neurotrack", "search-intent-v2/legacy", {}),
        ("search-intent-v2/canonical/V0.2", "neurotrack", "search-intent-v2/canonical", {}),
        ("typed-knowledge-retrieval/r4-quiescent", "typed", "typed-knowledge-retrieval", {}),
        ("evidence-context-yield/SolrCloud-v31", "fetchcore", "evidence-context-yield", {}),
        ("embedded-sqlite-v1/fetchcore/paired-results", "fetchcore", "evidence-context-yield", {"solr-lexical": "solr"}),
        ("embedded-sqlite-v1/retrievalgate/paired-results", "retrievalgate", "embedded-sqlite-v1", {"solr-lexical": "solr"}),
    )
    quality = SCORES[:6]
    output = {}
    for frozen, profile, suite, aliases in comparisons:
        old = history[frozen]["arms"]
        entry = output[frozen] = {}
        for kind in ("lexical", "vectors"):
            entry_key = f"current-{profile}-{kind}"
            if entry_key not in live:
                continue
            arms = live[entry_key]["suites"][suite]["arms"]
            for arm, rows in arms.items():
                historical_arm = old.get(aliases.get(arm, arm), {})
                if frozen == "evidence-context-yield/SolrCloud-v31" and arm == "solr-lexical":
                    historical_arm = {**old["solr-lexical"], **old["solr-targeted"]}
                for key in rows.keys() & historical_arm.keys():
                    now, then = rows[key], historical_arm[key]
                    changes = {metric: round(now[metric] - then[metric], 6) for metric in quality
                               if now.get(metric) is not None and then.get(metric) is not None}
                    if changes:
                        entry.setdefault(entry_key, {}).setdefault(arm, {})[key] = changes
    return output


def export_queries(output, live):
    fields = (
        "capture", "corpus", "suite", "intent_class", "query", "arm", "error",
        *SCORES, "p50_ms", "p95_ms", "p99_ms", "sdk_json_bytes", "candidate_basis",
        "yield_100", "yield_250", "yield_500", "yield_1000",
    )
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fields, lineterminator="\n")
        writer.writeheader()
        for label, capture in sorted(live.items()):
            corpus = capture["identity"]["corpus"]["repository"]
            for suite, data in sorted(capture["suites"].items()):
                for arm, rows in sorted(data["arms"].items()):
                    for key, row in sorted(rows.items()):
                        writer.writerow({
                            "capture": label, "corpus": corpus, "suite": suite, "query": key, "arm": arm,
                            "intent_class": data["classes"][key],
                            **{field: row.get(field) for field in (*SCORES, "sdk_json_bytes", "candidate_basis", "error")},
                            **{f"{p}_ms": (row.get("latency_ms") or {}).get(p) for p in ("p50", "p95", "p99")},
                            **{f"yield_{size}": value for size, value in row.get("context_yield", {}).items()},
                        })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_dir", type=Path)
    parser.add_argument("--query-csv", type=Path)
    args = parser.parse_args()
    frozen_files = {}

    def remember(relative):
        path = BENCHMARKS / relative
        frozen_files[relative] = digest(path.read_bytes())
        return read(path)

    profiles = {name: remember(path) for name, path in TRUTH.items()}
    cases = {name: {case.query_id: case for case in BaselineSuite.from_mapping(truth).cases}
             for name, truth in profiles.items() if name != "typed"}
    classes = {name: {query["id"]: query.get("intent_class") or classify(cases[name][query["id"]].intent)
                      for query in truth["queries"]} for name, truth in profiles.items() if name != "typed"}
    classes["typed"] = {case["id"]: case["kind"] for case in profiles["typed"]["acquisition_cases"]}
    history = historical(remember, cases)
    live = current(args.artifact_dir.glob("current-*.json.gz"))
    for name, entry in history.items():
        if "arms" not in entry:
            continue
        if name.startswith("search-intent-v2"):
            categories = INTENT_CLASSES
        elif name.startswith("embedded-sqlite"):
            categories = classes[name.split("/")[1]]
        elif name.startswith("evidence-context-yield"):
            categories = classes["fetchcore"]
        elif name.startswith("typed"):
            categories = classes["typed"]
        else:
            categories = INTENT_CLASSES
        entry["class_aggregates"] = aggregate(entry["arms"], categories)
    for data in live.values():
        for name, suite in data["suites"].items():
            if name == "baseline-v1" or name.startswith("search-intent-v2"):
                assert suite["classes"].keys() == INTENT_CLASSES.keys()
                suite["classes"] = INTENT_CLASSES
            suite["class_aggregates"] = aggregate(suite["arms"], suite["classes"])

    truth_sets = {name: {key: {req.id for req in case.truth.requirements} for key, case in rows.items()}
                  for name, rows in cases.items()}
    truth_sets["typed"] = {row["id"]: {row["id"]} for row in profiles["typed"]["ranking_ground_truth"]}
    for name, entry in history.items():
        if "arms" not in entry or name.startswith("embedded-sqlite"):
            continue
        profile = ("fetchcore" if name.startswith("evidence-context-yield") else
                   "typed" if name.startswith("typed-knowledge-retrieval") else "neurotrack")
        entry["marginal_by_query"] = marginal(entry["arms"], truth_sets[profile])
    output = {
        "schema_version": 1, "historical": history, "current": live, "frozen_input_sha256": frozen_files,
        "current_paired": paired(live, truth_sets),
        "historical_deltas_by_query": historical_deltas(history, live),
    }
    if args.query_csv is not None:
        export_queries(args.query_csv, live)
    encoded = json.dumps(output, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    sys.stdout.buffer.write(gzip.compress(encoded.encode(), mtime=0))


if __name__ == "__main__":
    main()
