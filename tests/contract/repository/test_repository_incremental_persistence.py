from __future__ import annotations

import copy
import json
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest

from fetchcore.search import KnowledgeSearchError
from fetchcore.application import (
    FindSymbolRequest, GetRelatedRequest, RepositoryBinding,
    RetrievalApplicationService, SourceReadRequest,
)
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.repository.incremental import GitDeltaPlan
from fetchcore.repository.incremental_persistence import (
    RepositorySyncOutcome,
    TargetedGitAwareSolrSynchronizer,
    targeted_incremental_sync,
)
from fetchcore.repository.index_contract import (
    IndexContractSolrSnapshot,
    bind_indexing_contract_store,
    indexing_contract_fingerprint,
)
from fetchcore.repository.indexing import (
    KnowledgeDocument,
    RepositoryIndexConfig,
    RepositoryIndexer,
    RepositoryIndexResult,
)
from fetchcore.repository.openapi_indexing import OpenApiRepositoryIndexer
from fetchcore.repository.postman_indexing import ApiContractRepositoryIndexer
from fetchcore.repository.navigation import find_symbol
from fetchcore.repository.safe_scan import SafeScanResult, SafeSource, scan_repository_text
from fetchcore.repository.structure_lookup import (
    structural_coverage_summary,
    structural_lookup_keys,
)
from fetchcore.backends.solr import (
    SOLR_PROJECTION_VERSION,
    SolrDocumentMapper,
    SolrIndexSnapshot,
    SolrIndexStore,
    SolrIndexSyncResult,
    SolrSettings,
    corpus_checksum,
)
from memory_solr_transport import MemoryTransport


