"""Static execution boundaries for hosted and persistent indexing callers."""
from pathlib import Path
import json
import os
import re
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text())


def test_operational_reuses_existing_snapshot_before_sync() -> None:
    caller = _workflow("operational-index.yml")["jobs"]["operational-index"]["with"]
    assert caller["solr_provision_mode"] == "reuse_only"
    assert caller["create_if_missing"] == (
        "${{ github.event_name == 'workflow_dispatch' && inputs.index_lifecycle == 'rebuild' }}"
    )
    assert "== 'sync'" in caller["require_existing_snapshot"]
    assert "inputs.index_lifecycle || 'sync'" in caller["index_lifecycle"]
    assert "FETCHCORE_OPERATIONAL_SOLR_PORT || '38983'" in caller["solr_url"]
    assert caller["solr_deployment_mode"] == "solrcloud"
    assert caller["solr_configset"] == "fetchcore-projection-v3"
    assert caller["start_operational_compose_solr"] is True
    assert caller["collection"] == "fc-operational-fetchcore-635ab7352c2850f2-cloud"
    reusable = _workflow("repository-index.yml")["jobs"]["index"]["steps"]
    names = [step.get("name") for step in reusable]
    assert names.index("Checkout FetchCore runtime") < names.index(
        "Validate workflow policy"
    ) < names.index("Start OPERATIONAL Compose SolrCloud") < names.index(
        "Discover and prepare Solr resource"
    )
    start = reusable[names.index("Start OPERATIONAL Compose SolrCloud")]
    assert start["if"] == (
        "${{ inputs.start_operational_compose_solr && inputs.index_lifecycle != 'plan' }}"
    )
    assert "up -d --no-recreate solr" in start["run"]
    assert names.index("Index status before execution") < names.index(
        "Require compatible existing operational snapshot"
    ) < names.index("Synchronize repository index")
    gate = reusable[names.index("Require compatible existing operational snapshot")]
    assert "require_existing_snapshot" in gate["if"]
    assert "incremental_possible" in gate["run"]
    assert "projection_compatible" in gate["run"]


def test_operational_overlay_uses_alias_and_keeps_other_backends_disabled() -> None:
    compose = yaml.safe_load((ROOT / "infra/compose/operational-mcp.yml").read_text())
    caller = _workflow("operational-index.yml")["jobs"]["operational-index"]["with"]
    solr = compose["services"]["solr"]
    assert set(compose["services"]) == {"solr", "api", "lab", "mcp"}
    assert solr["environment"]["FETCHCORE_SOLR_CREATE_COLLECTION"] == "false"
    assert solr["environment"]["FETCHCORE_SOLR_COLLECTION"] == caller["collection"]
    assert solr["environment"]["FETCHCORE_SOLR_CONFIGSET"] == (
        "${FETCHCORE_SOLR_CONFIGSET:-fetchcore-projection-v3}"
    )
    runtime = yaml.safe_load((ROOT / "infra/compose/operational-mcp.runtime.yml").read_text())
    assert runtime["backends"]["solr"]["collection"] == caller["collection"]
    assert runtime["retrieval"]["mode"] == "hybrid"
    assert runtime["retrieval"]["dense"]["enabled"] is True
    assert runtime["retrieval"]["hybrid"]["enabled"] is True


