from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
import hashlib
import json
from multiprocessing import get_context
import os
from pathlib import Path
import subprocess
from uuid import uuid4

import pytest

from fetchcore.adapters.retrieval.solr.backend import (
    SolrBackend,
    SolrIndexStore,
    SolrSettings,
    UrllibSolrTransport,
)
from fetchcore.adapters.retrieval.solr.cloud_lifecycle import (
    SolrCloudGeneration,
    SolrCloudGenerationManager,
    UrllibSolrCloudCollectionsApi,
)
from fetchcore.adapters.retrieval.solr.index_contract import bind_indexing_contract_store
from fetchcore.application import (
    FindSymbolRequest,
    AnalyzeImpactRequest,
    ChangedPath,
    GetRelatedRequest,
    RepositoryBinding,
    RetrievalApplicationService,
    SourceReadRequest,
)
from fetchcore.application.index_operations import (
    RepositoryIndexRuntime,
    prepare_repository_index_runtime,
)
from fetchcore.application.indexing import SolrCloudOperationalIndex
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.retrieval.contracts import (
    KnowledgeSearchError,
    KnowledgeSearchResponse,
    SearchIntent,
    SearchScope,
)


pytestmark = pytest.mark.skipif(
    "FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL" not in os.environ,
    reason="requires an explicitly configured disposable SolrCloud cluster",
)


def _commit(root: Path, message: str) -> str:
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=FetchCore Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            message,
        ],
        check=True,
    )
    return subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        text=True,
    ).strip()


def _runtime(root: Path, repository: str, revision: str) -> RepositoryIndexRuntime:
    return prepare_repository_index_runtime(
        root,
        repository=repository,
        branch="main",
        revision=revision,
    )