class RealtimeMemoryTransport(MemoryTransport):
    def get(
        self,
        path: str,
        params: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        if path == "get":
            ids = str((params or {}).get("ids", "")).split(",")
            return {
                "response": {
                    "docs": [self.documents[item] for item in ids if item in self.documents],
                },
            }
        return super().get(path, params)


def _indexer(revision: str = "rev-a") -> RepositoryIndexer:
    return RepositoryIndexer(
        RepositoryIndexConfig(repository="example/repo", branch="main", revision=revision)
    )


def _fingerprint() -> str:
    return indexing_contract_fingerprint(_indexer())


def _store(transport: MemoryTransport) -> SolrIndexStore:
    base = SolrIndexStore(
        transport,
        SolrSettings(url="http://solr.test/solr", collection="knowledge"),
        clock=lambda: "2026-08-19T17:00:00+00:00",
        timer=lambda: 1.0,
    )
    return bind_indexing_contract_store(base, _indexer())


def _cloud_store(
    transport: MemoryTransport, indexer: RepositoryIndexer | None = None,
) -> SolrIndexStore:
    base = SolrIndexStore(
        transport,
        SolrSettings(
            url="http://solr.test/solr",
            collection="generation",
            deployment_mode="solrcloud",
            configset="fetchcore-projection-v3",
        ),
        clock=lambda: "2026-08-19T17:00:00+00:00",
        timer=lambda: 1.0,
    )
    return bind_indexing_contract_store(base, indexer or _indexer())


def _index_pair(tmp_path: Path) -> tuple[RepositoryIndexResult, RepositoryIndexResult]:
    (tmp_path / "a.py").write_text("def first():\n    return 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def second():\n    return 2\n", encoding="utf-8")
    first = _indexer("rev-a").index(tmp_path)
    (tmp_path / "a.py").write_text("def first():\n    return 10\n", encoding="utf-8")
    (tmp_path / "b.py").unlink()
    (tmp_path / "c.py").write_text("def third():\n    return 3\n", encoding="utf-8")
    second = _indexer("rev-b").index(tmp_path, previous_documents=first.documents)
    return first, second


def test_solrcloud_full_rebuild_does_not_use_standalone_rollback(tmp_path: Path) -> None:
    (tmp_path / "source.py").write_text("def symbol():\n    return 1\n")
    result = _indexer().index(tmp_path)
    transport = RealtimeMemoryTransport()

    _cloud_store(transport).full_rebuild(result)

    assert not any(
        isinstance(payload, dict) and "rollback" in payload
        for path, payload, _params in transport.post_calls
        if path == "update"
    )


def test_solrcloud_staging_failure_does_not_attempt_unsupported_rollback(
    tmp_path: Path,
) -> None:
    (tmp_path / "source.py").write_text("def symbol():\n    return 1\n")
    result = _indexer().index(tmp_path)
    transport = RealtimeMemoryTransport()
    transport.fail_next_commit = True

    with pytest.raises(KnowledgeSearchError, match="generation validation failed"):
        _cloud_store(transport).full_rebuild(result)

    assert not any(
        isinstance(payload, dict) and "rollback" in payload
        for path, payload, _params in transport.post_calls
        if path == "update"
    )


def _seed(
    transport: MemoryTransport,
    first: RepositoryIndexResult,
) -> SolrIndexSnapshot:
    mapper = SolrDocumentMapper()
    for document in first.documents:
        projected = mapper.to_solr(document)
        projected.update(structural_lookup_keys(document).to_mapping())
        transport.documents[document.id] = projected
    snapshot = IndexContractSolrSnapshot(
        repository=first.repository,
        branch=first.branch,
        revision=first.revision,
        corpus_checksum=corpus_checksum(first.documents),
        document_count=len(first.documents),
        projection_version=SOLR_PROJECTION_VERSION,
        indexed_at="2026-08-19T16:00:00+00:00",
        indexing_fingerprint=_fingerprint(),
        structural_coverage=structural_coverage_summary(first.documents),
    )
    transport.documents[snapshot.id] = snapshot.to_solr()
    return snapshot


def test_structural_lookup_reads_bounded_candidates_without_corpus_load(tmp_path: Path) -> None:
    (tmp_path / "first.py").write_text("def exact_name():\n    return 1\n")
    (tmp_path / "other.py").write_text("def other_name():\n    return 2\n")
    transport = MemoryTransport()
    _seed(transport, _indexer().index(tmp_path))
    persistence = _store(transport)
    persistence.load_documents = lambda _repository: pytest.fail("full corpus read")  # type: ignore[method-assign]
    first = persistence.lookup_structural_documents(
        "example/repo", "rev-a", selector="name", value="exact_name", limit=2,
    )
    assert {item.path for item in first.documents} == {"first.py"}
    assert not first.has_more
    assert persistence.load_structural_targets(
        "example/repo", "rev-a", tuple(item.id for item in first.documents),
    ) == first.documents
    assert persistence.lookup_structural_documents(
        "example/repo", "rev-a", selector="source_ref",
        value="repository://example/repo/first.py", limit=2,
    ).documents == first.documents


def test_persisted_navigation_and_source_use_targeted_solr_reads(tmp_path: Path) -> None:
    (tmp_path / "module.py").write_text("import os\ndef exact_name():\n    return os.getcwd()\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=Test",
                    "-c", "user.email=test@example.test", "commit", "-qm", "fixture"], check=True)
    runtime = prepare_repository_index_runtime(
        tmp_path, repository="example/repo", branch=None, revision=None,
    )
    indexed = runtime.indexer.index(tmp_path)
    transport = MemoryTransport()
    mapper = SolrDocumentMapper()
    for document in indexed.documents:
        projected = mapper.to_solr(document)
        projected.update(structural_lookup_keys(document).to_mapping())
        transport.documents[document.id] = projected
    snapshot = IndexContractSolrSnapshot(
        repository=indexed.repository, branch=indexed.branch,
        revision=indexed.revision, corpus_checksum=corpus_checksum(indexed.documents),
        document_count=len(indexed.documents), projection_version=SOLR_PROJECTION_VERSION,
        indexed_at="2026-11-07T00:00:00+00:00", indexing_fingerprint=runtime.fingerprint,
        structural_coverage=structural_coverage_summary(indexed.documents),
    )
    transport.documents[snapshot.id] = snapshot.to_solr()
    persistence = _store(transport)
    persistence.load_documents = lambda _repository: pytest.fail("full corpus read")  # type: ignore[method-assign]
    binding = RepositoryBinding(
        "example/repo", tmp_path, "solr", knowledge_types=("code",),
    )
    application = RetrievalApplicationService(
        {binding.repository: binding}, navigation_store=lambda _binding: persistence,
    )
    found = application.find_symbol(FindSymbolRequest("exact_name"))
    assert found.results and found.results[0].path == "module.py"
    related = application.get_related(GetRelatedRequest(
        "repository://example/repo/module.py", relation_types=("imports",),
    ))
    assert related.results
    source = application.get_source(SourceReadRequest(
        "repository://example/repo/module.py", checksum=found.results[0].checksum,
    ))
    assert "def exact_name" in source.content
    assert application.find_symbol(FindSymbolRequest("exact_name")).results == found.results


