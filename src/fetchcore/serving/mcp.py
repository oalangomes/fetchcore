"""MCP v2 adapter for the FetchCore retrieval application service."""

import json
from dataclasses import replace
from functools import cache
from pathlib import Path
from typing import Annotated, TYPE_CHECKING, cast

import click
import yaml

from fetchcore.application import (
    FederatedRetrievalService, FederatedSearchRequest, FederationBudget,
    RetrievalApplicationService, SearchRequest, SourceReadRequest, federation_from_profiles,
)
from fetchcore.application.navigation import FindSymbolRequest, GetRelatedRequest
from fetchcore.application.impact import AnalyzeImpactRequest, ChangedPath
from fetchcore.application.graph_navigation import GraphDirection, NavigateGraphRequest, RouteSelector
from fetchcore.application.repository_serving import RepositoryRetrievalApplicationService
from fetchcore.application.runtime_config import load_runtime_config, service_from_runtime_config
from fetchcore.repository.registry import RepositoryRegistryError
from fetchcore.retrieval.contracts import KnowledgeSearchError, SearchIntent
from fetchcore.serving.search_response import SearchResponseFormat, serialize_search_response

if TYPE_CHECKING:
    from mcp.server import MCPServer

    mcp: MCPServer


def service_from_environment() -> RetrievalApplicationService:
    """Compatibility entry point for the application runtime bootstrap."""
    return service_from_runtime_config(load_runtime_config())


