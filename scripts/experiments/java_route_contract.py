"""Reproduce the v2 route/provenance contract on one pinned public Java method."""

from __future__ import annotations

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import perf_counter
from uuid import uuid4

from fetchcore.adapters.retrieval.solr.backend import SolrSettings, UrllibSolrTransport
from fetchcore.adapters.retrieval.solr.cloud_lifecycle import (
    SolrCloudGenerationManager, UrllibSolrCloudCollectionsApi,
)
from fetchcore.adapters.retrieval.solr.index_contract import IndexContractSolrIndexStore
from fetchcore.application.graph_navigation import (
    GraphWalk, NavigateGraphRequest, RouteSelector, compose_graph_map, walk_graph,
)
from fetchcore.application.graph_publication import GraphPublicationService
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.knowledge.graph_projection import GraphProjection, project_graph
from fetchcore.repository.indexing import RepositoryIndexResult
from fetchcore.repository.route_entities import AnchoredRegisteredRoute, RouteSourceAnchor, registered_routes
from fetchcore.repository.semantic import SemanticRelationEvidence


_REPOSITORY = "spring-projects/spring-petclinic"
_REVISION = "1a87d2987d2cb7bd4247859db286b068cad1c40c"
_CONTROLLER = "src/main/java/org/springframework/samples/petclinic/owner/OwnerController.java"
_ROUTE = "/owners/{ownerId}"


def _verify_publication(
    url: str, indexed: RepositoryIndexResult, projection: GraphProjection, selector: RouteSelector,
) -> dict[str, object]:
    key = "fc267java_" + uuid4().hex[:8]
    settings = SolrSettings(
        url=url, collection=key, deployment_mode="solrcloud",
        configset="fetchcore-projection-v3",
    )
    graph = replace(settings, collection=key + "_graph", configset="fetchcore-graph-v1")
    api = UrllibSolrCloudCollectionsApi(settings)

    def create_store(collection: str) -> IndexContractSolrIndexStore:
        physical = replace(settings, collection=collection)
        store = IndexContractSolrIndexStore(UrllibSolrTransport(physical), physical)
        store.indexing_fingerprint = projection.indexing_fingerprint
        return store

    physical = key + "_physical"
    store = create_store(physical)
    publisher = GraphPublicationService(
        SolrCloudGenerationManager(settings, api=api, store_factory=create_store), graph, api=api,
    )
    published = None
    api.create_collection(physical, settings.configset)
    try:
        started = perf_counter()
        store.full_rebuild(indexed)
        api.set_alias(key, physical)
        publication_seconds = perf_counter() - started
        started = perf_counter()
        published = publisher.publish(projection).active_collection
        graph_publication_seconds = perf_counter() - started
        snapshot = store.load_snapshot(_REPOSITORY)
        request = NavigateGraphRequest(route=selector, depth=1)
        measurements = []
        for _ in range(3):
            started = perf_counter()
            with publisher.read_active(_REPOSITORY, _REVISION, snapshot) as session:
                page = store.lookup_route_documents(
                    _REPOSITORY, _REVISION, method=selector.method, path=selector.path,
                    source_ref=None, paths=(), knowledge_types=(), limit=10, timeout_seconds=30,
                )
                assert not page.has_more
                routes = [
                    route for doc in page.documents for route in registered_routes(doc)
                    if selector.matches(route, doc)
                ]
                if routes:
                    route, = routes
                    seed = route.identity(_REPOSITORY)
                    walk = walk_graph(
                        session.store, session.graph_collection, _REPOSITORY, _REVISION,
                        session.manifest.generation, request, allowed_paths=(), seed_identity=seed,
                    )
                    assert walk.edges == projection.edges
                    ids = tuple(sorted({
                        doc_id for edge in walk.edges
                        for doc_id in (edge.source_document_id, edge.target_document_id)
                    }))
                    hydrated = compose_graph_map(
                        request, walk, store.load_structural_targets(_REPOSITORY, _REVISION, ids),
                        repository=_REPOSITORY, revision=_REVISION, generation=session.manifest.generation,
                        coverage=(), seed_identity=seed,
                    )
                    payload = hydrated.to_mapping()
                    assert hydrated.entities[0].route == route
                else:
                    assert not projection.edges
                    payload = {"matching_registrations": 0}
            measurements.append({
                "ms": (perf_counter() - started) * 1000,
                "bytes": len(json.dumps(payload).encode()),
            })
        return {
            "publication_seconds": publication_seconds,
            "graph_publication_seconds": graph_publication_seconds,
            "graph_bytes": len(projection.serialize()),
            "route_reads": measurements,
        }
    finally:
        for alias in (graph.collection, settings.collection):
            if alias in api.list_aliases():
                api.delete_alias(alias)
        if published is not None:
            api.delete_collection(published)
        api.delete_collection(physical)


