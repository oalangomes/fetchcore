"""Static execution boundaries for hosted and persistent indexing callers."""
from pathlib import Path
import json
import os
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
