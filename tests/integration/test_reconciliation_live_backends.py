"""Opt-in live old-generation reconciliation against disposable backend resources."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest

from fetchcore.adapters.retrieval.opensearch.backend import (
    OpenSearchIndexStore, OpenSearchSettings, UrllibOpenSearchTransport,
    _repository_alias as opensearch_alias,
)
from fetchcore.adapters.retrieval.opensearch.operational import OpenSearchOperationalIndex
from fetchcore.adapters.retrieval.qdrant.backend import (
    QdrantVectorIndexStore, QdrantVectorSettings, UrllibQdrantTransport,
)
from fetchcore.adapters.retrieval.qdrant.operational import QdrantOperationalIndex
from fetchcore.adapters.retrieval.solr.backend import (
    SolrIndexStore, SolrSettings, UrllibSolrTransport,
)
from fetchcore.adapters.retrieval.solr.index_contract import bind_indexing_contract_store
from fetchcore.adapters.retrieval.solr.reconciliation import rebuild_with_swap
from fetchcore.application import (
    FindSymbolRequest, GetRelatedRequest, RepositoryBinding,
    RetrievalApplicationService, SourceReadRequest,
)
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.application.indexing import IndexContext
from fetchcore.application.composition import EmbeddingProviderRegistry
from fetchcore.application.reconciliation import reconcile_index_context
from fetchcore.application.runtime_config import FetchCoreRuntimeConfig, ReconciliationSettings
from fetchcore.application.runtime_inspection import RuntimeInspectionService
from fetchcore.operational.solr_runtime import UrllibJsonClient
from fetchcore.repository import index_fingerprint
from fetchcore.repository.indexing import _canonical_payload
from fetchcore.retrieval.config import RetrievalConfig
from fetchcore.retrieval.contracts import KnowledgeSearchError


pytestmark = pytest.mark.skipif(
    "FETCHCORE_LIVE_RECONCILE_BACKEND" not in os.environ,
    reason="requires an explicitly selected live disposable backend",
)


class DeterministicEmbedder:
    provider_id = "reconciliation-test"
    model_id = "sha256-4"

    def __init__(self) -> None:
        self.vectors = 0

    def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        self.vectors += len(texts)
        return tuple(tuple((hashlib.sha256(text.encode()).digest()[i] + 1) / 256
                           for i in range(4)) for text in texts)


def _source(root: Path, repository: str):
    (root / "target.py").write_text("def exact_symbol():\n    return 42\n")
    (root / "caller.py").write_text(
        "from target import exact_symbol\n\n"
        "def caller():\n    return exact_symbol()\n",
    )
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Test",
                    "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture"],
                   check=True)
    revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"],
                                       text=True).strip()
    return prepare_repository_index_runtime(
        root, repository=repository, branch=None, revision=revision,
    )


def test_live_projection_integrity_after_a_same_head_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = os.environ["FETCHCORE_LIVE_RECONCILE_BACKEND"]
    if backend not in {"opensearch", "qdrant"}:
        pytest.skip("Solr parity is covered by its generation lifecycle smoke")
    repository = "integration/parity"
    token = uuid4().hex[:10]
    (tmp_path / "page.html").write_text('<script type="module" src="app.js"></script>\n')
    runtime = _source(tmp_path, repository)
    embedder = DeterministicEmbedder()
    embedder.provider_id = "ollama"

    def bound_driver(purpose, current=runtime):
        name = f"fetchcore-parity-{token}-{purpose}"
        clock = lambda: datetime.now(UTC).isoformat()
        if backend == "opensearch":
            settings = OpenSearchSettings.from_mapping({
                "url": os.environ["FETCHCORE_OPENSEARCH_URL"], "index": name,
            })
            store = OpenSearchIndexStore(UrllibOpenSearchTransport(settings), settings, clock=clock)
            return OpenSearchOperationalIndex(store, current)
        settings_q = QdrantVectorSettings.from_mapping({
            "url": os.environ["FETCHCORE_QDRANT_URL"], "collection": name,
            "embedding_model": "sha256-4", "vector_dimensions": 4,
        })
        store_q = QdrantVectorIndexStore(UrllibQdrantTransport(settings_q), settings_q,
                                         embedder, clock=clock)
        return QdrantOperationalIndex(store_q, current)

    driver = bound_driver("active")
    store = driver.store
    if backend == "opensearch":
        backend_settings = {"url": store.settings.url, "index": store.settings.index}
        retrieval = None
    else:
        backend_settings = {
            "url": store.settings.url, "collection": store.settings.collection,
            "embedding_model": "sha256-4", "vector_dimensions": 4,
        }
        retrieval = RetrievalConfig.from_mapping({
            "mode": "dense", "dense": {"enabled": True, "embedding": {
                "provider": "ollama", "model": "sha256-4", "dimensions": 4,
            }},
        })
    serving = RuntimeInspectionService(
        FetchCoreRuntimeConfig(
            backend="qdrant-vector" if backend == "qdrant" else backend,
            backend_settings=backend_settings, retrieval=retrieval,
            workspace=tmp_path, repository=repository, revision=runtime.revision,
        ),
        providers=EmbeddingProviderRegistry(factories={"ollama": lambda *_: embedder}),
    )
    with monkeypatch.context() as legacy:
        legacy.setattr(index_fingerprint, "INDEXING_CONTRACT_VERSION", "29")
        store.indexing_fingerprint = index_fingerprint.indexing_contract_fingerprint(runtime.indexer)
    old_snapshot = store.full_rebuild(runtime.indexer.index(tmp_path)).snapshot
    store.indexing_fingerprint = runtime.fingerprint
    assert driver.run("plan")["mode"] == "rebuild_required"
    assert serving.readiness()["checks"]["indexing_fingerprint"]["state"] == "incompatible"
    with pytest.raises(KnowledgeSearchError) as incompatible:
        driver.run("sync")
    assert incompatible.value.category == "rebuild_required"
    assert store.load_snapshot(repository) == old_snapshot
    driver.run("rebuild")
    report = serving.readiness()
    assert report["status"] == "ready", report
    baseline = store.load_snapshot(repository)
    previous = store.load_documents(repository)
    stable = next(doc.id for doc in previous if doc.path == "page.html")

    target = tmp_path / "target.py"
    original = target.read_bytes()
    target.write_bytes(original + b"\n")
    updated = driver.run("sync")["execution"]
    assert updated["updated"] == 1
    assert updated["snapshot"]["corpus_checksum"] == baseline.corpus_checksum
    assert updated["snapshot"]["semantic_corpus_digest"] != baseline.semantic_corpus_digest
    assert updated["snapshot"]["revision"] == baseline.revision
    target.write_bytes(original)
    planned = driver.run("plan")
    assert planned["planned_mutations"]["updated"] == 1
    assert driver.run("status")["mode"] == planned["mode"] == "incremental"
    restored = driver.run("sync")
    assert restored["execution"]["updated"] == 1
    terminal = store.load_snapshot(repository)
    assert terminal.indexing_fingerprint == runtime.fingerprint
    assert terminal.projection_fingerprint == baseline.projection_fingerprint
    assert terminal.semantic_corpus_digest == baseline.semantic_corpus_digest

    clean = bound_driver("clean")
    clean.run("rebuild")
    assert clean.store.load_snapshot(repository).semantic_corpus_digest == terminal.semantic_corpus_digest
    persisted = store.load_documents(repository)
    assert {_canonical_payload(doc) for doc in persisted} == {
        _canonical_payload(doc) for doc in clean.store.load_documents(repository)
    }
    html = next(doc for doc in persisted if doc.id == stable)
    assert html.evidence.structure.imports[0].kind == "html-module-script"
    assert driver.run("status")["mode"] == driver.run("plan")["mode"] == "noop"
    unchanged = driver.run("sync")["execution"]
    assert unchanged["noop"] is True
    assert unchanged["telemetry"]["backend_writes"] == 0
    assert unchanged["telemetry"]["embedding_requests"] == 0
    assert store.load_snapshot(repository) == terminal

    broken = tmp_path / "unsafe.py"
    broken.symlink_to(tmp_path / "target.py")
    assert driver.run("plan")["reason"] == "unsafe_snapshot"
    assert driver.run("status")["reason"] == "unsafe_snapshot"
    with pytest.raises(KnowledgeSearchError) as incomplete:
        driver.run("sync")
    assert incomplete.value.category == "unsafe_snapshot"
    assert store.load_snapshot(repository) == terminal
    broken.unlink()

    other_branch = prepare_repository_index_runtime(
        tmp_path, repository=repository, branch="other", revision=runtime.revision,
    )
    assert type(driver)(store, other_branch).run("plan")["mode"] == "incremental"

    old_target = next(doc for doc in previous if doc.path == "target.py")
    symbol = old_target.evidence.declarations[0].identity
    assert symbol is not None and runtime.revision is not None
    assert store.lookup_structural_documents(
        repository, runtime.revision, selector="incoming_identity", value=symbol.key, limit=8,
    ).documents
    target.rename(tmp_path / "renamed.py")
    git = ["git", "-C", str(tmp_path)]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-qm", "rename target"], check=True)
    revision = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    renamed = prepare_repository_index_runtime(tmp_path, repository=repository, branch=None,
                                               revision=revision)
    changed_driver = type(driver)(store, renamed)
    assert changed_driver.run("plan")["planned_mutations"]["deleted"] == 1
    assert changed_driver.run("sync")["execution"]["deleted"] == 1
    assert not store.lookup_structural_documents(
        repository, revision, selector="incoming_identity", value=symbol.key, limit=8,
    ).documents
    assert any(doc.id == stable for doc in store.load_documents(repository))


def test_live_solr_stage_reuse_checks_canonical_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if os.environ["FETCHCORE_LIVE_RECONCILE_BACKEND"] != "solr":
        pytest.skip("requires a disposable standalone Solr core")
    repository = "integration/stage-parity"
    runtime = _source(tmp_path, repository)
    configset = os.environ["FETCHCORE_SOLR_RECONCILE_CONFIGSET"]
    settings = SolrSettings.from_mapping({
        "url": os.environ["FETCHCORE_SOLR_URL"],
        "collection": f"fetchcore-stage-parity-{uuid4().hex[:10]}",
    })
    UrllibJsonClient().request(
        "GET", f"{settings.url}/admin/cores", timeout=settings.timeout_seconds,
        params={"action": "CREATE", "name": settings.collection, "configSet": configset, "wt": "json"},
    )
    store = bind_indexing_contract_store(
        SolrIndexStore(UrllibSolrTransport(settings), settings), runtime.indexer,
    )
    anchor = runtime.indexer.index(tmp_path)
    variant_file = tmp_path / "target.py"
    variant_file.write_bytes(variant_file.read_bytes() + b"\n")
    variant = runtime.indexer.index(tmp_path, previous_documents=anchor.documents)
    assert len(variant.changes.updated) == 1
    from fetchcore.projection import corpus_checksum
    assert corpus_checksum(variant.documents) == corpus_checksum(anchor.documents)
    rebuild = type(store).full_rebuild

    def interrupt(store, result):
        rebuild(store, result)
        raise RuntimeError("stage complete before activation")

    with monkeypatch.context() as fault:
        fault.setattr(type(store), "full_rebuild", interrupt)
        with pytest.raises(RuntimeError, match="stage complete before activation"):
            rebuild_with_swap(store, variant, configset=configset)
    cutover = rebuild_with_swap(store, anchor, configset=configset)
    assert cutover["reused_staged_generation"] is False
    assert {_canonical_payload(doc) for doc in store.load_documents(repository)} == {
        _canonical_payload(doc) for doc in anchor.documents
    }


def test_live_old_generation_reconciles_without_losing_prior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = os.environ["FETCHCORE_LIVE_RECONCILE_BACKEND"]
    repository = "integration/reconciliation"
    runtime = _source(tmp_path, repository)
    indexed = runtime.indexer.index(tmp_path)
    policy = ReconciliationSettings(mode="safe-auto", managed=True)
    token = uuid4().hex[:10]
    clock = lambda: datetime.now(UTC).isoformat()
    if backend == "opensearch":
        settings = OpenSearchSettings.from_mapping({
            "url": os.environ["FETCHCORE_OPENSEARCH_URL"],
            "index": f"fetchcore-reconcile-live-{token}",
        })
        store = OpenSearchIndexStore(UrllibOpenSearchTransport(settings), settings,
                                     clock=clock)
        store.repository = repository
        store.indexing_fingerprint = runtime.fingerprint
        alias = opensearch_alias(settings, repository)
        old = f"{alias}-old"
        mapping = store._generation_mapping(repository)
        properties = mapping["mappings"]["properties"]
        properties.pop("structural_names")
        store.transport.request("PUT", old, mapping)
        records, *_ = store._project_documents_with_telemetry(indexed.documents)
        for record in records:
            record.pop("structural_names", None)
        snapshot = store._snapshot(indexed, indexed_at=clock())
        store._bulk_upsert(old, (*records, snapshot.to_mapping()))
        store.transport.request("POST", f"{old}/_refresh", {})
        store.transport.request("POST", "_aliases", {"actions": [
            {"add": {"index": old, "alias": alias}},
        ]})
        context = IndexContext(tmp_path, "opensearch", runtime, store,
                               driver=OpenSearchOperationalIndex(store, runtime))
        report = reconcile_index_context(context, policy)
        assert report["schema_differences"]["missing_fields"] == ["structural_names"]
        assert report["ready"] is True
        assert store._alias_indexes(alias) != (old,)
        assert store.transport.request("GET", f"{old}/_mapping")
        assert store.load_snapshot(repository).revision == runtime.revision
        assert reconcile_index_context(context, policy)["action"] == "none"
        previous_alias = store._alias_indexes(alias)
        previous_snapshot = store.load_snapshot(repository)
        original_load = store.load_snapshot

        def fail_new_alias(name: str):
            if store._alias_indexes(alias) != previous_alias:
                raise KnowledgeSearchError("Injected post-promotion validation failure",
                                           category="index_update_failure")
            return original_load(name)

        with monkeypatch.context() as promotion_failure:
            promotion_failure.setattr(store, "load_snapshot", fail_new_alias)
            with pytest.raises(KnowledgeSearchError, match="Injected post-promotion"):
                reconcile_index_context(context, ReconciliationSettings(
                    mode="explicit-rebuild",
                ))
        assert store._alias_indexes(alias) == previous_alias
        assert store.load_snapshot(repository) == previous_snapshot
        assert reconcile_index_context(context, policy)["action"] == "none"
    elif backend == "qdrant":
        settings_q = QdrantVectorSettings.from_mapping({
            "url": os.environ["FETCHCORE_QDRANT_URL"],
            "collection": f"fetchcore-reconcile-live-{token}",
            "embedding_model": "sha256-4", "vector_dimensions": 4,
        })
        embedder = DeterministicEmbedder()
        store_q = QdrantVectorIndexStore(UrllibQdrantTransport(settings_q), settings_q,
                                         embedder, clock=clock)
        store_q.repository = repository
        store_q.indexing_fingerprint = "old-indexing-contract"
        first = store_q.full_rebuild(indexed)
        assert first.snapshot.active_collection is not None
        prior = first.snapshot.active_collection
        store_q.indexing_fingerprint = runtime.fingerprint
        context_q = IndexContext(tmp_path, "qdrant-vector", runtime, store_q,
                                 driver=QdrantOperationalIndex(store_q, runtime))
        before = embedder.vectors
        report_q = reconcile_index_context(context_q, policy)
        assert report_q["ready"] is True
        assert report_q["execution_result"]["telemetry"]["embedding_vectors_reused"] == len(indexed.documents)
        assert embedder.vectors == before + 1  # configured-provider probe only
        assert store_q.load_snapshot(repository).active_collection != prior
        assert prior in store_q._collection_names()
        active = store_q.load_snapshot(repository).active_collection
        assert active is not None
        store_q.transport.request("DELETE", f"collections/{active}/index/structural_names?wait=true")
        repaired = reconcile_index_context(context_q, policy)
        assert repaired["action"] == "add_payload_indexes"
        assert repaired["ready"] is True
        assert store_q.load_snapshot(repository).active_collection == active
        assert reconcile_index_context(context_q, policy)["action"] == "none"
    elif backend == "solr":
        configset = os.environ["FETCHCORE_SOLR_RECONCILE_CONFIGSET"]
        settings_s = SolrSettings.from_mapping({
            "url": os.environ["FETCHCORE_SOLR_URL"],
            "collection": f"fetchcore-reconcile-live-{token}",
        })
        client = UrllibJsonClient()
        client.request(
            "GET", f"{settings_s.url}/admin/cores",
            params={"action": "CREATE", "name": settings_s.collection,
                    "configSet": os.environ.get("FETCHCORE_SOLR_OLD_CONFIGSET", "fetchcore"),
                    "wt": "json"},
            timeout=settings_s.timeout_seconds,
        )
        store_s = bind_indexing_contract_store(
            SolrIndexStore(UrllibSolrTransport(settings_s), settings_s), runtime.indexer,
        )
        context_s = IndexContext(tmp_path, "solr", runtime, store_s)
        snapshot_method = type(store_s)._stage_snapshot

        def interrupt_during_rebuild(self, snapshot):
            if self.settings.collection != settings_s.collection:
                raise KeyboardInterrupt("Injected interruption during Solr staging")
            return snapshot_method(self, snapshot)

        with monkeypatch.context() as interruption:
            interruption.setattr(type(store_s), "_stage_snapshot", interrupt_during_rebuild)
            with pytest.raises(KeyboardInterrupt, match="Injected interruption"):
                reconcile_index_context(context_s, ReconciliationSettings(
                    mode="safe-auto", managed=True, solr_configset=configset,
                ))
        assert store_s.transport.get("select", {"q": "*:*", "rows": 0})["response"]["numFound"] == 0
        stage_method = type(store_s).full_rebuild

        def interrupt_after_stage(self, result):
            persisted = stage_method(self, result)
            if self.settings.collection != settings_s.collection:
                raise KnowledgeSearchError("Injected interruption after staging",
                                           category="index_update_failure")
            return persisted

        with monkeypatch.context() as interruption:
            interruption.setattr(type(store_s), "full_rebuild", interrupt_after_stage)
            with pytest.raises(KnowledgeSearchError, match="Injected interruption"):
                reconcile_index_context(context_s, ReconciliationSettings(
                    mode="safe-auto", managed=True, solr_configset=configset,
                ))
        assert store_s.transport.get("select", {"q": "*:*", "rows": 0})["response"]["numFound"] == 0
        # Resume in a new process; no Python object from staging survives.
        config_path = tmp_path.with_name(f"reconciliation-{token}.yml")
        config_path.write_text(
            "version: 1\nreconciliation:\n  mode: safe-auto\n"
            f"  managed: true\n  solr_configset: {configset}\n",
        )
        resumed = subprocess.run([
            sys.executable, "-m", "fetchcore.cli", "index",
            "--config", str(config_path), "--workspace", str(tmp_path),
            "--repository", repository, "--revision", str(runtime.revision),
            "--backend", "solr", "--backend-settings", json.dumps({
                "url": settings_s.url, "collection": settings_s.collection,
            }), "reconcile", "--json",
        ], capture_output=True, text=True, check=True, timeout=180)
        report_s = json.loads(resumed.stdout)["result"]
        store_s = bind_indexing_contract_store(
            SolrIndexStore(UrllibSolrTransport(settings_s), settings_s), runtime.indexer,
        )
        context_s = IndexContext(tmp_path, "solr", runtime, store_s)
        assert report_s["action"] == "staged_rebuild"
        assert report_s["ready"] is True
        assert report_s["execution_result"]["reused_staged_generation"] is True
        assert store_s.load_snapshot(repository).document_count == len(indexed.documents)
        application = RetrievalApplicationService(
            {repository: RepositoryBinding(repository, tmp_path, "solr")},
            navigation_store=lambda _binding: store_s,
        )
        definition = application.find_symbol(
            FindSymbolRequest("exact_symbol", repository)
        ).results[0]
        caller = application.find_symbol(
            FindSymbolRequest("caller", repository)
        ).results[0]
        assert application.get_related(GetRelatedRequest(
            caller.identity, repository, relation_types=("calls",),
        )).results
        assert "def exact_symbol" in application.get_source(SourceReadRequest(
            definition.source_ref, repository=repository, revision=definition.revision,
            checksum=definition.checksum,
        )).content
        prior = report_s["execution_result"]["preserved_previous_resource"]
        assert isinstance(prior, str)
        old_settings = SolrSettings.from_mapping({"url": settings_s.url, "collection": prior})
        old_store = SolrIndexStore(UrllibSolrTransport(old_settings), old_settings)
        assert old_store.transport.get("select", {"q": "*:*", "rows": 0})["response"]["numFound"] == 0
        assert reconcile_index_context(context_s, policy)["action"] == "none"
        active_snapshot = store_s.load_snapshot(repository)
        original_load = store_s.load_snapshot
        calls = 0

        def fail_post_cutover(name: str):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise KnowledgeSearchError("Injected post-cutover validation failure",
                                           category="index_update_failure")
            return original_load(name)

        monkeypatch.setattr(store_s, "load_snapshot", fail_post_cutover)
        with pytest.raises(KnowledgeSearchError, match="Injected post-cutover"):
            rebuild_with_swap(store_s, indexed, configset=configset, unique_stage=True)
        monkeypatch.setattr(store_s, "load_snapshot", original_load)
        assert store_s.load_snapshot(repository) == active_snapshot
        assert reconcile_index_context(context_s, policy)["action"] == "none"
        rebuilt = reconcile_index_context(context_s, ReconciliationSettings(
            mode="explicit-rebuild", solr_configset=configset,
        ))
        assert rebuilt["ready"] is True
        assert rebuilt["execution_result"]["preserved_previous_resource"] != prior
        assert old_store.transport.get("select", {"q": "*:*", "rows": 0})["response"]["numFound"] == 0
    else:
        raise ValueError("unsupported live reconciliation backend")


def test_live_qdrant_rebuilds_an_incompatible_embedding_deployment(tmp_path: Path) -> None:
    if os.environ["FETCHCORE_LIVE_RECONCILE_BACKEND"] != "qdrant":
        pytest.skip("requires disposable Qdrant")
    from fetchcore.adapters.retrieval.qdrant.backend import QdrantVectorBackend
    from fetchcore.retrieval.contracts import SearchIntent, SearchScope
    from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache

    class AxisEmbedder(DeterministicEmbedder):
        provider_id = "ollama"
        document_cache_fingerprint = "fixture-axis-v1"

        def __init__(self, axis: int) -> None:
            super().__init__()
            self.axis = axis

        def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            self.vectors += len(texts)
            return tuple(tuple(float(i == self.axis) for i in range(4)) for _ in texts)

    repository = "embedding-deployment/" + uuid4().hex[:10]
    settings = QdrantVectorSettings.from_mapping({
        "url": os.environ["FETCHCORE_QDRANT_URL"],
        "collection": "fetchcore-deployment-" + uuid4().hex[:10],
        "embedding_model": "sha256-4", "vector_dimensions": 4,
    })
    transport = UrllibQdrantTransport(settings)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime = _source(workspace, repository)
    pin_a, pin_b = ("sha256:" + label * 64 for label in ("a", "b"))
    a, b = AxisEmbedder(0), AxisEmbedder(1)

    def driver(pin: str, provider: AxisEmbedder, selected=runtime) -> QdrantOperationalIndex:
        cache = DocumentEmbeddingCache(tmp_path / "vectors", source_scope=repository, deployment_identity=pin)
        store = QdrantVectorIndexStore(
            transport, settings, provider, clock=lambda: datetime.now(UTC).isoformat(),
            embedding_deployment=pin, document_embedding_cache=cache,
        )
        return QdrantOperationalIndex(store, selected)

    first = driver(pin_a, a)
    try:
        source = runtime.indexer.index(workspace)
        original = first.store.full_rebuild(source)
        first.store.full_rebuild(source)
        assert a.vectors == len(source.documents)
        (workspace / "target.py").write_text("def exact_symbol():\n    return 23\n")
        current = prepare_repository_index_runtime(workspace, repository=repository, branch=None, revision=None)
        compatible = driver(pin_a, a, current)
        delta = current.indexer.index(workspace, previous_documents=compatible.store.load_documents(repository))
        assert compatible.store.incremental_sync(delta).telemetry.to_mapping()[
            "embedding_vectors_reused_from_projection"
        ] > 0
        snapshot_a = compatible.store.load_snapshot(repository)

        changed = driver(pin_b, b, current)
        for operation in ("plan", "status"):
            assert changed.run(operation)["reason"] == "embedding_deployment_changed"
        with pytest.raises(KnowledgeSearchError, match="Explicit Qdrant rebuild required"):
            changed.run("sync")
        with pytest.raises(KnowledgeSearchError, match="explicit rebuild required"):
            changed.store.reconcile_projection(delta, expected_snapshot=snapshot_a)
        assert changed.store.load_snapshot(repository) == snapshot_a

        retrieval = RetrievalConfig.from_mapping({
            "dense": {"enabled": True, "embedding": {
                "provider": "ollama", "model": "sha256-4", "dimensions": 4, "deployment_identity": pin_b,
            }},
        })
        backend = QdrantVectorBackend(embedding_factory=lambda settings, embedding: b)
        scope = SearchScope(
            workspace=workspace, repository=repository, revision=None,
            knowledge_types=(), max_results=5, retrieval=retrieval,
            settings={"url": settings.url, "collection": settings.collection,
                      "embedding_model": "sha256-4", "vector_dimensions": 4},
        )
        with pytest.raises(KnowledgeSearchError) as stale:
            backend.search(SearchIntent(canonical_query="exact_symbol"), scope, ())
        assert stale.value.category == "index_stale"
        assert b.vectors == 0
        rebuilt = changed.store.full_rebuild(current.indexer.index(workspace))
        assert rebuilt.snapshot.embedding_deployment == pin_b
        assert b.vectors == rebuilt.snapshot.document_count
        assert rebuilt.snapshot.active_collection != original.snapshot.active_collection
        assert rebuilt.snapshot.active_collection is not None
        points = tuple(changed.store._scroll_points(
            rebuilt.snapshot.active_collection, repository, with_vector=True,
        ))
        assert len(points) == rebuilt.snapshot.document_count
        assert all(point["vector"][""] == [0.0, 1.0, 0.0, 0.0] for point in points)
        assert backend.search(SearchIntent(canonical_query="exact_symbol"), scope, ()).results
    finally:
        first.store.reset(repository)
