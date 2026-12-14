"""Blind scoring and paired, task-level analysis for the frozen pilot."""

from __future__ import annotations

from collections import defaultdict
import math
from random import Random
from statistics import mean, median

from execution import CREDIT_SCALE, credit_units

CONTRASTS = (("B", "A"), ("C", "B"), ("C", "A"))
FACT_LABELS = {"correct", "absent", "incorrect"}
NON_INFERIORITY = -0.05
TOKEN_GAIN = 0.85
TIME_GAIN = 0.80
COST_GAIN = 0.85


def grade(spec: dict, row: dict) -> dict:
    count = len(spec["facts"])
    keys = {str(index) for index in range(1, count + 1)}
    statuses = row["facts"]
    if set(statuses) != keys or set(statuses.values()) - FACT_LABELS:
        raise ValueError("every expected fact needs one valid grade")
    if type(row["critical_error"]) is not bool or type(row["unblinded"]) is not bool:
        raise ValueError("critical_error and unblinded must be boolean")
    extras = row.get("extras", [])
    if not isinstance(extras, list) or any(not isinstance(value, str) for value in extras):
        raise ValueError("extra claims require their own observations")
    correct = sum(label == "correct" for label in statuses.values())
    essential = all(statuses[str(index)] == "correct" for index, fact in enumerate(spec["facts"], 1)
                    if fact["essential"])
    return {"passed": essential and correct * 5 >= count * 4 and not row["critical_error"],
            "critical_error": row["critical_error"], "unblinded": row["unblinded"],
            "facts": statuses, "extras": extras}


def interval(samples: list[float]) -> dict:
    sampled = sorted(samples)

    def quantile(q: float) -> float:
        position = q * (len(sampled) - 1)
        lo, hi = math.floor(position), math.ceil(position)
        return sampled[lo] + (sampled[hi] - sampled[lo]) * (position - lo)

    lo, hi = quantile(0.025), quantile(0.975)
    return {"lower": lo, "upper": hi, "degenerate": math.isclose(lo, hi, rel_tol=0.0, abs_tol=1e-12), "resamples": len(samples)}


def bootstrap(values: list[dict], key: str, statistic, rng: Random, count: int) -> dict | None:
    groups = defaultdict(list)
    for row in values:
        if row[key] is not None:
            groups[row["corpus"]].append(row[key])
    if not groups:
        return None
    return interval([statistic([item for group in groups.values() for item in rng.choices(group, k=len(group))])
                     for _ in range(count)])


def usage_ratio(left: dict, right: dict, measure) -> float | None:
    a, b = measure(left), measure(right)
    return a / b if a is not None and b is not None and b > 0 else None


def state(row: dict, review: dict | None, exclude_unblinded: bool) -> bool | None:
    if not row["started_model_turn"]:
        return None
    if row["status"] != "completed":
        return False
    if review is None or (exclude_unblinded and review["unblinded"]):
        return None
    return review["passed"]


def summarize_group(rows: list[dict]) -> dict:
    def observed(key, statistic):
        values = [row[key] for row in rows if row[key] is not None]
        return statistic(values) if values else None

    return {"tasks": len(rows), "quality_tasks_measured": sum(row["quality"] is not None for row in rows),
            "token_tasks_measured": sum(row["tokens"] is not None for row in rows),
            "quality_difference": observed("quality", mean), "median_input_ratio": observed("tokens", median),
            "median_time_ratio": observed("elapsed", median), "median_inference_credit_ratio": observed("credits", median),
            "median_recurrent_cost_ratio": observed("recurrent_credits", median),
            "treatment_success_rate": observed("treatment_success", mean),
            "comparison_success_rate": observed("comparison_success", mean),
            "treatment_only_success": sum(row["treatment_only_success"] for row in rows),
            "comparison_only_success": sum(row["comparison_only_success"] for row in rows)}


