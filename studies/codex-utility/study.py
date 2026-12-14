"""Prepare, replay and analyse the frozen main study outside FetchCore runtime."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from itertools import permutations
import json
from pathlib import Path
import time

from corpus import REPOSITORIES, sha256, write_json
from execution import MAIN_STUDY, Budget, Slot, execute
from qualify import ROOT, client_arguments, configure_client, metrics, run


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
    analyse = modes.add_parser("analyse")
    analyse.add_argument("--operational-evidence", type=Path)
    for name in ("execution", "rubric", "ratings", "output"):
        analyse.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    registration, tasks, slots = load_plan()
    if args.mode == "plan":
        write_json(args.output, {"blocks": registration["schedule"], "starts": len(slots),
                                 "authorization": registration["main_study_authorized"]})
        return
    if args.mode == "inspect-trace":
        result = metrics(read_notifications(args.trace))
        result.pop("answer")
        result.pop("last_quota_snapshot")
        print(json.dumps(result))
        return
    if args.mode == "analyse":
        from study_analysis import analyse_results, resolve_reviews

        if sha256(args.rubric) != registration["ground_truth_sha256"]:
            parser.error("private Ground Truth checksum differs from freeze")
        summary = json.loads((args.execution / "summary.json").read_text())
        if [row["slot"] for row in summary["runs"]] != [slot.key for slot in slots]:
            parser.error("execution slots do not follow frozen order")
        rubric = json.loads(args.rubric.read_text())["rubric"]
        blind = json.loads((args.execution / "blind-copies/answers.json").read_text())
        ratings = json.loads(args.ratings.read_text())
        review_kind = "synthetic" if summary["data_kind"] == "synthetic" else "human"
        if ratings.get("data_kind") != review_kind:
            parser.error("review provenance differs from execution")
        resolved = resolve_reviews(blind, rubric, ratings["reviews"])
        # The evaluation package and review records are processed before opening the key.
        key = json.loads((args.execution / "private-evaluator-key.json").read_text())
        if set(key) != set(resolved) or len(set(key.values())) != len(key):
            parser.error("blind answer and private key inventories differ")
        by_slot = {key[identifier]: grade for identifier, grade in resolved.items()}
        evidence = json.loads(args.operational_evidence.read_text()) if args.operational_evidence else {}
        report = analyse_results(tasks, summary["runs"], by_slot, seed=registration["seed"],
                                 adjudicated_attribution=evidence.get("adjudicated_attribution"),
                                 recurrent_cost=evidence.get("recurrent_cost_per_slot"))
        write_json(args.output, {"data_kind": summary["data_kind"], **report})
        return
    if args.mode == "replay":
        spec = json.loads(args.fixture.read_text())
        if spec.get("kind") != "synthetic":
            parser.error("study replay requires explicitly synthetic data; use inspect-trace for qualification receipts")
        overrides = spec.get("slots", {})
        if overrides.keys() - {slot.key for slot in slots}:
            parser.error("fixture contains slots outside the frozen plan")

        def replay_start(slot, directory, budget):
            case = spec["cases"][overrides.get(slot.key, spec["default"])]
            # Each replay receipt survives independently, just as a live per-session receipt does.
            directory.mkdir(mode=0o700)
            trace = args.fixture.parent / case["trace"]
            receipt, answer = replay_case(case, args.fixture.parent, budget)
            if answer is not None:
                answer = {"enunciado": tasks[slot.task]["prompt"], **answer}
            write_json(directory / "summary.json", receipt | {"synthetic": True, "trace_sha256": sha256(trace)})
            return receipt | {"synthetic": True}, answer

        execute(slots, replay_start, args.output, MAIN_STUDY, data_kind="synthetic")
        return
    if registration["main_study_authorized"] is not True:
        parser.error("main-study inference has not been authorized in the frozen registration")
    configure_client(args, registration)
    args.preflight_only = False

    def live_start(slot, directory, budget):
        if time.monotonic() >= budget.deadline:
            return {"started_model_turn": False, "status": "not_started"}, None
        receipt, answer = run(args, tasks[slot.task], slot.arm, directory, budget)
        return receipt, ({"enunciado": tasks[slot.task]["prompt"], **answer} if answer else None)

    execute(slots, live_start, args.output, MAIN_STUDY, data_kind="authorized-main")


if __name__ == "__main__":
    main()