def test_live_solrcloud_rebuild_incremental_sync_and_retrieval(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint = os.environ["FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL"]
    configset = os.environ.get(
        "FETCHCORE_SOLR_CLOUD_LIFECYCLE_CONFIGSET",
        "fetchcore-projection-v3",
    )
    token = uuid4().hex[:10]
    alias = f"fc-lifecycle-{token}"
    seed = f"{alias}-seed"
    clean_collection = f"{alias}-clean"
    repository = f"lifecycle/{token}"
    api_settings = SolrSettings.from_mapping(
        {
            "url": endpoint,
            "collection": alias,
            "deployment_mode": "solrcloud",
            "configset": configset,
        }
    )
    api = UrllibSolrCloudCollectionsApi(api_settings)
    before = set(api.list_collections())
    assert alias not in api.list_aliases()
    assert seed not in before
    lock_name = (
        "fetchcore-lock-" + hashlib.sha256(f"{alias}\0{repository}".encode()).hexdigest()[:20]
    )
    assert lock_name not in before

    subprocess.run(["git", "init", "-b", "main", str(tmp_path)], check=True)
    (tmp_path / "module.py").write_text(
        "def lifecycle_target():\n    return 'first lifecycle sentinel'\n",
        encoding="utf-8",
    )
    (tmp_path / "obsolete.py").write_text(
        "obsolete_lifecycle_sentinel = 'removed by incremental sync'\n",
        encoding="utf-8",
    )
    (tmp_path / "consumer.py").write_text(
        "from module import lifecycle_target\n\n"
        "def consume_lifecycle_target():\n"
        "    return lifecycle_target()\n",
        encoding="utf-8",
    )
    html = tmp_path / "page.html"
    shell = tmp_path / "run.sh"
    html.write_text('<script src="first.js"></script>\n', encoding="utf-8")
    shell.write_text("#!/bin/sh\necho before\n", encoding="utf-8")
    revision_a = _commit(tmp_path, "first generation")
    runtime_a = _runtime(tmp_path, repository, revision_a)
    api.create_collection(seed, configset)
    api.set_alias(alias, seed)

    def driver(runtime: RepositoryIndexRuntime) -> SolrCloudOperationalIndex:
        def store_for(collection: str) -> SolrIndexStore:
            selected = SolrSettings.from_mapping(
                {
                    "url": endpoint,
                    "collection": collection,
                    "deployment_mode": "solrcloud",
                    "configset": configset,
                }
            )
            store = SolrIndexStore(UrllibSolrTransport(selected), selected)
            return bind_indexing_contract_store(store, runtime.indexer)

        return SolrCloudOperationalIndex(store_for(alias), runtime)

    try:
        first = driver(runtime_a)
        assert first.run("bootstrap")["validated"] is True
        assert first.run("status")["mode"] == "initial"
        original_inspect = SolrCloudGenerationManager._inspect_generation
        validation_failed = False

        def fail_after_promotion(
            manager: SolrCloudGenerationManager,
            collection: str,
            selected_repository: str, *, verify_semantics: bool = True,
        ) -> SolrCloudGeneration:
            nonlocal validation_failed
            generation = original_inspect(manager, collection, selected_repository, verify_semantics=verify_semantics)
            if (
                collection == alias
                and manager.active_collection() != seed
                and not validation_failed
            ):
                validation_failed = True
                raise RuntimeError("injected post-promotion validation failure")
            return generation

        with monkeypatch.context() as injected:
            injected.setattr(
                SolrCloudGenerationManager,
                "_inspect_generation",
                fail_after_promotion,
            )
            with pytest.raises(
                KnowledgeSearchError,
                match="previous generation was restored",
            ):
                first.run("rebuild")
        assert validation_failed is True
        assert api.list_aliases()[alias] == seed

        original_set_alias = UrllibSolrCloudCollectionsApi.set_alias
        promotion_response_lost = False

        def lose_promotion_response(
            collections_api: UrllibSolrCloudCollectionsApi,
            target_alias: str,
            collection: str,
        ) -> None:
            nonlocal promotion_response_lost
            original_set_alias(collections_api, target_alias, collection)
            if target_alias == alias and not promotion_response_lost:
                promotion_response_lost = True
                raise KnowledgeSearchError(
                    "injected lost alias promotion response",
                    category="unavailable",
                )

        with monkeypatch.context() as injected:
            injected.setattr(
                UrllibSolrCloudCollectionsApi,
                "set_alias",
                lose_promotion_response,
            )
            rebuilt = first.run("rebuild")
        assert promotion_response_lost is True
        publication = rebuilt["publication"]
        assert isinstance(publication, dict)
        active = publication["active_collection"]
        assert isinstance(active, str)
        assert api.list_aliases()[alias] == active
        assert first.run("status")["indexed_revision"] == revision_a
        assert any(
            collection.startswith("fcg-" + hashlib.sha256(alias.encode()).hexdigest()[:10] + "-")
            and collection != active
            for collection in api.list_collections()
        )

        backend = SolrBackend()

        def search(query: str, revision: str) -> KnowledgeSearchResponse:
            return backend.search(
                SearchIntent(canonical_query=query),
                SearchScope(
                    workspace=tmp_path,
                    revision=revision,
                    repository=repository,
                    knowledge_types=(),
                    max_results=5,
                    settings={
                        "url": endpoint,
                        "collection": alias,
                        "deployment_mode": "solrcloud",
                        "configset": configset,
                    },
                ),
                (),
            )

        response = search("first lifecycle sentinel", revision_a)
        assert response.results
        assert response.results[0].revision == revision_a
        assert response.results[0].source_ref.startswith(f"repository://{repository}/")

        (tmp_path / "module.py").write_text(
            "def lifecycle_target():\n    return 'second lifecycle sentinel'\n",
            encoding="utf-8",
        )
        (tmp_path / "added.py").write_text(
            "added_lifecycle_sentinel = 'inserted by incremental sync'\n",
            encoding="utf-8",
        )
        (tmp_path / "obsolete.py").unlink()
        html.write_text('<script type="module" src="second.js"></script>\n', encoding="utf-8")
        shell.write_text("#!/bin/sh\nprintf after\n", encoding="utf-8")
        revision_b = _commit(tmp_path, "incremental update")
        runtime_b = _runtime(tmp_path, repository, revision_b)
        second = driver(runtime_b)

        generation_prefix = "fcg-" + hashlib.sha256(alias.encode()).hexdigest()[:10] + "-"
        active_before_crash = second.manager.require_active_generation(repository)
        original_upsert = SolrIndexStore._upsert_documents
        crash_after_write = False

        def terminate_after_cloud_write(
            store: SolrIndexStore,
            documents: Iterable[KnowledgeDocument],
        ) -> tuple[int, int, int]:
            nonlocal crash_after_write
            result = original_upsert(store, documents)
            if store.settings.collection.startswith(generation_prefix) and not crash_after_write:
                crash_after_write = True
                os._exit(73)
            return result

        def crash_worker() -> None:
            with monkeypatch.context() as injected:
                injected.setattr(
                    SolrIndexStore,
                    "_upsert_documents",
                    terminate_after_cloud_write,
                )
                second.run("sync")

        process = get_context("fork").Process(target=crash_worker)
        process.start()
        process.join(timeout=120)
        if process.is_alive():
            process.terminate()
            process.join(timeout=10)
            pytest.fail("interrupted SolrCloud writer did not terminate")
        assert process.exitcode == 73
        assert api.list_aliases()[alias] == active_before_crash

        lock_report = second.run("reconcile")
        assert lock_report["action"] == "recovery_required"
        assert lock_report["mutated"] is False
        crash_snapshot = lock_report["snapshot"]
        assert isinstance(crash_snapshot, dict)
        assert crash_snapshot["revision"] == revision_a
        assert search("first lifecycle sentinel", revision_a).results
        assert all(
            "second lifecycle sentinel" not in item.content
            for item in search("second lifecycle sentinel", revision_a).results
        )
        with pytest.raises(KnowledgeSearchError) as lock_failure:
            second.run("sync")
        assert lock_failure.value.category == "concurrent_write"
        assert lock_failure.value.metadata["recovery_required"] is True

        lock_store = second.manager.store_factory(lock_name)
        lock_records = lock_store._select(
            {
                "q": 'id:"fetchcore-writer-lock"',
                "rows": 2,
                "fl": "id,record_kind,repository,canonical_payload",
                "wt": "json",
            }
        )["docs"]
        assert len(lock_records) == 1
        lock_record = lock_records[0]
        ownership = json.loads(str(lock_record["canonical_payload"]))
        assert lock_record["record_kind"] == "writer_lock"
        assert lock_record["repository"] == repository
        assert ownership["alias"] == alias
        assert ownership["token"]
        api.delete_collection(lock_name)
        assert lock_name not in api.list_collections()

        active_before_failed_sync = second.manager.require_active_generation(repository)
        partial_write_applied = False

        def fail_after_cloud_write(
            store: SolrIndexStore,
            documents: Iterable[KnowledgeDocument],
        ) -> tuple[int, int, int]:
            nonlocal partial_write_applied
            result = original_upsert(store, documents)
            if (
                store.settings.collection.startswith(generation_prefix)
                and not partial_write_applied
            ):
                partial_write_applied = True
                raise RuntimeError("injected failure after Solr accepted an update")
            return result

        with monkeypatch.context() as injected:
            injected.setattr(SolrIndexStore, "_upsert_documents", fail_after_cloud_write)
            with pytest.raises(
                KnowledgeSearchError,
                match="incremental generation staging failed",
            ) as write_failure:
                second.run("sync")
        assert partial_write_applied is True
        assert write_failure.value.category == "index_update_failure"
        assert write_failure.value.metadata["activation"] == "not_attempted"
        assert write_failure.value.metadata["rollback"] == "succeeded"
        assert api.list_aliases()[alias] == active_before_failed_sync
        restored_report = second.manager.reconciliation_report(repository)
        restored_snapshot = restored_report["snapshot"]
        assert isinstance(restored_snapshot, dict)
        assert restored_snapshot["revision"] == revision_a
        assert search("first lifecycle sentinel", revision_a).results
        assert all(
            "second lifecycle sentinel" not in item.content
            for item in search("second lifecycle sentinel", revision_a).results
        )

        synced = second.run("sync")
        execution = synced["execution"]
        assert isinstance(execution, dict)
        publication = synced["publication"]
        assert isinstance(publication, dict)
        assert publication["previous_collection"] == active_before_failed_sync
        assert publication["active_collection"] != active_before_failed_sync
        assert publication["copied_records"] > 0
        assert publication["copy_duration_ms"] >= 0
        assert api.list_aliases()[alias] == publication["active_collection"]
        retained_store = second.manager.store_factory(active_before_failed_sync)
        assert retained_store.load_snapshot(repository).revision == revision_a
        snapshot = execution["snapshot"]
        assert isinstance(snapshot, dict)
        assert snapshot["revision"] == revision_b
        assert execution["added"] > 0
        assert execution["updated"] > 0
        assert execution["deleted"] > 0

        api.create_collection(clean_collection, configset)
        clean_store = second.manager.store_factory(clean_collection)
        clean = clean_store.full_rebuild(runtime_b.indexer.index(tmp_path)).snapshot
        active_store = second.manager.store_factory(str(publication["active_collection"]))
        active_snapshot = active_store.load_snapshot(repository)
        assert active_snapshot.revision == clean.revision == revision_b
        assert active_snapshot.corpus_checksum == clean.corpus_checksum
        assert active_snapshot.semantic_corpus_digest == clean.semantic_corpus_digest
        assert active_snapshot.semantic_corpus_digest is not None
        assert active_snapshot.projection_fingerprint == clean.projection_fingerprint
        assert active_snapshot.to_mapping()["indexing_fingerprint"] == (
            clean.to_mapping()["indexing_fingerprint"]
        )

        def canonical_payloads(store: SolrIndexStore) -> dict[str, dict[str, object]]:
            payloads = {}
            for document in store.load_documents(repository):
                payload = document.to_mapping()
                assert payload.pop("revision") == document.provenance.revision
                payload.pop("indexed_at")
                payload["provenance"] = {
                    key: value for key, value in document.provenance.to_mapping().items()
                    if key != "revision"
                }
                payloads[document.id] = payload
            return payloads

        assert canonical_payloads(active_store) == canonical_payloads(clean_store)
        assert any(
            item.kind == "html-module-script" and item.source == "second.js"
            for document in active_store.load_documents(repository) if document.path == html.name
            for item in document.evidence.structure.imports
        )
        assert any(
            item.kind == "shell_command" and item.callee == "printf"
            for document in active_store.load_documents(repository) if document.path == shell.name
            for item in document.evidence.relations.calls
        )
        added_results = search("inserted by incremental sync", revision_b).results
        assert any(
            "added.py" in item.source_ref
            and "inserted by incremental sync" in item.content
            for item in added_results
        )
        updated_results = search("second lifecycle sentinel", revision_b).results
        assert any(
            "module.py" in item.source_ref
            and "second lifecycle sentinel" in item.content
            for item in updated_results
        )
        assert all(
            "first lifecycle sentinel" not in item.content
            for item in search("first lifecycle sentinel", revision_b).results
        )
        assert all(
            "obsolete.py" not in item.source_ref
            for item in search("removed by incremental sync", revision_b).results
        )
        navigation = RetrievalApplicationService(
            {
                repository: RepositoryBinding(
                    repository,
                    tmp_path,
                    "solr",
                    knowledge_types=("code",),
                )
            },
            navigation_store=lambda _binding: second.store,
        )
        symbol = navigation.find_symbol(
            FindSymbolRequest("lifecycle_target", repository=repository, path="module.py")
        )
        assert symbol.status == "success"
        assert len(symbol.results) == 1
        for key in ("lifecycle_target", "module.lifecycle_target", symbol.results[0].identity):
            exact = navigation.find_symbol(FindSymbolRequest(
                key, repository=repository, revision=revision_b,
            ))
            assert exact.results == symbol.results
            assert navigation.find_symbol(FindSymbolRequest(
                f" \t{key}\t ", repository=repository, revision=revision_b,
            )) == exact
        related = navigation.get_related(
            GetRelatedRequest(
                f"repository://{repository}/consumer.py",
                repository=repository,
                relation_types=("imports",),
            )
        )
        assert related.status == "success"
        assert related.results
        incoming = navigation.get_related(GetRelatedRequest(
            symbol.results[0].identity, repository=repository,
            direction="incoming", relation_types=("calls",),
        ))
        assert incoming.results and incoming.results[0].path == "consumer.py"
        impact = navigation.analyze_impact(AnalyzeImpactRequest(
            repository, target_revision=revision_b, changes=(ChangedPath("module.py", 2, 2),),
            relation_types=("calls",), depth=1,
        ))
        assert [path.relations[0].path for path in impact.possible_impacts] == ["consumer.py"]
        assert impact.target.corpus_checksum == active_snapshot.corpus_checksum
        source = navigation.get_source(SourceReadRequest(
            symbol.results[0].source_ref, repository=repository, revision=revision_b,
        ))
        assert "second lifecycle sentinel" in source.content
        assert second.run("status")["indexed_revision"] == revision_b
        active_before_noop = second.manager.require_active_generation(repository)
        generations_before_noop = {
            collection for collection in api.list_collections()
            if collection.startswith(generation_prefix)
        }
        noop_execution = second.run("sync")["execution"]
        assert isinstance(noop_execution, dict)
        assert noop_execution["noop"] is True
        assert second.manager.require_active_generation(repository) == active_before_noop
        assert {
            collection for collection in api.list_collections()
            if collection.startswith(generation_prefix)
        } == generations_before_noop
        assert second.run("reconcile")["mutated"] is False
        assert not any(
            collection.startswith("fetchcore-lock-") for collection in api.list_collections()
        )
    finally:
        aliases = api.list_aliases()
        if alias in aliases:
            api.delete_alias(alias)
        created = set(api.list_collections()) - before
        generation_prefix = "fcg-" + hashlib.sha256(alias.encode()).hexdigest()[:10] + "-"
        for collection in sorted(created):
            if collection in {seed, lock_name, clean_collection} or collection.startswith(generation_prefix):
                api.delete_collection(collection)


def test_live_legacy_snapshot_keeps_lexical_reads_and_upgrades_explicitly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint = os.environ["FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL"]
    configset = os.environ.get("FETCHCORE_SOLR_CLOUD_LIFECYCLE_CONFIGSET", "fetchcore-projection-v3")
    token = uuid4().hex[:10]
    repository, alias = f"legacy/{token}", f"fc-legacy-{token}"
    seed = f"{alias}-seed"
    prefix = "fcg-" + hashlib.sha256(alias.encode()).hexdigest()[:10] + "-"
    settings = SolrSettings(url=endpoint, collection=alias, deployment_mode="solrcloud", configset=configset)
    api = UrllibSolrCloudCollectionsApi(settings)
    (tmp_path / "legacy.py").write_text("def legacy_sentinel():\n    return 42\n")
    runtime = _runtime(tmp_path, repository, "legacy-revision")
    driver = SolrCloudOperationalIndex(SolrIndexStore(UrllibSolrTransport(settings), settings), runtime)
    api.create_collection(seed, configset)
    try:
        old_store = driver.manager.store_factory(seed)
        seeded = old_store.full_rebuild(runtime.indexer.index(tmp_path)).snapshot
        legacy = replace(seeded, semantic_corpus_digest=None, indexing_dependencies=None)
        old_store._stage_snapshot(legacy)
        old_store._commit()
        api.set_alias(alias, seed)
        assert old_store.load_snapshot(repository) == legacy
        assert driver.run("reconcile")["action"] == "rebuild_required"
        assert SolrBackend().search(
            SearchIntent(canonical_query="legacy_sentinel"),
            SearchScope(
                workspace=tmp_path, repository=repository, revision=runtime.revision,
                knowledge_types=(), max_results=5,
                settings={"url": endpoint, "collection": alias, "deployment_mode": "solrcloud"},
            ),
            (),
        ).results

        inspect = SolrCloudGenerationManager._inspect_generation

        def fail_after_switch(self, collection, repository, *, verify_semantics=True):
            generation = inspect(self, collection, repository, verify_semantics=verify_semantics)
            if collection == alias and self.active_collection() != seed:
                raise RuntimeError("interrupted legacy upgrade")
            return generation

        with monkeypatch.context() as failure:
            failure.setattr(SolrCloudGenerationManager, "_inspect_generation", fail_after_switch)
            with pytest.raises(KnowledgeSearchError, match="previous generation was restored"):
                driver.run("rebuild")
        assert api.list_aliases()[alias] == seed
        assert old_store.load_snapshot(repository) == legacy
        driver.run("rebuild")
        current = driver.manager.store_factory(driver.manager.active_collection()).load_snapshot(repository)
        assert current.semantic_corpus_digest == seeded.semantic_corpus_digest
        assert current.corpus_checksum == legacy.corpus_checksum
        assert driver.run("reconcile")["ready"] is True
    finally:
        if alias in api.list_aliases():
            api.delete_alias(alias)
        for collection in api.list_collections():
            if collection == seed or collection.startswith(prefix):
                api.delete_collection(collection)


@pytest.mark.skipif(
    "FETCHCORE_DOCUMENT_CACHE_SMOKE_OLLAMA_URL" not in os.environ,
    reason="requires an explicitly configured disposable Ollama provider",
)
def test_live_solrcloud_hybrid_document_embedding_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fetchcore.adapters.embedding.ollama.provider import OllamaEmbeddingProvider
    from fetchcore.adapters.retrieval.solr.backend import SOLR_VECTOR_FIELD
    from fetchcore.application.composition import EmbeddingProviderRegistry
    from fetchcore.application.indexing import build_index_context
    from fetchcore.retrieval.config import RetrievalConfig

    class MeasuredOllama(OllamaEmbeddingProvider):
        def __init__(self) -> None:
            super().__init__(
                url=os.environ["FETCHCORE_DOCUMENT_CACHE_SMOKE_OLLAMA_URL"],
                model=os.environ.get("FETCHCORE_DOCUMENT_CACHE_SMOKE_MODEL", "embeddinggemma"),
            )
            self.inputs = 0

        def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            self.inputs += len(texts)
            return super().embed(texts)

    root = tmp_path / "source"
    root.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(root)], check=True)
    source = root / "health.py"
    source.write_text("def readiness_probe():\n    return 'ready'\n")
    (root / "version.py").write_text("version = 1\n")
    original = _commit(root, "seed smoke fixture")
    token = uuid4().hex[:10]
    alias = f"fc-cache-{token}"
    seed = f"{alias}-seed"
    repository = f"smoke/{token}"
    settings: dict[str, object] = {
        "url": os.environ["FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL"],
        "collection": alias, "deployment_mode": "solrcloud",
        "configset": os.environ.get(
            "FETCHCORE_SOLR_CLOUD_LIFECYCLE_CONFIGSET", "fetchcore-projection-v3",
        ),
    }
    api = UrllibSolrCloudCollectionsApi(SolrSettings.from_mapping(settings))
    before = set(api.list_collections())
    assert alias not in api.list_aliases()
    provider = MeasuredOllama()
    retrieval = RetrievalConfig.from_mapping({
        "dense": {"enabled": True, "embedding": {
            "model": provider.model_id,
            "dimensions": 768,
            "document_cache_directory": str(tmp_path / "document-vectors"),
            "document_cache_deployment": os.environ["FETCHCORE_DOCUMENT_CACHE_SMOKE_DEPLOYMENT"],
        }},
        "hybrid": {"enabled": True},
    })

    def driver(revision: str, embedder: MeasuredOllama) -> SolrCloudOperationalIndex:
        context = build_index_context(
            workspace=root, repository=repository, branch="main", revision=revision,
            backend="solr", backend_settings=settings, retrieval=retrieval,
            providers=EmbeddingProviderRegistry(factories={
                "ollama": lambda config, options: embedder,
            }),
        )
        assert isinstance(context.driver, SolrCloudOperationalIndex)
        return context.driver

    def telemetry(result: dict[str, object]) -> dict[str, object]:
        execution = result["execution"]
        assert isinstance(execution, dict)
        report = execution["telemetry"]
        assert isinstance(report, dict)
        return report

    def indexed_vectors(store: SolrIndexStore) -> dict[object, object]:
        return {
            record["id"]: record[SOLR_VECTOR_FIELD]
            for record in store._load_projection_records(repository)
            if record.get("record_kind") == "knowledge"
        }

    try:
        api.create_collection(seed, str(settings["configset"]))
        api.set_alias(alias, seed)
        initial = driver(original, provider)
        cold = telemetry(initial.run("rebuild"))
        assert cold["embedding_vectors_generated"] == provider.inputs >= 2
        assert cold["embedding_cache_hits"] == 0
        assert telemetry(initial.run("sync"))["embedding_vectors_generated"] == 0
        source.write_text("def readiness_probe():\n    return 'healthy'\n")
        changed = _commit(root, "update smoke fixture")
        updated = driver(changed, provider)
        delta = telemetry(updated.run("sync"))
        assert delta["embedding_vectors_generated"] == 1
        previous = api.list_aliases()[alias]
        active = updated.store.load_snapshot(repository)
        records = updated.store.load_documents(repository)
        active_vectors = indexed_vectors(updated.store)

        restarted = MeasuredOllama()
        warm = driver(changed, restarted)
        inspect_generation = SolrCloudGenerationManager._inspect_generation

        def fail_promoted_generation(
            manager: SolrCloudGenerationManager, collection: str, selected_repository: str,
            *, verify_semantics: bool = True,
        ) -> SolrCloudGeneration:
            generation = inspect_generation(manager, collection, selected_repository, verify_semantics=verify_semantics)
            if collection == alias and api.list_aliases()[alias] != previous:
                raise RuntimeError("injected failure after warm generation promotion")
            return generation

        with monkeypatch.context() as failure:
            failure.setattr(SolrCloudGenerationManager, "_inspect_generation", fail_promoted_generation)
            with pytest.raises(KnowledgeSearchError, match="previous generation was restored"):
                warm.run("rebuild")
        assert api.list_aliases()[alias] == previous
        assert warm.store.load_snapshot(repository) == active
        assert warm.store.load_documents(repository) == records
        assert indexed_vectors(warm.store) == active_vectors
        assert restarted.inputs == 0

        report = telemetry(warm.run("rebuild"))
        assert report["embedding_cache_hits"] == len(records)
        assert report["embedding_vectors_generated"] == restarted.inputs == 0
        rebuilt = warm.store.load_documents(repository)
        expected = warm.runtime.indexer.index(root).documents
        assert {doc.id: doc.to_mapping() | {"indexed_at": None} for doc in rebuilt} == {
            doc.id: doc.to_mapping() | {"indexed_at": None} for doc in expected
        }
        assert indexed_vectors(warm.store) == active_vectors
        response = SolrBackend(embedding_factory=lambda _: restarted).search(
            SearchIntent(canonical_query="readiness_probe"),
            SearchScope(
                workspace=root, repository=repository, revision=changed,
                max_results=5, knowledge_types=(), settings=settings, retrieval=retrieval,
            ),
            (),
        )
        assert response.metadata["fusion_strategy"] == "rrf"
        assert any(item.source_ref.endswith("/health.py") and "healthy" in item.content for item in response.results)
        assert restarted.inputs == 1
        print(json.dumps({"cold": cold, "delta": delta, "warm": report}, sort_keys=True))
    finally:
        if alias in api.list_aliases():
            api.delete_alias(alias)
        generation_prefix = "fcg-" + hashlib.sha256(alias.encode()).hexdigest()[:10] + "-"
        lock_name = (
            "fetchcore-lock-" + hashlib.sha256(f"{alias}\0{repository}".encode()).hexdigest()[:20]
        )
        for collection in set(api.list_collections()) - before:
            if collection.startswith(generation_prefix) or collection in {seed, lock_name}:
                api.delete_collection(collection)