def test_noop_uses_snapshot_count_without_loading_corpus(tmp_path: Path) -> None:
    snapshot = IndexContractSolrSnapshot(
        repository="example/repo",
        branch="main",
        revision="rev-a",
        corpus_checksum="checksum",
        document_count=2422,
        projection_version=SOLR_PROJECTION_VERSION,
        indexed_at="2026-08-19T16:00:00+00:00",
        indexing_fingerprint=_fingerprint(),
    )

    class SnapshotOnlyStore:
        def load_snapshot(self, repository: str) -> SolrIndexSnapshot:
            assert repository == "example/repo"
            return snapshot

        def embedding_snapshot_matches(self, value: SolrIndexSnapshot) -> bool:
            assert value == snapshot
            return True

        def load_documents(self, repository: str) -> object:
            pytest.fail("no-op must not load the repository corpus")

    class NoopDetector:
        def plan(
            self,
            workspace: Path,
            *,
            previous_revision: str | None,
            current_revision: str | None,
        ) -> GitDeltaPlan:
            return GitDeltaPlan(
                mode="git-delta",
                base_revision=previous_revision,
                current_revision=current_revision,
            )

    ticks = iter((0.0, 0.2))
    synchronizer = TargetedGitAwareSolrSynchronizer(
        cast(SolrIndexStore, SnapshotOnlyStore()),
        _indexer(),
        detector=NoopDetector(),  # type: ignore[arg-type]
        timer=lambda: next(ticks),
    )

    outcome = synchronizer.sync(tmp_path)

    assert outcome.noop is True
    assert outcome.storage.unchanged == 2422
    assert outcome.storage.duration_ms == 0
    assert outcome.stage_timings_ms == {"snapshot_load_ms": 200}


