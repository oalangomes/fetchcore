"""Sequential study allocation and observed-budget accounting (no model dependency)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import secrets
import time

from corpus import write_json

# Standard GPT-6 Luna credit rate in quarter-millionths of a credit.
CREDIT_SCALE = 4_000_000


def credit_units(usage: dict) -> int:
    return 10 * usage["uncachedInputTokens"] + usage["cachedInputTokens"] + 50 * usage["outputTokens"]


@dataclass(frozen=True)
class Limits:
    starts: int
    input_tokens: int
    output_tokens: int
    seconds: float
    credits: int
    session_seconds: float = 480


FOLLOWUP = Limits(2, 400_000, 14_000, 16 * 60, 2)
MAIN_STUDY = Limits(108, 21_600_000, 756_000, 15 * 60 * 60, 65)


@dataclass
class Budget:
    """Authoritative measured usage across starts, including unsuccessful turns."""

    limits: Limits
    deadline: float
    starts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    credit_total: int = 0
    usage_missing: bool = False

    def crossed(self, observed: dict | None = None, *, dispatch: bool = False) -> list[str]:
        usage = observed or {}
        reasons = []
        if self.usage_missing:
            reasons.append("usage_missing")
        if dispatch and self.starts >= self.limits.starts:
            reasons.append("session_limit")
        if time.monotonic() >= self.deadline:
            reasons.append("time_limit")
        if self.input_tokens + usage.get("inputTokens", 0) >= self.limits.input_tokens:
            reasons.append("input_limit")
        if self.output_tokens + usage.get("outputTokens", 0) >= self.limits.output_tokens:
            reasons.append("output_limit")
        if self.credit_total + (credit_units(usage) if usage else 0) >= self.limits.credits * CREDIT_SCALE:
            reasons.append("credit_limit")
        return reasons

    def charge(self, receipt: dict) -> None:
        if receipt["started_model_turn"]:
            self.starts += 1
            self.usage_missing |= receipt.get("tokens") is None
        if usage := receipt.get("tokens"):
            self.input_tokens += usage["inputTokens"]
            self.output_tokens += usage["outputTokens"]
            self.credit_total += credit_units(usage)

    def overshoot(self) -> dict:
        return {
            "starts": max(0, self.starts - self.limits.starts),
            "input_tokens": max(0, self.input_tokens - self.limits.input_tokens),
            "output_tokens": max(0, self.output_tokens - self.limits.output_tokens),
            "credit_equivalents": max(0, self.credit_total / CREDIT_SCALE - self.limits.credits),
        }

    def receipt(self) -> dict:
        return {
            "limits": asdict(self.limits), "starts": self.starts, "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens, "estimated_credits": self.credit_total / CREDIT_SCALE,
            "unmetered_started_turn": self.usage_missing, "overshoot": self.overshoot(),
        }


@dataclass(frozen=True)
class Slot:
    task: str
    corpus: str
    repetition: int
    arm: str

    @property
    def key(self) -> str:
        return f"{self.task}-{self.repetition}-{self.arm}"


def slot_digest(slots: list[Slot]) -> str:
    return hashlib.sha256(json.dumps(
        [asdict(slot) for slot in slots], sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()


def execute(
    slots: list[Slot], start, output: Path, limits: Limits, *,
    data_kind: str = "qualification", registration: dict | None = None,
) -> dict:
    """Allocate each slot once. Adapter returns a final receipt and a normalized answer."""
    output.mkdir(mode=0o700)
    budget = Budget(limits, time.monotonic() + limits.seconds)
    runs = []
    stop = []
    answers = {}
    evaluator = []
    answer_dir = output / "blind-copies"
    answer_dir.mkdir(mode=0o700)
    with (output / "allocation.jsonl").open("x", encoding="utf-8") as journal:
        for slot in slots:
            stop = stop or budget.crossed(dispatch=True)
            receipt = {"started_model_turn": False, "status": "not_started", "stop_reasons": stop}
            if not stop:
                journal.write(json.dumps({"slot": slot.key, "event": "dispatch"}) + "\n")
                journal.flush()
                directory = output / slot.key
                try:
                    receipt, answer = start(slot, directory, budget)
                except (ValueError, RuntimeError, OSError, KeyError) as exc:
                    # A missing receipt cannot prove that no model request escaped.
                    trace = directory / "events.jsonl"
                    started = False
                    if trace.is_file():
                        with trace.open(encoding="utf-8") as stream:
                            started = any('"method": "turn/start"' in line and '"direction": "client"' in line
                                          for line in stream)
                    receipt = {"started_model_turn": started, "status": "runner_error", "error": str(exc)}
                    answer = None
                    stop = ["runner_error"]
                budget.charge(receipt)
                if receipt["status"] in {"serving_identity_changed", "preflight_failed", "telemetry_incomplete",
                                         "invalid_telemetry_or_answer"}:
                    stop = [receipt["status"]]
                if answer is not None:
                    identifier = secrets.token_hex(16)
                    evaluator.append({"id": identifier, "task": slot.task, **answer})
                    answers[identifier] = slot.key
                journal.write(json.dumps({"slot": slot.key, "event": "receipt", **receipt}) + "\n")
                journal.flush()
            runs.append({**receipt, **asdict(slot), "slot": slot.key, "budget_after": budget.receipt()})
    secrets.SystemRandom().shuffle(evaluator)
    write_json(answer_dir / "answers.json", evaluator)
    write_json(output / "private-evaluator-key.json", answers)
    report = {"data_kind": data_kind, "runs": runs, "budget": budget.receipt(), "schedule_sha256": slot_digest(slots)}
    if registration is not None:
        report["registration"] = registration
    write_json(output / "summary.json", report)
    return report
