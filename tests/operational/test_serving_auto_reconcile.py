"""Automatic serving cutover uses the exact published master revision."""

import json
from hashlib import sha256
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest
import yaml

from fetchcore.operational import reconcile
from scripts.ci import operational_serving_reconcile as auto


ROOT = Path(__file__).resolve().parents[2]


def test_generated_binding_keeps_solrcloud(tmp_path: Path) -> None:
    template = ROOT / "infra/compose/operational-mcp.runtime.yml"
    output = tmp_path / "operator.yml"
    original = yaml.safe_load(template.read_text())
    revision = "a" * 40

    assert reconcile.write_binding(template, output, revision) is True

    bound = yaml.safe_load(output.read_text())
    assert bound["backends"]["solr"]["deployment_mode"] == "solrcloud"
    assert bound["backends"]["solr"]["configset"] == "fetchcore-projection-v3"
    original["runtime"]["revision"] = revision
    assert bound == original
    state = output.stat()
    assert reconcile.write_binding(template, output, revision) is False
    assert output.stat().st_ino == state.st_ino
    assert output.stat().st_mtime_ns == state.st_mtime_ns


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
    volumes = [
        {"type": "bind", "source": str(workspace), "target": "/workspace", "read_only": True},
        {"type": "bind", "source": str(output), "target": "/etc/fetchcore/operational-mcp.yml",
         "read_only": True},
    ]
    service = {"environment": {"FETCHCORE_CONFIG": "/etc/fetchcore/operational-mcp.yml"},
               "volumes": volumes}
    compose_calls = []
    stale_mount = False

    def run(command, *, env=None, **_kwargs):
        if command[1] == "exec":
            digest = "stale" if stale_mount and command[2] == "api-id" else sha256(output.read_bytes()).hexdigest()
            return SimpleNamespace(stdout=f"{digest}  {command[-1]}\n")
        assert env["FETCHCORE_OPERATIONAL_SOURCE_PATH"] == str(workspace)
        assert env["FETCHCORE_OPERATIONAL_RUNTIME_CONFIG"] == str(output)
        compose_calls.append(command[4:])
        if command[4] == "ps":
            return SimpleNamespace(stdout="mcp-id\napi-id\n")
        return SimpleNamespace(stdout=json.dumps({"services": {"api": service, "mcp": service}}))

    monkeypatch.setattr(reconcile.subprocess, "run", run)
    graph_status = {"ready": False, "reason": "snapshot_revision_mismatch"}

    def verify(*_args):
        assert yaml.safe_load(output.read_text())["backends"]["solr"]["deployment_mode"] == "solrcloud"
        return {"mcp_transport": "ready", "navigate_graph_exposed": True, "graph": graph_status}
    monkeypatch.setattr(auto, "verify_live_serving", verify)

    def activate():
        return auto.reconcile_after_sync(
            workspace=workspace, output=output, config=sample,
            compose_file=ROOT / "infra/compose/operational-mcp.yml",
            revision=revision, solr_url="http://127.0.0.1:38983/solr",
            ollama_url="http://127.0.0.1:11434",
        )

    result = activate()
    first = output.read_bytes(), output.stat().st_ino
    assert activate() == result
    assert (output.read_bytes(), output.stat().st_ino) == first
    stale_mount = True
    assert activate() == result
    assert (output.read_bytes(), output.stat().st_ino) == first
    assert compose_calls == [
        ["config", "--format", "json"], ["up", "-d", "--no-deps", "--force-recreate", "mcp", "api"],
        ["config", "--format", "json"], ["ps", "-q", "mcp", "api"], ["up", "-d", "--no-deps", "mcp", "api"],
        ["config", "--format", "json"], ["ps", "-q", "mcp", "api"],
        ["up", "-d", "--no-deps", "--force-recreate", "mcp", "api"],
    ]
    assert built == [1, 1, 1]
    assert result == {"status": "activated", "revision": revision,
                      "mode": "hybrid", "readiness": "ready", "mcp_transport": "ready",
                      "navigate_graph_exposed": True, "graph": graph_status}


def test_legacy_template_cannot_replace_a_solrcloud_binding(tmp_path: Path) -> None:
    template = ROOT / "infra/compose/operational-mcp.runtime.yml"
    output = tmp_path / "operator.yml"
    revision = "a" * 40
    reconcile.write_binding(template, output, revision)
    before = output.read_bytes()
    legacy = yaml.safe_load(template.read_text())
    del legacy["backends"]["solr"]["deployment_mode"]
    legacy_template = tmp_path / "legacy.yml"
    legacy_template.write_text(yaml.safe_dump(legacy))
    workspace = tmp_path / "source"
    workspace.mkdir()

    with pytest.raises(ValueError, match="expected the operational SolrCloud binding"):
        auto.reconcile_after_sync(
            workspace=workspace, output=output, config=legacy_template,
            compose_file=ROOT / "infra/compose/operational-mcp.yml",
            revision=revision, solr_url="http://127.0.0.1:38983/solr",
            ollama_url="http://127.0.0.1:11434",
        )
    assert output.read_bytes() == before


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


@pytest.mark.parametrize(("failure", "graph_status"), [
    (None, {"ready": True, "reason": "ready"}),
    (None, {"ready": False, "reason": "graph_alias_missing"}),
    (None, {"ready": False, "reason": "snapshot_revision_mismatch"}),
    (None, {"ready": None, "reason": "graph_status_unavailable"}),
    ("hybrid readiness or revision differs", {}),
    ("MCP tools/list unavailable", {}),
    ("MCP tools differ", {}),
    ("API or MCP SolrCloud binding differs", {}),
])
def test_live_probe_distinguishes_transport_tool_and_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    failure: str | None, graph_status: dict[str, object],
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
        if command[-1] == auto._MCP_PROBE:
            if failure == "MCP tools/list unavailable":
                return json.dumps({"error": {"code": -32601}})
            names = ["search", "get_source", "find_symbol", "get_related"]
            if failure != "MCP tools differ":
                names.append("navigate_graph")
            return json.dumps({"result": {"tools": [{"name": name} for name in names]}})
        if command[-1] == auto._BINDING_PROBE:
            binding = {"revision": target, "deployment_mode": "solrcloud", "configset": "fetchcore-projection-v3"}
            if command[2] == "mcp-id" and failure == "API or MCP SolrCloud binding differs":
                binding["deployment_mode"] = "standalone"
            return json.dumps(binding)
        if command[-1] == auto._GRAPH_PROBE:
            assert failure is None
            if graph_status["ready"] is None:
                raise ValueError("graph probe timeout")
            return json.dumps(graph_status)
        revision = "b" * 40 if failure == "hybrid readiness or revision differs" else target
        return json.dumps({"ready": True, "mode": "hybrid", "requested_revision": target,
                           "indexed_revision": revision})

    monkeypatch.setattr(auto, "_run", run)
    monkeypatch.setattr(auto, "sleep", lambda _seconds: None)
    verify = lambda: auto.verify_live_serving(
        ROOT / "infra/compose/operational-mcp.yml", workspace, output, target,
    )
    if failure is None:
        assert verify() == {"mcp_transport": "ready", "navigate_graph_exposed": True,
                            "graph": graph_status}
    else:
        with pytest.raises(ValueError, match=failure):
            verify()
