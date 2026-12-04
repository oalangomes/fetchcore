"""Physical Solr reconciliation for a dedicated standalone core.

The active core is never reset. A new core is built from a server-side configset,
validated, and atomically swapped into the stable name. The old core remains under
the staging name for operator recovery.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
import json
from xml.etree import ElementTree
from pathlib import Path
from uuid import uuid4

from fetchcore.adapters.retrieval.solr.backend import (
    SolrIndexStore, SolrSettings, UrllibSolrTransport,
)
from fetchcore.adapters.retrieval.solr.index_contract import (
    IndexContractSolrIndexStore, IndexContractSolrSnapshot,
)
from fetchcore.application.index_store import validate_semantic_corpus
from fetchcore.knowledge.semantic_digest import semantic_corpus_digest_v1
from fetchcore.operational.solr_runtime import (
    DeploymentMode, UrllibJsonClient, probe_solr_service,
)
from fetchcore.repository.indexing import RepositoryIndexResult, _diff_documents
from fetchcore.projection import corpus_checksum
from fetchcore.adapters.retrieval.solr.index_contract import snapshot_indexing_fingerprint
from fetchcore.retrieval.contracts import KnowledgeSearchError


@dataclass(frozen=True)
class SolrOwnership:
    total_records: int
    repository_records: int
    snapshot_records: int
    snapshot_signature: str | None = None


def _count(store: SolrIndexStore, query: str) -> int:
    payload = store.transport.get("select", {"q": query, "rows": 0, "wt": "json"})
    response = payload.get("response")
    count = response.get("numFound") if isinstance(response, dict) else None
    if (not isinstance(count, int) or isinstance(count, bool)
            or (isinstance(response, dict) and response.get("numFoundExact") is False)):
        raise KnowledgeSearchError("Solr ownership count is unavailable",
                                   category="ownership_unproven")
    return count


def inspect_ownership(store: SolrIndexStore, repository: str) -> SolrOwnership:
    """Prove a dedicated core contains only this repository and one snapshot."""
    from fetchcore.adapters.retrieval.solr.query import _term_filter

    total = _count(store, "*:*")
    matching = _count(store, _term_filter("repository", repository))
    snapshots = _count(store, "record_kind:snapshot")
    if matching != total or (total and snapshots != 1):
        raise KnowledgeSearchError(
            "Solr core ownership or snapshot identity is unproven",
            category="ownership_unproven",
            metadata={"total_records": total, "repository_records": matching,
                      "snapshot_records": snapshots},
        )
    signature: str | None = None
    if snapshots:
        raw = store.transport.get("select", {
            "q": "record_kind:snapshot", "rows": 2, "fl": "*", "wt": "json",
        })
        response = raw.get("response")
        docs = response.get("docs") if isinstance(response, dict) else None
        if (not isinstance(docs, list) or len(docs) != 1
                or not isinstance(docs[0], dict)
                or docs[0].get("repository") != repository):
            raise KnowledgeSearchError("Solr snapshot binding is unproven",
                                       category="ownership_unproven")
        snapshot = docs[0]
        if (snapshot.get("snapshot_status") != "ready"
                or snapshot.get("document_count") != total - 1
                or not isinstance(snapshot.get("snapshot_revision"), str)
                or not isinstance(snapshot.get("corpus_checksum"), str)):
            raise KnowledgeSearchError("Solr snapshot count or provenance is unproven",
                                       category="ownership_unproven")
        signature = sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()
    return SolrOwnership(total, matching, snapshots, signature)


def inspect_snapshot_identity(store: SolrIndexStore, repository: str) -> dict[str, object]:
    """Read raw persisted identity without accepting an incompatible snapshot."""
    from fetchcore.adapters.retrieval.solr.query import _term_filter

    payload = store.transport.get("select", {
        "q": "*:*", "fq": ["record_kind:snapshot", _term_filter("repository", repository)],
        "rows": 2, "fl": "*", "wt": "json",
    })
    response = payload.get("response")
    docs = response.get("docs") if isinstance(response, dict) else None
    if not isinstance(docs, list) or len(docs) != 1 or not isinstance(docs[0], dict):
        return {}
    snapshot = IndexContractSolrSnapshot.from_solr(docs[0])
    return {"indexed_revision": snapshot.revision,
            "semantic_corpus_digest": snapshot.semantic_corpus_digest,
            "snapshot_indexing_fingerprint": snapshot.indexing_fingerprint,
            "snapshot_projection_fingerprint": snapshot.projection_fingerprint}


def managed_schema(store: SolrIndexStore) -> bool:
    """Read the loaded core's schema filename; never infer from a mounted configset."""
    client = UrllibJsonClient()
    payload = client.request(
        "GET", f"{store.settings.url}/admin/cores",
        params={"action": "STATUS", "core": store.settings.collection,
                "indexInfo": "false", "wt": "json"},
        timeout=store.settings.timeout_seconds,
    )
    statuses = payload.get("status")
    core = statuses.get(store.settings.collection) if isinstance(statuses, dict) else None
    if not isinstance(core, dict) or not isinstance(core.get("schema"), str):
        raise KnowledgeSearchError("Solr core schema identity is unavailable",
                                   category="schema_mismatch")
    return "managed-schema" in core["schema"]


