#!/usr/bin/env python3
"""Compare fixed caller-provided acquisition forms on the frozen federation corpus."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
import json
from pathlib import Path
import subprocess
import time

import fetchcore
from fetchcore.application import FederatedHit, FindSymbolRequest, SearchRequest
from fetchcore.application.federation import rank_reciprocal
from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.retrieval.contracts import Anchor, KnowledgeSearchError, SearchIntent

from diagnose import assert_registered, bind, capture, digest, encoded, snapshot_view, source_inventory
from run import TRUTH, check, coordinates, label, measure, percentiles, verify_blobs

MANIFEST = Path(__file__).with_name("acquisition-inputs.json")
FROZEN_INPUT_SHA = "9116b8378f81c3db4e486baf26cf00ca7e640e4fe510ae167afbf0206c6820a5"


def identity(hit):
    return (
        hit.id, hit.source, hit.source_ref, hit.revision, hit.line_start, hit.line_end,
        hit.checksum, hit.metadata.get("source_checksum"),
    )


def policies(forms, arm, budget):
    if arm == "focus":
        check(len(forms["focus"]) == len(budget["focus_calls"]), "invalid number of explicit foci")
        return tuple(zip(forms["focus"], budget["focus_calls"], strict=True))
    return ((forms[arm], budget["local"]),)


def invoke(repo, item, text, limit):
    started = time.perf_counter()
    request = SearchRequest(intent=SearchIntent(canonical_query=text), repository=repo, limit=limit)
    try:
        response = item.search(request)
    except KnowledgeSearchError as exc:
        return None, {
            "requested_k": limit, "status": "refused", "category": exc.category,
            "translation": exc.metadata.get("intent_translation"),
            "metadata": exc.metadata, "wall_ms": (time.perf_counter() - started) * 1000,
        }
    wall = (time.perf_counter() - started) * 1000
    check(response.status in ("success", "found", "not_found"), f"unexpected backend status: {repo}")
    check(len(response.results) <= limit and response.metadata["snapshot_revision"] == item.snapshot["revision"]
          and response.metadata["snapshot_corpus_checksum"] == item.snapshot["corpus_checksum"],
          f"result drift or budget breach: {repo}")
    check(all(h.revision == item.snapshot["revision"] and h.metadata.get("repository") == repo
              for h in response.results), f"evidence escaped its pinned binding: {repo}")
    return response, {
        "requested_k": limit, "wall_ms": wall, "status": "searched" if response.results else "empty",
        "translation": response.metadata.get("intent_translation"),
        "backend_truncated": response.metadata.get("output_truncated"),
    }


def merge_local(repo, calls, local_limit):
    lists = [response.results if response is not None else () for response, _ in calls]
    merged = {}
    contributions = {}
    for slots in zip_longest(*lists):
        for focus, result in enumerate(slots, 1):
            if result is None:
                continue
            if result.id in merged:
                check(identity(merged[result.id]) == identity(result), f"conflicting local identity: {repo}")
            else:
                merged[result.id] = result
            contributions.setdefault(result.id, []).append(focus)
    check(len(merged) <= local_limit, "unique local candidates exceeded the budget")
    ranked = tuple(FederatedHit(repo, rank, hit) for rank, hit in enumerate(merged.values(), 1))
    return ranked, contributions


def acquire(pinned, registry, plan, budget):
    started = time.perf_counter()
    for repo, item in pinned.items():
        assert_registered(registry, repo, item.scope)

    def run_repository(repo):
        calls = [invoke(repo, pinned[repo], text, k) for text, k in plan]
        return repo, calls, *merge_local(repo, calls, budget["local"])

    with ThreadPoolExecutor(max_workers=budget["workers"]) as executor:
        lists = list(executor.map(run_repository, pinned))
    candidates = tuple(hit for _, _, local, _ in lists for hit in local)
    check(len(candidates) <= budget["global_window"], "global window exceeded")
    fusion_started = time.perf_counter()
    ranking = rank_reciprocal(candidates)
    ended = time.perf_counter()
    return lists, ranking, (ended - started) * 1000, (ended - fusion_started) * 1000


def call_metrics(repo, response, diagnostic, expected):
    if response is None:
        return {
            **diagnostic, "candidates_received": 0, "backend_candidates_examined": None,
            "query_embeddings_completed": None, "query_embeddings_reused": None, "payload_bytes": None,
        }
    telemetry = response.telemetry
    stages = telemetry.stages if telemetry else ()
    ranked = [coordinates(FederatedHit(repo, rank, result), expected)
              for rank, result in enumerate(response.results, 1)]
    return {
        **diagnostic,
        "candidates_received": len(ranked),
        "backend_candidates_examined": telemetry.candidates_examined if telemetry else None,
        "backend_budget": telemetry.budget if telemetry else None,
        "query_embeddings_completed": sum(stage.name == "embedding" for stage in stages),
        "query_embeddings_reused": 0,
        "backend_stages": [stage.to_mapping() for stage in stages],
        "payload_bytes": len(encoded(response.to_mapping())),
        "ranked": ranked,
    }


def first_ranks(hits, targets, *, global_rank=False):
    ranks = {item["id"]: None for item in targets}
    for index, hit in enumerate(hits, 1):
        for key in label(hit, targets):
            if ranks[key] is None:
                ranks[key] = index if global_rank else hit.local_rank
    return ranks


def measure_sample(pinned, registry, plan, budget, groups, targets):
    lists, ranked, duration, fusion_duration = acquire(pinned, registry, plan, budget)
    incoming_groups = first_ranks(ranked, targets)
    results = measure(ranked, groups, targets)
    # Keep the original rubric and both identities, before and after the global cutoff.
    results["first_rank_local"] = incoming_groups
    results["first_rank_full_fusion"] = first_ranks(ranked, targets, global_rank=True)
    results["first_rank_global"] = first_ranks(ranked[:budget["global_k"]], targets, global_rank=True)
    results["candidate_groups"] = sum(any(incoming_groups[key] is not None for key in group) for group in groups)
    results["candidate_group_recall"] = results["candidate_groups"] / len(groups) if groups else None
    results["candidate_to_global_lost_labels"] = sorted(
        key for key, rank in incoming_groups.items() if rank is not None and results["first_rank_global"][key] is None
    )
    results["latency_ms"] = duration
    results["fusion_ms"] = fusion_duration
    results["repositories"] = {}
    for repo, calls, local, contributions in lists:
        results["repositories"][repo] = {
            "snapshot": pinned[repo].snapshot["generation"],
            "calls": [
                call_metrics(repo, response, info, targets) for response, info in calls
            ],
            "unique_candidates": len(local),
            "first_admission_counts": [
                sum(focuses[0] == focus for focuses in contributions.values())
                for focus in range(1, len(calls) + 1)
            ],
            "ranked": [{**coordinates(hit, targets), "foci": contributions[hit.result.id]} for hit in local],
        }
    calls = [call for repo in results["repositories"].values() for call in repo["calls"]]
    results["cost"] = {
        "calls": len(calls), "requested_candidates": sum(call["requested_k"] for call in calls),
        "candidates_received": sum(call["candidates_received"] for call in calls),
        "distinct_candidates": len(ranked),
    }
    for field in ("query_embeddings_completed", "query_embeddings_reused", "backend_candidates_examined", "payload_bytes"):
        results["cost"][field] = (sum(call[field] for call in calls)
                                  if all(call[field] is not None for call in calls) else None)
    return results


def assert_baseline(samples, earlier):
    check(samples["ranked"] == earlier["ranked"] and
          samples["candidate_group_recall"] == earlier["candidate_group_recall"],
          "original federation baseline drift")


def summarise(samples, groups, targets):
    first = samples[0]
    for sample in samples[1:]:
        check(all(sample[key] == first[key] for key in (
            "ranked", "first_rank_local", "first_rank_full_fusion", "first_rank_global",
            "candidate_to_global_lost_labels",
        )), "replicated rank drift")
        for repo, result in sample["repositories"].items():
            prior = first["repositories"][repo]
            check(result["ranked"] == prior["ranked"] and [
                (x.get("ranked"), x["status"], x["translation"]) for x in result["calls"]
            ] == [(x.get("ranked"), x["status"], x["translation"]) for x in prior["calls"]], "replicated local drift")
    calls = [call for item in samples for repo in item["repositories"].values() for call in repo["calls"]]
    stable = {key: first[key] for key in (
        "candidate_groups", "candidate_group_recall", "evidence_group_recall_at_10", "recall_at_10",
        "judged_precision_at_10", "judged_ndcg_at_10", "first_rank_local", "first_rank_full_fusion",
        "first_rank_global",
        "candidate_to_global_lost_labels",
    )}
    stable.update(
        groups_total=len(groups), labels_total=len(targets), samples=len(samples),
        global_groups=sum(any(stable["first_rank_global"][key] is not None for key in group) for group in groups),
        latency_ms=percentiles([sample["latency_ms"] for sample in samples]),
        fusion_ms=percentiles([sample["fusion_ms"] for sample in samples]),
        global_hits_payload_bytes=first["payload_hits_bytes"],
        calls_refused=sum(call["status"] == "refused" for call in calls),
        cost={key: (percentiles([sample["cost"][key] for sample in samples])
                    if all(sample["cost"][key] is not None for sample in samples) else None)
              for key in first["cost"]},
    )
    return stable


def aggregate(cases, arms):
    output = {}
    for arm in arms:
        rows = [v["arms"][arm] for v in cases.values()]
        summaries = [row["summary"] for row in rows]
        samples = [sample for row in rows for sample in row["repetitions"]]
        total_groups = sum(row["groups_total"] for row in summaries)
        recv = sum(len(sample["ranked"]) for sample in samples)
        result = {
            "groups_total": total_groups,
            "candidate_groups": sum(row["candidate_groups"] for row in summaries),
            "global_groups": sum(row["global_groups"] for row in summaries),
            "judged_precision_mean": sum(row["judged_precision_at_10"] for row in summaries) / len(summaries),
            "positive_cases": sum(bool(row["groups_total"]) for row in summaries),
            "returned_hits": recv, "latency_samples": len(samples),
            "latency_ms": percentiles([sample["latency_ms"] for sample in samples]),
            "fusion_ms": percentiles([sample["fusion_ms"] for sample in samples]),
            "global_hits_payload_bytes": percentiles([sample["payload_hits_bytes"] for sample in samples]),
            "cost": {
                key: (percentiles([sample["cost"][key] for sample in samples])
                      if all(sample["cost"][key] is not None for sample in samples) else None)
                for key in samples[0]["cost"]
            },
        }
        output[arm] = result
    return output


def decide(cases, aggregate_results, rules, arms):
    base = aggregate_results["pt_full"]
    output = {}
    for arm in arms:
        if arm == "pt_full":
            continue
        results = aggregate_results[arm]
        wins, losses = {}, {}
        for case, record in cases.items():
            old = record["arms"]["pt_full"]["summary"]["first_rank_global"]
            new = record["arms"][arm]["summary"]["first_rank_global"]
            wins[case] = [key for key in old if old[key] is None and new[key] is not None]
            losses[case] = [key for key in old if old[key] is not None and new[key] is None]
        gain = results["global_groups"] - base["global_groups"]
        ratios = {"latency_p95": results["latency_ms"]["p95"] / base["latency_ms"]["p95"]}
        for key in ("backend_candidates_examined", "query_embeddings_completed"):
            current, reference = results["cost"][key], base["cost"][key]
            ratios[key] = current["p50"] / reference["p50"] if current and reference and reference["p50"] else None
        has_refusal = any(record["arms"][arm]["summary"]["calls_refused"] for record in cases.values())
        if gain <= 0:
            decision = "REJECT"
        elif (gain < rules["promotion_minimum_gain_groups"]
              or sum(bool(items) for items in wins.values()) < rules["promotion_minimum_gain_cases"]
              or sum(map(len, losses.values())) > rules["promotion_lost_group_limit"]
              or any(value is None or value > rules["promotion_max_cost_ratio"] for value in ratios.values())
              or has_refusal or (arm == "focus" and rules["focus_contract_requires_review"])):
            decision = "DEFER"
        else:
            decision = "PROMOTE"
        output[arm] = {"decision": decision, "gained_minus_lost": gain, "wins": wins, "losses": losses,
                       "cost_ratios": ratios, "had_refusal": has_refusal}
    return output


def structured_controls(pinned, causal, targets, extra):
    controls = {}
    for source in (*targets, extra):
        repo = source["repository"]
        item = pinned[repo]
        intents = {
            "path": SearchIntent(anchors=(Anchor("path", source["path"]),)),
            "source_ref": SearchIntent(anchors=(Anchor("source_ref", source["source_ref"]),)),
        }
        rows = {name: capture(repo, item, SearchRequest(intent=intent, limit=6), [source])[0]
                for name, intent in intents.items()}
        if symbol := source.get("symbol"):
            started = time.perf_counter()
            result = item.service.find_symbol(FindSymbolRequest(
                name=symbol, path=source["path"], revision=source["revision"], limit=6,
            )).to_mapping()
            rows["symbol"] = {"status": result["status"], "wall_ms": (time.perf_counter() - started)*1000,
                              "payload_bytes": len(encoded(result)), "results": result["results"]}
        controls[source["id"]] = rows
    return {
        "decision": "DEFER", "historical_causal_controls": causal["controls"],
        "independent_known_identity_controls": controls, "global_rank": None,
        "included_in_original_or_independent_quality": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", action="append", nargs=2, required=True, metavar=("REPOSITORY", "YAML"))
    parser.add_argument("--allowed-root", action="append", required=True, type=Path)
    parser.add_argument("--cache-root", required=True, type=Path)
    parser.add_argument("--causal-receipt", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    check(digest(MANIFEST) == FROZEN_INPUT_SHA, "acquisition manifest differs from the pre-run freeze")
    inputs = json.loads(MANIFEST.read_bytes())
    check(digest(TRUTH) == inputs["original_ground_truth_sha256"]
          and digest(args.causal_receipt) == inputs["causal_receipt_sha256"], "baseline evidence drift")
    root = TRUTH.resolve().parents[2]
    check(Path(fetchcore.__file__).resolve().is_relative_to(root / "src/fetchcore"), "load the checkout runtime")
    subprocess.run(["git", "diff", "--quiet", inputs["producer"], "--", "src/fetchcore"], check=True, cwd=root)
    profiles = dict(sorted((repo, Path(path)) for repo, path in args.profile))
    truth = json.loads(TRUTH.read_bytes())
    check(profiles.keys() == truth["snapshots"].keys(), "the original four profiles are required")
    causal = json.loads(args.causal_receipt.read_bytes())
    check(causal["producer_commit"] == inputs["producer"], "causal producer differs")
    registry = RepositoryApplicationService(cache_root=args.cache_root, allowed_roots=tuple(args.allowed_root))
    pinned = bind(registry, profiles, truth)
    snapshots = snapshot_view(pinned)
    check(snapshots == causal["snapshot_integrity_before_after"], "causal SQLite generation or bytes differ")
    independent = inputs["independent_sources"]
    verify_blobs(registry, independent)
    static = {item["id"]: source_inventory(pinned[item["repository"]], item) for item in independent}
    targets = {item["id"]: item for item in truth["sources"] + independent}
    budget = inputs["budget"]
    arms = tuple(inputs["rules"]["arms"])
    originals = [{**case, "forms": inputs["original_forms"][case["id"]]} for case in truth["scenarios"][:3]]
    # Keep the warm-up observable and outside aggregate cost and latency statistics.
    warmup = measure_sample(pinned, registry, policies(originals[0]["forms"], "pt_full", budget), budget,
                            originals[0]["groups"], [targets[x] for g in originals[0]["groups"] for x in g])
    assert_baseline(warmup, causal["queries"]["Q1"]["federation"])
    suite = {"original": {}, "independent": {}}
    for set_name, cases in (("original", originals), ("independent", inputs["independent"])):
        for case_index, case in enumerate(cases):
            key, groups = case["id"], case["groups"]
            expected = [targets[x] for group in groups for x in group]
            print(f"{set_name}/{key}: {budget['samples']} rotated replicates", flush=True)
            readings = {arm: [] for arm in arms}
            for sample_index in range(budget["samples"]):
                offset = (case_index + sample_index) % len(arms)
                for arm in arms[offset:] + arms[:offset]:
                    sample = measure_sample(pinned, registry, policies(case["forms"], arm, budget),
                                            budget, groups, expected)
                    if set_name == "original" and arm == "pt_full":
                        assert_baseline(sample, causal["queries"][key]["federation"])
                    readings[arm].append(sample)
            suite[set_name][key] = {"arms": {
                arm: {"summary": summarise(values, groups, expected), "repetitions": values}
                for arm, values in readings.items()
            }}
    aggregates = {key: aggregate(value, arms) for key, value in suite.items()}
    controls = structured_controls(pinned, causal, independent, inputs["extra_structural_control"])
    check(snapshot_view(pinned) == snapshots, "SQLite changed during the experiment")
    check(all(digest(path) == snapshots[repo]["profile_sha256"] for repo, path in profiles.items()),
          "operator profiles drifted")
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump({
            "schema_version": 1, "manifest_sha256": digest(MANIFEST), "producer": inputs["producer"],
            "causal_receipt_sha256": digest(args.causal_receipt), "snapshots_before_after": snapshots,
            "budget": budget, "warmup": warmup["cost"],
            "independent_source_inventory": static,
            "results": suite, "aggregates": aggregates, "controls_A4": controls,
            "decisions_independent": decide(suite["independent"], aggregates["independent"],
                                            inputs["rules"]["decisions"], arms),
        }, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
