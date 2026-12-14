"""The registered 108-slot executor and analysis are exercised without an inference client."""

import importlib
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

STUDY = Path(__file__).resolve().parents[1] / "studies" / "codex-utility"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "codex_utility"


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(STUDY))
    return importlib.import_module("study")


def test_registered_blocks_and_offline_replay(study, tmp_path):
    registration, tasks, slots = study.load_plan()
    assert registration["main_study_authorized"] is False
    assert len(tasks) == 12 and len(registration["schedule"]) == 36 and len(slots) == 108
    assert [slot.key for slot in slots[:3]] == ["F5-2-B", "F5-2-C", "F5-2-A"]

    out = tmp_path / "replay"
    completed = subprocess.run([sys.executable, str(STUDY / "study.py"), "replay",
                                "--fixture", str(FIXTURES / "replay.json"), "--output", str(out)],
                               capture_output=True, text=True, check=True, timeout=30)
    assert completed.stderr == ""
    summary = json.loads((out / "summary.json").read_text())
    assert summary["data_kind"] == "synthetic"
    assert summary["budget"]["starts"] == 108
    assert summary["budget"]["input_tokens"] == 108 * 140
    assert [row["slot"] for row in summary["runs"]] == [slot.key for slot in slots]
    assert sum(row["status"] == "timeout" for row in summary["runs"]) == 1
    assert sum(row["status"] == "failed" for row in summary["runs"]) == 1
    ids = json.loads((out / "private-evaluator-key.json").read_text())
    answers = json.loads((out / "blind-copies/answers.json").read_text())
    assert len(ids) == len(answers) == 106
    assert all(set(answer) == {"id", "task", "enunciado", "answer", "references", "invalid_references"}
               for answer in answers)
    assert set(ids) == {row["id"] for row in answers}

    blocked = subprocess.run([sys.executable, str(STUDY / "study.py"), "live",
                              *[part for flag in ("output", "auth", "python", "installed", "fetchcore", "runnerops")
                                for part in ("--" + flag, str(out / "absent"))]],
                             capture_output=True, text=True, check=False, timeout=20)
    assert blocked.returncode == 2 and "has not been authorized" in blocked.stderr
    assert not (out / "absent").exists()


def test_late_usage_goes_to_ledger_and_prevents_replacement(study, tmp_path):
    execution = importlib.import_module("execution")
    _, _, slots = study.load_plan()
    case = {"trace": "late.jsonl", "elapsed_seconds": 0.5}
    started = []

    def replay(slot, _directory, budget):
        started.append(slot.key)
        return study.replay_case(case, FIXTURES, budget)

    limits = execution.Limits(starts=108, input_tokens=100, output_tokens=200, seconds=60, credits=5)
    receipt = execution.execute(slots, replay, tmp_path / "ledger", limits)
    assert started == ["F5-2-B"]
    original, next_slot = receipt["runs"][:2]
    assert original["status"] == "completed"
    assert original["first_budget_observation"]["after_terminal"] is True
    assert original["budget_after"]["overshoot"]["input_tokens"] == 40
    assert next_slot["status"] == "not_started" and next_slot["stop_reasons"] == ["input_limit"]
    assert receipt["budget"]["input_tokens"] == 140


@pytest.mark.parametrize(("limits", "usage", "reason"), [
    ((108, 100_000_000, 100_000_000, 60, 2), (1_000_000, 0, 1), "credit_limit"),
    ((108, 100_000_000, 30, 60, 65), (30, 10, 30), "output_limit"),
    ((108, 100_000_000, 100_000_000, 0, 65), (0, 0, 0), "time_limit"),
])
def test_observed_credit_output_and_wall_limits(study, limits, usage, reason):
    execution = importlib.import_module("execution")
    configured = execution.Limits(*limits)
    budget = execution.Budget(configured, time.monotonic() + configured.seconds)
    total, cached, output = usage
    costable = {"inputTokens": total, "cachedInputTokens": cached,
                "uncachedInputTokens": total - cached, "outputTokens": output}
    assert reason in budget.crossed(costable)


def test_missing_usage_after_timeout_stops_further_starts(study, tmp_path):
    execution = importlib.import_module("execution")
    _, _, slots = study.load_plan()
    report = execution.execute(slots, lambda *_: ({"started_model_turn": True, "status": "timeout"}, None),
                               tmp_path / "missing", execution.MAIN_STUDY)
    assert report["budget"]["starts"] == 1
    assert report["budget"]["unmetered_started_turn"] is True
    assert report["runs"][1]["stop_reasons"] == ["usage_missing"]