def create_mcp_server(
    service: RetrievalApplicationService | RepositoryRetrievalApplicationService | FederatedRetrievalService,
    *, impact_base: RetrievalApplicationService | None = None,
) -> "MCPServer":
    """Create the thin MCP transport adapter around a retrieval service."""
    try:
        from mcp.server import MCPServer
        from mcp.server.mcpserver.exceptions import ToolError
        from mcp.types import CallToolResult, TextContent
    except ModuleNotFoundError as exc:  # pragma: no cover - packaging guard
        if exc.name == "mcp":
            raise RuntimeError(
                "FetchCore MCP serving requires the optional dependency: "
                "pip install 'fetchcore[mcp]'"
            ) from exc
        raise

    server = MCPServer(
        "FetchCore",
        instructions=(
            "Search authorized software repositories through FetchCore and read "
            "bounded source ranges by source_ref. Retrieval results remain evidence; "
            "the MCP server does not make lifecycle or approval decisions."
        ),
    )

    def get_source_tool(
        source_ref: str,
        repository: str | None = None,
        revision: str | None = None,
        line_start: int | None = None,
        line_end: int | None = None,
        context_lines: int = 0,
        checksum: str | None = None,
    ) -> dict[str, object]:
        """Read bounded source; optional revision is an exact materialized precondition."""
        try:
            result = service.get_source(
                SourceReadRequest(
                    source_ref=source_ref,
                    repository=repository,
                    revision=revision,
                    line_start=line_start,
                    line_end=line_end,
                    context_lines=context_lines,
                    checksum=checksum,
                )
            )
        except (KnowledgeSearchError, RepositoryRegistryError) as exc:
            raise ToolError(f"FetchCore source read failed: {exc.category}") from exc
        return result.to_mapping()

    if isinstance(service, FederatedRetrievalService):
        federation = service

        @server.tool(name="search_federated")
        def search_federated_tool(
            repositories: list[str],
            query: str = "",
            intent: dict[str, object] | None = None,
            knowledge_types: list[str] | None = None,
            local_candidates: int = 6,
            fusion_window: int = 24,
            limit: int = 10,
        ) -> CallToolResult:
            """Search two to four explicitly selected authorized repositories."""
            try:
                response = federation.search(FederatedSearchRequest(
                    tuple(repositories),
                    SearchRequest(
                        query=query, knowledge_types=tuple(knowledge_types or ()),
                        intent=SearchIntent.from_mapping(intent) if intent is not None else None,
                    ),
                    FederationBudget(local_candidates, fusion_window, limit),
                ))
            except (KnowledgeSearchError, RepositoryRegistryError, ValueError) as exc:
                category = getattr(exc, "category", "schema_mismatch")
                metadata = exc.metadata if isinstance(exc, KnowledgeSearchError) else {}
                payload: dict[str, object] = {"status": "failed", "error": {"category": category, **metadata}}
            else:
                payload = response.to_mapping()
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
                structured_content=payload,
                is_error=payload["status"] == "failed",
            )

        server.tool(name="get_source")(get_source_tool)
        return server

    @server.tool(name="search")
    def search_tool(
        query: str = "",
        repository: str | None = None,
        limit: int = 10,
        knowledge_types: list[str] | None = None,
        intent: dict[str, object] | None = None,
        response_format: SearchResponseFormat = "full",
    ) -> dict[str, object]:
        """Search technical repository knowledge inside the authorized scope.

        With response_format="f1", read payload.results. A normalized hit is
        [fields, shared_provenance, observations]. A plain observation object
        inherits the shared provenance. For [body, overrides, drops], remove
        the named keys from shared provenance and apply overrides to it.
        """
        try:
            response = service.search(
                SearchRequest(
                    query=query,
                    repository=repository,
                    limit=limit,
                    knowledge_types=tuple(knowledge_types or ()),
                    intent=SearchIntent.from_mapping(intent) if intent is not None else None,
                )
            )
        except (KnowledgeSearchError, RepositoryRegistryError) as exc:
            raise ToolError(f"FetchCore retrieval failed: {exc.category}") from exc
        return serialize_search_response(response.to_mapping(), response_format=response_format)

    @server.tool(name="find_symbol")
    def find_symbol_tool(
        name: str,
        repository: str | None = None,
        revision: str | None = None,
        language: str | None = None,
        kind: str | None = None,
        path: str | None = None,
        limit: int = 20,
    ) -> dict[str, object]:
        """Find exact names, qualified names or canonical identities; report coverage."""
        try:
            return service.find_symbol(FindSymbolRequest(
                name=name, repository=repository, revision=revision,
                language=language, kind=kind, path=path, limit=limit,
            )).to_mapping()
        except (KnowledgeSearchError, RepositoryRegistryError) as exc:
            raise ToolError(f"FetchCore symbol lookup failed: {exc.category}") from exc

    @server.tool(name="get_related")
    def get_related_tool(
        source: str,
        repository: str | None = None,
        revision: str | None = None,
        relation_types: list[str] | None = None,
        direction: str = "outgoing",
        limit: int = 20,
        depth: int = 1,
        require_resolution: bool = False,
    ) -> dict[str, object]:
        """Read observed relations by symbol identity or source_ref, without graph inference."""
        try:
            return service.get_related(GetRelatedRequest(
                source=source, repository=repository, revision=revision,
                relation_types=tuple(relation_types or ()), direction=direction,
                limit=limit, depth=depth, require_resolution=require_resolution,
            )).to_mapping()
        except (KnowledgeSearchError, RepositoryRegistryError) as exc:
            raise ToolError(f"FetchCore related lookup failed: {exc.category}") from exc

    @server.tool(name="analyze_impact")
    def analyze_impact_tool(
        repository: str,
        target_revision: str | None = None,
        base_revision: str | None = None,
        changes: list[dict[str, object]] | None = None,
        relation_types: list[str] | None = None,
        depth: int = 2,
        limit: int = 30,
        expansion_budget: int = 60,
    ) -> dict[str, object]:
        """Return possible impacts, related tests and coverage from a bounded repository diff."""
        try:
            request = AnalyzeImpactRequest(
                repository=repository, target_revision=target_revision, base_revision=base_revision,
                changes=tuple(ChangedPath.from_mapping(change) for change in changes or ()),
                depth=depth, limit=limit, expansion_budget=expansion_budget,
            )
            if relation_types is not None:
                request = replace(request, relation_types=tuple(relation_types))
            return service.analyze_impact(request, base_service=impact_base).to_mapping()
        except (KnowledgeSearchError, RepositoryRegistryError, ValueError) as exc:
            category = getattr(exc, "category", "schema_mismatch")
            raise ToolError(f"FetchCore impact analysis failed: {category}") from exc

    @server.tool(name="navigate_graph")
    def navigate_graph_tool(
        repository: str,
        seed: str = "",
        target: str | None = None,
        revision: str | None = None,
        relation_types: list[str] | None = None,
        direction: str = "outgoing",
        depth: int = 3,
        max_nodes: int = 50,
        max_edges: int = 100,
        max_paths: int = 100,
        expansion_budget: int = 100,
        timeout_seconds: float = 30.0,
        max_output_bytes: int = 100_000,
        route: RouteSelector | None = None,
    ) -> Annotated[CallToolResult, dict[str, object]]:
        """Return a bounded map of exact canonical relations and their provenance."""
        try:
            payload = service.navigate_graph(NavigateGraphRequest(
                seed=seed, target=target, repository=repository, revision=revision,
                relation_types=tuple(relation_types or ()), direction=cast(GraphDirection, direction),
                depth=depth, max_nodes=max_nodes, max_edges=max_edges,
                max_paths=max_paths, expansion_budget=expansion_budget,
                timeout_seconds=timeout_seconds, max_output_bytes=max_output_bytes, route=route,
            )).to_mapping()
        except (KnowledgeSearchError, RepositoryRegistryError) as exc:
            raise ToolError(f"FetchCore graph navigation failed: {exc.category}") from exc
        return CallToolResult(
            content=[TextContent(
                type="text",
                text=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            )],
            structured_content=payload,
        )

    server.tool(name="get_source")(get_source_tool)
    return server


