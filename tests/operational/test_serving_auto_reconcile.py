"""Automatic serving cutover uses the exact published master revision."""

import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest
import yaml

from scripts.ci import operational_serving_reconcile as auto


ROOT = Path(__file__).resolve().parents[2]


def _git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True,
    ).stdout.strip()


def _source(tmp_path: Path) -> tuple[Path, str, str]:
    remote = tmp_path / "remote.git"
    source = tmp_path / "source"
    _git("init", "--bare", "-q", str(remote))
    _git("clone", "-q", str(remote), str(source))
    _git("config", "user.name", "Test", cwd=source)
    _git("config", "user.email", "test@example.test", cwd=source)
    (source / "first.py").write_text("first\n", encoding="utf-8")
    _git("add", "first.py", cwd=source)
    _git("commit", "-qm", "first", cwd=source)
    _git("branch", "-M", "master", cwd=source)
    _git("push", "-q", "origin", "master", cwd=source)
    first = _git("rev-parse", "HEAD", cwd=source)
    (source / "second.py").write_text("second\n", encoding="utf-8")
    _git("add", "second.py", cwd=source)
    _git("commit", "-qm", "second", cwd=source)
    _git("push", "-q", "origin", "master", cwd=source)
    second = _git("rev-parse", "HEAD", cwd=source)
    _git("switch", "-q", "--detach", first, cwd=source)
    return source, first, second


def test_materialize_only_clean_current_master(tmp_path: Path) -> None:
    source, first, second = _source(tmp_path)
    with pytest.raises(ValueError, match="target_revision_not_current_master"):
        auto.materialize_target(source, first)
    assert _git("rev-parse", "HEAD", cwd=source) == first

    (source / "untracked.txt").write_text("operator content\n", encoding="utf-8")
    with pytest.raises(ValueError, match="workspace is dirty"):
        auto.materialize_target(source, second)
    assert (source / "untracked.txt").read_text() == "operator content\n"
    (source / "untracked.txt").unlink()

    auto.materialize_target(source, second)
    assert _git("rev-parse", "HEAD", cwd=source) == second
    assert _git("status", "--porcelain=v1", cwd=source) == ""


def test_incompatible_snapshot_never_activates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = "a" * 40
    workspace = tmp_path / "source"
    workspace.mkdir()
    output = tmp_path / "operator.yml"
    sample = ROOT / "infra/compose/operational-mcp.runtime.yml"
    assert yaml.safe_load(sample.read_text())["retrieval"]["mode"] == "hybrid"
    monkeypatch.setattr(auto, "materialize_target", lambda *_args: None)
    monkeypatch.setattr(auto, "_current_master", lambda *_args: None)
    monkeypatch.setattr(auto, "validate_candidate", lambda *_args, **_kwargs: (
        revision, SimpleNamespace(mode="lexical"),
    ))
    built: list[object] = []
    monkeypatch.setattr(auto, "build_serving_images", lambda *_args: built.append(1))
    activated: list[object] = []
    monkeypatch.setattr(auto, "activate_serving", lambda *_args, **_kwargs: activated.append(1))

    with pytest.raises(ValueError, match="revision or mode differs"):
        auto.reconcile_after_sync(
            workspace=workspace, output=output, config=sample,
            compose_file=ROOT / "infra/compose/operational-mcp.yml",
            revision=revision, solr_url="http://127.0.0.1:38983/solr",
            ollama_url="http://127.0.0.1:11434",
        )
    assert activated == []
    assert built == []
    assert not output.exists()


def test_compatible_snapshot_binds_validated_source_for_compose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = "a" * 40
    workspace = tmp_path / "source"
    workspace.mkdir()
    output = tmp_path / "operator.yml"
    sample = ROOT / "infra/compose/operational-mcp.runtime.yml"
    monkeypatch.setattr(auto, "materialize_target", lambda *_args: None)
    monkeypatch.setattr(auto, "_current_master", lambda *_args: None)
    monkeypatch.setattr(auto, "validate_candidate", lambda *_args, **_kwargs: (
        revision, SimpleNamespace(mode="hybrid"),
    ))
    built: list[object] = []
    monkeypatch.setattr(auto, "build_serving_images", lambda *_args: built.append(1))
    seen: list[str | None] = []
    monkeypatch.setattr(auto, "activate_serving", lambda *_args, **_kwargs:
                        seen.append(os.environ.get("FETCHCORE_OPERATIONAL_SOURCE_PATH")))
    monkeypatch.setattr(auto, "verify_live_serving", lambda *_args: None)

    result = auto.reconcile_after_sync(
        workspace=workspace, output=output, config=sample,
        compose_file=ROOT / "infra/compose/operational-mcp.yml",
        revision=revision, solr_url="http://127.0.0.1:38983/solr",
        ollama_url="http://127.0.0.1:11434",
    )

    assert seen == [str(workspace)]
    assert built == [1]
    assert result == {"status": "activated", "revision": revision,
                      "mode": "hybrid", "readiness": "ready"}