def test_review_requires_two_distinct_reviewers_and_optional_arbiter(study):
    analysis = importlib.import_module("study_analysis")
    rubric = {"F1": {"facts": [{"essential": True}, {"essential": False}]}}
    blind = [{"id": "fake-id", "task": "F1"}]
    submission = {"id": "fake-id", "reviewer": "R1", "role": "reviewer",
                  "facts": {"1": "correct", "2": "correct"}, "unblinded": False, "critical_error": False}
    assert analysis.resolve_reviews(blind, rubric, [submission]) == {"fake-id": None}
    other = submission | {"reviewer": "R2", "facts": {"1": "incorrect", "2": "correct"}, "unblinded": True}
    assert analysis.resolve_reviews(blind, rubric, [submission, other]) == {"fake-id": None}
    with pytest.raises(ValueError, match="distinct"):
        analysis.resolve_reviews(blind, rubric, [submission, submission])
    arbiter = submission | {"reviewer": "R3", "role": "adjudicator"}
    grade = analysis.resolve_reviews(blind, rubric, [submission, other, arbiter])["fake-id"]
    assert grade["passed"] and grade["unblinded"]


def test_pairwise_task_statistics_and_degenerate_decision(study):
    analysis = importlib.import_module("study_analysis")
    _, tasks, slots = study.load_plan()
    runs = [{"slot": slot.key, "task": slot.task, "arm": slot.arm, "repetition": slot.repetition,
             "started_model_turn": True, "status": "completed", "elapsed_seconds": 5,
             "tokens": {"inputTokens": 100 if slot.arm == "A" else 70, "cachedInputTokens": 50,
                        "uncachedInputTokens": 50 if slot.arm == "A" else 20, "outputTokens": 3}}
            for slot in slots]
    grades = {slot.key: {"passed": True, "unblinded": False, "critical_error": False} for slot in slots}
    report = analysis.analyse_results(tasks, runs, grades, seed=304, resamples=200)
    assert set(report["contrasts"]) == {"B-A", "C-B", "C-A"}
    contrast = report["contrasts"]["B-A"]
    assert contrast["quality_interval"]["degenerate"]
    assert contrast["all"]["median_input_ratio"] == 0.7
    assert contrast["decision"] == "INCONCLUSIVO"
    assert len(contrast["task"]) == 12 and contrast["task"][0]["quality_pairs"] == 3
    assert {key: value["tasks"] for key, value in contrast["by_repository"].items()} == {
        "fetchcore": 6, "runnerops": 6,
    }
    assert all(group["tasks"] == 4 for group in contrast["by_category"].values())
    grades["F1-1-B"] |= {"passed": False, "critical_error": True, "unblinded": True}
    report = analysis.analyse_results(tasks, runs, grades, seed=304, resamples=200,
                                      adjudicated_attribution={"B-A": ["F1-1-B"]})
    assert report["contrasts"]["B-A"]["decision"] == "REJEITAR"
    assert report["contrasts"]["B-A"]["all"]["comparison_only_success"] == 1
    assert report["contrasts"]["B-A"]["exclude_unblinded"]["comparison_only_success"] == 0


def test_model_interrupt_is_requested_once_even_when_usage_keeps_arriving(study):
    execution = importlib.import_module("execution")
    harness = importlib.import_module("qualify")
    events = study.read_notifications(FIXTURES / "late.jsonl")
    terminal = events.pop(2)
    events.append(terminal)

    class FakeRpc:
        def __init__(self):
            self.notifications = []
            self.interrupts = 0

        def call(self, method, params):
            assert method == "turn/start" and params["threadId"] == "synthetic"
            return {"turn": {"id": "synthetic-turn"}}

        def read(self):
            event = events.pop(0)
            self.notifications.append(event)
            return event

        def interrupt(self):
            self.interrupts += 1

    limits = execution.Limits(2, 70, 14_000, 60, 2)
    budget = execution.Budget(limits, time.monotonic() + limits.seconds)
    fake = FakeRpc()
    status, _ = harness.observe_turn(fake, "synthetic", {"prompt": "fixture"}, "B", budget)
    assert status == "input_limit" and fake.interrupts == 1
    assert harness.metrics(fake.notifications)["tokens"]["inputTokens"] == 140