def decision(rows: list[dict], quality_ci: dict | None, token_ci: dict | None) -> tuple[str, str]:
    summary = summarize_group(rows)
    if any(row["attributed_critical"] for row in rows):
        return "REJEITAR", "attributed_new_critical_failure"
    if summary["quality_tasks_measured"] != 12 or any(row["quality_pairs"] != 3 for row in rows):
        return "INCONCLUSIVO", "quality_coverage"
    if any(row["new_critical"] for row in rows):
        # A discordant critical failure blocks promotion. Attribution needs review of the evidence.
        return "INCONCLUSIVO", "new_critical_pending_attribution"
    if quality_ci and not quality_ci["degenerate"] and quality_ci["upper"] < NON_INFERIORITY:
        return "REJEITAR", "quality_below_margin"
    if not quality_ci or quality_ci["degenerate"] or not (
        summary["treatment_only_success"] or summary["comparison_only_success"]
    ):
        return "INCONCLUSIVO", "quality_interval_degenerate_or_no_discordance"
    if quality_ci["lower"] <= NON_INFERIORITY:
        return "INCONCLUSIVO", "quality_crosses_margin"
    if (summary["token_tasks_measured"] != 12 or any(row["token_pairs"] != 3 for row in rows)
            or not token_ci or token_ci["degenerate"]):
        return "INCONCLUSIVO", "token_coverage_or_degenerate_interval"
    if summary["median_input_ratio"] <= TOKEN_GAIN and token_ci["upper"] < 1:
        return "PROMOVER", "quality_and_input"
    if token_ci["lower"] > TOKEN_GAIN:
        elapsed = summary["median_time_ratio"]
        recurring = summary["median_recurrent_cost_ratio"]
        if (elapsed is not None and elapsed <= TIME_GAIN) or (recurring is not None and recurring <= COST_GAIN):
            return "INCONCLUSIVO", "secondary_gain_only"
        if any(row["elapsed_pairs"] != 3 or row["recurrent_pairs"] != 3 for row in rows):
            return "INCONCLUSIVO", "input_gain_excluded_secondary_coverage"
        return "REJEITAR", "input_gain_excluded_without_secondary_gain"
    return "INCONCLUSIVO", "input_crosses_margin"


def summarize_task(task: str, job: dict, pairs: list[tuple[dict, dict]], grades: dict,
                   exclude_unblinded: bool, attributed: set, recurrent: dict) -> dict:
    quality, tokens, elapsed, credits, recurrent_credits = [], [], [], [], []
    treated_pass = control_pass = upside = downside = new_critical = attributed_critical = 0
    for left, right in pairs:
        lg, rg = grades.get(left["slot"]), grades.get(right["slot"])
        a, b = state(left, lg, exclude_unblinded), state(right, rg, exclude_unblinded)
        if a is not None and b is not None:
            quality.append(int(a) - int(b))
            treated_pass += int(a)
            control_pass += int(b)
            upside += int(a and not b)
            downside += int(b and not a)
            new = bool(lg and rg and lg["critical_error"] and not rg["critical_error"])
            new_critical += int(new)
            attributed_critical += int(new and left["slot"] in attributed)
        if not left["started_model_turn"] or not right["started_model_turn"]:
            continue
        if exclude_unblinded and any(g and g["unblinded"] for g in (lg, rg)):
            continue
        for values, measure in (
            (tokens, lambda row: (row.get("tokens") or {}).get("inputTokens")),
            (elapsed, lambda row: row.get("elapsed_seconds")),
            (credits, lambda row: credit_units(row["tokens"]) / CREDIT_SCALE if row.get("tokens") else None),
            (recurrent_credits, lambda row: recurrent.get(row["slot"])),
        ):
            if (ratio := usage_ratio(left, right, measure)) is not None:
                values.append(ratio)
    return {"task": task, "corpus": job["corpus"], "category": job["category"],
            "quality": mean(quality) if quality else None, "quality_pairs": len(quality),
            "treatment_success": treated_pass / len(quality) if quality else None,
            "comparison_success": control_pass / len(quality) if quality else None,
            "tokens": median(tokens) if tokens else None, "token_pairs": len(tokens),
            "elapsed": median(elapsed) if elapsed else None, "elapsed_pairs": len(elapsed),
            "credits": median(credits) if credits else None,
            "recurrent_credits": median(recurrent_credits) if recurrent_credits else None,
            "recurrent_pairs": len(recurrent_credits),
            "treatment_only_success": upside, "comparison_only_success": downside,
            "new_critical": new_critical, "attributed_critical": attributed_critical}