@click.command()
@click.option("--repo", "repository", help="Bind one registered local workspace by identity or unique name.")
@click.option("--config", "config_path", type=click.Path(path_type=Path, dir_okay=False))
@click.option("--federated-profile", "profiles", type=(str, click.Path(path_type=Path, dir_okay=False)),
              multiple=True, help="Authorize a registered repository ID and runtime YAML for federation.")
@click.option("--cache-root", type=click.Path(path_type=Path, file_okay=False))
@click.option("--allowed-root", multiple=True, type=click.Path(path_type=Path, file_okay=False),
              help="Authorize workspaces within this root. Defaults to the process working directory.")
def main(repository: str | None, config_path: Path | None, cache_root: Path | None,
         allowed_root: tuple[Path, ...], profiles: tuple[tuple[str, Path], ...]) -> None:
    """Run the FetchCore MCP server over stdio."""
    if profiles and (repository is not None or config_path is not None):
        raise click.UsageError("--federated-profile cannot be combined with --repo or --config")
    if not profiles and repository is None and (cache_root is not None or allowed_root):
        raise click.UsageError("--cache-root and --allowed-root require --repo or --federated-profile")
    try:
        if profiles:
            server = create_mcp_server(federation_from_profiles(
                profiles, cache_root=cache_root, allowed_roots=allowed_root or None,
            ))
        elif repository is None:
            server = (_environment_mcp() if config_path is None else create_mcp_server(
                service_from_runtime_config(load_runtime_config(path=config_path))
            ))
        else:
            server = create_mcp_server(RepositoryRetrievalApplicationService.from_sources(
                config_path=config_path, cache_root=cache_root, allowed_roots=allowed_root or None,
                bind_repository=repository,
            ))
    except (KnowledgeSearchError, RepositoryRegistryError) as exc:
        raise click.ClickException(f"MCP configuration failed ({exc.category})") from exc
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise click.ClickException("MCP configuration failed (invalid_runtime_configuration)") from exc
    except RuntimeError as exc:
        if not isinstance(exc.__cause__, ModuleNotFoundError) or exc.__cause__.name != "mcp":
            raise
        raise click.ClickException(str(exc)) from exc
    server.run()


@cache
def _environment_mcp() -> "MCPServer":
    return create_mcp_server(service_from_environment())


def __getattr__(name: str) -> "MCPServer":
    if name == "mcp":
        return _environment_mcp()
    raise AttributeError(name)


if __name__ == "__main__":
    main()