def standalone_mode(store: SolrIndexStore) -> bool:
    service = probe_solr_service(
        store.settings.url, expected_mode=DeploymentMode.AUTO,
        timeout=store.settings.timeout_seconds, client=UrllibJsonClient(),
    )
    return service.deployment_mode is DeploymentMode.STANDALONE


def add_structural_fields(store: SolrIndexStore, missing: list[str]) -> bool:
    """Apply only exact additive field definitions from the packaged configset."""
    if not managed_schema(store):
        return False
    names = {
        "structural_names", "structural_qualified_names", "structural_identities",
        "structural_incoming_identities",
    }
    if not missing or not set(missing) <= names:
        raise KnowledgeSearchError("Solr additive field request is unsupported",
                                   category="schema_mismatch")
    schema_file = Path(__file__).parents[3] / "operational" / "configset" / "conf" / "schema.xml"
    root = ElementTree.parse(schema_file).getroot()
    fields = {field.attrib["name"]: field.attrib for field in root.findall(".//field")}
    for name in sorted(missing):
        spec = fields.get(name)
        if spec is None:
            raise KnowledgeSearchError("Versioned Solr field definition is missing",
                                       category="schema_mismatch")
        store.transport.post("schema", {"add-field": dict(spec)}, {"wt": "json"})
    store.validate_schema(require_vectors=store.embedding_provider is not None)
    return True


