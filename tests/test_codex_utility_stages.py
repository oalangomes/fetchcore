"""The revised protocol is exercised using synthetic data only."""

import hashlib
import importlib
import json
from pathlib import Path

import pytest

STUDY = Path(__file__).resolve().parents[1] / "studies" / "codex-utility"


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(STUDY))
    return importlib.import_module("study")


def test_exploratory_stage_is_descriptive_and_has_no_bootstrap(study, monkeypatch):
    analysis = importlib.import_module("study_analysis")
    registration, tasks, historical = study.load_plan()
    _, ordered, _ = study.load_stages(registration, tasks, historical)

    def forbidden(*_args):
        raise AssertionError("stage 1 must not run the complete-study bootstrap")

    monkeypatch.setattr(analysis, "bootstrap", forbidden)
    runs = [{"slot": s.key, "task": s.task, "arm": s.arm, "repetition": s.repetition,
             "started_model_turn": True, "status": "completed", "elapsed_seconds": 1,
             "mcp_calls": int(s.arm == "C"), "mcp_results": [{"payload_bytes": 20}] if s.arm == "C" else [],
             "tokens": {"inputTokens": 100, "cachedInputTokens": 60, "uncachedInputTokens": 40,
                        "outputTokens": 10}} for s in ordered["1"]]
    grades = {row["slot"]: {"passed": True, "unblinded": False, "critical_error": False} for row in runs}
    report = analysis.analyse_results(tasks, runs, grades, seed=304, exploratory=True)
    assert report["resamples"] == 0
    assert report["analysis_scope"] == "stage-1-exploratory"
    assert report["measurements_by_arm"]["C"]["turns_with_mcp_result"] == 12
    assert report["measurements_by_arm"]["B"]["turns_with_mcp_result"] == 0
    assert report["measurements_by_arm"]["C"]["token_totals"]["cachedInputTokens"] == 720
    assert all(value["quality_interval"] is None and value["input_ratio_interval"] is None
               and value["decision"] == "EXPLORATÓRIO" for value in report["contrasts"].values())
    with pytest.raises(ValueError, match="wrong repetition inventory"):
        analysis.analyse_results(tasks, runs, grades, seed=304)


def test_stage2_requires_exact_approved_stage1_receipt(study, tmp_path):
    from types import SimpleNamespace

    registration, tasks, original = study.load_plan()
    stages, ordered, digest = study.load_stages(registration, tasks, original)
    args = SimpleNamespace(stage1_execution=None)
    with pytest.raises(ValueError, match="has not been authorized"):
        study.check_live_approval("2", stages["2"], args, ordered, digest)
    auth = stages["2"] | {"authorized": True}
    with pytest.raises(ValueError, match="exact stage 1 receipt"):
        study.check_live_approval("2", auth, args, ordered, digest)
    args.stage1_execution = tmp_path
    study.execute(ordered["1"], lambda *_: ({"status": "not_started", "started_model_turn": False}, None),
                  tmp_path / "fake", study.Limits(**stages["1"]["limits"]), data_kind="synthetic",
                  registration={"stage": "1", "study_sha256": digest})
    args.stage1_execution = tmp_path / "fake"
    auth["stage_1_summary_sha256"] = study.sha256(args.stage1_execution / "summary.json")
    with pytest.raises(ValueError, match="complete, metered stage 1"):
        study.check_live_approval("2", auth, args, ordered, digest)