def test_operational_producers_use_one_release_and_extraction_constraints() -> None:
    version_file = "infra/operational-python-version"
    constraints = "infra/operational-extraction-constraints.txt"
    release = (ROOT / version_file).read_text().strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", release)

    compose = yaml.safe_load((ROOT / "infra/compose/operational-mcp.yml").read_text())
    api_build = compose["services"]["api"]["build"]
    assert api_build == compose["services"]["mcp"]["build"]
    assert api_build["target"] == "operational-runtime"
    assert re.fullmatch(
        rf"python:{re.escape(release)}-slim@sha256:[0-9a-f]{{64}}",
        api_build["args"]["PYTHON_IMAGE"],
    )
    dockerfile = (ROOT / api_build["dockerfile"]).read_text()
    operational_stage = dockerfile.split("AS operational-runtime\n", 1)[1].split("\nFROM ", 1)[0]
    assert f"COPY {constraints}" in operational_stage
    assert f"-c {constraints}" in operational_stage
    assert '".[mcp,structure]"' in operational_stage

    writer = _workflow("repository-index.yml")["jobs"]["index"]["steps"]
    steps = {step["name"]: step for step in writer}
    assert steps["Set up Python"]["with"]["python-version"] == "3.11"
    assert steps["Set up Python"]["if"] == "${{ !inputs.start_operational_compose_solr }}"
    setup = steps["Set up OPERATIONAL Python"]
    install = steps["Install OPERATIONAL FetchCore runtime"]
    assert setup["with"]["python-version-file"] == f".fetchcore-runtime/{version_file}"
    assert setup["if"] == install["if"] == "${{ inputs.start_operational_compose_solr }}"
    assert f"-c .fetchcore-runtime/{constraints}" in install["run"]
    assert '".fetchcore-runtime[mcp,structure]"' in install["run"]

    reconciler = _workflow("operational-index.yml")["jobs"]["reconcile-serving"]["steps"]
    setup = next(step for step in reconciler if step["name"] == "Set up Python")
    install = next(step for step in reconciler if step["name"] == "Install the exact FetchCore runtime")
    assert setup["with"]["python-version-file"] == version_file
    assert f"-c {constraints}" in install["run"]
    assert '".[mcp,structure]"' in install["run"]

    publish = steps["Publish graph for the explicit OPERATIONAL rebuild"]
    assert publish["if"] == (
        "${{ inputs.start_operational_compose_solr && inputs.index_lifecycle == 'rebuild' }}"
    )
    names = list(steps)
    assert names.index("Inspect requested Solr retrieval readiness") < names.index(publish["name"])
    assert publish["run"].index("graph-rebuild") < publish["run"].index("graph-status")


def test_operational_compose_start_rejects_mismatched_binding() -> None:
    steps = _workflow("repository-index.yml")["jobs"]["index"]["steps"]
    script = next(step["run"] for step in steps
                  if step.get("name") == "Validate workflow policy")
    base = {
        **os.environ,
        "DEPLOYMENT_MODE": "solrcloud", "PROVISION_MODE": "reuse_only",
        "INDEX_LIFECYCLE": "sync", "EVALUATION_MODES_JSON": '["lexical"]',
        "EMBEDDING_PROVIDER": "ollama", "EMBEDDING_MODEL": "embeddinggemma",
        "EMBEDDING_DIMENSIONS": "768", "OLLAMA_URL": "",
        "TARGET_REPOSITORY": "oalangomes/fetchcore", "SOLR_PORT": "", "SOLR_VOLUME": "",
        "START_OPERATIONAL_COMPOSE_SOLR": "true", "OPERATIONAL_COMPOSE_PORT": "38983",
        "SOLR_URL": "http://127.0.0.1:38983/solr",
        "COLLECTION": "fc-operational-fetchcore-635ab7352c2850f2-cloud",
        "CONFIGSET": "fetchcore-projection-v3",
    }
    assert subprocess.run(["bash", "-c", script], env=base, check=False).returncode == 0
    for override in (
        {"DEPLOYMENT_MODE": "standalone"},
        {"PROVISION_MODE": "provision_if_missing"},
        {"SOLR_URL": "http://127.0.0.1:28984/solr"},
        {"COLLECTION": "fetchcore"},
        {"CONFIGSET": "fetchcore"},
    ):
        result = subprocess.run(["bash", "-c", script], env={**base, **override},
                                capture_output=True, text=True, check=False)
        assert result.returncode == 2
        assert "binding mismatch" in result.stderr


def test_hosted_consumers_keep_run_owned_fixture_services() -> None:
    dogfood = _workflow("self-dogfood.yml")["jobs"]["self-index"]["with"]
    assert dogfood["runner_labels_json"] == '["ubuntu-latest"]'
    assert dogfood["create_if_missing"] is True
    assert dogfood["solr_provision_mode"] == "provision_if_missing"
    assert dogfood.get("require_existing_snapshot", False) is False
    explorer = _workflow("explorer.yml")["jobs"]["explorer"]["steps"]
    assert any("docker run -d --name fetchcore-explorer-solr" in step.get("run", "")
               for step in explorer)
    assert not any("38983" in step.get("run", "") for step in explorer)