def test_indexing_contract_mismatch_forces_rebuild_before_loading_corpus(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.py").write_text("def stable():\n    return True\n", encoding="utf-8")
    indexer = _indexer()
    stale = IndexContractSolrSnapshot(
        repository="example/repo",
        branch="main",
        revision="rev-a",
        corpus_checksum="old",
        document_count=10,
        projection_version=SOLR_PROJECTION_VERSION,
        indexed_at="2026-08-19T16:00:00+00:00",
        indexing_fingerprint="sha256:stale",
    )

    class StaleContractStore:
        def load_snapshot(self, repository: str) -> SolrIndexSnapshot:
            assert repository == "example/repo"
            return stale

        def load_documents(self, repository: str) -> object:
            pytest.fail("stale indexing contract must rebuild before loading old corpus")

        def full_rebuild(self, result: RepositoryIndexResult) -> SolrIndexSyncResult:
            snapshot = IndexContractSolrSnapshot(
                repository=result.repository,
                branch=result.branch,
                revision=result.revision,
                corpus_checksum=corpus_checksum(result.documents),
                document_count=len(result.documents),
                projection_version=SOLR_PROJECTION_VERSION,
                indexed_at="2026-08-19T17:00:00+00:00",
                indexing_fingerprint=indexing_contract_fingerprint(indexer),
            )
            return SolrIndexSyncResult(
                mode="full_rebuild",
                snapshot=snapshot,
                added=len(result.documents),
                updated=0,
                deleted=0,
                unchanged=0,
                duration_ms=1,
            )

    outcome = TargetedGitAwareSolrSynchronizer(
        cast(SolrIndexStore, StaleContractStore()),
        indexer,
    ).sync(tmp_path)

    assert outcome.noop is False
    assert outcome.discovery.mode == "full-scan"
    assert outcome.discovery.reason == "indexing_contract_changed"
    assert outcome.discovery.base_revision == "rev-a"
    assert outcome.storage.mode == "full_rebuild"
    assert outcome.storage.snapshot.document_count == 1
    assert (
        getattr(outcome.storage.snapshot, "indexing_fingerprint", None)
        == indexing_contract_fingerprint(indexer)
    )


def test_embedding_identity_mismatch_forces_rebuild_before_loading_corpus(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.py").write_text("def stable():\n    return True\n", encoding="utf-8")
    indexer = _indexer()
    stale = IndexContractSolrSnapshot(
        repository="example/repo",
        branch="main",
        revision="rev-a",
        corpus_checksum="old",
        document_count=10,
        projection_version=SOLR_PROJECTION_VERSION,
        indexed_at="2026-08-19T16:00:00+00:00",
        indexing_fingerprint=indexing_contract_fingerprint(indexer),
    )

    class StaleEmbeddingStore:
        def load_snapshot(self, repository: str) -> SolrIndexSnapshot:
            assert repository == "example/repo"
            return stale

        def embedding_snapshot_matches(self, value: SolrIndexSnapshot) -> bool:
            assert value == stale
            return False

        def load_documents(self, repository: str) -> object:
            pytest.fail("embedding identity drift must rebuild before loading old corpus")

        def full_rebuild(self, result: RepositoryIndexResult) -> SolrIndexSyncResult:
            snapshot = IndexContractSolrSnapshot(
                repository=result.repository,
                branch=result.branch,
                revision=result.revision,
                corpus_checksum=corpus_checksum(result.documents),
                document_count=len(result.documents),
                projection_version=SOLR_PROJECTION_VERSION,
                indexed_at="2026-08-19T17:00:00+00:00",
                indexing_fingerprint=indexing_contract_fingerprint(indexer),
            )
            return SolrIndexSyncResult(
                mode="full_rebuild",
                snapshot=snapshot,
                added=len(result.documents),
                updated=0,
                deleted=0,
                unchanged=0,
                duration_ms=1,
            )

    outcome = TargetedGitAwareSolrSynchronizer(
        cast(SolrIndexStore, StaleEmbeddingStore()),
        indexer,
    ).sync(tmp_path)

    assert outcome.noop is False
    assert outcome.discovery.mode == "full-scan"
    assert outcome.discovery.reason == "embedding_identity_changed"
    assert outcome.storage.mode == "full_rebuild"


def test_dirty_path_without_corpus_changes_skips_solr_mutation(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def stable():\n    return True\n", encoding="utf-8")
    first = _indexer().index(tmp_path)
    transport = MemoryTransport()
    snapshot = _seed(transport, first)
    transport.post_calls.clear()
    (tmp_path / "notes.bin").write_bytes(b"not indexable")

    class NonCorpusDetector:
        def plan(
            self,
            workspace: Path,
            *,
            previous_revision: str | None,
            current_revision: str | None,
        ) -> GitDeltaPlan:
            return GitDeltaPlan(
                mode="git-delta",
                base_revision=previous_revision,
                current_revision=current_revision,
                changed_paths=("notes.bin",),
            )

    indexer = _indexer()
    ticks = iter((0.0, 0.1, 0.2, 0.3, 0.4, 0.6))
    outcome = TargetedGitAwareSolrSynchronizer(
        _store(transport),
        indexer,
        detector=NonCorpusDetector(),  # type: ignore[arg-type]
        timer=lambda: next(ticks),
    ).sync(tmp_path)

    assert outcome.noop is True
    assert outcome.storage.snapshot == snapshot
    assert outcome.storage.duration_ms == 0
    assert outcome.storage.unchanged == len(first.documents)
    assert outcome.stage_timings_ms == {
        "snapshot_load_ms": 100,
        "previous_documents_load_ms": 100,
        "canonical_delta_index_ms": 200,
    }
    assert transport.post_calls == []


def test_targeted_delta_validates_only_mutated_ids_count_and_snapshot(tmp_path: Path) -> None:
    first, second = _index_pair(tmp_path)
    transport = MemoryTransport()
    snapshot = _seed(transport, first)
    store = _store(transport)
    transport.get_calls.clear()

    result = targeted_incremental_sync(
        store,
        second,
        previous_documents=first.documents,
        previous_snapshot=snapshot,
    )

    assert result.added == len(second.changes.added)
    assert result.updated == len(second.changes.updated)
    assert result.deleted == len(second.changes.removed)
    assert store.load_snapshot("example/repo").revision == "rev-b"
    assert store.load_documents("example/repo") == second.documents

    validation_calls = [params for path, params in transport.get_calls if path == "select"]
    assert any(params.get("rows") == 0 for params in validation_calls)
    assert any(
        any(str(item).startswith("{!terms f=id}") for item in cast(list[object], params.get("fq", [])))
        for params in validation_calls
    )


def test_targeted_delta_failure_restores_previous_projection(tmp_path: Path) -> None:
    first, second = _index_pair(tmp_path)
    transport = MemoryTransport()
    snapshot = _seed(transport, first)
    store = _store(transport)
    before = copy.deepcopy(transport.documents)
    transport.fail_next_commit = True

    with pytest.raises(KnowledgeSearchError) as failed:
        targeted_incremental_sync(
            store,
            second,
            previous_documents=first.documents,
            previous_snapshot=snapshot,
        )

    assert failed.value.category == "index_update_failure"
    assert failed.value.metadata["rollback"] == "succeeded"
    assert transport.documents == before


def _commit_fixture(workspace: Path, message: str) -> str:
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.test",
         "commit", "-qm", message],
        cwd=workspace, check=True,
    )
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=workspace, text=True).strip()


