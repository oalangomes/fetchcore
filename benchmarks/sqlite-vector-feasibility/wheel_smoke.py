"""Exercise an installed native vector wheel on a small local repository."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
from urllib.request import urlopen

from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.application.repository_serving import RepositoryRetrievalApplicationService
from fetchcore.application.service import SearchRequest
from fetchcore.retrieval.contracts import SearchIntent

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


PROTOCOL = json.loads(Path(__file__).with_name("protocol.json").read_bytes())


def require(condition, explanation):
    if not condition:
        raise ValueError(explanation)


def command(args, *options):
    response = subprocess.run(
        (sys.executable, "-m", *options), cwd=args.state, text=True, capture_output=True, check=False,
    )
    if response.returncode:
        (args.state / "client-error.txt").write_text(response.stdout + response.stderr, encoding="utf-8")
        raise ValueError("installed wheel command failed")
    return json.loads(response.stdout)["result"]


def identity(body):
    return [(row["id"], row["source_ref"], row["metadata"]["source_checksum"]) for row in body["results"]]


async def mcp_identity(args, config, query):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fetchcore.mcp_server", "--config", str(config), "--repo", args.repository,
              "--cache-root", str(args.state / "registry"), "--allowed-root", str(args.workspace)],
        cwd=str(args.state), env=dict(os.environ),
    )
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
        await session.initialize()
        response = await session.call_tool("search", arguments={"query": query, "limit": 5})
        require(not getattr(response, "is_error", getattr(response, "isError", False)), "MCP search failed")
        body = getattr(response, "structuredContent", None) or getattr(response, "structured_content", None)
        return identity(body or json.loads(response.content[0].text))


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
    with urlopen(endpoint + "/api/tags", timeout=10) as response:
        hosted = {row["digest"] for row in json.load(response)["models"] if row["name"] == model + ":latest"}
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
    checks = {item["name"]: item["status"] for item in doc["checks"]}
    require(checks.get("sqlite_vector_extension") == checks.get("embedding_provider") == "ok",
            "installed wheel doctor did not validate native extension and provider")
    prefix = ("index", "--cache-root", str(args.state / "registry"), "--allowed-root", str(args.workspace))
    command(args, "fetchcore.cli", *prefix, "--config", str(mode_files["lexical"]), "rebuild", args.repository, "--json")
    command(args, "fetchcore.cli", *prefix, "--config", str(mode_files["dense"]), "rebuild", args.repository, "--json")
    noop = command(
        args, "fetchcore.cli", *prefix, "--config", str(mode_files["hybrid"]), "sync", args.repository, "--json",
    )
    require(noop["mode"] == "noop", "installed wheel did not preserve the compatible vector snapshot")
    query = "calibrate bypass"
    for mode, config in mode_files.items():
        sdk = RepositoryRetrievalApplicationService.from_sources(
            config_path=config, cache_root=args.state / "registry",
            allowed_roots=(args.workspace,), bind_repository=args.repository,
        )
        answer = sdk.search(SearchRequest(intent=SearchIntent(canonical_query=query), limit=5))
        ranked = identity(answer.to_mapping())
        require(ranked and answer.telemetry.mode == mode, "installed SDK did not serve the configured profile")
        cli = command(args, "fetchcore.cli", "search", query, "--repo", args.repository,
                      "--config", str(config), "--cache-root", str(args.state / "registry"),
                      "--allowed-root", str(args.workspace), "--limit", "5", "--json")
        require(identity(cli) == ranked, "installed CLI differs")
        require(asyncio.run(mcp_identity(args, config, query)) == ranked, "installed MCP differs")
    print(json.dumps({"platform": platform.system(), "machine": platform.machine(),
                      "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                      "modes": list(mode_files), "surfaces": ["sdk", "cli", "mcp"],
                      "native_extension": "0.1.9", "noop": True}, sort_keys=True))


if __name__ == "__main__":
    main()