def test_live_authorized_branch_sync_in_solrcloud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typing import cast

    from fetchcore.application.composition import EmbeddingProviderRegistry
    from fetchcore.application.indexing import RepositoryIndexApplicationService
    from fetchcore.application.repositories import RepositoryApplicationService
    from fetchcore.application.repository_serving import RepositoryRetrievalApplicationService
    from fetchcore.application.runtime_config import FetchCoreRuntimeConfig, service_from_runtime_config
    from fetchcore.application.runtime_inspection import RuntimeInspectionService
    from fetchcore.application.service import SearchRequest
    from fetchcore.repository.indexing import RepositoryIndexer
    from fetchcore.retrieval.config import RetrievalConfig

    root = tmp_path / "source"
    subprocess.run(["git", "init", "-b", "user", str(root)], check=True, capture_output=True)
    (root / "module.py").write_text("def target():\n    return 'before'\n")
    r1 = _commit(root, "first branch revision")
    subprocess.run(["git", "-C", str(root), "branch", "knowledge"], check=True)
    writer = tmp_path / "writer"
    subprocess.run(["git", "clone", "-q", "-b", "knowledge", str(root), str(writer)], check=True)
    (root / "module.py").write_text("dirty workspace sentinel\n")
    (root / "untracked.txt").write_text("workspace notes")
    repositories = RepositoryApplicationService(
        cache_root=tmp_path / "cache", allowed_roots=(tmp_path,),
    )
    record = repositories.add(str(root), branch="knowledge")
    token = uuid4().hex[:10]
    alias = f"fc-branch-{token}"
    seed = f"{alias}-seed"
    settings: dict[str, object] = {
        "url": os.environ["FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL"],
        "collection": alias, "deployment_mode": "solrcloud",
        "configset": os.environ.get("FETCHCORE_SOLR_CLOUD_LIFECYCLE_CONFIGSET", "fetchcore-projection-v3"),
    }
    api = UrllibSolrCloudCollectionsApi(SolrSettings.from_mapping(settings))
    before = set(api.list_collections())
    assert alias not in api.list_aliases()

    def push() -> None:
        subprocess.run(["git", "-C", str(writer), "push", "-q", "origin", "knowledge"], check=True)

    class Provider:
        provider_id = "ollama"
        model_id = "branch-fixture"

        def __init__(self) -> None:
            self.failure = False
            self.advance = False
            self.inputs = 0
            self.next_revision: str | None = None

        def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            if self.failure:
                raise KnowledgeSearchError("fixture provider failed", category="embedding_failed")
            self.inputs += len(texts)
            if self.advance:
                self.advance = False
                (writer / "review.txt").write_text("ignored review note")
                self.next_revision = _commit(writer, "metadata-only branch revision")
                push()
                with pytest.raises(KnowledgeSearchError) as concurrent:
                    service.run("sync", record.repository)
                assert concurrent.value.category == "concurrent_write"
            return tuple((1.0,) + (0.0,) * 767 for _ in texts)

    provider = Provider()
    extracted: list[str] = []
    original_extraction = RepositoryIndexer._documents_for_source

    def observe_extraction(indexer, source, **options):
        extracted.append(source.relative)
        return original_extraction(indexer, source, **options)

    monkeypatch.setattr(RepositoryIndexer, "_documents_for_source", observe_extraction)
    providers = EmbeddingProviderRegistry(factories={"ollama": lambda _, __: provider})
    pin = "sha256:" + "a" * 64

    def retrieval(deployment: str) -> RetrievalConfig:
        return RetrievalConfig.from_mapping({
            "dense": {"enabled": True, "embedding": {
                "model": "branch-fixture", "dimensions": 768, "deployment_identity": deployment,
            }},
            "hybrid": {"enabled": True},
        })

    service = RepositoryIndexApplicationService(
        repositories, backend_settings=settings, retrieval=retrieval(pin), providers=providers,
    )
    try:
        assert service.run("plan", record.repository)["reason"] == "snapshot_missing"
        api.create_collection(seed, str(settings["configset"]))
        api.set_alias(alias, seed)
        # The tracked text file in R3 is outside the knowledge corpus.
        (writer / ".fetchcore").mkdir()
        (writer / ".fetchcore" / "indexing.yaml").write_text("version: 1\nselection:\n  exclude: [review.txt]\n")
        r1 = _commit(writer, "define branch corpus")
        push()
        assert service.run("rebuild", record.repository, revision=r1)["published_revision"] == r1
        first_generation = api.list_aliases()[alias]

        (writer / "module.py").write_text("def target():\n    return 'branch proof'\n")
        r2 = _commit(writer, "update a source")
        push()
        planned = service.run("plan", record.repository, revision=r2)
        assert planned["mode"] == "incremental" and planned["target_revision"] == r2
        provider.failure = True
        with pytest.raises(KnowledgeSearchError) as failed:
            service.run("sync", record.repository, revision=r2)
        assert failed.value.metadata.get("cause_category") == "embedding_failed"
        assert failed.value.metadata.get("rollback") == "succeeded"
        assert api.list_aliases()[alias] == first_generation

        provider.failure = False
        provider.advance = True
        extracted.clear()
        actual = service.run("sync", record.repository, revision=r2)
        assert actual["published_revision"] == r2
        assert extracted == ["module.py"]
        r2_extracted = len(extracted)
        second_generation = api.list_aliases()[alias]
        assert second_generation != first_generation
        assert provider.next_revision is not None
        r3 = provider.next_revision
        assert service.run("status", record.repository)["indexed_revision"] == r2

        # Use only an isolated checkout of the published revision for serving R2.
        scoped_checkout = tmp_path / "serving"
        subprocess.run(["git", "clone", "-q", "-b", "knowledge", str(root), str(scoped_checkout)], check=True)
        subprocess.run(["git", "-C", str(scoped_checkout), "switch", "--detach", r2], check=True, capture_output=True)
        config = FetchCoreRuntimeConfig(
            backend="solr", backend_settings=settings, workspace=scoped_checkout,
            repository=record.repository, branch="knowledge", revision=r2, retrieval=retrieval(pin),
        )
        serving = RepositoryRetrievalApplicationService(repositories, config, providers=providers)
        readiness = RuntimeInspectionService(config, providers=providers).readiness()
        assert readiness["ready"] is True, readiness
        response = serving.search(SearchRequest(query="branch proof", repository=record.repository))
        matched = next(item for item in response.results if "branch proof" in item.content)
        assert matched.revision == r2
        checksum = "sha256:" + hashlib.sha256((scoped_checkout / "module.py").read_bytes()).hexdigest()
        source = serving.get_source(SourceReadRequest(matched.source_ref, revision=r2, checksum=checksum))
        assert source.revision == r2
        assert source.content.splitlines() == (scoped_checkout / "module.py").read_text().splitlines()
        wrong = service_from_runtime_config(replace(config, branch="user"), providers=providers)
        with pytest.raises(KnowledgeSearchError) as mismatch:
            wrong.search(SearchRequest(query="branch proof", repository=record.repository))
        assert mismatch.value.category == "snapshot_branch_mismatch"

        incompatible = RepositoryIndexApplicationService(
            repositories, backend_settings=settings, retrieval=retrieval("sha256:" + "b" * 64), providers=providers,
        )
        assert incompatible.run("plan", record.repository)["reason"] == "embedding_deployment_changed"
        with pytest.raises(KnowledgeSearchError) as identity:
            incompatible.run("sync", record.repository)
        assert identity.value.category == "rebuild_required"
        assert api.list_aliases()[alias] == second_generation

        inputs = provider.inputs
        extracted.clear()
        advanced = service.run("sync", record.repository, revision=r3)
        execution = cast(dict[str, object], advanced["execution"])
        assert advanced["published_revision"] == r3
        assert advanced["reason"] == "revision_advanced"
        assert execution["added"] == execution["updated"] == execution["deleted"] == 0
        assert provider.inputs == inputs
        assert extracted == []
        before_noop = set(api.list_collections())
        noop = service.run("sync", record.repository)
        assert noop["mode"] == "noop"
        assert set(api.list_collections()) == before_noop
        assert (root / "module.py").read_text() == "dirty workspace sentinel\n"
        assert (root / "untracked.txt").read_text() == "workspace notes"
        branch = subprocess.check_output(["git", "-C", str(root), "branch", "--show-current"], text=True)
        assert branch.strip() == "user"
        print(json.dumps({
            "ref": actual["selected_ref"], "r1": r1,
            "r2": {"revision": r2, "extracted": r2_extracted, "execution": actual["execution"],
                   "publication": actual["publication"]},
            "r3": {"revision": r3, "extracted": len(extracted), "execution": execution,
                   "publication": advanced["publication"]},
            "noop": noop["execution"],
        }))
    finally:
        if alias in api.list_aliases():
            api.delete_alias(alias)
        generation_prefix = "fcg-" + hashlib.sha256(alias.encode()).hexdigest()[:10] + "-"
        lock = "fetchcore-lock-" + hashlib.sha256(f"{alias}\0{record.repository}".encode()).hexdigest()[:20]
        for collection in set(api.list_collections()) - before:
            if collection in {seed, lock} or collection.startswith(generation_prefix):
                api.delete_collection(collection)