def test_image_build_failure_preserves_serving_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = "a" * 40
    workspace = tmp_path / "source"
    workspace.mkdir()
    output = tmp_path / "operator.yml"
    output.write_text("old binding\n", encoding="utf-8")
    monkeypatch.setattr(auto, "materialize_target", lambda *_args: None)
    monkeypatch.setattr(auto, "_current_master", lambda *_args: None)
    monkeypatch.setattr(auto, "validate_candidate", lambda *_args, **_kwargs: (
        revision, SimpleNamespace(mode="hybrid"),
    ))
    def fail_build(*_args: object) -> None:
        raise ValueError("operator_command_failed: docker compose")
    monkeypatch.setattr(auto, "build_serving_images", fail_build)
    activated: list[object] = []
    monkeypatch.setattr(auto, "activate_serving", lambda *_args, **_kwargs: activated.append(1))

    with pytest.raises(ValueError, match="operator_command_failed"):
        auto.reconcile_after_sync(
            workspace=workspace, output=output,
            config=ROOT / "infra/compose/operational-mcp.runtime.yml",
            compose_file=ROOT / "infra/compose/operational-mcp.yml",
            revision=revision, solr_url="http://127.0.0.1:38983/solr",
            ollama_url="http://127.0.0.1:11434",
        )
    assert output.read_text(encoding="utf-8") == "old binding\n"
    assert activated == []


def test_workflow_reconciles_only_after_successful_auto_sync() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/operational-index.yml").read_text()
    )
    assert workflow["concurrency"]["cancel-in-progress"] is False
    job = workflow["jobs"]["reconcile-serving"]
    assert job["needs"] == "operational-index"
    assert "github.event_name == 'workflow_run'" in job["if"]
    assert "needs.operational-index.result == 'success'" in job["if"]
    assert "FETCHCORE_OPERATIONAL_SERVING_AUTO_RECONCILE == 'true'" in job["if"]
    assert job["steps"][0]["with"]["ref"] == "${{ github.event.workflow_run.head_sha }}"
    reconcile = job["steps"][-1]
    assert "operational_serving_reconcile.py" in reconcile["run"]
    assert "FETCHCORE_OPERATIONAL_SOURCE_PATH" in reconcile["env"]["SOURCE_PATH"]
    assert "FETCHCORE_OPERATIONAL_RUNTIME_CONFIG" in reconcile["env"]["RUNTIME_CONFIG"]


@pytest.mark.parametrize(("mode", "revision", "mcp_complete", "accepted"), [
    ("hybrid", "a" * 40, True, True),
    ("lexical", "a" * 40, True, False),
    ("hybrid", "b" * 40, True, False),
    ("hybrid", "a" * 40, False, False),
])
def test_live_probe_requires_hybrid_and_exact_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    mode: str, revision: str, mcp_complete: bool, accepted: bool,
) -> None:
    workspace = tmp_path / "source"
    workspace.mkdir()
    output = tmp_path / "operator.yml"
    target = "a" * 40

    def run(command: list[str], **_kwargs: object) -> str:
        if command[-2:] == ["-q", "api"]:
            return "api-id"
        if command[-2:] == ["-q", "mcp"]:
            return "mcp-id"
        if command[:2] == ["docker", "inspect"]:
            return "true"
        if command[-4] == "mcp-id":
            names = (("search", "get_source", "find_symbol", "get_related")
                     if mcp_complete else ("search",))
            return json.dumps({"result": {"tools": [{"name": name} for name in names]}})
        return json.dumps({"ready": True, "mode": mode, "indexed_revision": revision})

    monkeypatch.setattr(auto, "_run", run)
    monkeypatch.setattr(auto, "sleep", lambda _seconds: None)
    verify = lambda: auto.verify_live_serving(
        ROOT / "infra/compose/operational-mcp.yml", workspace, output, target,
    )
    if accepted:
        verify()
    else:
        with pytest.raises(ValueError, match="hybrid readiness, revision or MCP tools differ"):
            verify()
