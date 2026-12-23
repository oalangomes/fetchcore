"""Solr snapshot persistence for the canonical indexing fingerprint."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import cast

from fetchcore.knowledge.semantic_digest import (
    SEMANTIC_CORPUS_DIGEST_FIELD, semantic_corpus_digest_v1,
)
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.retrieval.embedding import vector_snapshot_payload
from fetchcore.repository.index_fingerprint import indexing_contract_fingerprint
from fetchcore.repository.snapshot_dependencies import DependencyDecision, SnapshotDependencyContext
from fetchcore.repository.structure_lookup import structural_coverage_summary
from fetchcore.repository.indexing import RepositoryIndexer, RepositoryIndexResult
from fetchcore.adapters.retrieval.solr.backend import (
    SolrIndexSnapshot, SolrIndexStore, corpus_checksum,
)
from fetchcore.adapters.retrieval.solr.query import _term_filter


@dataclass(frozen=True)
class IndexContractSolrSnapshot(SolrIndexSnapshot):
    """Snapshot carrying the canonical indexing contract in stored payload."""

    indexing_fingerprint: str | None = None
    structural_coverage: str | None = None
    indexing_dependencies: str | None = None

    def _snapshot_metadata(self) -> dict[str, object]:
        return {**super()._snapshot_metadata(), "indexing_fingerprint": self.indexing_fingerprint,
                "structural_coverage": self.structural_coverage,
                **({"indexing_dependencies": self.indexing_dependencies}
                   if self.indexing_dependencies is not None else {})}

    def to_mapping(self) -> dict[str, object]:
        """Return a stable mapping representation of the index-contract snapshot."""
        payload = super().to_solr()
        payload.pop("canonical_payload", None)
        if self.embedding_deployment is not None:
            payload["embedding_deployment"] = self.embedding_deployment
        if self.semantic_corpus_digest is not None:
            payload[SEMANTIC_CORPUS_DIGEST_FIELD] = self.semantic_corpus_digest
        payload["indexing_fingerprint"] = self.indexing_fingerprint
        payload["structural_coverage"] = self.structural_coverage
        return payload

    @classmethod
    def from_solr(cls, value: Mapping[str, object]) -> IndexContractSolrSnapshot:
        """Rebuild an index-contract snapshot from persisted Solr state."""
        base = SolrIndexSnapshot.from_solr(value)
        decoded = vector_snapshot_payload(value.get("canonical_payload"))
        fingerprint = decoded.get("indexing_fingerprint")
        coverage = decoded.get("structural_coverage")
        dependencies = decoded.get("indexing_dependencies")
        if coverage is not None and not isinstance(coverage, str):
            raise KnowledgeSearchError("Solr structural coverage is invalid",
                                       category="response_parsing_failure")
        return cls(
            embedding_deployment=base.embedding_deployment,
            repository=base.repository,
            branch=base.branch,
            revision=base.revision,
            corpus_checksum=base.corpus_checksum,
            semantic_corpus_digest=base.semantic_corpus_digest,
            document_count=base.document_count,
            projection_version=base.projection_version,
            indexed_at=base.indexed_at,
            status=base.status,
            embedding_provider=base.embedding_provider,
            embedding_model=base.embedding_model,
            vector_dimensions=base.vector_dimensions,
            embedding_serializer_mode=base.embedding_serializer_mode,
            embedding_serializer_version=base.embedding_serializer_version,
            embedding_serializer_fingerprint=base.embedding_serializer_fingerprint,
            projection_fingerprint=base.projection_fingerprint,
            indexing_fingerprint=None if fingerprint is None else str(fingerprint),
            structural_coverage=coverage,
            indexing_dependencies=(dependencies if isinstance(dependencies, str)
                                   else "" if "indexing_dependencies" in decoded else None),
        )


class IndexContractSolrIndexStore(SolrIndexStore):
    """Solr store variant that reads/writes the indexing fingerprint atomically."""

    indexing_fingerprint: str | None = None
    dependencies: SnapshotDependencyContext | None = None

    def load_snapshot(self, repository: str) -> IndexContractSolrSnapshot:
        """Load and validate the active repository snapshot and indexing contract."""
        if not repository.strip():
            raise KnowledgeSearchError(
                "Solr snapshot lookup requires a repository identity",
                category="schema_mismatch",
            )
        filters = ["record_kind:snapshot", _term_filter("repository", repository)]
        response = self._select(
            {"q": "*:*", "fq": filters, "rows": 2, "fl": "*", "sort": "id asc"}
        )
        docs = response["docs"]
        if not docs:
            raise KnowledgeSearchError(
                "Solr has no active index snapshot",
                category="snapshot_missing",
                metadata={"repository": repository},
            )
        if len(docs) != 1:
            raise KnowledgeSearchError(
                "Solr repository scope does not select exactly one snapshot",
                category="repository_resource_collision",
                metadata={"repository": repository, "snapshot_count": len(docs)},
            )
        snapshot = IndexContractSolrSnapshot.from_solr(docs[0])
        self._ensure_snapshot_compatible(snapshot)
        if snapshot.status != "ready":
            raise KnowledgeSearchError(
                "Solr snapshot is not ready",
                category="index_stale",
                metadata={"snapshot_status": snapshot.status},
            )
        return snapshot

    def _snapshot(self, result: RepositoryIndexResult) -> IndexContractSolrSnapshot:
        identity = self._embedding_snapshot_identity()
        snapshot = IndexContractSolrSnapshot(
            embedding_deployment=self.embedding_deployment,
            repository=result.repository,
            branch=result.branch,
            revision=result.revision,
            corpus_checksum=corpus_checksum(result.documents),
            semantic_corpus_digest=semantic_corpus_digest_v1(result.documents),
            document_count=len(result.documents),
            projection_version=self.settings.projection_version,
            indexed_at=self.clock(),
            status="ready",
            embedding_provider=None if identity is None else identity.provider,
            embedding_model=None if identity is None else identity.model,
            vector_dimensions=None if identity is None else identity.dimensions,
            embedding_serializer_mode=None if identity is None else identity.serializer_mode,
            embedding_serializer_version=(
                None if identity is None else identity.serializer_version
            ),
            embedding_serializer_fingerprint=(
                None if identity is None else identity.serializer_fingerprint
            ),
            projection_fingerprint=self.projection_fingerprint,
            indexing_fingerprint=self.indexing_fingerprint,
            structural_coverage=structural_coverage_summary(result.documents),
        )
        if self.dependencies is None:
            return snapshot
        return replace(snapshot, indexing_dependencies=self.dependencies.encode(snapshot, result))


def bind_indexing_contract_store(
    store: SolrIndexStore,
    indexer: RepositoryIndexer,
) -> SolrIndexStore:
    """Bind the current canonical indexing contract to a Solr store."""

    if not isinstance(store, SolrIndexStore):
        return store
    fingerprint = indexing_contract_fingerprint(indexer)
    dependencies = (SnapshotDependencyContext.from_indexer(indexer)
                    if store.settings.deployment_mode == "solrcloud" else None)
    if isinstance(store, IndexContractSolrIndexStore):
        store.indexing_fingerprint = fingerprint
        store.dependencies = dependencies
        return store
    bound = IndexContractSolrIndexStore(
        store.transport,
        store.settings,
        embedding_provider=store.embedding_provider,
        embedding_deployment=store.embedding_deployment,
        document_embedding_cache=store.document_embedding_cache,
        clock=store.clock,
        timer=store.timer,
    )
    bound.indexing_fingerprint = fingerprint
    bound.dependencies = dependencies
    return bound


def solr_indexing_decision(
    snapshot: SolrIndexSnapshot, store: SolrIndexStore, indexer: RepositoryIndexer, expected: str,
    *, require_manifest: bool = False,
) -> DependencyDecision:
    if getattr(getattr(store, "settings", None), "deployment_mode", None) == "solrcloud":
        dependencies = getattr(store, "dependencies", None) or SnapshotDependencyContext.from_indexer(indexer)
        return dependencies.check(snapshot, expected, require_manifest=require_manifest)
    return DependencyDecision("exact" if snapshot_indexing_fingerprint(snapshot) == expected
                              else "indexing_contract_changed")


def snapshot_indexing_fingerprint(snapshot: SolrIndexSnapshot) -> str | None:
    """Return the persisted indexing fingerprint when the snapshot provides one."""
    return cast(str | None, getattr(snapshot, "indexing_fingerprint", None))


def snapshot_mapping(snapshot: SolrIndexSnapshot) -> dict[str, object]:
    """Return a stable mapping for any supported Solr snapshot contract."""
    if isinstance(snapshot, IndexContractSolrSnapshot):
        return snapshot.to_mapping()
    return snapshot.to_solr()

# Historical public class paths are retained for serialized Python consumers.
IndexContractSolrSnapshot.__module__ = "fetchcore.repository.index_contract"
IndexContractSolrIndexStore.__module__ = "fetchcore.repository.index_contract"
