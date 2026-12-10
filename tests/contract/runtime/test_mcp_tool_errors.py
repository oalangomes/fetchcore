"""Expected serving failures remain actionable through the MCP transport."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from click.testing import CliRunner
from mcp.server.mcpserver.exceptions import ToolError

from fetchcore.application import RepositoryBinding, RetrievalApplicationService
from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.application.repository_serving import RepositoryRetrievalApplicationService
from fetchcore.application.runtime_config import FetchCoreRuntimeConfig
from fetchcore.cli import main as cli
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.serving.mcp import create_mcp_server, main


def test_unbound_repository_returns_categorized_mcp_tool_error(tmp_path: Path) -> None:
    binding = RepositoryBinding(repository="owner/repo", workspace=tmp_path, backend="solr")
    server = create_mcp_server(RetrievalApplicationService({binding.repository: binding}))

    async def check() -> None:
        with pytest.raises(ToolError, match="unauthorized_repository"):
            await server.call_tool("search", {
                "query": "needle", "repository": "other/repo",
            })
        with pytest.raises(ToolError, match="unauthorized_repository"):
            await server.call_tool("get_source", {
                "source_ref": "repository://other/repo/code.py", "repository": "other/repo",
            })

    asyncio.run(check())


@pytest.mark.parametrize(
    ("overrides", "category"),
    [
        pytest.param({"revision": "2" * 40}, "source_revision_mismatch", id="revision"),
        pytest.param({"checksum": "sha256:" + "0" * 64}, "source_revision_mismatch", id="checksum"),
        pytest.param({"source_ref": "repository://owner/repo/missing.py"}, "source_missing", id="missing"),
    ],
)
def test_source_precondition_errors_reach_mcp(
    tmp_path: Path, overrides: dict[str, str], category: str,
) -> None:
    (tmp_path / "code.py").write_text("x = 1\n", encoding="utf-8")
    binding = RepositoryBinding("owner/repo", tmp_path, "solr", revision="1" * 40)
    server = create_mcp_server(RetrievalApplicationService({binding.repository: binding}))
    arguments = {
        "repository": binding.repository,
        "source_ref": "repository://owner/repo/code.py",
        "revision": binding.revision,
        **overrides,
    }

    with pytest.raises(ToolError, match=category):
        asyncio.run(server.call_tool("get_source", arguments))


def test_unavailable_graph_capability_returns_mcp_tool_error(tmp_path: Path) -> None:
    binding = RepositoryBinding("owner/repo", tmp_path, "local-semantic", revision="1" * 40)
    server = create_mcp_server(RetrievalApplicationService({binding.repository: binding}))

    with pytest.raises(ToolError, match="unsupported_capability"):
        asyncio.run(server.call_tool("navigate_graph", {
            "repository": binding.repository,
            "revision": binding.revision,
            "seed": "symbol:v1:sha256:" + "a" * 64,
        }))


def test_registered_mcp_authorizes_one_workspace_on_every_call(tmp_path: Path) -> None:
    workspace = tmp_path / "project"
    workspace.mkdir()
    cached_state = tmp_path / "registry"
    repositories = RepositoryApplicationService(
        cache_root=cached_state, allowed_roots=(tmp_path,),
    )
    record = repositories.add(str(workspace))
    (workspace / "code.py").write_text("def registered_probe():\n    return 3\n", encoding="utf-8")
    server = create_mcp_server(RepositoryRetrievalApplicationService(
        repositories, FetchCoreRuntimeConfig(), bind_repository=record.repository,
    ))

    async def check() -> None:
        await server.call_tool("search", {"query": "registered_probe"})
        with pytest.raises(ToolError, match="unauthorized_repository"):
            await server.call_tool("search", {"query": "registered_probe", "repository": "other"})
        with pytest.raises(ToolError, match="unauthorized_repository|unauthorized_source"):
            await server.call_tool("get_source", {"source_ref": "repository://other/code.py"})

        workspace.rename(tmp_path / "moved")
        workspace.symlink_to(tmp_path / "moved", target_is_directory=True)
        with pytest.raises(ToolError, match="registry_persistence_failure"):
            await server.call_tool("search", {"query": "registered_probe"})

    asyncio.run(check())


def test_mcp_registry_arguments_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "project"
    workspace.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    cache = tmp_path / "cache"
    repositories = RepositoryApplicationService(cache_root=cache, allowed_roots=(workspace,))
    repository = repositories.add(str(workspace)).repository
    args = ["--repo", repository, "--cache-root", str(cache)]

    monkeypatch.setenv("FETCHCORE_CONFIG", str(tmp_path / "missing.yaml"))
    assert CliRunner().invoke(main, ["--help"]).exit_code == 0
    monkeypatch.delenv("FETCHCORE_CONFIG")

    result = CliRunner().invoke(main, [*args, "--allowed-root", str(other)])
    assert result.exit_code == 1
    assert "unsafe_source" in result.output

    runtime = FetchCoreRuntimeConfig(
        workspace=other, sources={"runtime.workspace": "explicit"},
    )
    with pytest.raises(KnowledgeSearchError, match="workspace conflicts") as error:
        RepositoryRetrievalApplicationService(repositories, runtime, bind_repository=repository)
    assert error.value.category == "unauthorized_source"

    readiness_args = ["readiness", *args, "--json", "--allowed-root"]
    result = CliRunner().invoke(cli, [*readiness_args, str(workspace)])
    assert result.exit_code == 0, result.output
    assert '"ready": true' in result.output
    result = CliRunner().invoke(cli, [*readiness_args, str(other)])
    assert result.exit_code == 1
    assert "unsafe_source" in result.output
