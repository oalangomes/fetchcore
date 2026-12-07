"""Compare K0 and the knowledge map against a disposable SolrCloud.

Use this runner and the same admission policy and Ground Truth for both SHAs.
Only collections and aliases with a generated fc267_ prefix are created.
"""
import argparse
import asyncio
from contextlib import ExitStack
from dataclasses import asdict, replace
import json
from pathlib import Path
import resource
import subprocess
import time
from unittest.mock import patch
from uuid import uuid4

from fetchcore.adapters.retrieval.solr.backend import SolrSettings, UrllibSolrTransport
from fetchcore.adapters.retrieval.solr.cloud_lifecycle import SolrCloudGenerationManager, UrllibSolrCloudCollectionsApi
from fetchcore.adapters.retrieval.solr.index_contract import IndexContractSolrIndexStore
from fetchcore.application.graph_navigation import NavigateGraphRequest
from fetchcore.application.graph_publication import GraphPublicationService
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.application.navigation import FindSymbolRequest, GetRelatedRequest
from fetchcore.application.service import RepositoryBinding, RetrievalApplicationService, SearchRequest, SourceReadRequest
from fetchcore.knowledge.graph_projection import project_graph
from fetchcore.retrieval.contracts import KnowledgeSearchError


def run(root, url, ground_truth, mapping):
    repository = "open-webui/open-webui"
    revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    assert revision == "a7271532f8a38da46785afcaa7e65f9a45e7d753"
    cases = json.loads(ground_truth.read_text())
    truth = cases["main"]
    runtime = prepare_repository_index_runtime(root, repository=repository, branch=None, revision=revision)
    output = {"repository": repository, "revision": revision, "calls": {}}
    started = time.monotonic()
    resolution_seconds = 0.0

    def measured(resolve):
        def invoke(documents):
            nonlocal resolution_seconds
            start = time.monotonic()
            try:
                return resolve(documents)
            finally:
                resolution_seconds += time.monotonic() - start
        return invoke

    with ExitStack() as instrumentation:
        for resolver in runtime.indexer.corpus_resolvers:
            instrumentation.enter_context(patch.object(resolver, "resolve", measured(resolver.resolve)))
        result = runtime.indexer.index(root)
    output["resolution_seconds"] = resolution_seconds
    output["index_seconds"] = time.monotonic() - started
    assert result.changes.removal_detection_complete and result.telemetry.scan_traversal_complete
    output["telemetry"] = asdict(result.telemetry)
    output["declared"] = []
    for document in result.documents:
        if document.path not in (truth["handler"][0], truth["target"][0]):
            continue
        for route in document.evidence.behavior.routes:
            if route.path == "/create":
                output["declared"].append(route.to_mapping())
        for relation in document.evidence.relations.calls:
            if relation.line == truth["call"][1]:
                output["declared"].append(relation.to_mapping())
        for relation in document.evidence.relations.semantic:
            if relation.line in {truth["handler"][1], truth["call"][1]}:
                output["declared"].append(relation.to_mapping())
    suffix = uuid4().hex[:8]
    settings = SolrSettings(url=url, collection="fc267_" + suffix, deployment_mode="solrcloud",
                            configset="fetchcore-projection-v3")
    physical = settings.collection + "_physical"
    graph = replace(settings, collection=settings.collection + "_graph", configset="fetchcore-graph-v1")
    api = UrllibSolrCloudCollectionsApi(settings)
    def store(collection):
        local = replace(settings, collection=collection)
        value = IndexContractSolrIndexStore(UrllibSolrTransport(local), local)
        value.indexing_fingerprint = runtime.fingerprint
        return value
    collection = None
    api.create_collection(physical, settings.configset)
    try:
        start = time.monotonic()
        write = store(physical).full_rebuild(result)
        api.set_alias(settings.collection, physical)
        output["publication_seconds"] = time.monotonic() - start
        output["backend_writes"] = write.added + write.updated
        manager = SolrCloudGenerationManager(settings, api=api, store_factory=store)
        publisher = GraphPublicationService(manager, graph, api=api)
        start = time.monotonic()
        projected = project_graph(result.documents, generation="graph-" + suffix,
                                  indexing_fingerprint=runtime.fingerprint)
        output["projection_seconds"] = time.monotonic() - start
        output["projected_edge_count"] = len(projected.edges)
        output["projected_bytes"] = len(projected.serialize())
        start = time.monotonic()
        collection = publisher.publish(projected).active_collection
        output["graph_publication_seconds"] = time.monotonic() - start
        service = RetrievalApplicationService({repository: RepositoryBinding(
            repository, root, "solr", revision=revision,
            settings={"url": url, "collection": settings.collection, "deployment_mode": "solrcloud"},
        )}, navigation_store=lambda _: store(physical), graph_publication=lambda _: publisher)

        def call(label, invoke, *values):
            start = time.monotonic()
            try:
                payload = invoke(*values).to_mapping()
            except KnowledgeSearchError as error:
                payload = {"error": error.category, "message": str(error)}
            output["calls"][label] = {
                "ms": (time.monotonic() - start) * 1000,
                "bytes": len(json.dumps(payload).encode()),
                "result": payload,
            }
            return payload

        handler = call("find_symbol", lambda: service.find_symbol(FindSymbolRequest(
            truth["handler"][2], repository=repository, revision=revision, path=truth["handler"][0],
        )))["results"][0]
        method = call("find_target", lambda: service.find_symbol(FindSymbolRequest(
            "insert_new_note", repository=repository, revision=revision, path=truth["target"][0],
        )))["results"][0]
        call("search", lambda: service.search(SearchRequest(
            query="POST /api/v1/notes/create create_new_note", repository=repository, limit=5,
        )))
        for label, ref, line in (
            ("registration", truth["registration"][0], truth["registration"][1]),
            ("handler", truth["handler"][0], truth["handler"][1]),
            ("receiver", truth["receiver"][0], truth["receiver"][1]),
        ):
            call(label, service.get_source, SourceReadRequest(
                f"repository://{repository}/{ref}", repository=repository,
                revision=revision, line_start=line, line_end=line, context_lines=2,
            ))
        call("get_related", lambda: service.get_related(GetRelatedRequest(
            handler["identity"], repository=repository, revision=revision, relation_types=("calls",),
        )))
        call("navigate_symbol", lambda: service.navigate_graph(NavigateGraphRequest(
            handler["identity"], repository=repository, revision=revision, relation_types=("calls",), depth=2,
        )))
        if mapping:
            from fetchcore.application.graph_navigation import RouteSelector
            for case in [truth, *cases["reserved"]]:
                path, verb = case["path"], case["method"]
                request = NavigateGraphRequest(
                    repository=repository, revision=revision, depth=2,
                    route=RouteSelector(verb, path),
                )
                for attempt in range(3):
                    payload = call(f"{verb} {path} #{attempt + 1}", service.navigate_graph, request)
                expected_line = case["handler"][1] if case is truth else case["line"]
                expected_source = case["handler"][0] if case is truth else case["source"]
                links = [edge for edge in payload["edges"] if edge["relation_kind"] == "handled_by"]
                assert len(links) == 1 and links[0]["line"] == expected_line
                assert links[0]["source_ref"] == f"repository://{repository}/{expected_source}"
                if case is truth:
                    assert any(
                        edge["target_identity"] == method["identity"] and edge["line"] == truth["call"][1]
                        for edge in payload["edges"] if edge["relation_kind"] == "calls"
                    )
                    assert any(len(item["edge_ids"]) == 2 for item in payload["paths"])
                    output["transports"] = verify_transports(service, request, payload)
                    for qualifier in (
                        {"application": f"{truth['registration'][0]}:app"},
                        {"source_ref": f"repository://{repository}/{expected_source}"},
                    ):
                        qualified = call(
                            f"qualifier {next(iter(qualifier))}", service.navigate_graph,
                            replace(request, route=RouteSelector(verb, path, **qualifier)),
                        )
                        assert qualified["seed"] == payload["seed"]
                    scoped_binding = RepositoryBinding(
                        repository, root, "solr", revision=revision,
                        settings={"url": url, "collection": settings.collection,
                                  "deployment_mode": "solrcloud"},
                        repository_paths=("backend/open_webui",), knowledge_types=("code",),
                    )
                    scoped = RetrievalApplicationService(
                        {repository: scoped_binding}, navigation_store=lambda _: store(physical),
                        graph_publication=lambda _: publisher,
                    )
                    scoped_result = call("authorized route", scoped.navigate_graph, request)
                    assert scoped_result["seed"] == payload["seed"]
                    disallowed = replace(scoped_binding, repository_paths=(expected_source,))
                    denied = RetrievalApplicationService(
                        {repository: disallowed}, navigation_store=lambda _: store(physical),
                        graph_publication=lambda _: publisher,
                    )
                    denied_result = call("registration outside scope", denied.navigate_graph, request)
                    assert denied_result["error"] == "source_missing"
            for verb, path in (("POST", "/create"), ("GET", truth["path"])):
                negative = call(f"negative {verb} {path}", service.navigate_graph, NavigateGraphRequest(
                    repository=repository, revision=revision, route=RouteSelector(verb, path),
                ))
                assert negative["error"] == "source_missing"
            storage = call("storage", service.navigate_graph, NavigateGraphRequest(
                method["identity"], repository=repository, revision=revision, depth=2,
                relation_types=("instantiates", "mapped_to"),
            ))
            assert any(
                item.get("table", {}).get("name") == cases["storage"]["mapping"][2]
                for item in storage["entities"]
            )
            assert any(len(item["edge_ids"]) == 2 for item in storage["paths"])
            events = cases["events"]
            update = call("update route", service.navigate_graph, NavigateGraphRequest(
                repository=repository, revision=revision, depth=2,
                route=RouteSelector(events["method"], events["path"]),
            ))
            assert any(edge["relation_kind"] == "handled_by" and edge["line"] == events["handler_line"]
                       for edge in update["edges"])
            assert any(item["line"] == events["emit_line"] and item["target"] == "sio.emit"
                       for item in update["inconclusive_observations"])
        output["peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
        return output
    finally:
        aliases = api.list_aliases()
        for alias in (graph.collection, settings.collection):
            if alias in aliases:
                api.delete_alias(alias)
        collections = api.list_collections()
        for name in (collection, physical):
            if name in collections:
                api.delete_collection(name)


def verify_transports(service, request, sdk):
    """Exercise the public adapters over the identical live application binding."""
    from click.testing import CliRunner
    from fastapi.testclient import TestClient

    from fetchcore import cli
    from fetchcore.serving.mcp import create_mcp_server
    from tools.explorer.api.app import ExplorerContext, create_app

    route = asdict(request.route)
    payload = {
        "repository": request.repository, "revision": request.revision,
        "depth": request.depth, "route": route,
    }

    def normalized(result):
        # Backend QTime is observed per call and may legitimately differ.
        return {key: value for key, value in result.items() if key != "backend_qtime_ms"}

    server = create_mcp_server(service)
    mcp = asyncio.run(server.call_tool("navigate_graph", payload))
    assert not mcp.is_error and normalized(mcp.structured_content) == normalized(sdk)
    assert sdk["runtime_observed"] is False

    qualifiers = []
    for key, option in (("application", "--application"), ("source_ref", "--route-source-ref")):
        if route[key] is not None:
            qualifiers.extend((option, route[key]))
    with patch.object(cli.RepositoryRetrievalApplicationService, "from_sources", return_value=service):
        command = CliRunner().invoke(cli.main, [
            "navigate-graph", "--repo", request.repository, "--revision", request.revision,
            "--depth", str(request.depth), "--method", route["method"], "--route-path", route["path"],
            *qualifiers, "--json",
        ])
    assert command.exit_code == 0, command.output
    assert normalized(json.loads(command.output)["result"]) == normalized(sdk)

    http = TestClient(create_app(ExplorerContext(
        service, request.repository, "solr", request.revision, {}, None,
    )))
    response = http.post("/api/graph", json=payload)
    assert response.status_code == 200 and normalized(response.json()) == normalized(sdk)
    return ["SDK", "CLI", "MCP", "HTTP"]


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--workspace", type=Path, required=True)
    args.add_argument("--solr-url", required=True)
    args.add_argument("--output", type=Path, required=True)
    args.add_argument("--ground-truth", type=Path,
                      default=Path("benchmarks/knowledge-mapping/ground-truth.json"))
    args.add_argument("--mapping", action="store_true")
    options = args.parse_args()
    report = run(options.workspace, options.solr_url, options.ground_truth, options.mapping)
    options.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
