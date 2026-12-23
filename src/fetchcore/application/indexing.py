"""Operational indexing composition, including the legacy CI and registered surfaces.

This is the single backend-selection boundary for indexing commands. Repository
identity belongs to RepositoryApplicationService; delta and persistence belong to
the existing indexing runtime and adapter.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, cast
from datetime import UTC, datetime
import time

from fetchcore.application.composition import EmbeddingProviderRegistry
from fetchcore.application.index_store import (
    OperationalIndexDriver, OperationalIndexStore, branch_sync_problem, complete_corpus_observation,
)
from fetchcore.application.runtime_config import ReconciliationSettings
from fetchcore.application.index_operations import (
    RepositoryIndexRuntime, dry_run_repository_index, prepare_repository_index_runtime,
    repository_index_status,
)
from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.adapters.retrieval.solr.backend import (
    SOLR_VECTOR_DIMENSIONS,
    SolrIndexStore,
    SolrIndexSyncResult,
    SolrSettings,
    UrllibSolrTransport,
)
from fetchcore.adapters.retrieval.solr.index_contract import (
    bind_indexing_contract_store, snapshot_indexing_fingerprint, solr_indexing_decision,
)
from fetchcore.adapters.retrieval.solr.incremental_persistence import (
    TargetedGitAwareSolrSynchronizer,
)
from fetchcore.adapters.retrieval.solr.incremental import RepositorySyncOutcome
from fetchcore.adapters.retrieval.solr.cloud_lifecycle import SolrCloudGenerationManager
from fetchcore.adapters.retrieval.opensearch.backend import (
    OPENSEARCH_VECTOR_DIMENSIONS, OpenSearchIndexStore, OpenSearchSettings,
    UrllibOpenSearchTransport,
)
from fetchcore.adapters.retrieval.opensearch.operational import OpenSearchOperationalIndex
from fetchcore.adapters.retrieval.qdrant.backend import (
    QdrantVectorBackend,
    QdrantVectorIndexStore,
    QdrantVectorSettings,
    UrllibQdrantTransport,
)
from fetchcore.adapters.retrieval.qdrant.operational import QdrantOperationalIndex
from fetchcore.repository.sources import LocalWorkspaceSourceProvider
from fetchcore.repository.snapshot_dependencies import UNUSED_CSHARP
from fetchcore.repository.registry import RepositoryRegistryError, normalize_sync_branch, validate_sync_revision
from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache
from fetchcore.retrieval.config import EmbeddingConfig, RetrievalConfig
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.telemetry import IndexStageTelemetry, IndexSyncTelemetry, elapsed_ms
from fetchcore.retrieval.embedding import (
    VECTOR_EMBEDDING_SERIALIZATION_VERSION,
    validate_vector_dimensions,
)


_EMBEDDING_PROBE_TEXT = "fetchcore embedding probe"


@dataclass(frozen=True)
class IndexingCapabilities:
    incremental: bool
    rebuild: bool


def indexing_capabilities(backend: str) -> IndexingCapabilities:
    # Retrieval capability declarations do not imply operational persistence support.
    if backend == "solr":
        return IndexingCapabilities(incremental=True, rebuild=True)
    if backend in {"opensearch", "sqlite"}:
        return IndexingCapabilities(incremental=True, rebuild=True)
    if backend == "qdrant-vector":
        return IndexingCapabilities(incremental=True, rebuild=True)
    raise KnowledgeSearchError(
        "Unsupported operational indexing backend", category="unsupported_backend",
    )


@dataclass(frozen=True)
class IndexContext:
    workspace: Path
    backend: str
    runtime: RepositoryIndexRuntime
    store: OperationalIndexStore
    retrieval: RetrievalConfig | None = None
    driver: OperationalIndexDriver | None = None

    @property
    def retrieval_mode(self) -> str:
        if self.retrieval is not None:
            return self.retrieval.mode
        return "dense" if self.backend == "qdrant-vector" else "lexical"

    @property
    def require_vectors(self) -> bool:
        return self.retrieval_mode in {"dense", "hybrid"}

    def legacy(self, operation: str) -> dict[str, object]:
        if self.backend == "qdrant-vector":
            store_qdrant = cast(QdrantVectorIndexStore, self.store)
            driver_qdrant = cast(QdrantOperationalIndex, self.driver)
            if operation == "bootstrap":
                store_qdrant.validate_schema(require_vectors=True)
                dimensions = store_qdrant.settings.vector_dimensions
                if dimensions is None:
                    raise KnowledgeSearchError(
                        "Qdrant operational indexing requires configured vector_dimensions",
                        category="schema_mismatch",
                    )
                qdrant_result: dict[str, object] = {
                    "schema": "fetchcore.qdrant.projection-v3",
                    "projection_version": store_qdrant.settings.projection_version,
                    "validated": True,
                    "retrieval_mode": self.retrieval_mode,
                    "vectors_required": True,
                    "retrieval_capabilities": QdrantVectorBackend.retrieval_capabilities.to_mapping(),
                    "embedding_probe": _probe_embedding_provider(
                        store_qdrant,
                        expected_dimensions=dimensions,
                    ),
                }
                qdrant_result.update(driver_qdrant.run("status"))
                return qdrant_result
            return driver_qdrant.run("plan" if operation == "dry-run" else operation)
        if self.backend == "opensearch":
            store = cast(OpenSearchIndexStore, self.store)
            driver = OpenSearchOperationalIndex(store, self.runtime)
            if operation == "bootstrap":
                store.validate_schema(require_vectors=self.require_vectors)
                os_result: dict[str, object] = {
                    "schema": "fetchcore.opensearch.projection-v3",
                    "projection_version": store.settings.projection_version,
                    "validated": True,
                    "retrieval_mode": self.retrieval.mode if self.retrieval else "lexical",
                    "vectors_required": self.require_vectors,
                }
                if self.require_vectors:
                    os_result["embedding_probe"] = _probe_embedding_provider(
                        store, expected_dimensions=OPENSEARCH_VECTOR_DIMENSIONS,
                    )
                return os_result
            return driver.run("plan" if operation == "dry-run" else operation)
        solr = cast(SolrIndexStore, self.store)
        if self.driver is not None:
            return self.driver.run("plan" if operation == "dry-run" else operation)
        if operation == "bootstrap":
            solr.validate_schema(require_vectors=self.require_vectors)
            result: dict[str, object] = {
                "schema": "fetchcore.solr.projection-v3",
                "projection_version": solr.settings.projection_version,
                "validated": True,
                "retrieval_mode": self.retrieval.mode if self.retrieval else "lexical",
                "vectors_required": self.require_vectors,
            }
            if self.require_vectors:
                result["embedding_probe"] = _probe_embedding_provider(solr)
            return result
        if operation == "status":
            return repository_index_status(solr, self.runtime, verify_workspace=True)
        if operation == "dry-run":
            return dry_run_repository_index(solr, self.runtime)
        if operation == "sync":
            return TargetedGitAwareSolrSynchronizer(
                solr, self.runtime.indexer,
            ).sync(self.workspace).to_mapping()
        raise ValueError("Unsupported legacy indexing operation")


def build_index_context(
    *, workspace: Path, repository: str, branch: str | None, revision: str | None,
    backend: str, backend_settings: dict[str, object],
    retrieval: RetrievalConfig | None = None,
    providers: EmbeddingProviderRegistry | None = None,
    source_scope: str | None = None,
    branch_scoped: bool = False,
) -> IndexContext:
    indexing_capabilities(backend)
    root = workspace.expanduser().resolve(strict=True)
    runtime = prepare_repository_index_runtime(
        root, repository=repository.strip(), branch=branch or None, revision=revision or None,
    )
    if branch_scoped:
        runtime = replace(runtime, branch_scoped=True)
    document_cache = None
    embedding_deployment = None
    if retrieval is not None and retrieval.mode in {"dense", "hybrid"}:
        configured = retrieval.dense.embedding
        embedding_deployment = configured.vector_deployment
        if configured.document_cache_directory and embedding_deployment is not None:
            document_cache = DocumentEmbeddingCache(
                Path(configured.document_cache_directory).expanduser(),
                source_scope=source_scope if source_scope is not None else root.as_uri(),
                deployment_identity=embedding_deployment,
                max_entries=configured.document_cache_max_entries,
                max_mib=configured.document_cache_max_mib,
            )
    if backend == "sqlite":
        from fetchcore.adapters.retrieval.sqlite.backend import validate_retrieval
        from fetchcore.adapters.retrieval.sqlite.operational import SQLiteOperationalIndex
        from fetchcore.adapters.retrieval.sqlite.store import SQLiteIndexStore
        from fetchcore.adapters.retrieval.sqlite.vectors import SQLiteVectorIndex

        runtime.indexer.capture_source_admission = backend_settings.get("component_snapshot_reuse") is True
        vectors = None
        if retrieval is not None:
            validate_retrieval(retrieval)
            if retrieval.mode != "lexical":
                embedding = retrieval.dense.embedding
                registry = providers or EmbeddingProviderRegistry()
                vectors = SQLiteVectorIndex(
                    embedding, lambda: registry.create(embedding, backend_id="sqlite", backend_name="SQLite"),
                    cache=document_cache,
                )
        sqlite_store = SQLiteIndexStore(
            backend_settings, repository=runtime.repository, workspace=root,
            source_scope=source_scope, indexing_fingerprint=runtime.fingerprint, vectors=vectors, indexer=runtime.indexer,
        )
        return IndexContext(
            root, backend, runtime, sqlite_store, retrieval, SQLiteOperationalIndex(sqlite_store, runtime),
        )
    if backend == "qdrant-vector":
        settings_data = dict(backend_settings)
        configured_settings = QdrantVectorSettings.from_mapping(settings_data)
        if retrieval is not None:
            if retrieval.mode not in {"dense", "hybrid"} or not retrieval.dense.enabled:
                raise KnowledgeSearchError(
                    "Qdrant operational indexing requires dense or hybrid retrieval capability",
                    category="unsupported_capability",
                    metadata={"backend": backend, "requested_mode": retrieval.mode},
                )
            embedding = retrieval.dense.embedding
        else:
            embedding = EmbeddingConfig(model=configured_settings.embedding_model)
        configured_dimensions = configured_settings.vector_dimensions
        requested_dimensions = embedding.dimensions
        if (
            configured_dimensions is not None
            and requested_dimensions is not None
            and configured_dimensions != requested_dimensions
        ):
            raise KnowledgeSearchError(
                "configured embedding dimensions do not match the Qdrant vector schema",
                category="schema_mismatch",
                metadata={
                    "configured_dimensions": configured_dimensions,
                    "requested_dimensions": requested_dimensions,
                    "rebuild_required": True,
                },
            )
        vector_dimensions = configured_dimensions or requested_dimensions
        if vector_dimensions is None:
            raise KnowledgeSearchError(
                "Qdrant operational indexing requires explicit vector_dimensions",
                category="schema_mismatch",
                metadata={"rebuild_required": True},
            )
        settings_data.update(
            embedding_model=embedding.model,
            vector_dimensions=vector_dimensions,
        )
        settings_qdrant = QdrantVectorSettings.from_mapping(settings_data)
        registry = providers or EmbeddingProviderRegistry(
            settings={"ollama": {"url": settings_qdrant.embedding_url}},
        )
        embedder = registry.create(
            embedding,
            backend_id=backend,
            backend_name="Qdrant",
        )
        store_qdrant = QdrantVectorIndexStore(
            UrllibQdrantTransport(settings_qdrant),
            settings_qdrant,
            embedder,
            clock=lambda: datetime.now(UTC).isoformat(),
            document_embedding_cache=document_cache,
            embedding_deployment=embedding_deployment,
        )
        store_qdrant.repository = runtime.repository
        store_qdrant.indexing_fingerprint = runtime.fingerprint
        return IndexContext(
            root,
            backend,
            runtime,
            store_qdrant,
            retrieval,
            QdrantOperationalIndex(store_qdrant, runtime),
        )
    if backend == "opensearch":
        settings_os = OpenSearchSettings.from_mapping(backend_settings)
        provider_os = None
        if retrieval is not None and retrieval.mode in {"dense", "hybrid"}:
            configured_dimensions = retrieval.dense.embedding.dimensions
            if configured_dimensions not in {None, OPENSEARCH_VECTOR_DIMENSIONS}:
                raise KnowledgeSearchError(
                    "configured embedding dimensions do not match OpenSearch vector mapping",
                    category="schema_mismatch",
                    metadata={"expected_dimensions": OPENSEARCH_VECTOR_DIMENSIONS,
                              "actual_dimensions": configured_dimensions,
                              "rebuild_required": True},
                )
            provider_os = (providers or EmbeddingProviderRegistry()).create(
                retrieval.dense.embedding, backend_id="opensearch", backend_name="OpenSearch",
            )
        store_os = OpenSearchIndexStore(
            UrllibOpenSearchTransport(settings_os), settings_os,
            clock=lambda: datetime.now(UTC).isoformat(), embedding_provider=provider_os,
            document_embedding_cache=document_cache,
            embedding_deployment=embedding_deployment,
        )
        store_os.repository = runtime.repository
        store_os.indexing_fingerprint = runtime.fingerprint
        return IndexContext(
            root, backend, runtime, store_os, retrieval,
            OpenSearchOperationalIndex(store_os, runtime),
        )
    settings = SolrSettings.from_mapping(backend_settings)
    runtime.indexer.capture_source_admission = settings.component_snapshot_reuse
    embedding_provider = None
    if retrieval is not None and retrieval.mode in {"dense", "hybrid"}:
        configured_dimensions = retrieval.dense.embedding.dimensions
        if configured_dimensions not in {None, SOLR_VECTOR_DIMENSIONS}:
            raise KnowledgeSearchError(
                "configured embedding dimensions do not match the frozen Solr vector schema",
                category="schema_mismatch",
                metadata={
                    "expected_dimensions": SOLR_VECTOR_DIMENSIONS,
                    "actual_dimensions": configured_dimensions,
                    "rebuild_required": True,
                },
            )
        embedding_provider = (providers or EmbeddingProviderRegistry()).create(
            retrieval.dense.embedding,
            backend_id="solr",
            backend_name="Solr",
        )
    store = SolrIndexStore(
        UrllibSolrTransport(settings),
        settings,
        embedding_provider=embedding_provider,
        document_embedding_cache=document_cache,
        embedding_deployment=embedding_deployment,
    )
    if settings.deployment_mode == "solrcloud":
        store = bind_indexing_contract_store(store, runtime.indexer)
        return IndexContext(
            root,
            backend,
            runtime,
            store,
            retrieval,
            SolrCloudOperationalIndex(store, runtime),
        )
    return IndexContext(root, backend, runtime, store, retrieval)


def _probe_embedding_provider(
    store: SolrIndexStore | OpenSearchIndexStore | QdrantVectorIndexStore,
    *,
    expected_dimensions: int = SOLR_VECTOR_DIMENSIONS,
) -> dict[str, object]:
    """Probe the configured provider once without mutating the projection."""
    provider = store.embedding_provider
    serializer = store.embedding_serializer
    if provider is None or serializer is None:
        raise KnowledgeSearchError(
            "vector indexing requires a composed embedding provider",
            category="unsupported_capability",
            metadata={"capability": "embedding_provider"},
        )
    vectors = provider.embed((_EMBEDDING_PROBE_TEXT,))
    dimensions = validate_vector_dimensions(vectors)
    if len(vectors) != 1:
        raise KnowledgeSearchError(
            "embedding probe returned an unexpected vector count",
            category="embedding_failed",
        )
    if dimensions != expected_dimensions:
        raise KnowledgeSearchError(
            "embedding probe dimensions do not match the vector schema",
            category="schema_mismatch",
            metadata={
                "expected_dimensions": expected_dimensions,
                "actual_dimensions": dimensions,
                "rebuild_required": True,
            },
        )
    return {
        "requests": 1,
        "vectors": 1,
        "provider": provider.provider_id,
        "model": provider.model_id,
        "dimensions": dimensions,
        "serializer_mode": serializer.mode.value,
        "serializer_version": VECTOR_EMBEDDING_SERIALIZATION_VERSION,
        "serializer_fingerprint": serializer.serializer_fingerprint,
        "projection_fingerprint": serializer.projection_fingerprint,
    }


@dataclass(frozen=True)
class IndexObservation:
    mode: Literal["initial", "incremental", "noop", "rebuild_required"]
    currentness: Literal["current", "stale", "absent", "incompatible", "unknown"]
    reason: str
    indexed_revision: str | None = None
    schema_compatible: bool = True
    projection_compatible: bool | None = None
    discovery: dict[str, object] | None = None
    snapshot_indexing_fingerprint: str | None = None
    snapshot_projection_fingerprint: str | None = None


def _observe(context: IndexContext, *, verify_workspace: bool = False) -> IndexObservation:
    store, runtime = cast(SolrIndexStore, context.store), context.runtime
    try:
        store.validate_schema(require_vectors=store.embedding_provider is not None)
    except KnowledgeSearchError as exc:
        if exc.category != "schema_mismatch":
            raise
        return IndexObservation("rebuild_required", "incompatible", "schema_mismatch",
                                schema_compatible=False)
    try:
        snapshot = store.load_snapshot(runtime.repository)
    except KnowledgeSearchError as exc:
        if exc.category == "snapshot_missing" and "snapshot_count" not in exc.metadata:
            return IndexObservation(
                "rebuild_required" if runtime.branch_scoped else "initial", "absent", "snapshot_missing",
            )
        if exc.category in {"snapshot_missing", "schema_mismatch", "index_stale",
                            "response_parsing_failure"}:
            actual_fingerprint = exc.metadata.get("actual_projection_fingerprint")
            return IndexObservation(
                "rebuild_required", "incompatible", exc.category,
                projection_compatible=False if exc.category == "schema_mismatch" else None,
                snapshot_projection_fingerprint=(
                    actual_fingerprint if isinstance(actual_fingerprint, str) else None
                ),
            )
        raise
    branch_problem = branch_sync_problem(runtime, snapshot)
    if branch_problem is not None:
        return IndexObservation("rebuild_required", "incompatible", branch_problem,
                                indexed_revision=snapshot.revision, projection_compatible=True,
                                snapshot_indexing_fingerprint=snapshot_indexing_fingerprint(snapshot),
                                snapshot_projection_fingerprint=snapshot.projection_fingerprint)
    check_vectors = store.embedding_provider is not None or runtime.branch_scoped
    if check_vectors and store.embedding_deployment != snapshot.embedding_deployment:
        return IndexObservation("rebuild_required", "incompatible", "embedding_deployment_changed",
                                indexed_revision=snapshot.revision,
                                snapshot_indexing_fingerprint=snapshot_indexing_fingerprint(snapshot),
                                snapshot_projection_fingerprint=snapshot.projection_fingerprint)
    if check_vectors and not store.embedding_snapshot_matches(snapshot):
        return IndexObservation("rebuild_required", "incompatible", "embedding_identity_changed",
                                snapshot.revision, projection_compatible=True,
                                snapshot_indexing_fingerprint=snapshot_indexing_fingerprint(snapshot),
                                snapshot_projection_fingerprint=snapshot.projection_fingerprint)
    status = repository_index_status(store, runtime, verify_workspace=verify_workspace)
    if status["state"] == "rebuild_required":
        return IndexObservation(
            "rebuild_required", "incompatible", str(status["reason"]), snapshot.revision, projection_compatible=True,
            snapshot_indexing_fingerprint=snapshot_indexing_fingerprint(snapshot),
            snapshot_projection_fingerprint=snapshot.projection_fingerprint,
        )
    currentness: Literal["current", "stale", "unknown"] = (
        "current" if status["state"] == "ready" else
        "unknown" if (
            runtime.revision is None or status["reason"] == "unsafe_snapshot"
            or (not verify_workspace and runtime.revision == snapshot.revision)
        ) else "stale"
    )
    return IndexObservation(
        "noop" if status["state"] == "ready" else "incremental",
        currentness, str(status["reason"]), snapshot.revision, projection_compatible=True,
        discovery=cast(dict[str, object] | None, status.get("discovery")),
        snapshot_indexing_fingerprint=snapshot_indexing_fingerprint(snapshot),
        snapshot_projection_fingerprint=snapshot.projection_fingerprint,
    )


class SolrCloudOperationalIndex:
    """Run SolrCloud indexing through versioned collections and one stable alias."""

    def __init__(self, store: SolrIndexStore, runtime: RepositoryIndexRuntime) -> None:
        self.store = store
        self.runtime = runtime
        self.manager = SolrCloudGenerationManager(
            store.settings,
            store_factory=self._store_for_collection,
        )

    def run(self, operation: str) -> dict[str, object]:
        if operation not in {
            "bootstrap", "status", "plan", "dry-run", "sync", "rebuild", "reconcile",
            "graph-rebuild", "graph-status",
        }:
            raise ValueError("Unsupported SolrCloud indexing operation")
        if operation in {"graph-rebuild", "graph-status"}:
            from uuid import uuid4

            from fetchcore.application.graph_publication import GraphPublicationService
            from fetchcore.knowledge.graph_projection import project_graph

            graph_settings = replace(
                self.store.settings,
                collection=self.store.settings.collection + "_graph",
                configset="fetchcore-graph-v1",
            )
            publisher = GraphPublicationService(self.manager, graph_settings)
            if operation == "graph-status":
                return publisher.inspect(self.runtime.repository)
            snapshot = self.store.load_snapshot(self.runtime.repository)
            decision = solr_indexing_decision(snapshot, self.store, self.runtime.indexer, self.runtime.fingerprint)
            if not decision.compatible:
                raise KnowledgeSearchError("graph source requires an explicit knowledge rebuild",
                                           category="rebuild_required", metadata={"reason": decision.reason})
            if decision.reused:
                if (self.runtime.revision != snapshot.revision
                        or self.runtime.branch is not None and self.runtime.branch != snapshot.branch):
                    raise KnowledgeSearchError("graph source revision differs from active knowledge",
                                               category="snapshot_revision_mismatch")
                documents = tuple(replace(document, revision=snapshot.revision)
                                  for document in self.store.load_documents(snapshot.repository))
                revision = snapshot.revision
            else:
                indexed = self.runtime.indexer.index(self.runtime.workspace)
                if not complete_corpus_observation(indexed):
                    raise KnowledgeSearchError("graph source observation is incomplete", category="unsafe_snapshot")
                documents = indexed.documents
                revision = indexed.revision
            fingerprint = snapshot_indexing_fingerprint(snapshot)
            assert fingerprint is not None
            projection = project_graph(
                documents, generation="graph-" + uuid4().hex, indexing_fingerprint=fingerprint,
            )
            published = publisher.publish(projection)
            return {
                "repository": snapshot.repository,
                "revision": revision,
                "generation": projection.generation,
                "graph_collection": published.active_collection,
                "previous_graph_collection": published.previous_collection,
                "edge_count": len(projection.edges),
                "corpus_checksum": projection.corpus_checksum,
                "semantic_corpus_digest": projection.semantic_corpus_digest,
                "graph_projection_fingerprint": projection.fingerprint,
            }
        if operation == "reconcile":
            report = self.manager.reconciliation_report(self.runtime.repository)
            active = report.get("active_collection")
            if self.store.settings.component_snapshot_reuse and report["ready"] and isinstance(active, str):
                status = repository_index_status(self._store_for_collection(active), self.runtime)
                self.manager.assert_active_generation(active)
                if status["state"] == "rebuild_required":
                    report.update(action="rebuild_required", ready=False, reason=status["reason"])
                elif status["reason"] == UNUSED_CSHARP:
                    report["reason"] = UNUSED_CSHARP
            return report
        if operation == "bootstrap":
            self.store.validate_schema(require_vectors=self.store.embedding_provider is not None)
            self.manager.require_active_generation(self.runtime.repository)
            result: dict[str, object] = {
                "schema": "fetchcore.solr.projection-v3",
                "projection_version": self.store.settings.projection_version,
                "validated": True,
                "deployment_mode": "solrcloud",
            }
            if self.store.embedding_provider is not None:
                result["embedding_probe"] = _probe_embedding_provider(self.store)
            return result

        active_collection = None
        started = time.monotonic()
        try:
            if operation != "rebuild":
                active_collection = self.manager.require_active_generation(self.runtime.repository)
        except KnowledgeSearchError as exc:
            absent_alias = exc.category == "repository_resource_collision" and exc.metadata.get("targets") == ()
            if not self.runtime.branch_scoped or not (absent_alias or exc.category == "schema_mismatch"):
                raise
            reason = "snapshot_missing" if absent_alias else "schema_mismatch"
            if operation in {"plan", "status"}:
                return {
                    "mode": "rebuild_required", "currentness": "absent" if absent_alias else "incompatible",
                    "reason": reason,
                    "indexed_revision": None, "incremental_possible": False,
                }
            if operation == "sync":
                raise KnowledgeSearchError(
                    "Explicit rebuild required: " + reason,
                    category="rebuild_required", metadata={"reason": reason},
                ) from exc
            raise
        context = IndexContext(
            self.runtime.workspace,
            "solr",
            self.runtime,
            self._store_for_collection(active_collection) if active_collection is not None else self.store,
            driver=None,
        )
        observation = _observe(context, verify_workspace=operation == "status")
        result = {
            "indexed_revision": observation.indexed_revision,
            "mode": observation.mode,
            "currentness": observation.currentness,
            "reason": observation.reason,
            "schema_compatible": observation.schema_compatible,
            "projection_compatible": observation.projection_compatible,
            "incremental_possible": observation.mode in {"incremental", "noop"},
            "indexing_fingerprint": self.runtime.fingerprint,
            "projection_fingerprint": self.store.projection_fingerprint,
            "snapshot_indexing_fingerprint": observation.snapshot_indexing_fingerprint,
            "snapshot_projection_fingerprint": observation.snapshot_projection_fingerprint,
            "deployment_mode": "solrcloud",
        }
        if observation.mode == "noop" and observation.reason == UNUSED_CSHARP:
            # The alias check is read-only. The selected physical generation
            # was validated before comparison and is never copied or locked.
            assert active_collection is not None
            active_store = cast(SolrIndexStore, context.store)
            snapshot = active_store.load_snapshot(self.runtime.repository)
            self.manager.assert_active_generation(active_collection)
            result.update(
                incremental_possible=False, noop=True, discovery=observation.discovery,
                stage_timings_ms={"component_reuse_check_ms": elapsed_ms(started, time.monotonic())},
                changed_indexing_components=["extractors.csharp.version"], snapshot_generation=active_collection,
            )
            if operation == "sync":
                result["previous_indexed_revision"] = result.pop("indexed_revision")
                result["previous_currentness"] = result.pop("currentness")
                result["execution"] = _execution_result(SolrIndexSyncResult(
                    mode="incremental", snapshot=snapshot, added=0, updated=0, deleted=0,
                    unchanged=snapshot.document_count, duration_ms=0,
                    telemetry=IndexSyncTelemetry(
                        duration_ms=0, backend_writes=0, backend_deletes=0,
                        embedding_requests=0, embedding_vectors=0, embedding_duration_ms=0,
                    ),
                )) | {"noop": True}
            elif operation in {"plan", "dry-run"}:
                result["planned_mutations"] = {
                    "added": 0, "updated": 0, "deleted": 0, "unchanged": snapshot.document_count,
                    "upsert_documents": 0, "resulting_document_count": snapshot.document_count,
                    "replace_repository": False,
                }
            return result
        if operation == "status":
            if observation.discovery is not None:
                result["discovery"] = observation.discovery
            return result
        if operation in {"plan", "dry-run"}:
            if observation.mode != "rebuild_required":
                preview = dry_run_repository_index(self.store, self.runtime)
                result["reason"] = preview["reason"]
                result["mode"] = "noop" if preview["noop"] else preview["mode"]
                result["noop"] = preview["noop"]
                if preview["noop"]:
                    result["currentness"] = "current"
                elif observation.mode != "initial":
                    result["currentness"] = (
                        "unknown" if preview["reason"] == "unsafe_snapshot"
                        or self.runtime.revision is None else "stale"
                    )
                for key in ("planned_mutations", "discovery", "indexing_telemetry",
                            "stage_timings_ms", "snapshot_error"):
                    if key in preview:
                        result[key] = preview[key]
            return result
        if operation == "sync":
            if observation.mode == "initial":
                raise KnowledgeSearchError(
                    "Index absent; call index rebuild explicitly",
                    category="snapshot_missing",
                )
            if observation.mode == "rebuild_required":
                raise KnowledgeSearchError(
                    "Explicit rebuild required: " + observation.reason,
                    category="rebuild_required",
                )
            noop_outcome: RepositorySyncOutcome | None = None
            synced_outcome: RepositorySyncOutcome | None = None

            def no_op(active_store: SolrIndexStore) -> SolrIndexSyncResult | None:
                nonlocal noop_outcome
                if self.runtime.branch_scoped:
                    locked = _observe(replace(context, store=active_store))
                    if locked.mode == "rebuild_required":
                        raise KnowledgeSearchError(
                            "Explicit rebuild required: " + locked.reason,
                            category="rebuild_required", metadata={"reason": locked.reason},
                        )
                noop_outcome = TargetedGitAwareSolrSynchronizer(
                    active_store,
                    self.runtime.indexer,
                    allow_rebuild=False,
                ).noop_if_current(self.runtime.workspace)
                return None if noop_outcome is None else noop_outcome.storage

            def synchronize(staged_store: SolrIndexStore) -> SolrIndexSyncResult | None:
                nonlocal noop_outcome, synced_outcome
                candidate = TargetedGitAwareSolrSynchronizer(
                    staged_store,
                    self.runtime.indexer,
                    allow_rebuild=False,
                ).sync(self.runtime.workspace)
                if candidate.noop:
                    noop_outcome = candidate
                    return None
                synced_outcome = candidate
                return candidate.storage

            publication = self.manager.incremental_sync(
                self.runtime.repository,
                no_op=no_op,
                synchronize=synchronize,
            )
            synced = noop_outcome if publication.noop else synced_outcome
            if synced is None or synced.storage.snapshot != publication.storage.snapshot:
                raise KnowledgeSearchError(
                    "SolrCloud incremental publication has no matching sync outcome",
                    category="index_update_failure",
                    metadata={
                        "active_collection": publication.active_collection,
                        "noop": publication.noop,
                    },
                )
            execution = _execution_result(publication.storage)
            execution["noop"] = synced.noop
            execution["discovery"] = synced.discovery.to_mapping()
            result["execution"] = execution
            result["mode"] = "noop" if publication.noop else "incremental"
            if not publication.noop:
                result["publication"] = {
                    "alias": self.store.settings.collection,
                    "previous_collection": publication.previous_collection,
                    "active_collection": publication.active_collection,
                    "retained_previous_generation": True,
                    "copied_records": publication.copied_records,
                    "copy_duration_ms": publication.copy_duration_ms,
                }
            result["previous_indexed_revision"] = result.pop("indexed_revision")
            result["previous_currentness"] = result.pop("currentness")
            return result

        self.store.validate_schema(require_vectors=self.store.embedding_provider is not None)
        previous_revision = observation.indexed_revision
        previous_currentness = observation.currentness
        indexed = self.runtime.indexer.index(self.runtime.workspace)
        publication = self.manager.rebuild(indexed)
        result["execution"] = _execution_result(publication.storage)
        result["publication"] = {
            "alias": self.store.settings.collection,
            "previous_collection": publication.previous_collection,
            "active_collection": publication.active_collection,
            "retained_previous_generation": True,
        }
        result["mode"] = "rebuild"
        result["previous_indexed_revision"] = previous_revision
        result["previous_currentness"] = previous_currentness
        result["reason"] = "explicit_rebuild"
        return result

    def _store_for_collection(self, collection: str) -> SolrIndexStore:
        settings = replace(self.store.settings, collection=collection)
        store = SolrIndexStore(
            UrllibSolrTransport(settings),
            settings,
            embedding_provider=self.store.embedding_provider,
            document_embedding_cache=self.store.document_embedding_cache,
            embedding_deployment=self.store.embedding_deployment,
            clock=self.store.clock,
            timer=self.store.timer,
        )
        return bind_indexing_contract_store(store, self.runtime.indexer)


class RepositoryIndexApplicationService:
    def __init__(self, repositories: RepositoryApplicationService, *, backend: str = "solr",
                 backend_settings: Mapping[str, object] | None = None,
                 retrieval: RetrievalConfig | None = None,
                 providers: EmbeddingProviderRegistry | None = None,
                 reconciliation: ReconciliationSettings | None = None) -> None:
        self.repositories = repositories
        self.backend = backend
        self.backend_settings = dict(backend_settings or {})
        self.retrieval = retrieval
        self.providers = providers
        self.reconciliation = reconciliation or ReconciliationSettings()

    def run(
        self, operation: str, reference: str, *, branch: str | None = None, revision: str | None = None,
    ) -> dict[str, object]:
        if operation not in {"plan", "status", "sync", "rebuild", "reconcile",
                             "graph-rebuild", "graph-status"}:
            raise ValueError("Unsupported indexing operation")
        if operation == "reconcile" and self.backend == "sqlite":
            raise KnowledgeSearchError("SQLite uses explicit rebuild and sync",
                                       category="unsupported_capability")
        if operation in {"graph-rebuild", "graph-status"} and self.backend != "solr":
            raise KnowledgeSearchError("graph capability requires SolrCloud",
                                       category="unsupported_capability")
        capabilities = indexing_capabilities(self.backend)
        if operation == "sync" and not capabilities.incremental:
            raise KnowledgeSearchError("Incremental indexing unavailable",
                                       category="incremental_unsupported")
        if operation == "rebuild" and not capabilities.rebuild:
            raise KnowledgeSearchError("Rebuild unavailable", category="unsupported_backend")
        registered = self.repositories.inspect(reference)
        if branch is not None and normalize_sync_branch(branch) != registered.sync_branch:
            raise RepositoryRegistryError("branch_not_authorized", "The selected branch is not authorized for sync")
        scoped = registered.sync_branch is not None
        if revision is not None:
            if not scoped:
                raise RepositoryRegistryError(
                    "branch_not_authorized", "Authorize a sync branch before pinning a registered revision",
                )
            validate_sync_revision(revision)
        if scoped and operation not in {"plan", "status", "sync", "rebuild"}:
            raise RepositoryRegistryError(
                "unsupported_branch_operation", "Use plan, status, sync or explicit rebuild for an authorized branch",
            )
        request = registered.source_request()
        scope_facts: dict[str, object] = (
            {} if registered.sync_branch is None
            else {"selected_ref": f"refs/heads/{registered.sync_branch}"}
        )
        with ExitStack() as stack:
            try:
                if scoped:
                    materialization = self.repositories.materialize_branch(registered, revision=revision)
                elif registered.provider == "git":
                    materialization = self.repositories.git.materialize(request, refresh=False)
                else:
                    materialization = LocalWorkspaceSourceProvider().materialize(request)
                source = stack.enter_context(materialization)
            except RepositoryRegistryError:
                raise
            except (OSError, ValueError) as exc:
                raise RepositoryRegistryError(
                    "materialization_failure", "Registered source could not be materialized",
                ) from exc
            context = build_index_context(
                workspace=source.workspace, repository=source.repository, branch=source.branch,
                revision=source.revision, backend=self.backend, backend_settings=self.backend_settings,
                retrieval=self.retrieval, providers=self.providers,
                source_scope=registered.source,
                branch_scoped=scoped,
            )
            scope_facts["extraction_runtime"] = context.runtime.extraction_manifest()
            if operation == "reconcile":
                from fetchcore.application.reconciliation import reconcile_index_context
                return {
                    **scope_facts,
                    "repository": source.repository, "provider": source.provider,
                    "source_ref": source.source_ref, "target_revision": source.revision,
                    **reconcile_index_context(context, self.reconciliation),
                }
            if context.driver is not None:
                driver_result = {
                    **scope_facts,
                    "repository": source.repository, "provider": source.provider,
                    "source": registered.source, "source_ref": source.source_ref,
                    "branch": source.branch, "registered_revision": registered.revision,
                    "target_revision": source.revision,
                    "retrieval_mode": context.retrieval_mode,
                    **context.driver.run(operation),
                }
                return _branch_publication_facts(driver_result) if scoped else driver_result
            store = bind_indexing_contract_store(
                cast(SolrIndexStore, context.store), context.runtime.indexer,
            )
            context = IndexContext(
                context.workspace,
                context.backend,
                context.runtime,
                store,
                context.retrieval,
            )
            if scoped and operation in {"sync", "rebuild"}:
                from fetchcore.application.reconciliation import _resource_lock
                stack.enter_context(_resource_lock(context))
            observation = _observe(context, verify_workspace=True) if operation == "status" else _observe(context)
            result: dict[str, object] = {
                **scope_facts,
                "repository": source.repository, "provider": source.provider,
                "source": registered.source, "source_ref": source.source_ref,
                "branch": source.branch, "registered_revision": registered.revision,
                "target_revision": source.revision, "indexed_revision": observation.indexed_revision,
                "mode": observation.mode, "currentness": observation.currentness,
                "reason": observation.reason,
                "schema_compatible": observation.schema_compatible,
                "projection_compatible": observation.projection_compatible,
                "incremental_possible": observation.mode in {"incremental", "noop"},
                "indexing_fingerprint": context.runtime.fingerprint,
                "projection_fingerprint": store.projection_fingerprint,
                "snapshot_indexing_fingerprint": observation.snapshot_indexing_fingerprint,
                "snapshot_projection_fingerprint": observation.snapshot_projection_fingerprint,
                "retrieval_mode": self.retrieval.mode if self.retrieval else "lexical",
            }
            if operation == "status":
                if observation.discovery is not None:
                    result["discovery"] = observation.discovery
                return result
            if operation == "plan":
                if observation.mode != "rebuild_required":
                    preview = dry_run_repository_index(store, context.runtime)
                    # Canonical comparison can prove no-op for already-indexed dirty
                    # content, or require a wider scan than the cheap status observed.
                    result["reason"] = preview["reason"]
                    if preview["mode"] == "full_rebuild":
                        initial = preview.get("snapshot_error") == "snapshot_missing"
                        result["mode"] = "initial" if initial else "rebuild_required"
                        result["currentness"] = "absent" if initial else "incompatible"
                        result["incremental_possible"] = False
                    else:
                        result["mode"] = "noop" if preview["noop"] else "incremental"
                        result["currentness"] = (
                            "current" if preview["noop"] else
                            "unknown" if source.revision is None or preview["reason"] == "unsafe_snapshot"
                            else "stale"
                        )
                    # Only expose runtime-proven quantities. Full-scan path counts are
                    # discovery placeholders, not measured changed/deleted file counts.
                    for key in ("planned_mutations", "discovery", "indexing_telemetry",
                                "stage_timings_ms"):
                        if key in preview:
                            result[key] = preview[key]
                    mutations = result.get("planned_mutations")
                    if observation.mode == "initial" and isinstance(mutations, dict):
                        # An absent snapshot does not prove that no orphan records exist.
                        result["planned_mutations"] = {
                            **mutations, "deleted": None, "previous_document_count": None,
                        }
                    discovery = result.get("discovery")
                    if isinstance(discovery, dict) and discovery.get("mode") == "full-scan":
                        result["discovery"] = {
                            k: v for k, v in discovery.items()
                            if k not in {"changed_paths", "removed_paths", "targeted_paths",
                                         "changed_path_values", "removed_path_values"}
                        }
                    # Timing measurements cannot be deterministic planning facts.
                    telemetry = result.get("indexing_telemetry")
                    if isinstance(telemetry, dict):
                        result["indexing_telemetry"] = {
                            k: v for k, v in telemetry.items()
                            if not k.endswith("_ms") and "throughput" not in k
                        }
                return result
            if operation == "sync":
                if observation.mode == "initial":
                    raise KnowledgeSearchError("Index absent; call index rebuild explicitly",
                                               category="snapshot_missing")
                if observation.mode == "rebuild_required":
                    raise KnowledgeSearchError(
                        "Explicit rebuild required: " + observation.reason,
                        category="rebuild_required",
                    )
                synced = TargetedGitAwareSolrSynchronizer(
                    store, context.runtime.indexer, allow_rebuild=False,
                ).sync(context.workspace)
                outcome = _execution_result(synced.storage)
                outcome["noop"] = synced.noop
                outcome["discovery"] = synced.discovery.to_mapping()
                if synced.stage_timings_ms is not None:
                    outcome["stage_timings_ms"] = IndexStageTelemetry.from_mapping(
                        synced.stage_timings_ms,
                    ).to_mapping()
            else:
                # Validate live schema even for explicit rebuild; never repair it here.
                store.validate_schema(require_vectors=context.require_vectors)
                started = time.monotonic()
                indexed = context.runtime.indexer.index(context.workspace)
                canonical_full_index_ms = elapsed_ms(started, time.monotonic())
                started = time.monotonic()
                persisted = store.full_rebuild(indexed)
                persistence_call_ms = elapsed_ms(started, time.monotonic())
                outcome = _execution_result(persisted)
                outcome["stage_timings_ms"] = IndexStageTelemetry(
                    canonical_full_index_ms=canonical_full_index_ms,
                    persistence_call_ms=persistence_call_ms,
                ).to_mapping()
            result["execution"] = outcome
            result["mode"] = "rebuild" if operation == "rebuild" else (
                "noop" if outcome.get("noop") else "incremental"
            )
            # Pre-execution observations are retained explicitly; status is a separate read.
            result["previous_indexed_revision"] = result.pop("indexed_revision")
            result["previous_currentness"] = result.pop("currentness")
            result["reason"] = "explicit_rebuild" if operation == "rebuild" else observation.reason
            return _branch_publication_facts(result) if scoped else result
        raise AssertionError("indexing operation did not return a result")


def _branch_publication_facts(result: dict[str, object]) -> dict[str, object]:
    execution = result.get("execution")
    if isinstance(execution, dict):
        snapshot = execution.get("snapshot")
        if isinstance(snapshot, dict):
            published = snapshot.get("revision")
            result["published_revision"] = published
            if (result["mode"] == "incremental" and result.get("previous_indexed_revision") != published
                    and all(execution.get(key) == 0 for key in ("added", "updated", "deleted"))):
                result["reason"] = "revision_advanced"
    return result


def _execution_result(storage: SolrIndexSyncResult) -> dict[str, object]:
    """Translate persisted adapter output without exposing its native snapshot record."""
    snapshot = storage.snapshot
    result = storage.to_mapping()
    result["snapshot"] = {
        "repository": snapshot.repository, "branch": snapshot.branch,
        "revision": snapshot.revision, "document_count": snapshot.document_count,
        "corpus_checksum": snapshot.corpus_checksum,
        "semantic_corpus_digest": snapshot.semantic_corpus_digest,
        "projection_version": snapshot.projection_version,
        "indexed_at": snapshot.indexed_at, "status": snapshot.status,
        "projection_fingerprint": snapshot.projection_fingerprint,
        "indexing_fingerprint": snapshot_indexing_fingerprint(snapshot),
        "embedding_provider": snapshot.embedding_provider,
        "embedding_model": snapshot.embedding_model,
        "vector_dimensions": snapshot.vector_dimensions,
        "serializer_mode": snapshot.embedding_serializer_mode,
        "serializer_version": snapshot.embedding_serializer_version,
        "serializer_fingerprint": snapshot.embedding_serializer_fingerprint,
        **({"embedding_deployment": snapshot.embedding_deployment}
           if snapshot.embedding_deployment is not None else {}),
    }
    return result
