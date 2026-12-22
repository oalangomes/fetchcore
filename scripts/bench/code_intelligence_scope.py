"""Replay a sanitized structural lookup through real, disposable publications."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fetchcore.adapters.retrieval.solr.backend import SolrSettings
from fetchcore.adapters.retrieval.solr.cloud_lifecycle import UrllibSolrCloudCollectionsApi
from fetchcore.application import (
    FindSymbolRequest, GetRelatedRequest, NavigateGraphRequest, SourceReadRequest,
)
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.application.navigation import RepositoryKnowledgeNavigationService
from fetchcore.application.runtime_config import load_runtime_config, service_from_runtime_config
from fetchcore.repository.structure_lookup import structural_lookup_keys
from fetchcore.retrieval.contracts import KnowledgeSearchError

REPO = "example/catalog"
OTHER = "unrelated/inventory"
DATE = "2001-01-01T00:00:00+00:00"
TARGET = "src/catalog.py"
CALLER = "src/order.py"
FILES = {
    TARGET: "def publish():\n    return 1\n",
    CALLER: (
        "from src.catalog import publish\n\n"
        "def run(client):\n    publish()\n    client.publish()\n"
    ),
    "src/other.py": "def publish():\n    return 2\n",
    "Types.java": (
        "package demo;\n"
        "class Encoder {\n"
        "    void encode(String value) {}\n"
        "    void encode(Integer value) {}\n"
        "}\n"
    ),
}


def git(workspace: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=FetchCore Fixture", "-c", "user.email=fixture@example.test",
         "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", "-C", str(workspace), *args],
        env={**os.environ, "GIT_AUTHOR_DATE": DATE, "GIT_COMMITTER_DATE": DATE},
        text=True,
    ).strip()


def commit(workspace: Path, message: str) -> str:
    git(workspace, "add", ".")
    git(workspace, "commit", "-qm", message)
    return git(workspace, "rev-parse", "HEAD")


def quantiles(samples: list[float]) -> dict[str, float]:
    return {
        "p50_ms": round(statistics.median(samples), 3),
        "p95_ms": round(statistics.quantiles(samples, n=100, method="inclusive")[94], 3),
    }


def checksum(path: str) -> str:
    return "sha256:" + hashlib.sha256(FILES[path].encode()).hexdigest()


async def probe(root: Path, solr_url: str | None) -> dict[str, object]:
    workspace = root / "source"
    (workspace / "src").mkdir(parents=True)
    for path, text in FILES.items():
        (workspace / path).write_text(text, encoding="utf-8")
    git(workspace, "init", "-qb", "main", "--object-format=sha1")
    git(workspace, "remote", "add", "origin", f"https://github.com/{REPO}.git")
    revision = commit(workspace, "initial fixture")
    backend = "solr" if solr_url else "sqlite"
    data = root / "sqlite"
    data.mkdir(mode=0o700)
    settings = (
        {"url": solr_url, "collection": f"fc-scope-{uuid4().hex[:12]}",
         "deployment_mode": "solrcloud", "configset": "fetchcore-projection-v3"}
        if solr_url else {"data_dir": str(data)}
    )
    if solr_url:
        api = UrllibSolrCloudCollectionsApi(SolrSettings.from_mapping(settings))
        alias = settings["collection"]
        api.create_collection(alias + "-seed", settings["configset"])
        api.set_alias(alias, alias + "-seed")

    def config_at(path: str, pin: str) -> Path:
        config_path = root / path
        config_path.write_text(json.dumps({
            "version": 1,
            "runtime": {"backend": backend, "repository": REPO,
                        "workspace": str(workspace), "revision": pin},
            "backends": {backend: settings},
        }), encoding="utf-8")
        return config_path

    config = config_at("baseline.json", revision)
    registry = ["--cache-root", str(root / "registry"), "--allowed-root", str(workspace)]

    def cli(*args: str, fail: bool = False) -> dict:
        run = subprocess.run(
            [sys.executable, "-m", "fetchcore.cli", *args, "--json"],
            capture_output=True, text=True, check=False, timeout=90,
        )
        assert run.returncode == int(fail), (args, run.stdout, run.stderr)
        payload = json.loads(run.stdout)
        return payload.get("result", payload)

    def index(action: str) -> dict:
        return cli("index", "--config", str(config), *registry, action, REPO)

    def consume(command: str, argument: str, *options: str, fail: bool = False, repo: str = REPO) -> dict:
        return cli(command, argument, "--repo", repo, "--config", str(config), *registry, *options, fail=fail)

    cli("repo", *registry, "add", str(workspace))
    initial = index("rebuild")["execution"]["snapshot"]
    sdk = service_from_runtime_config(load_runtime_config(path=config))
    wrong = FindSymbolRequest("publish", repository=OTHER, path=TARGET, limit=5)
    correct = replace(wrong, repository=REPO, revision=revision)
    try:
        sdk.find_symbol(wrong)
    except KnowledgeSearchError as exc:
        assert exc.category == "unauthorized_repository"
    else:
        raise AssertionError("the unauthorized repository was accepted")
    rejected = consume("find-symbol", "publish", "--path", TARGET, "--limit", "5", fail=True, repo=OTHER)
    assert rejected["error"]["category"] == "repository_not_found"

    canonical = prepare_repository_index_runtime(
        workspace, repository=REPO, branch=None, revision=revision,
    ).indexer.index(workspace)
    navigation = RepositoryKnowledgeNavigationService(canonical.documents)
    expected = sdk.find_symbol(correct)
    target, = expected.results
    assert expected.results == navigation.find_symbol("publish", path=TARGET)
    target_document = next(document for document in canonical.documents if document.id == target.document_id)
    assert target.identity in structural_lookup_keys(target_document).identities
    assert sdk.find_symbol(replace(correct, repository=None)) == expected
    assert (target.repository, target.revision, target.path, target.line_start, target.line_end) == (
        REPO, revision, TARGET, 1, 2,
    )
    assert target.checksum == checksum(TARGET)
    assert consume("find-symbol", "publish", "--path", TARGET, "--limit", "5",
                   "--revision", revision) == expected.to_mapping()
    cases = {
        "homonym": ("publish", None, {(TARGET, 1), ("src/other.py", 1)}),
        "module": ("catalog.publish", None, {(TARGET, 1)}),
        "overload": ("demo.Encoder.encode", None, {("Types.java", 3), ("Types.java", 4)}),
        "other_package": ("other.Encoder.encode", None, set()),
        "identity": (target.identity, None, {(TARGET, 1)}),
        "missing": ("missing", TARGET, set()),
        "case": ("Publish", TARGET, set()),
    }
    caller, = sdk.find_symbol(FindSymbolRequest("run", path=CALLER)).results
    outgoing = GetRelatedRequest(caller.identity, relation_types=("calls",))
    incoming = GetRelatedRequest(target.identity, relation_types=("calls",), direction="incoming")
    forward = sdk.get_related(outgoing)
    reverse = sdk.get_related(incoming)
    resolved = [edge for edge in forward.results if edge.target_identity is not None]
    edge, = resolved
    assert edge.target_identity == target.identity and edge.line == 4 and edge.status == "resolved"
    caller_document = next(document for document in canonical.documents if document.id == caller.document_id)
    assert structural_lookup_keys(caller_document).incoming_identities == (target.identity,)
    assert (edge.repository, edge.revision, edge.checksum, edge.target_revision, edge.target_checksum) == (
        REPO, revision, checksum(CALLER), revision, target.checksum,
    )
    inconclusive, = [edge for edge in forward.results if edge.target_identity is None]
    assert inconclusive.line == 5 and inconclusive.target_source_ref is None and inconclusive.status == "unresolved"
    back, = reverse.results
    assert back.source_identity == caller.identity and back.target_identity == target.identity
    source = SourceReadRequest(target.source_ref, revision=revision, checksum=target.checksum)
    read = sdk.get_source(source)
    assert read.content.rstrip("\n") == FILES[TARGET].rstrip("\n")
    assert consume("source", target.source_ref, "--revision", revision,
                   "--checksum", target.checksum) == read.to_mapping()
    comparable_source = read.to_mapping()
    comparable_source.pop("snapshot_generation", None)
    comparable_payloads = [expected.to_mapping(), forward.to_mapping(), reverse.to_mapping(), comparable_source]

    if solr_url:
        index("graph-rebuild")
    graph = NavigateGraphRequest(caller.identity, target=target.identity, repository=REPO, depth=1)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "fetchcore.mcp_server", "--config", str(config)],
        env={"PYTHONPATH": os.environ.get("PYTHONPATH", "")},
    )
    async with stdio_client(params) as (rx, tx), ClientSession(rx, tx) as mcp:
        await mcp.initialize()
        tools = {tool.name: tool for tool in (await mcp.list_tools()).tools}
        error = await mcp.call_tool("find_symbol", {
            "name": wrong.name, "path": wrong.path, "limit": wrong.limit, "repository": OTHER,
        })
        assert error.is_error and "unauthorized_repository" in error.content[0].text
        args = {"name": "publish", "path": TARGET, "limit": 5, "revision": revision}
        for request in (args, {**args, "repository": REPO}):
            result = await mcp.call_tool("find_symbol", request)
            assert not result.is_error and result.structured_content == expected.to_mapping()
        symbol_count = 1
        for name, path, truth in cases.values():
            request = FindSymbolRequest(name, path=path, revision=revision)
            lookup = sdk.find_symbol(request)
            assert {(symbol.path, symbol.line_start) for symbol in lookup.results} == truth, (name, lookup)
            assert len({symbol.identity for symbol in lookup.results}) == len(truth) == len(lookup.results)
            assert lookup.status == ("success" if truth else "not_found")
            comparable_payloads.append(lookup.to_mapping())
            assert consume("find-symbol", name, "--revision", revision,
                           *(("--path", path) if path else ())) == lookup.to_mapping()
            result = await mcp.call_tool("find_symbol", asdict(request))
            assert not result.is_error and result.structured_content == lookup.to_mapping()
            symbol_count += len(truth)
        for request, evidence in ((outgoing, forward), (incoming, reverse)):
            assert consume("get-related", request.source, "--direction", request.direction,
                           "--relation-type", "calls") == evidence.to_mapping()
            result = await mcp.call_tool("get_related", asdict(request))
            assert not result.is_error and result.structured_content == evidence.to_mapping()
        result = await mcp.call_tool("get_source", asdict(source))
        assert not result.is_error and result.structured_content == read.to_mapping()
        result = await mcp.call_tool("navigate_graph", asdict(graph))
        if solr_url:
            linked = sdk.navigate_graph(graph)
            assert linked.target_reached and len(linked.edges) == 1
            graph_cli = consume("navigate-graph", caller.identity, "--target", target.identity, "--depth", "1")
            assert not result.is_error and result.structured_content["edges"] == graph_cli["edges"]
            assert result.structured_content["edges"] == linked.to_mapping()["edges"]
            comparable_payloads.append(linked.to_mapping()["edges"])
        else:
            assert result.is_error and "unsupported_capability" in result.content[0].text
            assert consume("navigate-graph", caller.identity, fail=True)["error"]["category"] == "unsupported_capability"
            try:
                sdk.navigate_graph(graph)
            except KnowledgeSearchError as exc:
                assert exc.category == "unsupported_capability"
            else:
                raise AssertionError("graph support was expected to be unavailable")
        times: dict[str, list[float]] = {"sdk": [], "cli": [], "mcp": []}
        for _ in range(25):
            start = perf_counter_ns()
            assert sdk.find_symbol(correct) == expected
            times["sdk"].append((perf_counter_ns() - start) / 1e6)
            start = perf_counter_ns()
            assert consume("find-symbol", "publish", "--path", TARGET, "--limit", "5",
                           "--revision", revision) == expected.to_mapping()
            times["cli"].append((perf_counter_ns() - start) / 1e6)
            start = perf_counter_ns()
            result = await mcp.call_tool("find_symbol", {**args, "repository": REPO})
            assert not result.is_error and result.structured_content == expected.to_mapping()
            times["mcp"].append((perf_counter_ns() - start) / 1e6)

    (workspace / CALLER).write_text(FILES[CALLER].replace("    publish()\n", ""), encoding="utf-8")
    next_revision = commit(workspace, "remove exact cross-file call")
    config = config_at("changed.json", next_revision)
    synced = index("sync")
    assert synced["mode"] == "incremental"
    current = service_from_runtime_config(load_runtime_config(path=config))
    selected = current.find_symbol(replace(correct, revision=next_revision))
    assert selected.results[0].identity == target.identity
    after_incoming = current.get_related(incoming)
    assert not after_incoming.results
    remaining = current.get_related(outgoing)
    assert len(remaining.results) == 1 and remaining.results[0].target_identity is None
    if solr_url:
        try:
            current.navigate_graph(graph)
        except KnowledgeSearchError as exc:
            assert exc.category == "snapshot_revision_mismatch"
        else:
            raise AssertionError("the stale graph was served")
    clean = index("rebuild")["execution"]["snapshot"]
    for field in ("revision", "document_count", "corpus_checksum", "semantic_corpus_digest",
                  "indexing_fingerprint", "projection_fingerprint"):
        assert synced["execution"]["snapshot"][field] == clean[field], field
    rebuilt = service_from_runtime_config(load_runtime_config(path=config))
    assert rebuilt.find_symbol(replace(correct, revision=next_revision)) == selected
    assert rebuilt.get_related(incoming) == after_incoming
    assert rebuilt.get_related(outgoing) == remaining
    serialized = json.dumps(expected.to_mapping(), sort_keys=True, separators=(",", ":")).encode()
    comparable_payloads.extend([selected.to_mapping(), after_incoming.to_mapping(), remaining.to_mapping()])
    comparable = json.dumps(comparable_payloads, sort_keys=True, separators=(",", ":")).encode()
    return {
        "backend": "solrcloud" if solr_url else backend,
        "revisions": [revision, next_revision],
        "sdk_and_mcp_scope_error": "unauthorized_repository",
        "cli_scope_error": rejected["error"]["category"],
        "mcp_description": tools["find_symbol"].description,
        "mcp_input_schema": tools["find_symbol"].input_schema,
        "mcp_output_schema": tools["find_symbol"].output_schema,
        "expected_and_recovered_symbols": symbol_count,
        "lookup_cases": 1 + len(cases),
        "declaration_coverage": [(item.supported_sources, item.sources) for item in expected.coverage],
        "relation_coverage": {label: response.to_mapping()["coverage"]
                              for label, response in (("outgoing", forward), ("incoming", reverse))},
        "exact_calls": len(resolved),
        "inconclusive_calls": 1,
        "find_symbol_compact_bytes": len(serialized),
        "find_symbol_payload_sha256": hashlib.sha256(serialized).hexdigest(),
        "evidence_payloads_sha256": hashlib.sha256(comparable).hexdigest(),
        "find_symbol_ms": {surface: quantiles(samples) for surface, samples in times.items()},
        "indexing_fingerprint": initial["indexing_fingerprint"],
        "projection_fingerprint": initial["projection_fingerprint"],
        "incremental_equals_rebuild": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--solr-url", help="Explicit disposable SolrCloud with knowledge and graph configsets")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="fc-scope-") as directory:
        print(json.dumps(asyncio.run(probe(Path(directory).resolve(), args.solr_url)), indent=2))


if __name__ == "__main__":
    main()
