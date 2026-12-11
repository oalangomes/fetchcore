"""Exercise an installed native vector wheel on a small local repository."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import platform
import sqlite3
from types import SimpleNamespace

from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.application.repository_serving import RepositoryRetrievalApplicationService
from fetchcore.application.service import SearchRequest
from fetchcore.retrieval.contracts import SearchIntent

from product import command, result_identity, search_cli, verify_mcp
from run import PROTOCOL, json_get, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--ollama-port", required=True, type=int)
    args = parser.parse_args()
    require(40000 < args.ollama_port <= 65535, "use an isolated loopback embedding provider")
    args.state = args.state.resolve()
    args.state.mkdir(mode=0o700)
    args.workspace = args.state / "fixture"
    args.workspace.mkdir()
    (args.workspace / "valve.py").write_text("def valve():\n    return 'calibrate bypass valve'\n")
    (args.workspace / "gauge.py").write_text("def gauge():\n    return 'record pressure'\n")
    registry = RepositoryApplicationService(cache_root=args.state / "registry", allowed_roots=(args.workspace,))
    args.repository = registry.add(str(args.workspace)).repository
    data = args.state / "data"
    data.mkdir(mode=0o700)
    endpoint = f"http://127.0.0.1:{args.ollama_port}"
    model, digest = PROTOCOL["embedding_model"], PROTOCOL["ollama_model_digest"]
    hosted = {row["digest"] for row in json_get(endpoint + "/api/tags")["models"] if row["name"] == model + ":latest"}
    require(hosted == {digest}, "unexpected installed smoke embedding model")
    profile = {"version": 1, "runtime": {"backend": "sqlite"}, "backends": {"sqlite": {"data_dir": str(data)}}}
    mode_files = {}
    for mode in ("lexical", "dense", "hybrid"):
        config = {**profile}
        if mode != "lexical":
            config["embedding"] = {"ollama": {"url": endpoint}}
            config["retrieval"] = {
                "dense": {"enabled": True, "embedding": {
                    "provider": "ollama", "model": model, "dimensions": 768, "deployment_identity": "sha256:" + digest,
                }},
                "hybrid": {"enabled": mode == "hybrid"},
            }
        mode_files[mode] = args.state / f"{mode}.yaml"
        mode_files[mode].write_text(json.dumps(config))

    doc = command(args, "fetchcore.cli", "doctor", "--config", str(mode_files["hybrid"]), "--json")
    checks = {item["name"]: item["status"] for item in doc["result"]["checks"]}
    require(checks.get("sqlite_vector_extension") == checks.get("embedding_provider") == "ok",
            "installed wheel doctor did not validate native extension and provider")
    prefix = ("index", "--cache-root", str(args.state / "registry"), "--allowed-root", str(args.workspace))
    command(args, "fetchcore.cli", *prefix, "--config", str(mode_files["lexical"]), "rebuild", args.repository, "--json")
    command(args, "fetchcore.cli", *prefix, "--config", str(mode_files["dense"]), "rebuild", args.repository, "--json")
    noop = command(
        args, "fetchcore.cli", *prefix, "--config", str(mode_files["hybrid"]), "sync", args.repository, "--json",
    )
    require(noop["result"]["mode"] == "noop", "installed wheel did not preserve the compatible vector snapshot")
    case = SimpleNamespace(query_id="smoke", intent=SearchIntent(canonical_query="calibrate bypass"))
    for mode, config in mode_files.items():
        sdk = RepositoryRetrievalApplicationService.from_sources(
            config_path=config, cache_root=args.state / "registry",
            allowed_roots=(args.workspace,), bind_repository=args.repository,
        )
        answer = sdk.search(SearchRequest(intent=case.intent, limit=5))
        identity = result_identity(answer.to_mapping())
        require(identity and answer.telemetry.mode == mode, "installed SDK did not serve the configured profile")
        require(result_identity(search_cli(args, config, case, 5, ())) == identity, "installed CLI differs")
        asyncio.run(verify_mcp(args, config, (case,), 5, (), {case.query_id: identity}))
    print(json.dumps({"platform": platform.system(), "machine": platform.machine(),
                      "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                      "modes": list(mode_files), "surfaces": ["sdk", "cli", "mcp"],
                      "native_extension": "0.1.9", "noop": True}, sort_keys=True))


if __name__ == "__main__":
    main()