def run(workspace: Path, solr_url: str | None = None) -> dict[str, object]:
    revision = subprocess.check_output(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"], text=True,
    ).strip()
    if revision != _REVISION:
        raise ValueError("probe requires the pinned Spring PetClinic revision")
    verified = subprocess.check_output(["git", "-C", str(workspace), "show", f"HEAD:{_CONTROLLER}"])
    if (workspace / _CONTROLLER).read_bytes() != verified:
        raise ValueError("probe source differs from the pinned revision")
    lines = verified.decode().splitlines()
    route_line = lines.index(f'\t@GetMapping("{_ROUTE}")') + 1
    call_source = "this.owners.findById(ownerId)"
    call_line = next(index for index, line in enumerate(lines, 1)
                     if index > route_line and call_source in line)
    runtime = prepare_repository_index_runtime(
        workspace, repository=_REPOSITORY, branch=None, revision=revision,
    )
    indexed = runtime.indexer.index(workspace)
    candidates = [
        (document, declaration) for document in indexed.documents if document.path == _CONTROLLER
        for declaration in document.evidence.declarations if declaration.identity is not None
        and declaration.name == "showOwner" and declaration.kind == "method"
        and document.line_start <= route_line <= call_line <= document.line_end
        and document.line_start <= declaration.line_start <= declaration.line_end <= document.line_end
    ]
    owner, handler = min(candidates, key=lambda item: item[0].line_end - item[0].line_start)
    assert handler.identity is not None
    assert any(
        call.callee == "this.owners.findById" and call.line == call_line
        for call in owner.evidence.relations.calls
    ), "the ordinary Java extractor lost the call observation"

    # A manually adjudicated producer for this one source revision. The route
    # annotation and handler are concrete, with independent canonical anchors.
    route = AnchoredRegisteredRoute(
        "GET", _ROUTE, "petclinic:owner-controller", handler.identity.key,
        RouteSourceAnchor.from_document(owner, route_line, route_line), (),
        RouteSourceAnchor.from_document(owner, handler.line_start, handler.line_end),
    )
    relation = SemanticRelationEvidence(
        "handled_by", handler.name, "exact-unique", "petclinic-adjudicated-annotation",
        owner.id, owner.source_ref, owner.path, route.identity(_REPOSITORY),
        handler.identity.key, route_line,
    )
    evidence = replace(
        owner.evidence, semantic=(*owner.evidence.semantic, route.to_envelope()),
        relations=replace(owner.evidence.relations, semantic=(*owner.evidence.relations.semantic, relation)),
    )
    enriched = replace(owner, evidence=evidence)
    documents = tuple(enriched if doc.id == owner.id else doc for doc in indexed.documents)
    baseline = project_graph(
        indexed.documents, generation="java-baseline", indexing_fingerprint=runtime.fingerprint,
    )
    probe_identity = sha256(f"java-contract-probe:v1:{runtime.fingerprint}".encode()).hexdigest()
    projection = project_graph(
        documents, generation="java-contract", indexing_fingerprint=f"sha256:{probe_identity}",
    )
    edge, = [edge for edge in projection.edges if edge.evidence_basis == "petclinic-adjudicated-annotation"]
    selected = RouteSelector("GET", _ROUTE)
    assert selected.matches(route, enriched)
    hydrated = compose_graph_map(
        NavigateGraphRequest(route=selected, depth=1),
        GraphWalk((edge.source_identity, edge.target_identity), (edge,), (), (), 1, 2, 1, 0, None),
        (enriched,), repository=_REPOSITORY, revision=revision,
        generation=projection.generation, coverage=(), seed_identity=edge.source_identity,
    )
    assert hydrated.entities[0].route == route
    assert baseline.semantic_corpus_digest != projection.semantic_corpus_digest
    report: dict[str, object] = {
        "revision": revision, "documents": len(documents),
        "baseline_edges": len(baseline.edges), "candidate_edges": len(projection.edges),
        "baseline_digest": baseline.semantic_corpus_digest,
        "candidate_digest": projection.semantic_corpus_digest,
        "route_proof": hydrated.entities[0].to_mapping(),
        "unresolved_call_line": call_line,
    }
    if solr_url is not None:
        report["solrcloud"] = {
            "baseline": _verify_publication(solr_url, indexed, baseline, selected),
            "candidate": _verify_publication(
                solr_url, replace(indexed, documents=documents), projection, selected,
            ),
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--solr-url", help="Run the paired publication on disposable SolrCloud")
    options = parser.parse_args()
    options.output.write_text(json.dumps(run(options.workspace, options.solr_url), indent=2) + "\n")