def rebuild_with_swap(
    store: SolrIndexStore, result: RepositoryIndexResult, *, configset: str,
    unique_stage: bool = False,
) -> dict[str, object]:
    """Stage a complete projection and swap only on standalone Solr."""
    if not configset or not configset.replace("-", "").replace("_", "").isalnum():
        raise ValueError("A safe server-side Solr configset name is required")
    store._ensure_complete(result)
    service = probe_solr_service(
        store.settings.url, expected_mode=DeploymentMode.STANDALONE,
        timeout=store.settings.timeout_seconds, client=UrllibJsonClient(),
    )
    original = inspect_ownership(store, result.repository)
    original_digest = (
        inspect_snapshot_identity(store, result.repository).get("semantic_corpus_digest")
        if original.snapshot_records else None
    )
    semantic_digest = semantic_corpus_digest_v1(result.documents)
    identity = sha256(
        f"{result.repository}\0{result.revision}\0{semantic_digest}\0{getattr(store, 'indexing_fingerprint', '')}".encode()
    ).hexdigest()[:16]
    active = store.settings.collection
    stage = f"{active}-fc-reconcile-{identity}"
    if unique_stage:
        stage = f"{stage}-{uuid4().hex[:8]}"
    client = UrllibJsonClient()
    def core_exists(name: str) -> bool:
        status = client.request(
            "GET", f"{service.endpoint}/admin/cores",
            params={"action": "STATUS", "core": name, "indexInfo": "false", "wt": "json"},
            timeout=store.settings.timeout_seconds,
        )
        cores = status.get("status")
        details = cores.get(name) if isinstance(cores, dict) else None
        return isinstance(details, dict) and details.get("name") == name

    def bound_stage(name: str) -> SolrIndexStore:
        settings: SolrSettings = replace(store.settings, collection=name)
        candidate = type(store)(
            UrllibSolrTransport(settings), settings,
            embedding_provider=store.embedding_provider,
            embedding_deployment=store.embedding_deployment,
            document_embedding_cache=store.document_embedding_cache,
            clock=store.clock, timer=store.timer,
        )
        if isinstance(store, IndexContractSolrIndexStore):
            assert isinstance(candidate, IndexContractSolrIndexStore)
            candidate.indexing_fingerprint = store.indexing_fingerprint
        return candidate

    checksum = corpus_checksum(result.documents)

    def reusable(candidate: SolrIndexStore) -> bool:
        try:
            candidate.validate_schema(require_vectors=store.embedding_provider is not None)
            inspect_ownership(candidate, result.repository)
            snapshot = candidate.load_snapshot(result.repository)
            if not (
                snapshot.revision == result.revision
                and snapshot.branch == result.branch
                and snapshot.document_count == len(result.documents)
                and snapshot.corpus_checksum == checksum
                and snapshot.semantic_corpus_digest == semantic_digest
                and snapshot_indexing_fingerprint(snapshot)
                == getattr(store, "indexing_fingerprint", None)
                and candidate.embedding_snapshot_matches(snapshot)
            ):
                return False
            prior = candidate.load_documents(result.repository)
            validate_semantic_corpus(snapshot, prior, required=True)
        except KnowledgeSearchError:
            return False
        changes = _diff_documents(result.documents, prior, removal_detection_complete=True)
        return len(prior) == len(result.documents) and not (changes.added or changes.updated or changes.removed)

    reuse = core_exists(stage) and reusable(bound_stage(stage))
    if not reuse and not unique_stage:
        # An earlier partial deterministic stage may be followed by a complete
        # suffixed stage. Discover only names in this exact target namespace and
        # reuse only a fully verified matching snapshot.
        payload = client.request(
            "GET", f"{service.endpoint}/admin/cores",
            params={"action": "STATUS", "indexInfo": "false", "wt": "json"},
            timeout=store.settings.timeout_seconds,
        )
        statuses = payload.get("status")
        if not isinstance(statuses, dict):
            raise KnowledgeSearchError("Solr core inventory is unavailable",
                                       category="publication_indeterminate")
        for name in sorted(statuses):
            if (name.startswith(f"{stage}-") and core_exists(name)
                    and reusable(bound_stage(name))):
                stage, reuse = name, True
                break
    if core_exists(stage) and not reuse:
        # A deterministic name can hold the former active core after SWAP, or
        # an interrupted partial stage. Neither may be overwritten or deleted.
        stage = f"{stage}-{uuid4().hex[:8]}"
    if not core_exists(stage):
        client.request(
            "GET", f"{service.endpoint}/admin/cores",
            params={"action": "CREATE", "name": stage, "configSet": configset,
                    "wt": "json"},
            timeout=store.settings.timeout_seconds,
        )
    stage_store = bound_stage(stage)
    stage_store.validate_schema(require_vectors=store.embedding_provider is not None)
    if reuse:
        staged = stage_store.load_snapshot(result.repository)
        telemetry = None
    else:
        inspect_ownership(stage_store, result.repository)
        persisted = stage_store.full_rebuild(result)
        staged = stage_store.load_snapshot(result.repository)
        if staged != persisted.snapshot:
            raise KnowledgeSearchError("Solr staged snapshot changed before cutover",
                                       category="concurrent_write")
        telemetry = None if persisted.telemetry is None else persisted.telemetry.to_mapping()
    staged_ownership = inspect_ownership(stage_store, result.repository)
    # Recheck ownership before the name swap; a separate writer may have acted.
    if inspect_ownership(store, result.repository) != original:
        raise KnowledgeSearchError("Solr active core changed while staging",
                                   category="concurrent_write")
    def swap() -> None:
        client.request(
            "GET", f"{service.endpoint}/admin/cores",
            params={"action": "SWAP", "core": active, "other": stage, "wt": "json"},
            timeout=store.settings.timeout_seconds,
        )

    def pair() -> tuple[SolrOwnership, SolrOwnership]:
        return (inspect_ownership(store, result.repository),
                inspect_ownership(stage_store, result.repository))

    try:
        swap()
    except Exception as exc:
        try:
            observed = pair()
        except Exception as read_error:
            raise KnowledgeSearchError("Solr cutover state cannot be confirmed",
                                       category="publication_indeterminate") from read_error
        if observed == (original, staged_ownership):
            raise
        if observed != (staged_ownership, original):
            raise KnowledgeSearchError("Solr cutover state is indeterminate",
                                       category="publication_indeterminate") from exc
    try:
        store.validate_schema(require_vectors=store.embedding_provider is not None)
        published = store.load_snapshot(result.repository)
        if published != staged or pair() != (staged_ownership, original):
            raise KnowledgeSearchError("Solr published snapshot differs from stage",
                                       category="index_update_failure")
        validate_semantic_corpus(
            published, store.load_documents(result.repository),
            required=True, category="index_update_failure",
        )
    except Exception:
        try:
            if pair() != (staged_ownership, original):
                raise KnowledgeSearchError("Solr active core changed before rollback",
                                           category="publication_indeterminate")
            rollback_response_error: KnowledgeSearchError | OSError | None = None
            try:
                swap()
            except (KnowledgeSearchError, OSError) as response_error:
                rollback_response_error = response_error
            if pair() != (original, staged_ownership):
                raise KnowledgeSearchError("Solr rollback is unverified",
                                           category="publication_indeterminate") from rollback_response_error
            if original_digest is not None:
                restored = store.load_snapshot(result.repository)
                validate_semantic_corpus(restored, store.load_documents(result.repository))
        except Exception as rollback_error:
            raise KnowledgeSearchError("Solr rollback is unverified",
                                       category="publication_indeterminate") from rollback_error
        raise
    return {"active_resource": active, "preserved_previous_resource": stage,
            "snapshot": staged.to_solr(), "telemetry": telemetry,
            "reused_staged_generation": reuse}