def test_existing_snapshot_gate_reads_cli_envelope_and_fails_closed(tmp_path: Path) -> None:
    steps = _workflow("repository-index.yml")["jobs"]["index"]["steps"]
    script = next(step["run"] for step in steps
                  if step.get("name") == "Require compatible existing operational snapshot")
    path = tmp_path / "status-before.json"
    environment = {**os.environ, "FETCHCORE_DOGFOOD_OUTPUT": str(tmp_path),
                   "EXPECTED_REPOSITORY": "oalangomes/fetchcore", "EXPECTED_BRANCH": "master"}
    compatible = {
        "repository": "oalangomes/fetchcore", "branch": "master",
        "mode": "noop", "currentness": "current", "incremental_possible": True,
        "schema_compatible": True, "projection_compatible": True,
        "indexed_revision": "old", "indexing_fingerprint": "sha256:index",
        "projection_fingerprint": "sha256:projection",
    }
    cases = [
        (compatible, True),
        ({**compatible, "mode": "incremental", "currentness": "stale"}, True),
        ({**compatible, "mode": "initial", "currentness": "absent",
          "indexed_revision": None, "incremental_possible": False}, False),
        ({**compatible, "mode": "rebuild_required", "currentness": "incompatible"}, False),
        ({**compatible, "repository": "other/repository"}, False),
        ({**compatible, "branch": "other"}, False),
        ({**compatible, "schema_compatible": False}, False),
        ({**compatible, "projection_compatible": False}, False),
        ({**compatible, "indexing_fingerprint": None}, False),
    ]
    for payload, allowed in cases:
        path.write_text(json.dumps({"status": "succeeded", "result": payload}))
        result = subprocess.run(["bash", "-c", script], env=environment,
                                capture_output=True, text=True, check=False)
        assert (result.returncode == 0) is allowed, result.stderr


def test_indexing_upload_stages_portable_paths_without_rewriting_raw_evidence(
    tmp_path: Path,
) -> None:
    steps = _workflow("repository-index.yml")["jobs"]["index"]["steps"]
    stage = next(step for step in steps if step.get("id") == "stage-index-evidence")
    upload = next(step for step in steps if step.get("name") == "Upload FetchCore indexing evidence")
    assert steps.index(stage) < steps.index(upload)
    assert upload["if"] == "${{ always() && steps.stage-index-evidence.outcome == 'success' }}"
    assert upload["with"]["path"].endswith("/published-evidence/")

    workspace = tmp_path / "runner workspace"
    run = tmp_path / "fetchcore-123-1"
    evidence = run / "evidence"
    evidence.mkdir(parents=True)
    original = {
        "status": "succeeded",
        "result": {
            "source": str(workspace / "target"),
            "source_ref": (workspace / "target").as_uri(),
            "workspace": str(workspace / "target"),
            "indexing_fingerprint": "sha256:original",
        },
    }
    failed = {
        "status": "failed",
        "error": {
            "category": "workspace_invalid",
            "message": f"repository workspace is not a directory: {workspace / 'target'}",
        },
    }
    manifest = '{"observations": [], "revision": "original"}\n'
    (evidence / "plan.json").write_text(json.dumps(original), encoding="utf-8")
    (evidence / "execution.json").write_text(json.dumps(failed), encoding="utf-8")
    (evidence / "run-manifest.json").write_text(manifest, encoding="utf-8")
    environment = {
        **os.environ, "GITHUB_WORKSPACE": str(workspace),
        "RUNNER_TEMP": str(tmp_path), "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1",
    }
    subprocess.run(["bash", "-c", stage["run"]], env=environment, check=True)

    published = run / "published-evidence"
    sanitized = json.loads((published / "plan.json").read_text(encoding="utf-8"))
    assert sanitized["result"] == {
        "source": "/workspace/target",
        "source_ref": "file:///workspace/target",
        "workspace": "/workspace/target",
        "indexing_fingerprint": "sha256:original",
    }
    assert json.loads((evidence / "plan.json").read_text(encoding="utf-8")) == original
    assert json.loads((published / "execution.json").read_text(encoding="utf-8")) == {
        "status": "failed",
        "error": {
            "category": "workspace_invalid",
            "message": "repository workspace is not a directory: /workspace/target",
        },
    }
    assert json.loads((evidence / "execution.json").read_text(encoding="utf-8")) == failed
    assert (published / "run-manifest.json").read_text(encoding="utf-8") == manifest

    for attempt, path, content, error in (
        ("2", "new-field.json", json.dumps({"path": str(workspace)}), "path remains"),
        ("3", "plan.json", "{", "JSONDecodeError"),
    ):
        blocked = tmp_path / f"fetchcore-123-{attempt}" / "evidence"
        blocked.mkdir(parents=True)
        (blocked / path).write_text(content, encoding="utf-8")
        result = subprocess.run(
            ["bash", "-c", stage["run"]], env={**environment, "GITHUB_RUN_ATTEMPT": attempt},
            capture_output=True, text=True, check=False,
        )
        assert result.returncode != 0
        assert error in result.stderr
        assert str(workspace) not in result.stderr
