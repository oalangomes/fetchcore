"""Compatibility entry point for the FetchCore MCP transport."""

from typing import TYPE_CHECKING

from fetchcore.serving.mcp import __getattr__ as _serving_getattr
from fetchcore.serving.mcp import create_mcp_server, main, service_from_environment

if TYPE_CHECKING:
    from mcp.server import MCPServer

    mcp: MCPServer

__all__ = ["create_mcp_server", "main", "mcp", "service_from_environment"]


def __getattr__(name: str) -> "MCPServer":
    return _serving_getattr(name)


if __name__ == "__main__":
    main()
