"""Small backend-neutral persistence boundary for operational indexing.

The application owns repository binding and canonical indexing. An adapter owns
schema validation, snapshots and projection writes. Retrieval semantics remain
outside this port.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from dataclasses import dataclass
from typing import Literal, Protocol

from fetchcore.projection import corpus_checksum
from fetchcore.knowledge.semantic_digest import (
    is_semantic_corpus_digest_v1,
    semantic_corpus_digest_v1,
)
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.repository.incremental import GitDeltaPlan, GitRepositoryChangeDetector
from fetchcore.repository.indexing import (
    KnowledgeDocument,
    RepositoryIndexer,
    RepositoryIndexResult,
)


class RepositoryIndexRuntimeView(Protocol):
    """Resolved canonical inputs an operational adapter may observe."""

    @property
    def workspace(self) -> Path: ...

    @property
    def repository(self) -> str: ...

    @property
    def branch(self) -> str | None: ...

    @property
    def revision(self) -> str | None: ...

    @property
    def indexer(self) -> RepositoryIndexer: ...

    @property
    def fingerprint(self) -> str: ...


class IndexSnapshot(Protocol):
    @property
    def repository(self) -> str: ...

    @property
    def branch(self) -> str | None: ...

    @property
    def revision(self) -> str: ...

    @property
    def corpus_checksum(self) -> str: ...

    @property
    def semantic_corpus_digest(self) -> str | None: ...

    @property
    def document_count(self) -> int: ...

    @property
    def projection_version(self) -> str: ...

    @property
    def projection_fingerprint(self) -> str | None: ...

    @property
    def status(self) -> str: ...


def branch_sync_problem(
    runtime: RepositoryIndexRuntimeView, snapshot: IndexSnapshot, discovery: GitDeltaPlan | None = None,
) -> str | None:
    """Require a scoped sync to keep branch identity and advance on proven Git history."""
    if not getattr(runtime, "branch_scoped", False):
        return None
    if snapshot.branch != runtime.branch:
        return "snapshot_branch_mismatch"
    if discovery is None:
        discovery = GitRepositoryChangeDetector().plan(
            runtime.workspace, previous_revision=snapshot.revision, current_revision=runtime.revision,
        )
    if discovery.mode != "git-delta":
        return discovery.reason or "branch_history_unverifiable"
    return None


def complete_corpus_observation(result: RepositoryIndexResult) -> bool:
    return result.changes.removal_detection_complete and result.telemetry.scan_traversal_complete


def read_semantic_corpus_digest(value: object) -> str | None:
    """Preserve the persisted identity for readers and explicit rebuilds."""
    if value is not None and not isinstance(value, str):
        raise ValueError("semantic corpus digest must be a versioned string")
    return value


def require_semantic_corpus_digest(value: object) -> str:
    if not is_semantic_corpus_digest_v1(value):
        raise KnowledgeSearchError(
            "Snapshot requires a supported semantic corpus digest",
            category="rebuild_required",
            metadata={"reason": "semantic_corpus_digest_missing" if value is None
                      else "semantic_corpus_digest_incompatible", "rebuild_required": True},
        )
    assert isinstance(value, str)
    return value


def validate_semantic_corpus(
    snapshot: IndexSnapshot, documents: tuple[KnowledgeDocument, ...], *,
    required: bool = False, category: str = "index_stale",
) -> None:
    """Validate already hydrated canonical records at a lifecycle boundary."""
    expected = snapshot.semantic_corpus_digest
    if expected is None and not required:
        return
    require_semantic_corpus_digest(expected)
    try:
        actual = semantic_corpus_digest_v1(documents)
    except (TypeError, ValueError) as exc:
        raise KnowledgeSearchError(
            "Persisted canonical facts cannot be hashed", category=category,
        ) from exc
    if actual != expected or any(document.repository != snapshot.repository for document in documents):
        raise KnowledgeSearchError(
            "Persisted canonical facts do not match the semantic corpus digest",
            category=category, metadata={"reason": "semantic_corpus_digest_mismatch"},
        )


def can_skip_publication(snapshot: IndexSnapshot, result: RepositoryIndexResult) -> bool:
    """Check the corpus as well as Git identity, which can label dirty observations."""
    changes = result.changes
    return (
        snapshot.repository == result.repository
        and snapshot.revision == result.revision
        and snapshot.branch == result.branch
        and snapshot.document_count == len(result.documents)
        and complete_corpus_observation(result)
        and not (changes.added or changes.updated or changes.removed)
        and snapshot.corpus_checksum == corpus_checksum(result.documents)
        and (snapshot.semantic_corpus_digest is None
             or snapshot.semantic_corpus_digest == semantic_corpus_digest_v1(result.documents))
    )


class IndexSyncResult(Protocol):
    def to_mapping(self) -> dict[str, object]: ...


StructuralSelector = Literal["name", "qualified_name", "identity", "incoming_identity", "source_ref"]
STRUCTURAL_SELECTOR_FIELDS: dict[StructuralSelector, str] = {
    "name": "structural_names",
    "qualified_name": "structural_qualified_names",
    "identity": "structural_identities",
    "incoming_identity": "structural_incoming_identities",
    "source_ref": "source_ref",
}


@dataclass(frozen=True)
class StructuralDocumentPage:
    """Bounded canonical candidates from an exact derived lookup field."""

    documents: tuple[KnowledgeDocument, ...]
    has_more: bool


def structural_candidate_matches(
    raw: Mapping[str, object], document: KnowledgeDocument,
    selector: StructuralSelector, value: str,
) -> bool:
    """Check stored exact keys against hydrated canonical evidence."""

    from fetchcore.repository.structure_lookup import structural_lookup_keys

    expected = structural_lookup_keys(document).to_mapping()
    for key, values in expected.items():
        observed = raw.get(key, [])
        if not isinstance(observed, list) or any(not isinstance(item, str) for item in observed):
            return False
        if not isinstance(values, list) or set(observed) != set(values):
            return False
    field = STRUCTURAL_SELECTOR_FIELDS[selector]
    if field == "source_ref":
        return document.source_ref == value
    selected = expected[field]
    return isinstance(selected, list) and value in selected


class OperationalIndexStore(Protocol):
    """Required storage operations; optional features stay in adapter capabilities."""

    projection_fingerprint: str

    def validate_schema(self, *, require_vectors: bool = False) -> None: ...

    def load_snapshot(self, repository: str) -> IndexSnapshot: ...

    def load_documents(self, repository: str) -> tuple[KnowledgeDocument, ...]: ...

    def lookup_structural_documents(
        self, repository: str, revision: str, *,
        selector: StructuralSelector, value: str, limit: int,
    ) -> StructuralDocumentPage: ...

    def load_structural_targets(
        self, repository: str, revision: str, identifiers: tuple[str, ...],
    ) -> tuple[KnowledgeDocument, ...]: ...

    def full_rebuild(self, result: RepositoryIndexResult) -> IndexSyncResult: ...

    def incremental_sync(self, result: RepositoryIndexResult) -> IndexSyncResult: ...


class OperationalIndexDriver(Protocol):
    """Adapter lifecycle after application source binding and materialization."""

    def run(self, operation: str) -> dict[str, object]: ...