def analyse_results(
    tasks: dict, runs: list[dict], grades: dict, *, seed: int, resamples: int = 10_000,
    adjudicated_attribution: dict | None = None, recurrent_cost: dict | None = None,
    exploratory: bool = False,
) -> dict:
    if not exploratory and resamples < 2:
        raise ValueError("stratified bootstrap needs at least two replicates")
    keyed = {(row["task"], row["repetition"], row["arm"]): row for row in runs}
    repetitions = {task: sorted({row["repetition"] for row in runs if row["task"] == task}) for task in tasks}
    if any((len(numbers) != 1 or numbers[0] not in (1, 2, 3)) if exploratory else numbers != [1, 2, 3]
           for numbers in repetitions.values()):
        raise ValueError("wrong repetition inventory for the analysis stage")
    expected = {(task, r, arm) for task, numbers in repetitions.items() for r in numbers for arm in "ABC"}
    if set(keyed) != expected or len(keyed) != len(runs):
        raise ValueError("execution inventory must contain exactly the frozen slots")
    attribution = adjudicated_attribution or {}
    recurrent = recurrent_cost or {}
    known_slots = {row["slot"]: row for row in runs}
    if recurrent.keys() - known_slots.keys() or any(
        type(cost) not in {int, float} or not math.isfinite(cost) or cost < 0 for cost in recurrent.values()
    ):
        raise ValueError("invalid recurrent cost values")
    if set(attribution) - {f"{a}-{b}" for a, b in CONTRASTS}:
        raise ValueError("unknown critical-error contrast")
    results = {}
    for treatment, comparison in CONTRASTS:
        label = f"{treatment}-{comparison}"
        attributed = set(attribution.get(label, []))
        for slot in attributed:
            treated = known_slots.get(slot)
            if not treated or treated["arm"] != treatment:
                raise ValueError("critical attribution must identify a slot in the named treatment")
            control = keyed[treated["task"], treated["repetition"], comparison]
            lg, rg = grades.get(slot), grades.get(control["slot"])
            if not (lg and rg and lg["critical_error"] and not rg["critical_error"]):
                raise ValueError("attribution requires paired grades with a new critical error")
        rows = []
        sensitivity_rows = []
        for task, job in tasks.items():
            pairs = [(keyed[task, number, treatment], keyed[task, number, comparison]) for number in repetitions[task]]
            rows.append(summarize_task(task, job, pairs, grades, False, attributed, recurrent))
            sensitivity_rows.append(summarize_task(task, job, pairs, grades, True, attributed, recurrent))
        if exploratory:
            quality_ci = token_ci = None
            outcome, reason = "EXPLORATÓRIO", "one_repetition_per_task_and_arm"
        else:
            rng = Random(seed)
            quality_ci = bootstrap(rows, "quality", mean, rng, resamples)
            token_ci = bootstrap(rows, "tokens", median, rng, resamples)
            outcome, reason = decision(rows, quality_ci, token_ci)
        results[label] = {
            "decision": outcome, "reason": reason, "task": rows, "all": summarize_group(rows),
            "quality_interval": quality_ci, "input_ratio_interval": token_ci,
            "by_repository": {value: summarize_group([row for row in rows if row["corpus"] == value])
                              for value in sorted({row["corpus"] for row in rows})},
            "by_category": {value: summarize_group([row for row in rows if row["category"] == value])
                            for value in sorted({row["category"] for row in rows})},
            "leave_one_task_out": {row["task"]: summarize_group([other for other in rows if other is not row])
                                   for row in rows},
            "exclude_unblinded": summarize_group(sensitivity_rows),
        }
    def arm_measurements(arm: str, task: str | None = None) -> dict:
        rows = [row for row in runs if row["arm"] == arm and (task is None or row["task"] == task)]
        started = [row for row in rows if row["started_model_turn"]]
        metered = [row["tokens"] for row in started if row.get("tokens") is not None]
        factual = [result for row in started if (result := grades.get(row["slot"])) is not None]
        mcp_observed = [row for row in started if row.get("mcp_calls") is not None]
        return {"planned": len(rows), "started": len(started), "factually_reviewed": len(factual),
                "human_quality_pass": sum(result["passed"] for result in factual),
                "critical_errors": sum(result["critical_error"] for result in factual),
                "fact_labels": {label: sum(
                    value == label for result in factual for value in result.get("facts", {}).values()
                ) for label in sorted(FACT_LABELS)} if factual else None,
                "turns_with_mcp_telemetry": len(mcp_observed),
                "turns_with_mcp_attempt": sum(bool(row["mcp_calls"]) for row in mcp_observed),
                "turns_with_mcp_result": sum(any(
                    call.get("payload_bytes", 0) > 0 for call in row.get("mcp_results", [])
                ) for row in started),
                "tool_calls": sum(row.get("tools_started", 0) for row in started),
                "mcp_calls": sum(row.get("mcp_calls", 0) for row in started),
                "metered_turns": len(metered),
                "token_totals": {key: sum(item.get(key, 0) for item in metered) for key in (
                    "inputTokens", "cachedInputTokens", "uncachedInputTokens", "outputTokens",
                )} if metered else None,
                "elapsed_seconds": sum(row.get("elapsed_seconds", 0) for row in started),
                "estimated_inference_credits": sum(map(credit_units, metered)) / CREDIT_SCALE if metered else None}

    return {"experimental_unit": "task", "analysis_scope": "stage-1-exploratory" if exploratory else "complete",
            "resamples": 0 if exploratory else resamples, "seed": seed, "contrasts": results,
            "measurements_by_arm": {arm: arm_measurements(arm) for arm in "ABC"},
            "measurements_by_task": {task: {arm: arm_measurements(arm, task) for arm in "ABC"} for task in tasks},
            "status_counts": {arm: {status: sum(row["arm"] == arm and row["status"] == status for row in runs)
                                    for status in sorted({row["status"] for row in runs})} for arm in "ABC"}}
