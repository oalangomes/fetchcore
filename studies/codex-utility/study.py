"""Prepare, replay and analyse the frozen main study outside FetchCore runtime."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
import hashlib
from itertools import permutations
import json
from pathlib import Path
import time

from corpus import REPOSITORIES, sha256, write_json
from execution import MAIN_STUDY, Budget, Limits, Slot, execute, slot_digest
from qualify import ROOT, client_arguments, configure_client, metrics, run
from stage_review import check_references, resolve_assisted_reviews


def load_plan(root: Path = ROOT) -> tuple[dict, dict[str, dict], list[Slot]]:
    registration = json.loads((root / "freeze.json").read_text())
    task_path = root / "tasks.json"
    if sha256(task_path) != registration["tasks_sha256"] or sha256(root / "PROTOCOL.md") != registration["protocol_sha256"]:
        raise ValueError("official enunciados or protocol changed after freeze")
    tasks = {task["id"]: task for task in json.loads(task_path.read_text())}
    strata = Counter((task["corpus"], task["category"]) for task in tasks.values())
    if (len(tasks) != 12 or len(strata) != 6 or set(strata.values()) != {2}
            or {task["corpus"] for task in tasks.values()} != REPOSITORIES.keys()):
        raise ValueError("invalid task strata")
    expected = {(task, repetition) for task in tasks for repetition in (1, 2, 3)}
    seen = set()
    orders = defaultdict(Counter)
    slots = []
    for block in registration["schedule"]:
        task, repetition = block["task"], block["repetition"]
        order = tuple(block["order"])
        if (task, repetition) not in expected or (task, repetition) in seen or sorted(order) != ["A", "B", "C"]:
            raise ValueError("invalid pair block")
        seen.add((task, repetition))
        job = tasks[task]
        orders[(job["corpus"], job["category"])][order] += 1
        slots.extend(Slot(task, job["corpus"], repetition, arm) for arm in order)
    if seen != expected or any(
        observed != Counter(permutations("ABC")) for observed in orders.values()
    ):
        raise ValueError("missing blocks or unbalanced orders within strata")
    return registration, tasks, slots


def load_stages(registration: dict, tasks: dict, slots: list[Slot], root: Path = ROOT) -> tuple[dict, dict, str]:
    staged = json.loads((root / "stage-plan.json").read_text())
    if staged["schema"] != 1 or staged["baseline_freeze_sha256"] != sha256(root / "freeze.json"):
        raise ValueError("stages refer to a different experiment")
    if staged["staged_protocol_sha256"] != sha256(root / "STAGED-PROTOCOL.md"):
        raise ValueError("staged protocol differs from the registered revision")
    stages = staged["stages"]
    if set(stages) != {"1", "2"}:
        raise ValueError("two registered stages are required")
    first, second = (stages[key]["source_block_numbers"] for key in ("1", "2"))
    if (len(first) != 12 or len(second) != 24 or first != sorted(first) or second != sorted(second)
            or Counter(first + second) != Counter(range(1, len(registration["schedule"]) + 1))):
        raise ValueError("stages must partition the original ordered blocks exactly once")
    blocks = [registration["schedule"][number - 1] for number in first]
    if {block["task"] for block in blocks} != tasks.keys():
        raise ValueError("stage 1 needs one full block per task")
    for corpus in REPOSITORIES:
        if Counter(tuple(block["order"]) for block in blocks if tasks[block["task"]]["corpus"] == corpus) != (
            Counter(permutations("ABC"))
        ):
            raise ValueError("stage 1 needs each permutation in each repository")
    for category in {task["category"] for task in tasks.values()}:
        matching = [block for block in blocks if tasks[block["task"]]["category"] == category]
        for position in range(3):
            counts = Counter(block["order"][position] for block in matching)
            if sorted(counts.values()) != [1, 1, 2]:
                raise ValueError("stage 1 order is unbalanced within a task category")
    limits = {key: Limits(**value["limits"]) for key, value in stages.items()}
    if limits != {"1": Limits(36, 7_200_000, 252_000, 18_000, 22),
                  "2": Limits(72, 14_400_000, 504_000, 36_000, 43)}:
        raise ValueError("stages exceed or change the registered budget")
    if limits["1"].credits + limits["2"].credits != MAIN_STUDY.credits:
        raise ValueError("combined credit ceiling differs from the frozen study")
    ordered = {key: [slot for number in value["source_block_numbers"] for slot in slots[(number - 1) * 3:number * 3]]
               for key, value in stages.items()}
    # Approval fields may change later without changing the identity of the registered experiment.
    identity = {"baseline": staged["baseline_freeze_sha256"], "protocol": staged["staged_protocol_sha256"], "stages": {
        key: {"schedule": slot_digest(ordered[key]), "limits": asdict(limits[key])} for key in stages
    }}
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return stages, ordered, digest


def read_execution(directory: Path, stage: str, slots: list[Slot], digest: str) -> dict:
    summary = json.loads((directory / "summary.json").read_text())
    if summary.get("registration") != {"stage": stage, "study_sha256": digest} or (
        summary["schedule_sha256"] != slot_digest(slots)
    ):
        raise ValueError("execution identity or stage differs from frozen allocation")
    runs = summary["runs"]
    if len(runs) != len(slots) or any(
        any(row.get(key) != value for key, value in (asdict(slot) | {"slot": slot.key}).items())
        for row, slot in zip(runs, slots, strict=True)
    ):
        raise ValueError("execution slots do not match the frozen order")
    return summary


def load_blind_executions(args, ordered: dict, digest: str) -> tuple[list, list[dict], str]:
    directories = [args.execution]
    if args.second_execution:
        directories.append(args.second_execution)
    runs, answers = [], []
    data_kind = None
    for number, directory in enumerate(directories, 1):
        stage = str(number)
        summary = read_execution(directory, stage, ordered[stage], digest)
        kind = summary["data_kind"]
        if kind not in {"synthetic", "authorized-main"} or (data_kind is not None and kind != data_kind):
            raise ValueError("cannot combine different experiment or replay origins")
        data_kind = kind
        runs.extend(summary["runs"])
        answers.extend(json.loads((directory / "blind-copies/answers.json").read_text()))
    return runs, answers, data_kind


def check_live_approval(stage: str, config: dict, args, ordered: dict, digest: str) -> None:
    if config["authorized"] is not True:
        raise ValueError(f"stage {stage} inference has not been authorized in the frozen stage plan")
    if stage == "2":
        path = args.stage1_execution
        if not path or sha256(path / "summary.json") != config["stage_1_summary_sha256"]:
            raise ValueError("stage 2 requires the exact stage 1 receipt approved after exploratory review")
        first = read_execution(path, "1", ordered["1"], digest)
        if (first["data_kind"] != "authorized-main" or first["budget"]["starts"] != 36
                or first["budget"]["unmetered_started_turn"] or any(first["budget"]["overshoot"].values())):
            raise ValueError("stage 2 requires complete, metered stage 1 allocation within budget")


def read_notifications(path: Path) -> list[dict]:
    """Use the same app-server event schema as the live adapter. Accept a journal or a fixture."""
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError("JSONL event must be an object")
        if value.get("direction") == "client":
            continue
        event = value.get("message", value)
        if not isinstance(event, dict):
            raise ValueError("JSONL message must be an object")
        if "method" in event:
            events.append(event)
    return events


def replay_case(case: dict, fixture_dir: Path, budget: Budget) -> tuple[dict, dict | None]:
    events = read_notifications(fixture_dir / case["trace"])
    status = case.get("status", "completed")
    first_limit = None
    terminal_seen = False
    for index, event in enumerate(events, start=1):
        if event["method"] == "turn/completed":
            terminal_seen = True
        if event["method"] == "thread/tokenUsage/updated" and first_limit is None:
            observed = metrics(events[:index])["tokens"]
            if reasons := budget.crossed(observed):
                first_limit = {"reason": reasons[0], "event_index": index, "after_terminal": terminal_seen}
    observed = metrics(events)
    observed.pop("answer")
    if first_limit and not first_limit["after_terminal"]:
        status = first_limit["reason"]
    return {"started_model_turn": case.get("started", True), "status": status,
            "elapsed_seconds": case["elapsed_seconds"], "first_budget_observation": first_limit, **observed}, case.get("answer")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    plan = modes.add_parser("plan")
    plan.add_argument("--output", type=Path, required=True)
    replay = modes.add_parser("replay")
    replay.add_argument("--fixture", type=Path, required=True)
    replay.add_argument("--output", type=Path, required=True)
    inspect = modes.add_parser("inspect-trace")
    inspect.add_argument("trace", type=Path)
    live = modes.add_parser("live")
    client_arguments(live)
    live.add_argument("--stage1-execution", type=Path)
    for child in (live, replay):
        child.add_argument("--stage", choices=("1", "2"), required=True)
    analysis_parser = modes.add_parser("analyse")
    analysis_parser.add_argument("--operational-evidence", type=Path)
    for name in ("rubric", "ratings"):
        analysis_parser.add_argument(f"--{name}", type=Path, required=True)
    verify = modes.add_parser("verify-references")
    for child in (analysis_parser, verify):
        for name in ("execution", "output", "fetchcore", "runnerops"):
            child.add_argument(f"--{name}", type=Path, required=True)
        child.add_argument("--second-execution", type=Path)
    args = parser.parse_args()
    registration, tasks, historical = load_plan()
    stages, ordered, digest = load_stages(registration, tasks, historical)
    if args.mode == "plan":
        write_json(args.output, {"study_sha256": digest, "stages": {
            key: {"blocks": [registration["schedule"][n - 1] for n in stage["source_block_numbers"]],
                  "starts": len(ordered[key]), "limits": stage["limits"], "authorization": stage["authorized"]}
            for key, stage in stages.items()
        }})
        return
    if args.mode == "inspect-trace":
        result = metrics(read_notifications(args.trace))
        result.pop("answer")
        result.pop("last_quota_snapshot")
        print(json.dumps(result))
        return
    if args.mode in {"analyse", "verify-references"}:
        runs, blind, data_kind = load_blind_executions(args, ordered, digest)
        checks = check_references(blind, tasks, registration, {key: getattr(args, key) for key in REPOSITORIES})
        if args.mode == "verify-references":
            write_json(args.output, checks)
        else:
            analyse(args, registration, tasks, runs, blind, data_kind, checks)
        return

    stage = args.stage
    config = stages[stage]
    slots = ordered[stage]
    limits = Limits(**config["limits"])
    allocation = {"stage": stage, "study_sha256": digest}
    if args.mode == "replay":
        spec = json.loads(args.fixture.read_text())
        if spec.get("kind") != "synthetic":
            parser.error("study replay requires explicitly synthetic data; use inspect-trace for qualification receipts")
        overrides = spec.get("slots", {})
        if overrides.keys() - {slot.key for slot in historical}:
            parser.error("fixture contains slots outside the frozen plan")

        def replay_start(slot, directory, budget):
            case = spec["cases"][overrides.get(slot.key, spec["default"])]
            directory.mkdir(mode=0o700)
            trace = args.fixture.parent / case["trace"]
            receipt, answer = replay_case(case, args.fixture.parent, budget)
            if answer is not None:
                answer = {"enunciado": tasks[slot.task]["prompt"], **answer}
            write_json(directory / "summary.json", receipt | {"synthetic": True, "trace_sha256": sha256(trace)})
            return receipt | {"synthetic": True}, answer

        execute(slots, replay_start, args.output, limits, data_kind="synthetic", registration=allocation)
        return
    try:
        check_live_approval(stage, config, args, ordered, digest)
    except ValueError as exc:
        parser.error(str(exc))
    configure_client(args, registration)
    args.preflight_only = False

    def live_start(slot, directory, budget):
        if time.monotonic() >= budget.deadline:
            return {"started_model_turn": False, "status": "not_started"}, None
        receipt, answer = run(args, tasks[slot.task], slot.arm, directory, budget)
        return receipt, ({"enunciado": tasks[slot.task]["prompt"], **answer} if answer else None)

    execute(slots, live_start, args.output, limits, data_kind="authorized-main", registration=allocation)


def analyse(args, registration, tasks, runs, blind, data_kind, checks) -> None:
    from study_analysis import analyse_results

    if sha256(args.rubric) != registration["ground_truth_sha256"]:
        raise ValueError("private Ground Truth checksum differs from freeze")
    rubric = json.loads(args.rubric.read_text())["rubric"]
    ratings = json.loads(args.ratings.read_text())
    review_kind = "synthetic" if data_kind == "synthetic" else "human-ai-assisted"
    if ratings.get("data_kind") != review_kind:
        raise ValueError("review provenance differs from execution")
    resolved = resolve_assisted_reviews(blind, rubric, ratings["reviews"], checks)
    # The execution keys are consulted only after resolving the blind judgments.
    directories = [args.execution] + ([args.second_execution] if args.second_execution else [])
    key = {}
    planned = {row["slot"]: row["task"] for row in runs}
    blind_tasks = {answer["id"]: answer["task"] for answer in blind}
    for directory in directories:
        part = json.loads((directory / "private-evaluator-key.json").read_text())
        if key.keys() & part.keys():
            raise ValueError("blind IDs overlap between stages")
        key.update(part)
    if (set(key) != set(resolved) or len(set(key.values())) != len(key)
            or any(planned.get(slot) != blind_tasks[identifier] for identifier, slot in key.items())):
        raise ValueError("blind answer and private key inventories differ")
    by_slot = {key[identifier]: result for identifier, result in resolved.items()}
    evidence = json.loads(args.operational_evidence.read_text()) if args.operational_evidence else {}
    report = analyse_results(tasks, runs, by_slot, seed=registration["seed"],
                             exploratory=args.second_execution is None,
                             adjudicated_attribution=evidence.get("adjudicated_attribution"),
                             recurrent_cost=evidence.get("recurrent_cost_per_slot"))
    write_json(args.output, {"data_kind": data_kind, "review_method": "one_human_with_blind_ai_assistance",
                             "blind_reviews_pending": sum(value is None for value in resolved.values()),
                             "reference_checks_requiring_review": sum(c["needs_human_review"] for c in checks.values()),
                             **report})


if __name__ == "__main__":
    main()
