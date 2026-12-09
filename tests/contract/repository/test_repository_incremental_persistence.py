from __future__ import annotations

import copy
import json
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Mapping
from functools import wraps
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
from fetchcore.repository import (
    cross_file_relations, incremental, index_fingerprint, indexing, semantic_indexing,
)
from fetchcore.repository.incremental_persistence import (
    RepositorySyncOutcome,
    TargetedGitAwareSolrSynchronizer,
    targeted_incremental_sync,
)
from fetchcore.repository.index_contract import (
    IndexContractSolrSnapshot,
    bind_indexing_contract_store,
    indexing_contract_fingerprint,
    snapshot_indexing_fingerprint,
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


def test_python_policy_change_blocks_explicit_sync_before_loading_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    indexer = _indexer()
    (tmp_path / "a.py").write_text("def stable():\n    return True\n", encoding="utf-8")
    transport = MemoryTransport()
    store = _store(transport)
    persisted = _seed(transport, indexer.index(tmp_path))
    assert snapshot_indexing_fingerprint(persisted) == indexing_contract_fingerprint(indexer)

    monkeypatch.setattr(index_fingerprint, "PYTHON_EXTRACTION_POLICY", "alternate-policy")
    assert snapshot_indexing_fingerprint(persisted) != indexing_contract_fingerprint(indexer)

    def unexpected_load(repository: str) -> tuple[KnowledgeDocument, ...]:
        pytest.fail("incompatible producers must be rejected before reusing old documents")

    monkeypatch.setattr(store, "load_documents", unexpected_load)
    with pytest.raises(KnowledgeSearchError, match="indexing_contract_changed") as rejected:
        TargetedGitAwareSolrSynchronizer(store, indexer, allow_rebuild=False).sync(tmp_path)
    assert rejected.value.category == "rebuild_required"
    assert store.load_snapshot("example/repo") == persisted
    assert transport.post_calls == []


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


@pytest.mark.parametrize(("filename", "before", "after", "evidence_field", "kind"), [
    ("page.html", '<script src="one.js"></script>\n',
     '<script type="module" src="two.js"></script>\n', "imports", "html-module-script"),
    ("run.sh", "#!/bin/sh\necho one\n", "#!/bin/sh\nprintf two\n", "calls", "shell_command"),
])
def test_generic_delta_preserves_specialized_evidence(
    tmp_path: Path, filename: str, before: str, after: str, evidence_field: str, kind: str,
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    path = tmp_path / filename
    path.write_text(before, encoding="utf-8")
    base = _commit_fixture(tmp_path, "base")

    def runtime_at(revision: str) -> RepositoryIndexer:
        return prepare_repository_index_runtime(
            tmp_path, repository="example/repo", branch="main", revision=revision,
        ).indexer

    first = runtime_at(base)
    transport = RealtimeMemoryTransport()
    store = _cloud_store(transport, first)
    store.full_rebuild(first.index(tmp_path))
    path.write_text(after, encoding="utf-8")
    head = _commit_fixture(tmp_path, "edit typed source")
    indexer = runtime_at(head)
    sync = TargetedGitAwareSolrSynchronizer(store, indexer).sync(tmp_path)
    clean_transport = RealtimeMemoryTransport()
    clean = _cloud_store(clean_transport, indexer).full_rebuild(indexer.index(tmp_path))
    assert sync.discovery.mode == "git-delta"
    assert sync.storage.snapshot.revision == clean.snapshot.revision == head
    assert sync.storage.snapshot.to_mapping()["indexing_fingerprint"] == (
        clean.snapshot.to_mapping()["indexing_fingerprint"]
    )
    assert sync.storage.snapshot.projection_fingerprint == clean.snapshot.projection_fingerprint
    assert sync.storage.snapshot.corpus_checksum == clean.snapshot.corpus_checksum
    expected = _canonical_records(clean_transport)
    assert any(
        item["kind"] == kind for record in expected.values()
        for item in record["canonical_payload"]["evidence"][
            "structure" if evidence_field == "imports" else "relations"
        ][evidence_field]
    )
    assert _canonical_records(transport) == expected


@pytest.mark.parametrize("enable_api", [False, True])
def test_mixed_corpus_matches_clean_projection_after_individual_source_changes(
    tmp_path: Path, enable_api: bool,
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    sources = {
        "module.py": ("def sample():\n    return 1\n", "def sample():\n    return 2\n"),
        "page.html": ('<form action="/one"></form>\n', '<form action="/two"></form>\n'),
        "run.sh": ("#!/bin/sh\necho one\n", "#!/bin/sh\nprintf two\n"),
        "README.md": ("# Example\n\nInitial procedure.\n", "# Example\n\nUpdated procedure.\n"),
        "settings.yaml": ("service: one\n", "service: two\n"),
    }
    for filename, (content, _) in sources.items():
        (tmp_path / filename).write_text(content, encoding="utf-8")
    spec = tmp_path / "openapi.json"
    _write_api(spec, ["/before"])
    excluded = tmp_path / "excluded"
    excluded.mkdir()
    (excluded / "run.sh").write_text("#!/bin/sh\necho excluded\n", encoding="utf-8")

    def runtime_at(revision: str) -> RepositoryIndexer:
        runtime = prepare_repository_index_runtime(
            tmp_path, repository="example/repo", branch="main", revision=revision,
            base_config=RepositoryIndexConfig(
                exclude_patterns=(*RepositoryIndexConfig().exclude_patterns, "excluded"),
            ),
        )
        if not enable_api:
            return runtime.indexer
        indexer = OpenApiRepositoryIndexer(runtime.indexer.config)
        indexer.symbol_extractors.update(runtime.indexer.symbol_extractors)
        return indexer

    first = runtime_at(_commit_fixture(tmp_path, "mixed corpus"))
    transport = RealtimeMemoryTransport()
    store = _cloud_store(transport, first)
    store.full_rebuild(first.index(tmp_path))

    def compare(message: str, mode: str) -> None:
        revision = _commit_fixture(tmp_path, message)
        indexer = runtime_at(revision)
        synced = TargetedGitAwareSolrSynchronizer(store, indexer).sync(tmp_path)
        clean_transport = RealtimeMemoryTransport()
        clean = _cloud_store(clean_transport, indexer).full_rebuild(indexer.index(tmp_path))
        assert synced.discovery.mode == mode
        assert synced.storage.snapshot.revision == clean.snapshot.revision == revision
        assert synced.storage.snapshot.projection_fingerprint == clean.snapshot.projection_fingerprint
        assert synced.storage.snapshot.to_mapping()["indexing_fingerprint"] == (
            clean.snapshot.to_mapping()["indexing_fingerprint"]
        )
        assert _canonical_records(transport) == _canonical_records(clean_transport)
        documents = store.load_documents("example/repo")
        assert not any(document.path.startswith("excluded/") for document in documents)
        assert any(document.path == spec.name for document in documents) is enable_api

    for filename, (_, content) in sources.items():
        (tmp_path / filename).write_text(content, encoding="utf-8")
        compare(f"edit {filename}", "full-scan" if enable_api else "git-delta")

    settings = tmp_path / "settings.yaml"
    _write_api(settings, ["/new-artifact"])
    compare("reclassify configuration as an API artifact", "full-scan" if enable_api else "git-delta")
    assert not any(doc.path == settings.name for doc in store.load_documents("example/repo"))
    settings.write_text(sources[settings.name][1], encoding="utf-8")
    compare("restore the configuration", "full-scan" if enable_api else "git-delta")

    _write_api(spec, ["/after"])
    compare("edit API spec", "git-delta")
    renamed = tmp_path / "renamed.sh"
    (tmp_path / "run.sh").rename(renamed)
    compare("rename Shell source", "full-scan" if enable_api else "git-delta")
    renamed.unlink()
    compare("delete Shell source", "full-scan" if enable_api else "git-delta")
    renamed.write_text(sources["run.sh"][1], encoding="utf-8")
    compare("add Shell source", "full-scan" if enable_api else "git-delta")


@pytest.mark.parametrize("blocker", ["max_files", "max_total_bytes", "unsafe_path_or_symlink"])
def test_generic_delta_does_not_publish_a_snapshot_after_incomplete_acquisition(
    tmp_path: Path, blocker: str,
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    current = tmp_path / "a.py"
    unchanged = tmp_path / "z.py"
    current.write_text("value = 1\n", encoding="utf-8")
    unchanged.write_text("keep = 2\n", encoding="utf-8")
    base = _commit_fixture(tmp_path, "initial corpus fits")

    def indexer_at(revision: str) -> RepositoryIndexer:
        return RepositoryIndexer(RepositoryIndexConfig(
            repository="example/repo", revision=revision,
            max_files=2, max_total_bytes=30,
        ))

    first = indexer_at(base)
    transport = RealtimeMemoryTransport()
    store = _cloud_store(transport, first)
    store.full_rebuild(first.index(tmp_path))
    before = copy.deepcopy(transport.documents)
    if blocker == "max_files":
        (tmp_path / "b.py").write_text("added = 2\n", encoding="utf-8")
    elif blocker == "max_total_bytes":
        current.write_text("value = 'long enough'\n", encoding="utf-8")
    else:
        current.unlink()
        current.symlink_to(unchanged)
    revision = _commit_fixture(tmp_path, blocker)
    transport.post_calls.clear()
    with pytest.raises(KnowledgeSearchError) as error:
        TargetedGitAwareSolrSynchronizer(store, indexer_at(revision)).sync(tmp_path)
    assert error.value.category == "unsafe_snapshot"
    assert blocker in error.value.metadata["blockers"]
    assert transport.post_calls == []
    assert transport.documents == before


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


@pytest.mark.parametrize("language", ["python", "typescript"])
def test_existing_structural_delta_matches_rebuild_through_relation_lifecycle(
    tmp_path: Path, language: str,
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    if language == "python":
        suffix = ".py"
        alternate = tmp_path / "provider" / "__init__.py"
        no_import = "def consume():\n    return run()\n"
        with_import = "from provider import run\n\n" + no_import
        first_target = "def run():\n    return 1\n"
        second_target = first_target.replace("1", "2")
        cyclic_target = "from consumer import consume\n\ndef run():\n    return consume()\n"
        stable_source = "def stable():\n    return 0\n"
    else:
        suffix = ".ts"
        alternate = tmp_path / "provider" / "index.ts"
        no_import = "export function consume() { return run(); }\n"
        with_import = "import { run } from './provider';\n" + no_import
        first_target = "export function run() { return 1; }\n"
        second_target = first_target.replace("1", "2")
        cyclic_target = "import { consume } from './consumer';\n" + (
            "export function run() { return consume(); }\n"
        )
        stable_source = "export function stable() { return 0; }\n"
    consumer = tmp_path / ("consumer" + suffix)
    target = tmp_path / ("provider" + suffix)
    stable_path = tmp_path / ("stable" + suffix)
    consumer.write_text(no_import, encoding="utf-8")
    target.write_text(first_target, encoding="utf-8")
    stable_path.write_text(stable_source, encoding="utf-8")
    alternate.parent.mkdir()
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
    for path, content, resolved, observed_binding in (
        (consumer, with_import, True, True),
        (target, second_target, True, True),
        (target, second_target.replace("run", "renamed"), False, True),
        (target, None, False, True),
        (target, second_target, True, True),
        (alternate, first_target, False, True),
        (alternate, None, True, True),
        (target, cyclic_target, True, True),
        (stable_path, stable_source.replace("0", "9"), True, True),
        (consumer, no_import, False, False),
        (consumer, with_import, True, True),
        (target, None, False, True),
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
        current_stable = find_symbol(store.load_documents("example/repo"), "stable")[0]
        if path == stable_path:
            assert current_stable.identity == stable.identity
            assert current_stable.document_id == stable.document_id
            assert current_stable.revision == revision
            assert current_stable.checksum != stable.checksum
            stable = current_stable
        else:
            assert current_stable == stable
        caller = application.find_symbol(FindSymbolRequest("consume")).results[0]
        outgoing = GetRelatedRequest(
            caller.identity, relation_types=("calls",), require_resolution=True,
        )
        calls = application.get_related(outgoing)
        assert calls == clean_application.get_related(outgoing)
        assert bool(calls.results) is resolved, (path, content, calls)
        # The syntax-level import observation survives an absent or ambiguous target.
        assert any(
            item.source is not None and item.resolution == "import_binding"
            for document in store.load_documents("example/repo") if document.path == consumer.name
            for item in document.evidence.relations.calls
        ) is observed_binding
        if path == alternate and content is not None:
            ambiguous = application.get_related(GetRelatedRequest(
                run.identity, direction="incoming", relation_types=("calls",),
            ))
            assert not ambiguous.results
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
            if content == cyclic_target:
                reverse_call = application.get_related(GetRelatedRequest(
                    observed.identity, relation_types=("calls",), require_resolution=True,
                ))
                assert [item.target_identity for item in reverse_call.results] == [caller.identity]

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


def test_import_bound_resolution_cost_in_a_mixed_language_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for index in range(120):
        (tmp_path / f"provider_{index}.py").write_text(
            f"def run_{index}():\n    return {index}\n", encoding="utf-8",
        )
        (tmp_path / f"consumer_{index}.py").write_text(
            f"from provider_{index} import run_{index}\n\n"
            f"def consume_{index}():\n    return run_{index}()\n", encoding="utf-8",
        )
        (tmp_path / f"provider_{index}.ts").write_text(
            f"export function run_{index}() {{ return {index}; }}\n", encoding="utf-8",
        )
        (tmp_path / f"consumer_{index}.ts").write_text(
            f"import {{ run_{index} }} from './provider_{index}';\n"
            f"export function consume_{index}() {{ return run_{index}(); }}\n",
            encoding="utf-8",
        )
    (tmp_path / "README.md").write_text("# Relation corpus\n\nExample contract.\n", encoding="utf-8")

    def runtime_at(revision: str) -> RepositoryIndexer:
        return prepare_repository_index_runtime(
            tmp_path, repository="example/repo", branch="main", revision=revision,
        ).indexer

    first = runtime_at(_commit_fixture(tmp_path, "baseline dependency pairs"))
    transport = RealtimeMemoryTransport()
    store = _cloud_store(transport, first)
    before = first.index(tmp_path)
    store.full_rebuild(before)
    (tmp_path / "provider_0.py").write_text("def new_name():\n    return 0\n", encoding="utf-8")
    head = runtime_at(_commit_fixture(tmp_path, "rename one imported symbol"))
    counters: Counter[str] = Counter()
    timings: Counter[str] = Counter()

    def measure(owner: object, name: str, stage: str,
                observe: Callable[[Any, Any], None] | None = None) -> None:
        original = getattr(owner, name)

        @wraps(original)
        def observed(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter_ns()
            result = original(*args, **kwargs)
            timings[stage] += time.perf_counter_ns() - started
            if observe is not None:
                observe(args, result)
            return result

        monkeypatch.setattr(owner, name, observed)

    def observe_scan(_args: Any, scan: SafeScanResult) -> None:
        counters.update(files_examined=scan.evaluated_files, files_read=len(scan.sources))

    def observe_extraction(_args: Any, documents: tuple[KnowledgeDocument, ...]) -> None:
        counters.update(files_extracted=1, chunks_materialized=len(documents))

    def observe_resolver(args: Any, _result: Any) -> None:
        documents = args[1]
        counters["documents_revisited"] += len(documents)
        by_path = {}
        for document in documents:
            if document.language in {"python", "javascript", "typescript"}:
                by_path.setdefault(document.path, document)
                counters["relations_examined"] += (
                    len(document.evidence.relations.calls) + len(document.evidence.relations.test_targets)
                )
        counters["relations_examined"] += sum(
            len(document.evidence.structure.imports) for document in by_path.values()
        )

    def observe_target(args: Any, _result: Any) -> None:
        documents, name = args
        if name is not None:
            counters["declaration_visits"] += sum(len(doc.evidence.declarations) for doc in documents)

    def observe_owner(args: Any, _result: Any) -> None:
        counters["declaration_visits"] += len(args[0].evidence.declarations)

    measure(indexing, "scan_repository_text", "scan", observe_scan)
    measure(head, "_documents_for_source", "extraction", observe_extraction)
    measure(cross_file_relations.ImportBoundRelationResolver, "resolve", "resolution", observe_resolver)
    measure(cross_file_relations, "_unique_target", "target_lookup", observe_target)
    measure(cross_file_relations, "_unique_owner", "owner_lookup", observe_owner)
    measure(cross_file_relations, "_unique_owner_at_line", "owner_lookup", observe_owner)
    for module in (indexing, incremental, semantic_indexing):
        measure(module, "_diff_documents", "canonical_diff")

    def measurements(sync: SolrIndexSyncResult, traffic: MemoryTransport) -> dict[str, object]:
        writes = sum(
            document["record_kind"] == "knowledge"
            for _, request, _ in traffic.post_calls if isinstance(request, list)
            for document in request
        )
        assert writes == sync.added + sync.updated
        return {
            **counters,
            "stage_ms": {stage: round(ns / 1_000_000, 2) for stage, ns in timings.items()},
            "writes": writes,
            "deletes": sync.deleted,
            "embedding_requests": 0,  # Both stores use lexical mode without a provider.
        }

    clean_transport = RealtimeMemoryTransport()
    clean_store = _cloud_store(clean_transport, head)
    measure(clean_store, "full_rebuild", "persistence")
    assert clean_store.embedding_provider is None and store.embedding_provider is None
    measured_rebuild = clean_store.full_rebuild(head.index(tmp_path))
    rebuild = measurements(measured_rebuild, clean_transport)
    counters.clear()
    timings.clear()
    transport.post_calls.clear()
    measured_delta = TargetedGitAwareSolrSynchronizer(store, head).sync(tmp_path)
    delta = measurements(measured_delta.storage, transport)

    def edges(documents: tuple[KnowledgeDocument, ...]) -> set[tuple[str, object]]:
        return {(doc.id, edge) for doc in documents for edge in doc.evidence.relations.semantic}

    changed_edges = len(edges(before.documents) ^ edges(store.load_documents("example/repo")))
    assert _canonical_records(transport) == _canonical_records(clean_transport)
    assert measured_delta.discovery.mode == "git-delta"
    assert rebuild["files_read"] == delta["files_read"] == 481
    assert rebuild["files_extracted"] == 481
    assert delta["files_extracted"] == delta["chunks_materialized"] == 1
    assert rebuild["documents_revisited"] == delta["documents_revisited"]
    assert changed_edges > 0
    print(json.dumps({
        "rebuild": rebuild, "delta": delta, "changed_edges": changed_edges,
        "git_discovery_ms": measured_delta.discovery.discovery_duration_ms,
        "sync_stages_ms": measured_delta.stage_timings_ms,
    }, sort_keys=True))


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


def test_same_head_sync_restores_canonical_source_after_dirty_observation(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    path = tmp_path / "sample.py"
    original = "def sample():\n    return 'clean'\n"
    path.write_text(original, encoding="utf-8")
    head = _commit_fixture(tmp_path, "base")
    indexer = _indexer(head)
    transport = RealtimeMemoryTransport()
    store = _cloud_store(transport, indexer)
    baseline = store.full_rebuild(indexer.index(tmp_path))
    clean_records = _canonical_records(transport)
    synchronizer = TargetedGitAwareSolrSynchronizer(store, indexer)

    path.write_text(original.replace("clean", "dirty"), encoding="utf-8")
    dirty = synchronizer.sync(tmp_path)
    assert dirty.storage.snapshot.revision == head
    assert dirty.storage.snapshot.corpus_checksum != baseline.snapshot.corpus_checksum
    path.write_text(original, encoding="utf-8")

    assert synchronizer.noop_if_current(tmp_path) is None
    restored = synchronizer.sync(tmp_path)
    assert not restored.noop
    assert restored.storage.snapshot.corpus_checksum == baseline.snapshot.corpus_checksum
    assert _canonical_records(transport) == clean_records
    transport.post_calls.clear()
    noop = synchronizer.sync(tmp_path)
    assert noop.noop
    assert noop.storage.unchanged == baseline.snapshot.document_count
    assert noop.stage_timings_ms is not None
    assert "previous_documents_load_ms" in noop.stage_timings_ms
    assert transport.post_calls == []


def test_fastapi_graph_sync_matches_rebuild_through_route_and_target_changes(tmp_path: Path) -> None:
    from fetchcore.knowledge.graph_projection import project_graph

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    manifest = tmp_path / "pyproject.toml"
    application = tmp_path / "app.py"
    handlers = tmp_path / "handlers.py"
    logic = tmp_path / "logic.py"
    renamed_logic = tmp_path / "renamed_logic.py"
    manifest.write_text('[project]\ndependencies = ["fastapi"]\n')
    registration = 'from fastapi import FastAPI\nfrom handlers import router\napp = FastAPI()\n'
    application.write_text(registration)
    handler = ('from fastapi import APIRouter\nfrom logic import worker\nrouter = APIRouter()\n'
               '@router.post("/items")\ndef create():\n    worker.run()\n')
    handlers.write_text(handler)
    logic.write_text('class Worker:\n    def run(self):\n        return 1\nworker = Worker()\n')
    first_revision = _commit_fixture(tmp_path, "base")

    def runtime(revision):
        return prepare_repository_index_runtime(
            tmp_path, repository="example/routes", branch=None, revision=revision,
        )

    first = runtime(first_revision)
    transport = RealtimeMemoryTransport()
    store = _cloud_store(transport, first.indexer)
    store.full_rebuild(first.indexer.index(tmp_path))

    def compare(message, expected):
        current = runtime(_commit_fixture(tmp_path, message))
        updated = TargetedGitAwareSolrSynchronizer(store, current.indexer).sync(tmp_path)
        assert updated.discovery.reason == "delta_scan_unsafe"
        clean_transport = RealtimeMemoryTransport()
        rebuilt = current.indexer.index(tmp_path)
        _cloud_store(clean_transport, current.indexer).full_rebuild(rebuilt)
        assert _canonical_records(transport) == _canonical_records(clean_transport)
        projection = project_graph(rebuilt.documents, generation="test", indexing_fingerprint=current.fingerprint)
        assert {edge.relation_kind for edge in projection.edges if edge.relation_kind != "imports"} == expected

    application.write_text(registration + 'app.include_router(router, prefix="/v1")\n')
    compare("create registration", {"handled_by", "calls"})
    application.write_text(registration + 'app.include_router(router, prefix="/v2")\n')
    compare("edit registration", {"handled_by", "calls"})
    logic.rename(renamed_logic)
    compare("rename target", {"handled_by"})
    handlers.write_text(handler.replace("from logic", "from renamed_logic"))
    compare("repair import", {"handled_by", "calls"})
    handlers.unlink()
    compare("delete handler", set())

    local_router = 'from fastapi import APIRouter, FastAPI\napp = FastAPI()\nrouter = APIRouter()\n'
    declaration = '@router.post("/items")\ndef create():\n    pass\n'
    inclusion = 'app.include_router(router, prefix="/v2")\n'
    application.write_text(local_router + declaration + inclusion)
    compare("include local router after decorator", {"handled_by"})
    application.write_text(local_router + inclusion + declaration)
    compare("move inclusion before decorator", set())
