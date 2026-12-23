"""Read-only, backend-neutral composition of existing operational observations.

A healthy process is not evidence that a repository snapshot is current, and
readiness is never a judgement of retrieval quality or consumer satisfaction.
This module does not write, index, migrate, or implicitly repair projections.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, TYPE_CHECKING, cast

from fetchcore.retrieval.contracts import KnowledgeSearchError, require_snapshot_branch
from fetchcore.retrieval.config import EmbeddingConfig

if TYPE_CHECKING:
    from fetchcore.application.runtime_inspection import RuntimeInspectionService

ReadinessState = Literal[
    "ready", "absent", "stale", "incompatible", "unavailable",
    "unsupported", "unknown", "not_required",
]
_REQUIRED_CHECKS = frozenset((
    "service", "schema", "snapshot", "currentness",
    "indexing_fingerprint", "embedding", "retrieval",
))

@dataclass(frozen=True)
class ReadinessFact:
    state: ReadinessState
    category: str | None = None

    def to_mapping(self) -> dict[str, str]:
        data: dict[str, str] = {"state": self.state}
        if self.category is not None:
            data["category"] = self.category
        return data


@dataclass(frozen=True)
class ReadinessReport:
    backend: str
    repository: str | None
    requested_revision: str | None
    indexed_revision: str | None
    mode: str
    checks: dict[str, ReadinessFact]
    fingerprints: dict[str, str | None]
    observations: dict[str, object] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        return (
            _REQUIRED_CHECKS <= self.checks.keys()
            and all(f.state in {"ready", "not_required"} for f in self.checks.values())
        )

    def to_mapping(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "status": "ready" if self.ready else "not_ready",
            "ready": self.ready,
            "backend": self.backend,
            "repository": self.repository,
            "requested_revision": self.requested_revision,
            "indexed_revision": self.indexed_revision,
            "mode": self.mode,
            "checks": {key: value.to_mapping() for key, value in sorted(self.checks.items())},
            "fingerprints": dict(sorted(self.fingerprints.items())),
            "observations": self.observations,
        }


def _category(exc: Exception) -> str:
    value = getattr(exc, "category", None)
    return value if isinstance(value, str) and value else "inspection_failed"


def _failed(category: str) -> ReadinessFact:
    if category in {"unsupported_backend", "unsupported_capability", "incremental_unsupported"}:
        return ReadinessFact("unsupported", category)
    if category in {"snapshot_missing", "index_missing", "collection_missing"}:
        return ReadinessFact("absent", category)
    if category in {"index_stale", "snapshot_revision_mismatch"}:
        return ReadinessFact("stale", category)
    if category in {"schema_mismatch", "rebuild_required", "indexing_contract_changed",
                    "repository_binding_mismatch"}:
        return ReadinessFact("incompatible", category)
    if category in {"unavailable", "timeout", "connection_failure", "embedding_failed"}:
        return ReadinessFact("unavailable", category)
    return ReadinessFact("unknown", category)


def _from_doctor(status: str, category: str | None) -> ReadinessFact:
    if status == "ok":
        return ReadinessFact("ready")
    if status == "not_required":
        return ReadinessFact("not_required")
    if status == "failed":
        return _failed(category or "inspection_failed")
    return ReadinessFact("unknown", category)


def inspect_readiness(inspector: RuntimeInspectionService) -> ReadinessReport:
    """Inspect explicit configured repository/mode without writes or search.

    Versioned facts are derived from doctor, persisted snapshots, and existing
    registered-index status semantics. Unsupported checks remain unknown rather
    than being invented from HTTP process liveness.
    """
    config = inspector.config
    mode = (config.retrieval.mode if config.retrieval is not None else
            "dense" if config.backend == "qdrant-vector" else "lexical")
    report = inspector.doctor()
    doctor = {c.name: c for c in report.checks}
    def check(name: str) -> ReadinessFact:
        item = doctor.get(name)
        return (_from_doctor(item.status, item.category) if item is not None
                else ReadinessFact("unknown", "not_checked"))
    connectivity = check("backend_connectivity")
    schema = check("schema_compatibility")
    translation = check("retrieval_compatibility")
    if translation.state == "unknown" and config.retrieval is None:
        # No explicit policy: the backend's normal default mode applies.
        translation = check("backend_resolution")
    checks = {
        "service": connectivity,
        "schema": schema,
        "snapshot": ReadinessFact("unknown", "not_checked"),
        "currentness": ReadinessFact("unknown", "not_checked"),
        "indexing_fingerprint": ReadinessFact("unknown", "not_checked"),
        "embedding": (ReadinessFact("not_required") if mode == "lexical"
                      else check("embedding_provider")),
        "retrieval": translation,
    }
    fingerprints: dict[str, str | None] = {}
    indexed_revision: str | None = None
    observations: dict[str, object] = {}

    if config.repository is None:
        checks["snapshot"] = ReadinessFact("unknown", "repository_unbound")
        checks["currentness"] = ReadinessFact("unknown", "repository_unbound")
        checks["indexing_fingerprint"] = ReadinessFact("unknown", "repository_unbound")
        return ReadinessReport(
            config.backend, config.repository, config.revision, None,
            mode, checks, fingerprints,
        )

    if config.backend == "sqlite":
        return _inspect_sqlite(inspector, mode, checks)

    if (connectivity.state != "ready"
            or schema.state in {"incompatible", "unavailable", "absent"}
            or (mode in {"dense", "hybrid"} and checks["embedding"].state != "ready")):
        checks["snapshot"] = ReadinessFact("unknown", "probe_blocked")
        return ReadinessReport(
            config.backend, config.repository, config.revision, None,
            mode, checks, fingerprints,
        )

    # Local scanning has no persisted repository snapshot.
    if config.backend == "local-semantic":
        checks["snapshot"] = ReadinessFact("not_required")
        checks["currentness"] = ReadinessFact("not_required")
        checks["indexing_fingerprint"] = ReadinessFact("not_required")
        return ReadinessReport(
            config.backend, config.repository, config.revision, None,
            mode, checks, fingerprints,
        )

    try:
        from fetchcore.adapters.retrieval.solr.backend import (
            SolrIndexStore, SolrIndexSnapshot, SolrSettings, UrllibSolrTransport,
            SOLR_VECTOR_DIMENSIONS,
        )
        from fetchcore.adapters.retrieval.opensearch.backend import (
            OpenSearchIndexStore, OpenSearchIndexSnapshot, OpenSearchSettings,
            UrllibOpenSearchTransport, OPENSEARCH_VECTOR_DIMENSIONS,
        )
        from fetchcore.adapters.retrieval.qdrant.backend import (
            QdrantVectorIndexStore, QdrantVectorSettings, QdrantVectorSnapshot,
            UrllibQdrantTransport,
        )
        provider = None
        embedding_deployment = None
        if mode in {"dense", "hybrid"}:
            selected = (
                config.retrieval.dense.embedding
                if config.retrieval is not None
                else EmbeddingConfig(
                    model=str(config.backend_settings.get("embedding_model", EmbeddingConfig.model)),
                )
            )
            if config.backend in {"solr", "opensearch"}:
                expected_dimensions = (
                    SOLR_VECTOR_DIMENSIONS if config.backend == "solr"
                    else OPENSEARCH_VECTOR_DIMENSIONS
                )
                if selected.dimensions not in {None, expected_dimensions}:
                    checks["embedding"] = ReadinessFact(
                        "incompatible", "vector_dimensions_mismatch"
                    )
                    checks["snapshot"] = ReadinessFact("unknown", "probe_blocked")
                    return ReadinessReport(
                        config.backend, config.repository, config.revision, None,
                        mode, checks, fingerprints,
                    )
            provider = inspector.providers.create(
                selected, backend_id=config.backend, backend_name=config.backend,
            )
            embedding_deployment = selected.vector_deployment
        store: SolrIndexStore | OpenSearchIndexStore | QdrantVectorIndexStore
        if config.backend == "solr":
            # Read the canonical indexing fingerprint from the bound store.
            # The legacy SolrIndexSnapshot silently discards the canonical payload.
            from fetchcore.application.indexing import build_index_context
            from fetchcore.application.index_operations import repository_index_status
            from fetchcore.adapters.retrieval.solr.index_contract import (
                bind_indexing_contract_store, snapshot_indexing_fingerprint,
            )
            index = build_index_context(
                workspace=config.workspace, repository=config.repository,
                branch=None, revision=config.revision, backend="solr",
                backend_settings=dict(config.backend_settings),
            )
            if provider is None:
                store = bind_indexing_contract_store(cast(SolrIndexStore, index.store), index.runtime.indexer)
            else:
                settings = SolrSettings.from_mapping(dict(config.backend_settings))
                vector_store = SolrIndexStore(
                    UrllibSolrTransport(settings), settings, embedding_provider=provider,
                    embedding_deployment=embedding_deployment,
                )
                store = bind_indexing_contract_store(vector_store, index.runtime.indexer)
        elif config.backend == "opensearch":
            os_settings = OpenSearchSettings.from_mapping(dict(config.backend_settings))
            store = OpenSearchIndexStore(
                UrllibOpenSearchTransport(os_settings), os_settings,
                clock=lambda: "", embedding_provider=provider,
                embedding_deployment=embedding_deployment,
            )
        elif config.backend == "qdrant-vector" and provider is not None:
            q_settings = QdrantVectorSettings.from_mapping(dict(config.backend_settings))
            store = QdrantVectorIndexStore(
                UrllibQdrantTransport(q_settings), q_settings, provider, clock=lambda: "",
                embedding_deployment=embedding_deployment,
            )
        else:
            checks["snapshot"] = ReadinessFact("unsupported", "unsupported_backend")
            return ReadinessReport(
                config.backend, config.repository, config.revision, None,
                mode, checks, fingerprints,
            )
        snapshot = store.load_snapshot(config.repository)
        if snapshot.repository != config.repository:
            raise KnowledgeSearchError(
                "persisted snapshot repository does not match serving binding",
                category="repository_binding_mismatch",
            )
        indexed_revision = snapshot.revision
        if config.branch is not None:
            observations["branch"] = {"requested": config.branch, "indexed": snapshot.branch}
            require_snapshot_branch(config.branch, snapshot.branch)
        fingerprints["projection"] = snapshot.projection_fingerprint
        fingerprints["embedding_serializer"] = snapshot.embedding_serializer_fingerprint if hasattr(
            snapshot, "embedding_serializer_fingerprint"
        ) else getattr(snapshot, "serializer_fingerprint", None)
        if config.backend == "solr":
            # The runtime branch always composes a Solr-backed, contract-bound store.
            solr_store = cast(SolrIndexStore, store)
            solr_snapshot = cast(SolrIndexSnapshot, snapshot)
            status = repository_index_status(solr_store, index.runtime)
            discovery = status.get("discovery")
            observed_currentness: dict[str, object] = {}
            if isinstance(discovery, dict):
                observed_currentness = {
                    key: discovery[key] for key in (
                        "mode", "reason", "changed_paths", "removed_paths",
                        "targeted_paths", "changed_path_values", "removed_path_values",
                        "path_sample_limit", "path_samples_truncated",
                    ) if key in discovery
                }
            observed_currentness["status_reason"] = status.get("reason")
            observations["currentness"] = observed_currentness
            expected = index.runtime.fingerprint
            actual = snapshot_indexing_fingerprint(solr_snapshot)
            fingerprints["indexing"] = actual
            fingerprints["expected_indexing"] = expected
            checks["indexing_fingerprint"] = (
                ReadinessFact("ready") if actual == expected or status["reason"] == "unused_csharp_extractor"
                else ReadinessFact("incompatible", "indexing_contract_changed")
            )
            if status["state"] == "rebuild_required":
                checks["indexing_fingerprint"] = ReadinessFact(
                    "incompatible", str(status.get("reason", "rebuild_required")),
                )
            if config.revision is not None and snapshot.revision != config.revision:
                checks["currentness"] = ReadinessFact("stale", "snapshot_revision_mismatch")
            elif status["state"] == "ready" and config.revision is not None:
                checks["currentness"] = ReadinessFact("ready")
            elif status["state"] == "changes_pending":
                checks["currentness"] = ReadinessFact("stale", "changes_pending")
            else:
                checks["currentness"] = ReadinessFact("unknown", "revision_unbound")
            if mode in {"dense", "hybrid"}:
                if not solr_store.embedding_snapshot_matches(solr_snapshot):
                    checks["embedding"] = ReadinessFact("incompatible", "embedding_identity_changed")
                elif provider is None:
                    checks["embedding"] = ReadinessFact("unavailable", "embedding_provider_missing")
                else:
                    # A provider object alone is not a live provider. A bounded explicit
                    # readiness check verifies reachability and live vector dimensions.
                    from fetchcore.retrieval.embedding import validate_vector_dimensions
                    dimensions = validate_vector_dimensions(provider.embed(("fetchcore readiness",)))
                    checks["embedding"] = (
                        ReadinessFact("ready") if dimensions == SOLR_VECTOR_DIMENSIONS
                        else ReadinessFact("incompatible", "vector_dimensions_mismatch")
                    )
        elif config.backend == "opensearch":
            from fetchcore.application.index_operations import prepare_repository_index_runtime
            from fetchcore.adapters.retrieval.opensearch.operational import OpenSearchOperationalIndex
            os_store = cast(OpenSearchIndexStore, store)
            os_snapshot = cast(OpenSearchIndexSnapshot, snapshot)
            runtime = prepare_repository_index_runtime(
                config.workspace, repository=config.repository, branch=None,
                revision=config.revision,
            )
            observation = OpenSearchOperationalIndex(os_store, runtime).observe()
            checks["schema"] = (
                ReadinessFact("ready") if observation.schema_compatible
                else ReadinessFact("incompatible", "schema_mismatch")
            )
            fingerprints["indexing"] = os_snapshot.indexing_fingerprint
            fingerprints["expected_indexing"] = runtime.fingerprint
            checks["indexing_fingerprint"] = (
                ReadinessFact("ready")
                if os_snapshot.indexing_fingerprint == runtime.fingerprint
                else ReadinessFact("incompatible", "indexing_contract_changed")
            )
            checks["currentness"] = ReadinessFact(
                "ready" if observation.currentness == "current" else cast(ReadinessState, observation.currentness),
                None if observation.currentness == "current" else observation.reason,
            )
            if mode in {"dense", "hybrid"}:
                if not os_store.embedding_snapshot_matches(os_snapshot):
                    checks["embedding"] = ReadinessFact("incompatible", "embedding_identity_changed")
                elif provider is None:
                    checks["embedding"] = ReadinessFact("unavailable", "embedding_provider_missing")
                else:
                    from fetchcore.retrieval.embedding import validate_vector_dimensions
                    dimensions = validate_vector_dimensions(provider.embed(("fetchcore readiness",)))
                    checks["embedding"] = (
                        ReadinessFact("ready") if dimensions == OPENSEARCH_VECTOR_DIMENSIONS
                        else ReadinessFact("incompatible", "vector_dimensions_mismatch")
                    )
        else:
            from fetchcore.application.index_operations import prepare_repository_index_runtime
            from fetchcore.adapters.retrieval.qdrant.operational import QdrantOperationalIndex
            from fetchcore.retrieval.embedding import validate_vector_dimensions
            q_store = cast(QdrantVectorIndexStore, store)
            q_snapshot = cast(QdrantVectorSnapshot, snapshot)
            runtime = prepare_repository_index_runtime(
                config.workspace, repository=config.repository, branch=None,
                revision=config.revision,
            )
            q_observation = QdrantOperationalIndex(q_store, runtime).observe()
            checks["schema"] = (
                ReadinessFact("ready") if q_observation.schema_compatible
                else ReadinessFact("incompatible", "schema_mismatch")
            )
            fingerprints["indexing"] = q_snapshot.indexing_fingerprint
            fingerprints["expected_indexing"] = runtime.fingerprint
            checks["indexing_fingerprint"] = (
                ReadinessFact("ready")
                if q_snapshot.indexing_fingerprint == runtime.fingerprint
                else ReadinessFact("incompatible", "indexing_contract_changed")
            )
            checks["currentness"] = ReadinessFact(
                "ready" if q_observation.currentness == "current"
                else cast(ReadinessState, q_observation.currentness),
                None if q_observation.currentness == "current" else q_observation.reason,
            )
            if mode in {"dense", "hybrid"}:
                if selected.dimensions not in {None, q_snapshot.vector_dimensions}:
                    checks["embedding"] = ReadinessFact(
                        "incompatible", "vector_dimensions_mismatch",
                    )
                elif not q_store.embedding_snapshot_matches(q_snapshot):
                    checks["embedding"] = ReadinessFact(
                        "incompatible", "embedding_identity_changed",
                    )
                elif provider is None:
                    checks["embedding"] = ReadinessFact(
                        "unavailable", "embedding_provider_missing",
                    )
                else:
                    dimensions = validate_vector_dimensions(provider.embed(("fetchcore readiness",)))
                    checks["embedding"] = (
                        ReadinessFact("ready") if dimensions == q_snapshot.vector_dimensions
                        else ReadinessFact("incompatible", "vector_dimensions_mismatch")
                    )
        from fetchcore.application.index_store import (
            require_semantic_corpus_digest, validate_semantic_corpus,
        )

        digest = require_semantic_corpus_digest(
            snapshot.semantic_corpus_digest,
        )
        documents = store.load_documents(config.repository)
        if len(documents) != snapshot.document_count:
            raise KnowledgeSearchError("Persisted document count differs from the snapshot",
                                       category="index_stale")
        validate_semantic_corpus(snapshot, documents, required=True)
        observed = store.load_snapshot(config.repository)
        if (observed != snapshot
                or getattr(observed, "active_collection", None)
                != getattr(snapshot, "active_collection", None)):
            raise KnowledgeSearchError("Snapshot changed during readiness inspection",
                                       category="snapshot_revision_mismatch")
        observations["semantic_corpus_digest"] = digest
        checks["snapshot"] = ReadinessFact("ready")
    except (KnowledgeSearchError, OSError, ValueError) as exc:
        category = _category(exc)
        if isinstance(exc, KnowledgeSearchError):
            reason = exc.metadata.get("reason")
            if isinstance(reason, str) and reason.startswith("semantic_corpus_digest_"):
                observations["semantic_integrity_error"] = reason
        failure = _failed(category)
        if category in {"snapshot_missing", "index_missing"}:
            checks["snapshot"] = ReadinessFact("absent", "snapshot_missing")
            checks["currentness"] = ReadinessFact("absent", "snapshot_missing")
        elif category in {"schema_mismatch", "index_stale", "response_parsing_failure", "snapshot_branch_mismatch"}:
            checks["snapshot"] = ReadinessFact("incompatible", category)
        elif checks["snapshot"].state == "unknown":
            checks["snapshot"] = failure
        if category in {"embedding_failed", "timeout", "unavailable"} and mode != "lexical":
            checks["embedding"] = _failed(category)

    return ReadinessReport(
        config.backend, config.repository, config.revision, indexed_revision,
        mode, checks, fingerprints, observations,
    )


def _inspect_sqlite(
    inspector: RuntimeInspectionService, mode: str, checks: dict[str, ReadinessFact],
) -> ReadinessReport:
    from fetchcore.application.indexing import build_index_context

    config = inspector.config
    assert config.repository is not None
    fingerprints: dict[str, str | None] = {}
    observations: dict[str, object] = {}
    indexed_revision = None
    if checks["service"].state == "ready" and checks["retrieval"].state == "ready":
        try:
            context = build_index_context(
                workspace=config.workspace, repository=config.repository, branch=config.branch,
                revision=config.revision, backend=config.backend, backend_settings=dict(config.backend_settings),
                source_scope=config.source_scope, retrieval=config.retrieval, providers=inspector.providers,
            )
            assert context.driver is not None
            status = context.driver.run("status")
            reason = str(status["reason"])
            currentness = str(status["currentness"])
            snapshot = status.get("snapshot")
            fingerprints["expected_indexing"] = context.runtime.fingerprint
            if isinstance(snapshot, dict):
                indexed_revision = str(snapshot["revision"])
                fingerprints["projection"] = snapshot["projection_fingerprint"]
                fingerprints["indexing"] = snapshot["indexing_fingerprint"]
                observations["semantic_corpus_digest"] = snapshot["semantic_corpus_digest"]
                if "snapshot_generation" in snapshot:
                    observations["snapshot_generation"] = snapshot["snapshot_generation"]
                require_snapshot_branch(config.branch, snapshot.get("branch"))
                checks["snapshot"] = (
                    ReadinessFact("incompatible", reason) if currentness == "incompatible" else ReadinessFact("ready")
                )
                checks["indexing_fingerprint"] = ReadinessFact("ready")
            elif currentness == "absent":
                checks["snapshot"] = ReadinessFact("absent", reason)
            else:
                checks["snapshot"] = ReadinessFact("incompatible", reason)
                if reason == "rebuild_required":
                    checks["indexing_fingerprint"] = ReadinessFact("incompatible", reason)
            if status.get("indexing_compatible") is False:
                checks["indexing_fingerprint"] = ReadinessFact("incompatible", reason)
            if config.revision is not None and indexed_revision is not None and indexed_revision != config.revision:
                checks["currentness"] = ReadinessFact("stale", "snapshot_revision_mismatch")
            elif currentness == "current":
                checks["currentness"] = ReadinessFact("ready")
            else:
                checks["currentness"] = ReadinessFact(cast(ReadinessState, currentness), reason)
        except (KnowledgeSearchError, OSError, ValueError) as exc:
            checks["snapshot"] = _failed(_category(exc))
    return ReadinessReport(
        config.backend, config.repository, config.revision, indexed_revision,
        mode, checks, fingerprints, observations,
    )