def _write_api(path: Path, routes: list[str], *, swagger: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    spec = {"swagger": "2.0"} if swagger else {"openapi": "3.1.0"}
    path.write_text(json.dumps({
        **spec,
        "info": {"title": "Fixture", "version": "1"},
        "paths": {
            route: {"get": {"responses": {"200": {"description": "ok"}}}}
            for route in routes
        },
    }), encoding="utf-8")


def _canonical_records(transport: MemoryTransport) -> dict[str, dict[str, object]]:
    records = {}
    for record in transport.documents.values():
        if record["record_kind"] != "knowledge":
            continue
        normalized = dict(record)
        payload = json.loads(str(normalized["canonical_payload"]))
        # Unchanged Solr records keep their original observation revision.
        assert payload["revision"] == payload["provenance"]["revision"]
        for key in ("revision", "indexed_at"):
            payload.pop(key)
        payload["provenance"].pop("revision")
        normalized["canonical_payload"] = payload
        for key in ("document_revision", "indexed_at"):
            normalized.pop(key, None)
        records[str(record["id"])] = normalized
    return records


def test_openapi_source_delta_matches_clean_solr_projection_with_less_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    changed = tmp_path / "changed" / "openapi.json"
    _write_api(changed, ["/previous", "/stable"])
    for index in range(6):
        swagger = index % 2 == 0
        filename = "swagger.json" if swagger else "openapi.json"
        _write_api(
            tmp_path / f"api-{index}" / filename,
            [f"/resource-{route}" for route in range(12)],
            swagger=swagger,
        )
    (tmp_path / "stable.py").write_text("def stable():\n    return 1\n", encoding="utf-8")
    base = _commit_fixture(tmp_path, "base")

    def indexer_at(revision: str) -> OpenApiRepositoryIndexer:
        return OpenApiRepositoryIndexer(RepositoryIndexConfig(
            repository="example/repo", branch="main", revision=revision,
        ))

    first = indexer_at(base)
    transport = RealtimeMemoryTransport()
    store = _cloud_store(transport, first)
    before = first.index(tmp_path)
    store.full_rebuild(before)
    assert TargetedGitAwareSolrSynchronizer(store, first).sync(tmp_path).noop

    _write_api(changed, ["/replacement", "/stable"])
    head = _commit_fixture(tmp_path, "edit OpenAPI")
    indexer = indexer_at(head)
    fingerprint = indexing_contract_fingerprint(indexer)
    assert fingerprint == indexing_contract_fingerprint(first)
    clean_transport = RealtimeMemoryTransport()
    clean = _cloud_store(clean_transport, indexer).full_rebuild(indexer.index(tmp_path))

    extracted: dict[str, int] = {}
    extraction_ms = 0.0
    scan_ms = 0.0
    files_read = 0
    extract = indexer._documents_for_source

    def measure(source: SafeSource, **identity: str) -> tuple[KnowledgeDocument, ...]:
        nonlocal extraction_ms
        started = time.perf_counter()
        documents = extract(source, **identity)
        extraction_ms += (time.perf_counter() - started) * 1_000
        extracted[source.relative] = len(documents)
        return documents

    def measure_scan(workspace: Path, **options: Any) -> SafeScanResult:
        nonlocal files_read, scan_ms
        started = time.perf_counter()
        scan = scan_repository_text(workspace, **options)
        scan_ms += (time.perf_counter() - started) * 1_000
        files_read += len(scan.sources)
        return scan

    def measurements(sync: RepositorySyncOutcome) -> dict[str, object]:
        return {
            "files_read": files_read,
            "files_extracted": len(extracted),
            "chunks_extracted": sum(extracted.values()),
            "scan_ms": round(scan_ms, 2),
            "extraction_ms": round(extraction_ms, 2),
            "sync_stages_ms": sync.stage_timings_ms,
            "discovery_ms": sync.discovery.discovery_duration_ms,
            "embedding_requests": 0,  # The fixture has no embedding provider.
            "writes": sync.storage.added + sync.storage.updated,
            "deletes": sync.storage.deleted,
            "discovery": sync.discovery.mode,
        }

    monkeypatch.setattr(indexer, "_documents_for_source", measure)
    monkeypatch.setattr("fetchcore.repository.indexing.scan_repository_text", measure_scan)
    control_transport = RealtimeMemoryTransport()
    control_transport.documents = copy.deepcopy(transport.documents)
    control_store = _cloud_store(control_transport, indexer)
    with monkeypatch.context() as config:
        config.setattr(indexer, "_index_source_local_delta", lambda *args, **kwargs: None,
                       raising=False)
        baseline = TargetedGitAwareSolrSynchronizer(control_store, indexer).sync(tmp_path)
    control = measurements(baseline)
    assert control["files_extracted"] == 8
    assert control["chunks_extracted"] == 75

    transport.post_calls.clear()
    extracted.clear()
    extraction_ms = 0.0
    scan_ms = 0.0
    files_read = 0
    sync = TargetedGitAwareSolrSynchronizer(store, indexer).sync(tmp_path)
    assert _canonical_records(transport) == _canonical_records(clean_transport)
    assert _canonical_records(control_transport) == _canonical_records(clean_transport)
    assert sync.storage.snapshot.revision == clean.snapshot.revision == head
    assert sync.storage.snapshot.corpus_checksum == clean.snapshot.corpus_checksum
    assert sync.storage.snapshot.projection_fingerprint == clean.snapshot.projection_fingerprint
    assert sync.storage.snapshot.to_mapping()["indexing_fingerprint"] == fingerprint

    writes = sum(
        record["record_kind"] == "knowledge"
        for _, payload, _ in transport.post_calls if isinstance(payload, list)
        for record in payload
    )
    assert writes == sync.storage.added + sync.storage.updated == 2
    assert sync.storage.deleted == baseline.storage.deleted == 1
    assert sync.storage.added == baseline.storage.added == 1
    assert sync.storage.updated == baseline.storage.updated == 1
    assert files_read == control["files_read"] == 8
    assert store.embedding_provider is None
    assert clean.telemetry is not None
    print(json.dumps({
        "baseline": control,
        "m1": measurements(sync),
        "full_rebuild_writes": clean.telemetry.backend_writes,
        "full_rebuild_embeddings": clean.telemetry.embedding_requests,
        "revision": head,
        "corpus_checksum": clean.snapshot.corpus_checksum,
        "indexing_fingerprint": fingerprint,
        "projection_fingerprint": clean.snapshot.projection_fingerprint,
    }, sort_keys=True))
    assert sync.discovery.mode == "git-delta"
    assert extracted == {"changed/openapi.json": 2, "stable.py": 1}


def test_existing_structural_delta_matches_rebuild_through_relation_lifecycle(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    consumer = tmp_path / "consumer.py"
    target = tmp_path / "target.py"
    no_import = "def consume():\n    return run()\n"
    with_import = "from target import run\n\n" + no_import
    consumer.write_text(no_import, encoding="utf-8")
    target.write_text("def run():\n    return 1\n", encoding="utf-8")
    (tmp_path / "stable.py").write_text("def stable():\n    return 0\n", encoding="utf-8")
    base = _commit_fixture(tmp_path, "base")

    def runtime_at(revision: str) -> RepositoryIndexer:
        return prepare_repository_index_runtime(
            tmp_path, repository="example/repo", branch="main", revision=revision,
        ).indexer

    first = runtime_at(base)
    transport = RealtimeMemoryTransport()
    store = _cloud_store(transport, first)
    before = first.index(tmp_path)
    store.full_rebuild(before)
    run = find_symbol(before.documents, "run")[0]
    stable = find_symbol(before.documents, "stable")[0]
    for path, content, resolved in (
        (consumer, with_import, True),
        (target, "def run():\n    return 2\n", True),
        (target, "def renamed():\n    return 2\n", False),
        (target, "def run():\n    return 3\n", True),
        (consumer, no_import, False),
        (consumer, with_import, True),
        (target, None, False),
    ):
        if content is None:
            path.unlink()
        else:
            path.write_text(content, encoding="utf-8")
        revision = _commit_fixture(tmp_path, "mutate structural evidence")
        indexer = runtime_at(revision)
        outcome = TargetedGitAwareSolrSynchronizer(store, indexer).sync(tmp_path)
        assert outcome.discovery.mode == "git-delta"
        clean_transport = RealtimeMemoryTransport()
        clean_store = _cloud_store(clean_transport, indexer)
        rebuilt = clean_store.full_rebuild(indexer.index(tmp_path))
        assert _canonical_records(transport) == _canonical_records(clean_transport)
        assert outcome.storage.snapshot.revision == rebuilt.snapshot.revision == revision
        assert outcome.storage.snapshot.corpus_checksum == rebuilt.snapshot.corpus_checksum
        assert outcome.storage.snapshot.projection_fingerprint == rebuilt.snapshot.projection_fingerprint
        assert outcome.storage.snapshot.to_mapping()["indexing_fingerprint"] == (
            indexing_contract_fingerprint(first)
        )

        binding = RepositoryBinding("example/repo", tmp_path, "solr", revision=revision)
        application = RetrievalApplicationService(
            {binding.repository: binding}, navigation_store=lambda _binding: store,
        )
        clean_application = RetrievalApplicationService(
            {binding.repository: binding},
            navigation_store=lambda _binding, persistence=clean_store: persistence,
        )
        assert find_symbol(store.load_documents("example/repo"), "stable")[0] == stable
        caller = application.find_symbol(FindSymbolRequest("consume")).results[0]
        outgoing = GetRelatedRequest(
            caller.identity, relation_types=("calls",), require_resolution=True,
        )
        calls = application.get_related(outgoing)
        assert calls == clean_application.get_related(outgoing)
        assert bool(calls.results) is resolved
        if resolved:
            observed = application.find_symbol(FindSymbolRequest("run")).results[0]
            assert observed.identity == run.identity
            assert observed.document_id == run.document_id
            assert calls.results[0].target_checksum == observed.checksum
            assert calls.results[0].target_revision == revision
            incoming = GetRelatedRequest(
                observed.identity, direction="incoming", relation_types=("calls",),
            )
            callers = application.get_related(incoming)
            assert callers == clean_application.get_related(incoming)
            assert callers.results

    subprocess.run(["git", "checkout", "--detach", "-q", base], cwd=tmp_path, check=True)
    rolled_back = TargetedGitAwareSolrSynchronizer(store, first).sync(tmp_path)
    assert rolled_back.discovery.reason == "history_not_ancestor"
    assert rolled_back.storage.snapshot.revision == base
    rebuilt_transport = RealtimeMemoryTransport()
    _cloud_store(rebuilt_transport, first).full_rebuild(before)
    assert _canonical_records(transport) == _canonical_records(rebuilt_transport)


def test_source_local_delta_keeps_full_scan_for_corpus_resolvers(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    spec = tmp_path / "openapi.json"
    _write_api(spec, ["/before"])
    base = _commit_fixture(tmp_path, "base")
    first = ApiContractRepositoryIndexer(
        RepositoryIndexConfig(repository="example/repo", revision=base),
        resolve_local_references=True,
    )
    transport = RealtimeMemoryTransport()
    store = _cloud_store(transport, first)
    store.full_rebuild(first.index(tmp_path))

    _write_api(spec, ["/after"])
    head = _commit_fixture(tmp_path, "edit API spec")
    current_config = RepositoryIndexConfig(repository="example/repo", revision=head)
    current = ApiContractRepositoryIndexer(current_config, resolve_local_references=True)
    sync = TargetedGitAwareSolrSynchronizer(store, current).sync(tmp_path)
    assert sync.discovery.mode == "full-scan"
    assert sync.discovery.reason == "delta_scan_unsafe"
    clean_transport = RealtimeMemoryTransport()
    _cloud_store(clean_transport, current).full_rebuild(current.index(tmp_path))
    assert _canonical_records(transport) == _canonical_records(clean_transport)

    incompatible = OpenApiRepositoryIndexer(current_config)
    transport.post_calls.clear()
    with pytest.raises(KnowledgeSearchError) as error:
        TargetedGitAwareSolrSynchronizer(store, incompatible, allow_rebuild=False).sync(tmp_path)
    assert error.value.category == "rebuild_required"
    assert error.value.metadata["reason"] == "indexing_contract_changed"
    assert not transport.post_calls


def test_source_local_delta_does_not_publish_an_incomplete_scan(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    spec = tmp_path / "openapi.json"
    _write_api(spec, ["/before"])
    stable = tmp_path / "stable.py"
    stable.write_text("value = 1\n", encoding="utf-8")
    budget = spec.stat().st_size + stable.stat().st_size
    base = _commit_fixture(tmp_path, "base")
    transport = RealtimeMemoryTransport()
    first = OpenApiRepositoryIndexer(RepositoryIndexConfig(
        repository="example/repo", revision=base, max_total_bytes=budget,
    ))
    store = _cloud_store(transport, first)
    store.full_rebuild(first.index(tmp_path))
    before = dict(transport.documents)

    _write_api(spec, ["/before-is-now-a-much-longer-route"])
    head = _commit_fixture(tmp_path, "exceed the corpus byte budget")
    current = OpenApiRepositoryIndexer(RepositoryIndexConfig(
        repository="example/repo", revision=head, max_total_bytes=budget,
    ))
    transport.post_calls.clear()
    with pytest.raises(KnowledgeSearchError) as error:
        TargetedGitAwareSolrSynchronizer(store, current).sync(tmp_path)
    assert error.value.category == "unsafe_snapshot"
    assert not transport.post_calls
    assert transport.documents == before
