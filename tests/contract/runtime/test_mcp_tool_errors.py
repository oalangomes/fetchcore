"""Expected serving failures remain actionable through the MCP transport."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fetchcore.application import RepositoryBinding, RetrievalApplicationService
from fetchcore.serving.mcp import create_mcp_server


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
