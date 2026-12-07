"""Rebind the local OPERATIONAL serving pair after a successful index sync.

Only the CI job that owns the persistent host should call this command. The
canonical snapshot remains the authority for the revision and embedding identity.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import sleep
from unittest.mock import patch

import yaml

from fetchcore.application.runtime_config import load_runtime_config
from fetchcore.operational.reconcile import (
    activate_serving, materialized_head, validate_candidate,
)
from fetchcore.retrieval.contracts import KnowledgeSearchError


_SHA = re.compile(r"[0-9a-f]{40}\Z")
_SOLRCLOUD = {"deployment_mode": "solrcloud", "configset": "fetchcore-projection-v3"}
_API_PROBE = (
    "import json,urllib.request; "
    "r=urllib.request.urlopen('http://127.0.0.1:8765/api/readiness',timeout=5); "
    "print(r.read().decode())"
)
_MCP_PROBE = (
    "import json,urllib.request; "
    "body=json.dumps({'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}}).encode(); "
    "request=urllib.request.Request('http://127.0.0.1:8766/mcp',body,"
    "headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream'}); "
    "print(urllib.request.urlopen(request,timeout=5).read().decode())"
)
_BINDING_PROBE = (
    "import json; from fetchcore.application.runtime_config import load_runtime_config; "
    "c=load_runtime_config(); print(json.dumps({'revision':c.revision, "
    "'deployment_mode':c.backend_settings.get('deployment_mode'), "
    "'configset':c.backend_settings.get('configset')}))"
)
_GRAPH_PROBE = (
    "import json; from fetchcore.operational.reconcile import inspect_serving_graph; "
    "print(json.dumps(inspect_serving_graph()))"
)


def _run(command: list[str], *, env: dict[str, str] | None = None,
         timeout: int = 120) -> str:
    try:
        result = subprocess.run(
            command, env=env, capture_output=True, text=True,
            check=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"operator_command_failed: {command[0]} {command[1]}") from exc
    return result.stdout.strip()


def materialize_target(workspace: Path, revision: str) -> None:
    """Move only a clean, durable clone to the exact current master commit."""
    if not _SHA.fullmatch(revision) or not workspace.is_absolute() or workspace.is_symlink():
        raise ValueError("invalid_operational_source_or_revision")
    root = workspace.resolve(strict=True)
    git = ["git", "-C", str(root)]
    if Path(_run([*git, "rev-parse", "--show-toplevel"])).resolve() != root:
        raise ValueError("materialization_unavailable: workspace must be the Git root")
    if _run([*git, "status", "--porcelain=v1", "--untracked-files=all"]):
        raise ValueError("materialization_unavailable: workspace is dirty")
    _run([*git, "fetch", "--no-tags", "origin", "master"], timeout=180)
    if _run([*git, "rev-parse", "--verify", "FETCH_HEAD^{commit}"]) != revision:
        raise ValueError("target_revision_not_current_master")
    if materialized_head(root) != revision:
        _run([*git, "switch", "--detach", revision])
    if materialized_head(root) != revision or _run(
        [*git, "status", "--porcelain=v1", "--untracked-files=all"]
    ):
        raise ValueError("materialization_unavailable: checkout differs from target")


def _current_master(workspace: Path, revision: str) -> None:
    remote = _run(["git", "-C", str(workspace), "ls-remote", "origin", "refs/heads/master"])
    if remote.split("\t", 1)[0] != revision:
        raise ValueError("target_revision_not_current_master")


def build_serving_images(compose_file: Path, workspace: Path, output: Path) -> None:
    """Build API/MCP code from the checked out revision before activation."""
    env = dict(os.environ)
    env["FETCHCORE_OPERATIONAL_SOURCE_PATH"] = str(workspace)
    env["FETCHCORE_OPERATIONAL_RUNTIME_CONFIG"] = str(output)
    _run(["docker", "compose", "-f", str(compose_file.resolve(strict=True)),
          "build", "api", "mcp"], env=env, timeout=900)


def verify_live_serving(compose_file: Path, workspace: Path, output: Path,
                        revision: str) -> dict[str, object]:
    """Require the live SolrCloud binding and observe optional graph readiness."""
    env = dict(os.environ)
    env["FETCHCORE_OPERATIONAL_SOURCE_PATH"] = str(workspace)
    env["FETCHCORE_OPERATIONAL_RUNTIME_CONFIG"] = str(output)
    compose = ["docker", "compose", "-f", str(compose_file.resolve(strict=True))]
    api = _run([*compose, "ps", "-q", "api"], env=env)
    mcp = _run([*compose, "ps", "-q", "mcp"], env=env)
    if not api or not mcp or _run(["docker", "inspect", "-f", "{{.State.Running}}", mcp]) != "true":
        raise ValueError("serving_activation_failed: containers are not running")

    def probe(container: str, code: str, *, timeout: int = 15) -> object:
        return json.loads(_run(["docker", "exec", container, "python", "-c", code], timeout=timeout))

    expected_binding = {"revision": revision, **_SOLRCLOUD}
    for _ in range(20):
        try:
            payload = probe(api, _API_PROBE)
            if (not isinstance(payload, dict) or payload.get("ready") is not True
                    or payload.get("mode") != "hybrid"
                    or payload.get("requested_revision") != revision
                    or payload.get("indexed_revision") != revision):
                raise ValueError("hybrid readiness or revision differs")
            try:
                tools = probe(mcp, _MCP_PROBE)
            except ValueError as exc:
                raise ValueError("MCP tools/list unavailable") from exc
            if (not isinstance(tools, dict) or "error" in tools
                    or not isinstance(tools.get("result"), dict)):
                raise ValueError("MCP tools/list unavailable")
            tools = tools["result"].get("tools")
            if not isinstance(tools, list):
                raise ValueError("MCP tools/list unavailable")
            names = {item["name"] for item in tools if isinstance(item, dict)
                     and isinstance(item.get("name"), str)}
            if not {"search", "get_source", "find_symbol", "get_related", "navigate_graph"} <= names:
                raise ValueError("MCP tools differ")
            for container in (api, mcp):
                binding = probe(container, _BINDING_PROBE)
                if binding != expected_binding:
                    raise ValueError("API or MCP SolrCloud binding differs")
        except ValueError as exc:
            last_failure = str(exc)
            sleep(2)
            continue
        break
    else:
        raise ValueError(f"serving_activation_failed: {last_failure}")

    # A knowledge sync can legitimately leave the old graph ineligible.
    try:
        graph = probe(mcp, _GRAPH_PROBE, timeout=20)
        if (not isinstance(graph, dict) or type(graph.get("ready")) is not bool
                or not isinstance(graph.get("reason"), str)):
            raise ValueError("invalid graph status")
    except ValueError:
        graph = {"ready": None, "reason": "graph_status_unavailable"}
    return {"mcp_transport": "ready", "navigate_graph_exposed": True, "graph": graph}


def reconcile_after_sync(*, workspace: Path, output: Path, config: Path,
                         compose_file: Path, revision: str, solr_url: str,
                         ollama_url: str) -> dict[str, object]:
    if not workspace.is_absolute() or not output.is_absolute() or not output.parent.is_dir():
        raise ValueError("operator_paths_must_be_existing_absolute_paths")
    if output.is_symlink() or output.resolve(strict=False).is_relative_to(workspace.resolve()):
        raise ValueError("invalid_output_path")
    profile = load_runtime_config(path=config, environ={})
    if (profile.repository != "oalangomes/fetchcore" or profile.retrieval is None
            or profile.retrieval.mode != "hybrid"
            or profile.retrieval.dense.embedding.provider != "ollama"):
        raise ValueError("unsupported_serving_profile: expected FetchCore hybrid Ollama")
    if any(profile.backend_settings.get(key) != value for key, value in _SOLRCLOUD.items()):
        raise ValueError("unsupported_serving_profile: expected the operational SolrCloud binding")
    materialize_target(workspace, revision)
    _current_master(workspace, revision)
    checked_revision, report = validate_candidate(
        config, workspace=workspace, solr_url=solr_url, ollama_url=ollama_url,
    )
    if checked_revision != revision or report.mode != "hybrid":
        raise ValueError("serving_reconciliation_rejected: revision or mode differs")
    build_serving_images(compose_file, workspace, output)
    _current_master(workspace, revision)
    # The existing reconciler validates the resolved Compose bind mounts from
    # its process environment before writing the operator-owned runtime file.
    with patch.dict(os.environ, {"FETCHCORE_OPERATIONAL_SOURCE_PATH": str(workspace)}):
        activate_serving(
            compose_file, output, config_path=config, workspace=workspace,
            revision=revision, force_recreate=False,
        )
    verification = verify_live_serving(compose_file, workspace, output, revision)
    return {"status": "activated", "revision": revision, "mode": "hybrid",
            "readiness": "ready", **verification}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--compose-file", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--solr-url", required=True)
    parser.add_argument("--ollama-url", required=True)
    args = parser.parse_args(argv)
    try:
        result = reconcile_after_sync(**vars(args))
    except (OSError, ValueError, KnowledgeSearchError, yaml.YAMLError) as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
