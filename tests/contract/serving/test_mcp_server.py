from __future__ import annotations

import asyncio
from pathlib import Path

from fetchcore.application import RepositoryBinding, RetrievalApplicationService
from fetchcore.mcp_server import create_mcp_server


def test_mcp_server_registers_p0_tools(tmp_path: Path) -> None:
    service = RetrievalApplicationService(
        {
            "owner/repo": RepositoryBinding(
                repository="owner/repo",
                workspace=tmp_path,
                backend="local-semantic",
            )
        }
    )

    server = create_mcp_server(service)
    tools = asyncio.run(server.list_tools())

    assert {tool.name for tool in tools} == {
        "search", "get_source", "find_symbol", "get_related", "navigate_graph", "analyze_impact",
    }


def test_find_symbol_advertises_bound_repository_selection(tmp_path: Path) -> None:
    binding = RepositoryBinding("owner/repo", tmp_path, "local-semantic")
    server = create_mcp_server(RetrievalApplicationService({binding.repository: binding}))
    tool = next(tool for tool in asyncio.run(server.list_tools()) if tool.name == "find_symbol")

    assert "single-repository server" in tool.description
    assert "omit `repository`" in tool.description
    assert "exact canonical ID" in tool.description
    assert "repository" not in tool.input_schema["required"]