def test_reference_check_requires_pinned_revision_and_frozen_bytes(study, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source = workspace / "sample.py"
    source.write_text("first\nsecond\n")
    frozen = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest = tmp_path / "files.json"
    manifest.write_text(json.dumps({"sample.py": frozen}))
    registration = {"corpora": {"fetchcore": {"repository": "owner/repo", "revision": "frozen",
                                              "manifest_sha256": study.sha256(manifest)}}}
    tasks = {"F1": {"corpus": "fetchcore"}}
    ref = {"path": "sample.py", "repository": "owner/repo", "revision": "frozen", "sha256": frozen,
           "line_start": 1, "line_end": 2}
    blind = [{"id": "x", "task": "F1", "invalid_references": [],
              "references": [ref, ref | {"revision": "other"}, ref | {"line_end": 3},
                             ref | {"path": "../sample.py"}, ref | {"sha256": "fabricated"}]}]
    checks = study.check_references(blind, tasks, registration, {"fetchcore": tmp_path})
    assert checks["x"]["needs_human_review"]
    assert [r["issue"] for r in checks["x"]["references"]] == [
        None, "repository_or_revision", "span", "path", "checksum",
    ]
    source.write_text("changed\nsecond\n")
    checks = study.check_references(blind, tasks, registration, {"fetchcore": tmp_path})
    assert checks["x"]["references"][0]["issue"] == "checksum"
    manifest.write_text("{}")
    with pytest.raises(ValueError, match="manifest differs"):
        study.check_references(blind, tasks, registration, {"fetchcore": tmp_path})


def test_mixed_review_leaves_disputes_critical_and_bad_references_pending(study):
    blind = [{"id": "r", "task": "F1"}]
    rubric = {"F1": {"facts": [{"essential": True}]}}
    human = {"id": "r", "reviewer": "synthetic-human", "role": "human",
             "facts": {"1": "correct"}, "critical_error": False, "unblinded": False}
    ai = human | {"role": "ai", "reviewer": "synthetic-ai", "model": "fixture", "provider": "mock",
                  "session_id": "synthetic-session"}
    ready = {"r": {"needs_human_review": False}}
    pending = {"r": {"needs_human_review": True}}
    damaged = ai | {"facts": {"1": "incorrect"}, "critical_error": True, "unblinded": True}
    resolve = study.resolve_assisted_reviews
    assert resolve(blind, rubric, [human], ready)["r"] is None
    assert resolve(blind, rubric, [human, ai], ready)["r"]["passed"]
    assert resolve(blind, rubric, [human, ai], pending)["r"] is None
    assert resolve(blind, rubric, [human, damaged], ready)["r"] is None
    resolution = human | {"role": "human_resolution", "rationale": "Compared the claimed fact with the source."}
    graded = resolve(blind, rubric, [human, damaged, resolution], pending)["r"]
    assert graded["passed"] and graded["unblinded"] and graded["ai_disagreement"] and graded["human_resolution"]
    with pytest.raises(ValueError, match="requires model"):
        resolve(blind, rubric, [human, ai | {"session_id": None}], ready)
    with pytest.raises(ValueError, match="one responsible human"):
        resolve(blind, rubric, [human, damaged, resolution | {"reviewer": "another"}], ready)


def test_analysis_entrypoint_distinguishes_partial_and_combined_receipts(study, monkeypatch, tmp_path):
    import sys

    rubric = tmp_path / "rubric.json"
    rubric.write_text('{"rubric": {}}')
    ratings = tmp_path / "ratings.json"
    ratings.write_text('{"data_kind": "synthetic", "reviews": []}')
    registration, tasks, originals = study.load_plan()
    registration["ground_truth_sha256"] = study.sha256(rubric)
    stages, ordered, digest = study.load_stages(registration, tasks, originals)
    monkeypatch.setattr(study, "load_plan", lambda: (registration, tasks, originals))
    for stage, slots in ordered.items():
        study.execute(slots, lambda *_: ({"started_model_turn": False, "status": "not_started"}, None),
                      tmp_path / stage, study.Limits(**stages[stage]["limits"]), data_kind="synthetic",
                      registration={"stage": stage, "study_sha256": digest})
    for mode in ("partial", "full"):
        output = tmp_path / f"{mode}.json"
        argv = ["study.py", "analyse", "--execution", str(tmp_path / "1"), "--fetchcore", str(tmp_path),
                "--runnerops", str(tmp_path), "--rubric", str(rubric), "--ratings", str(ratings),
                "--output", str(output)]
        if mode == "full":
            argv += ["--second-execution", str(tmp_path / "2")]
        monkeypatch.setattr(sys, "argv", argv)
        study.main()
        result = json.loads(output.read_text())
        assert result["analysis_scope"] == ("stage-1-exploratory" if mode == "partial" else "complete")
        assert all(value["decision"] == ("EXPLORATÓRIO" if mode == "partial" else "INCONCLUSIVO")
                   for value in result["contrasts"].values())
