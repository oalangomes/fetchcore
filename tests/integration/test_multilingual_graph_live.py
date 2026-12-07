"""Serve optional v2 route evidence through all four interfaces on disposable SolrCloud."""

from dataclasses import replace
import os
from pathlib import Path
from uuid import uuid4

import pytest

from fetchcore.adapters.retrieval.solr.backend import SolrSettings, UrllibSolrTransport
from fetchcore.adapters.retrieval.solr.cloud_lifecycle import (
    SolrCloudGenerationManager, UrllibSolrCloudCollectionsApi,
)
from fetchcore.adapters.retrieval.solr.index_contract import IndexContractSolrIndexStore
from fetchcore.application.graph_navigation import NavigateGraphRequest, RouteSelector
from fetchcore.application.graph_publication import GraphPublicationService
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.application.navigation import FindSymbolRequest
from fetchcore.application.service import RepositoryBinding, RetrievalApplicationService
from fetchcore.knowledge.graph_projection import project_graph
from fetchcore.knowledge.semantic_digest import semantic_corpus_digest_v1
from fetchcore.retrieval.contracts import KnowledgeSearchError
from scripts.experiments.automatic_knowledge_mapping import verify_transports


def test_live_typescript_composition_round_trip(tmp_path: Path, monkeypatch) -> None:
    endpoint = os.environ.get("FETCHCORE_GRAPH_TEST_SOLR_URL")
    compiler = os.environ.get("FETCHCORE_TEST_TYPESCRIPT_COMPILER")
    if not endpoint or not compiler:
        pytest.skip("requires disposable SolrCloud and a locally installed compiler")
    repository = "local/multilingual-fixture"
    revision = "initial"
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", repository)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    (tmp_path / "app.js").write_text(
        'import express from "express";\nimport api from "./api.js";\n'
        'const app = express();\napp.use("/v1", api);\n',
    )
    (tmp_path / "api.js").write_text(
        'import express from "express";\nimport handler from "./handler.js";\n'
        'const router = express.Router();\nrouter.post("/records", handler.write);\n'
        'export default router;\n',
    )
    (tmp_path / "handler.js").write_text(
        'const handler = {\n  write() { return 1; }\n};\nexport default handler;\n',
    )
    runtime = prepare_repository_index_runtime(
        tmp_path, repository=repository, revision=revision, branch=None,
    )
    result = runtime.indexer.index(tmp_path)
    prefix = "fc267live_" + uuid4().hex[:8]
    settings = SolrSettings(
        url=endpoint, collection=prefix, deployment_mode="solrcloud",
        configset="fetchcore-projection-v3",
    )
    graph = replace(settings, collection=prefix + "_graph", configset="fetchcore-graph-v1")
    api = UrllibSolrCloudCollectionsApi(settings)

    def store_for(collection: str) -> IndexContractSolrIndexStore:
        physical = replace(settings, collection=collection)
        store = IndexContractSolrIndexStore(UrllibSolrTransport(physical), physical)
        store.indexing_fingerprint = runtime.fingerprint
        return store

    physical_name = prefix + "_physical"
    api.create_collection(physical_name, settings.configset)
    store = store_for(physical_name)
    publisher = GraphPublicationService(
        SolrCloudGenerationManager(settings, api=api, store_factory=store_for), graph, api=api,
    )
    graph_collections = []
    try:
        store.full_rebuild(result)
        api.set_alias(settings.collection, physical_name)
        projected = project_graph(
            result.documents, generation=prefix, indexing_fingerprint=runtime.fingerprint,
        )
        graph_collections.append(publisher.publish(projected).active_collection)
        binding = RepositoryBinding(repository, tmp_path, "solr", revision=revision)
        service = RetrievalApplicationService(
            {repository: binding}, navigation_store=lambda _: store,
            graph_publication=lambda _: publisher,
        )
        request = NavigateGraphRequest(
            repository=repository, revision=revision, depth=1,
            route=RouteSelector("POST", "/v1/records"),
        )
        payload = service.navigate_graph(request).to_mapping()
        assert verify_transports(service, request, payload) == ["SDK", "CLI", "MCP", "HTTP"]
        assert payload["edges"][0]["relation_kind"] == "handled_by"
        assert len(payload["entities"][0]["route"]["mounts"]) == 1
        monkeypatch.delenv("FETCHCORE_TYPESCRIPT_REPOSITORIES")
        with pytest.raises(KnowledgeSearchError) as error:
            service.find_symbol(FindSymbolRequest("write", repository=repository))
        assert error.value.category == "schema_mismatch"
        monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", repository)

        (tmp_path / "handler.js").write_text(
            'const handler = {\n  replaced() { return 2; }\n};\nexport default handler;\n',
        )
        current = runtime.indexer.index(tmp_path, previous_documents=result.documents)
        assert current.changes.removal_detection_complete
        store.incremental_sync(current)
        rebuilt = runtime.indexer.index(tmp_path)
        assert store.load_snapshot(repository).semantic_corpus_digest == semantic_corpus_digest_v1(
            rebuilt.documents,
        )
        assert not any(
            relation.kind == "handled_by" for doc in current.documents
            for relation in doc.evidence.relations.semantic
        )
    finally:
        for alias in (graph.collection, settings.collection):
            if alias in api.list_aliases():
                api.delete_alias(alias)
        for collection in (*graph_collections, physical_name):
            if collection in api.list_collections():
                api.delete_collection(collection)
