"""Reproduce the v2 route/provenance contract on one pinned public Java method."""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import subprocess

from fetchcore.application.graph_navigation import (
    GraphWalk, NavigateGraphRequest, RouteSelector, compose_graph_map,
)
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.knowledge.graph_projection import project_graph
from fetchcore.repository.route_entities import AnchoredRegisteredRoute, RouteSourceAnchor
from fetchcore.repository.semantic import SemanticRelationEvidence


_REPOSITORY = "spring-projects/spring-petclinic"
_REVISION = "1a87d2987d2cb7bd4247859db286b068cad1c40c"
_CONTROLLER = "src/main/java/org/springframework/samples/petclinic/owner/OwnerController.java"
_ROUTE = "/owners/{ownerId}"


def run(workspace: Path) -> dict[str, object]:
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
    projection = project_graph(
        documents, generation="java-contract", indexing_fingerprint="java-contract-probe:v1:" + runtime.fingerprint,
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
    return {
        "revision": revision, "documents": len(documents),
        "baseline_edges": len(baseline.edges), "candidate_edges": len(projection.edges),
        "baseline_digest": baseline.semantic_corpus_digest,
        "candidate_digest": projection.semantic_corpus_digest,
        "route_proof": hydrated.entities[0].to_mapping(),
        "unresolved_call_line": call_line,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    options.output.write_text(json.dumps(run(options.workspace), indent=2) + "\n")
