"""Qualify component-only reuse through real SQLite and disposable SolrCloud."""

from __future__ import annotations

from dataclasses import replace
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter
from uuid import uuid4

import pytest

from fetchcore.adapters.retrieval.solr.backend import SolrSettings, UrllibSolrTransport
from fetchcore.adapters.retrieval.solr.cloud_lifecycle import UrllibSolrCloudCollectionsApi
from fetchcore.adapters.retrieval.sqlite.store import SQLiteIndexStore
from fetchcore.application.composition import EmbeddingProviderRegistry
from fetchcore.application import index_operations
from fetchcore.application.graph_navigation import NavigateGraphRequest
from fetchcore.application.indexing import build_index_context
from fetchcore.application.navigation import FindSymbolRequest, GetRelatedRequest
from fetchcore.application.runtime_config import FetchCoreRuntimeConfig, service_from_runtime_config
from fetchcore.application.runtime_inspection import RuntimeInspectionService
from fetchcore.application.service import SearchRequest, SourceReadRequest
from fetchcore.repository import index_fingerprint
from fetchcore.repository import snapshot_dependencies
from fetchcore.repository.extractors.languages.tree_sitter import TreeSitterStructuralExtractor
from fetchcore.repository.indexing import RepositoryIndexer
from fetchcore.repository.semantic import SemanticRelationEvidence
from fetchcore.retrieval.config import RetrievalConfig
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.retrieval.source_ref import format_source_ref


class Producer:
    csharp_version = "4:0.13.0"
    grammar = None

    def __init__(self) -> None:
        self.sources: list[str] = []
        self.embeddings: list[tuple[str, ...]] = []

    def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        self.embeddings.append(texts)
        return tuple((1.0,) + (0.0,) * 767 for _ in texts)


@pytest.fixture
def producer(monkeypatch: pytest.MonkeyPatch) -> Producer:
    try:
        language_pack = version("tree-sitter-language-pack")
    except PackageNotFoundError:
        language_pack = None
    if language_pack != "0.13.0":
        message = "component qualification requires the optional tree-sitter-language-pack==0.13.0"
        if "FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL" in os.environ:
            pytest.fail(message)
        pytest.skip(message)
    current = Producer()
    original_init = TreeSitterStructuralExtractor.__init__
    original_extract = RepositoryIndexer._documents_for_source
    original_version = index_fingerprint.version

    def init(extractor, language):
        original_init(extractor, language)
        if language == "csharp":
            extractor.indexing_contract_version = current.csharp_version

    def extract(indexer, source, **kwargs):
        current.sources.append(source.relative)
        return original_extract(indexer, source, **kwargs)

    def distribution(name):
        if name == "tree-sitter-c-sharp" and current.grammar is not None:
            return current.grammar
        return original_version(name)

    monkeypatch.setattr(TreeSitterStructuralExtractor, "__init__", init)
    monkeypatch.setattr(RepositoryIndexer, "_documents_for_source", extract)
    monkeypatch.setattr(index_fingerprint, "version", distribution)
    return current


def _commit(root: Path) -> str:
    _git(root, "add", ".")
    _git(root, "-c", "user.name=Component Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    return _git(root, "rev-parse", "HEAD")


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def _fixture(root: Path) -> str:
    root.mkdir()
    _git(root, "init", "-qb", "main")
    (root / "a.py").write_text("from b import target\ndef caller():\n    return target()\n", encoding="utf-8")
    (root / "b.py").write_text("def target():\n    return 'component proof'\n", encoding="utf-8")
    return _commit(root)


def _embedding(producer: Producer) -> EmbeddingProviderRegistry:
    class Provider:
        provider_id = "ollama"
        model_id = "embeddinggemma"
        document_cache_fingerprint = "component-proof-test"
        embed = staticmethod(producer.embed)

    return EmbeddingProviderRegistry({"ollama": lambda embedding, _settings: Provider()})


def _retrieval(hybrid: bool) -> RetrievalConfig | None:
    if not hybrid:
        return None
    return RetrievalConfig.from_mapping({
        "dense": {"enabled": True, "embedding": {"deployment_identity": "sha256:" + "1" * 64}},
        "hybrid": {"enabled": True},
    })


def _different_deployment(retrieval: RetrievalConfig) -> RetrievalConfig:
    return replace(retrieval, dense=replace(retrieval.dense, embedding=replace(
        retrieval.dense.embedding, deployment_identity="sha256:" + "2" * 64,
    )))


def _documents(store, repository):
    documents = store.load_documents(repository)
    return tuple(sorted((replace(doc, indexed_at="").to_mapping() for doc in documents), key=lambda d: d["id"]))


def _evidence(config, providers):
    reader = service_from_runtime_config(config, providers=providers)
    search = reader.search(SearchRequest(query="component proof"))
    hit = search.results[0]
    symbol = reader.find_symbol(FindSymbolRequest("a.caller", revision=config.revision))
    related = reader.get_related(GetRelatedRequest(symbol.results[0].identity, relation_types=("calls",)))
    assert related.results
    source = reader.get_source(SourceReadRequest(hit.source_ref, revision=hit.revision,
                                                checksum=hit.metadata["source_checksum"]))
    assert "component proof" in source.content
    hits = tuple(
        (item.id, item.score, item.content, item.source_ref, item.revision, item.checksum,
         item.metadata["source_checksum"], item.observations, item.relationships)
        for item in search.results
    )
    reread = source.to_mapping()
    reread.pop("snapshot_generation", None)
    return hits, symbol.results, related.results, reread


def _run_reuse(driver, producer: Producer, label: str) -> None:
    producer.sources.clear()
    producer.embeddings.clear()
    for operation in ("plan", "status", "sync"):
        started = perf_counter()
        report = driver.run(operation)
        print(f"{label} {operation}: {(perf_counter() - started) * 1000:.1f} ms")
        assert report["mode"] == "noop", report["reason"]
        assert report["reason"] == "unused_csharp_extractor"
        assert report["incremental_possible"] is False
    assert producer.sources == []
    assert producer.embeddings == []


def _blocked(driver, reason: str) -> None:
    for operation in ("plan", "status"):
        report = driver.run(operation)
        assert (report["mode"], report["reason"]) == ("rebuild_required", reason)
    with pytest.raises(KnowledgeSearchError) as exc:
        driver.run("sync")
    assert exc.value.category == "rebuild_required"


@pytest.mark.parametrize("hybrid", [False, True], ids=["lexical", "hybrid"])
def test_sqlite_reuse_matches_clean_rebuild(tmp_path: Path, producer: Producer, hybrid: bool, monkeypatch) -> None:
    if hybrid:
        pytest.importorskip("sqlite_vec")
    root = tmp_path / "corpus"
    revision = _fixture(root)
    repo = "component/sqlite"
    providers = _embedding(producer)
    retrieval = _retrieval(hybrid)

    def context(data, at=revision, profile=retrieval):
        data.mkdir(mode=0o700, exist_ok=True)
        return build_index_context(workspace=root, repository=repo, branch="main", revision=at,
                                   backend="sqlite", backend_settings={
                                       "data_dir": str(data), "component_snapshot_reuse": True,
                                   },
                                   retrieval=profile, providers=providers)

    data = tmp_path / "active"
    prior = context(data)
    build = prior.driver.run("rebuild")
    assert len(producer.sources) == 2
    assert sum(map(len, producer.embeddings)) == (3 if hybrid else 0)
    assert isinstance(prior.store, SQLiteIndexStore)
    before = prior.store.load_snapshot(repo)
    files_before = prior.store.path.read_bytes()
    producer.csharp_version = "5:0.13.0"
    upgraded = context(data)
    assert prior.runtime.fingerprint != upgraded.runtime.fingerprint

    with monkeypatch.context() as patch:
        def write(*args, **kwargs):
            pytest.fail("compatible reuse attempted a SQLite publication")
        patch.setattr(SQLiteIndexStore, "publish", write)
        _run_reuse(upgraded.driver, producer, f"SQLite {hybrid=}")
    assert upgraded.store.load_snapshot(repo) == before
    assert prior.store.path.read_bytes() == files_before
    if retrieval is not None:
        mismatch = context(data, profile=_different_deployment(retrieval)).driver.run("status")
        assert mismatch["mode"] == "rebuild_required"

    def config(directory):
        return FetchCoreRuntimeConfig(backend="sqlite", workspace=root, repository=repo, branch="main",
                                     revision=revision, backend_settings={
                                         "data_dir": str(directory), "component_snapshot_reuse": True,
                                     },
                                     **({"retrieval": retrieval} if retrieval else {}))

    assert RuntimeInspectionService(config(data), providers=providers).readiness()["ready"]
    clean_data = tmp_path / "clean"
    clean = context(clean_data)
    producer.sources.clear()
    producer.embeddings.clear()
    started = perf_counter()
    rebuilt = clean.driver.run("rebuild")
    print(f"SQLite {hybrid=} rebuild: {(perf_counter() - started) * 1000:.1f} ms, "
          f"{len(producer.sources)} extractions, {sum(map(len, producer.embeddings))} embeddings, "
          f"{rebuilt['execution']['added']} canonical inserts")
    assert rebuilt["execution"]["document_count"] == build["execution"]["document_count"] == 3
    reference = clean.store.load_snapshot(repo)
    assert reference.semantic_corpus_digest == before.semantic_corpus_digest
    assert reference.corpus_checksum == before.corpus_checksum
    assert _documents(upgraded.store, repo) == _documents(clean.store, repo)
    assert _evidence(config(data), providers) == _evidence(config(clean_data), providers)
    (root / "New.cs").write_text("namespace Demo;\nclass Foo { void Bar() {} }\n", encoding="utf-8")
    _blocked(context(data).driver, "component_reuse_requires_unchanged_revision")
    new_revision = _commit(root)
    _blocked(context(data, new_revision).driver, "component_reuse_requires_unchanged_revision")
    next_context = context(data, new_revision)
    original_snapshot = SQLiteIndexStore.snapshot
    with monkeypatch.context() as patch:
        def fail_during_commit(store, db, **kwargs):
            observed = original_snapshot(store, db, **kwargs)
            if observed.generation != before.generation:
                raise RuntimeError("interrupt before committing new manifest")
            return observed
        patch.setattr(SQLiteIndexStore, "snapshot", fail_during_commit)
        with pytest.raises(RuntimeError, match="interrupt before committing"):
            next_context.driver.run("rebuild")
    assert upgraded.store.load_snapshot(repo) == before
    next_context.driver.run("rebuild")
    assert next_context.store.load_snapshot(repo).revision == new_revision


@pytest.mark.parametrize("control,reason", [
    ("mixed", "csharp_extractor_used"), ("grammar", "parser_runtime_changed"),
    ("legacy", "dependency_manifest_missing"), ("legacy-exact", "dependency_manifest_missing"),
    ("incomplete", "dependency_manifest_invalid"),
    ("shared", "indexing_contract_changed"), ("documents", "indexing_contract_changed"),
    ("foreign-producer", "indexing_contract_changed"),
    ("indirect", "indexing_contract_changed"),
])
def test_sqlite_unsafe_dependencies_require_rebuild(tmp_path, producer, monkeypatch, control, reason) -> None:
    root = tmp_path / "corpus"
    revision = _fixture(root)
    if control in ("mixed", "grammar"):
        (root / "Case.cs").write_text("namespace Demo;\nclass Foo { void Bar() {} }\n", encoding="utf-8")
        revision = _commit(root)
    if control == "documents":
        policy = root / ".fetchcore/document-indexing.yaml"
        policy.parent.mkdir()
        policy.write_text("enabled: true\n", encoding="utf-8")
        revision = _commit(root)
    if control == "indirect":
        # The extension can read the runtime when resolving Python documents.
        # Its unchanged contract ID does not establish C# independence.
        class Resolver:
            indexing_contract_id = "example.indirect-dependency"
            indexing_contract_version = "1"

            def resolve(self, documents):
                dependency = SemanticRelationEvidence("references", producer.csharp_version)
                return tuple(
                    replace(doc, evidence=replace(
                        doc.evidence, relations=replace(
                            doc.evidence.relations, semantic=(*doc.evidence.relations.semantic, dependency),
                        ),
                    )) for doc in documents
                )

        class Pack:
            pack_id = "example.pack"
            version = "1"

            def matches(self, workspace): return True
            def configure(self, config, *, apply_defaults): return config
            def source_interpreters(self): return ()
            def semantic_enrichers(self): return ()
            def corpus_resolvers(self): return (Resolver(),)

        monkeypatch.setattr(index_operations, "default_repository_knowledge_packs", lambda *a, **kw: (Pack(),))
    data = tmp_path / "data"
    data.mkdir(mode=0o700)

    def context():
        return build_index_context(workspace=root, repository="component/control", branch="main",
                                   revision=revision, backend="sqlite", backend_settings={
                                       "data_dir": str(data), "component_snapshot_reuse": True,
                                   })

    prior = context()
    if control == "documents":
        # An otherwise unchanged corpus with the independently configured
        # shared document channel must never obtain the source-local proof.
        assert prior.runtime.indexer.document_policy.enabled
    prior.driver.run("rebuild")
    if control == "foreign-producer":
        producer.csharp_version = "5:0.13.0"
        other = context().runtime.indexer.index(root)
        prior.store.full_rebuild(other)
    old_digest = prior.store.load_snapshot(prior.runtime.repository).semantic_corpus_digest
    generation = prior.store.generation()
    if control in ("legacy", "legacy-exact", "incomplete"):
        with prior.store.transaction(write=True) as db:
            if control.startswith("legacy"):
                db.execute("DROP TABLE indexing_dependencies")
            else:
                raw = db.execute("SELECT payload FROM indexing_dependencies").fetchone()["payload"]
                manifest = json.loads(raw)
                del manifest["body"]["source_admission"]
                db.execute("UPDATE indexing_dependencies SET payload = ?", (json.dumps(manifest),))
    if control == "grammar":
        producer.grammar = "0.25.0" if version("tree-sitter-c-sharp") != "0.25.0" else "0.24.0"
    elif control != "legacy-exact":
        producer.csharp_version = "5:0.13.0"
    if control == "shared":
        monkeypatch.setattr(index_fingerprint, "INDEXING_CONTRACT_VERSION", "test-next")
    next_context = context()
    assert (next_context.runtime.fingerprint == prior.runtime.fingerprint) == (control in ("grammar", "legacy-exact"))
    _blocked(next_context.driver, reason)
    assert next_context.store.generation() == generation
    next_context.driver.run("rebuild")
    assert next_context.store.generation() != generation
    if control == "indirect":
        assert next_context.store.load_snapshot(prior.runtime.repository).semantic_corpus_digest != old_digest


def test_sqlite_default_does_not_require_a_component_manifest(tmp_path, producer) -> None:
    root = tmp_path / "corpus"
    revision = _fixture(root)
    data = tmp_path / "data"
    data.mkdir(mode=0o700)

    def context(**settings):
        return build_index_context(workspace=root, repository="component/default", branch="main",
                                   revision=revision, backend="sqlite",
                                   backend_settings={"data_dir": str(data), **settings})

    current = context()
    current.driver.run("rebuild")
    snapshot = current.store.load_snapshot(current.runtime.repository)
    assert snapshot.indexing_dependencies is None
    assert not current.runtime.indexer.capture_source_admission
    assert current.driver.run("sync")["mode"] == "noop"
    _blocked(context(component_snapshot_reuse=True).driver, "dependency_manifest_missing")
    assert current.store.load_snapshot(current.runtime.repository) == snapshot


def test_sqlite_component_reuse_stops_on_head_change_during_scan(tmp_path, producer, monkeypatch) -> None:
    root = tmp_path / "corpus"
    revision = _fixture(root)
    data = tmp_path / "data"
    data.mkdir(mode=0o700)

    def context():
        return build_index_context(workspace=root, repository="component/race", branch="main",
                                   revision=revision, backend="sqlite", backend_settings={
                                       "data_dir": str(data), "component_snapshot_reuse": True,
                                   })

    prior = context()
    prior.driver.run("rebuild")
    snapshot = prior.store.load_snapshot(prior.runtime.repository)
    producer.csharp_version = "5:0.13.0"
    scan = snapshot_dependencies.scan_repository_text

    def advance_after_scan(*args, **kwargs):
        sources = scan(*args, **kwargs)
        _git(root, "-c", "user.name=Component Test", "-c", "user.email=test@example.invalid",
             "commit", "--allow-empty", "-qm", "concurrent revision")
        return sources

    monkeypatch.setattr(snapshot_dependencies, "scan_repository_text", advance_after_scan)
    upgraded = context()
    with pytest.raises(KnowledgeSearchError) as exc:
        upgraded.driver.run("sync")
    assert exc.value.metadata["reason"] == "component_reuse_requires_unchanged_revision"
    assert upgraded.store.load_snapshot(prior.runtime.repository) == snapshot


@pytest.mark.skipif("FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL" not in os.environ, reason="needs a disposable SolrCloud")
@pytest.mark.parametrize("hybrid", [False, True], ids=["lexical", "hybrid"])
def test_solrcloud_reuse_matches_clean_rebuild(tmp_path, producer, hybrid, monkeypatch) -> None:
    from fetchcore.adapters.retrieval.solr.cloud_lifecycle import _generation_prefix

    root = tmp_path / "corpus"
    revision = _fixture(root)
    suffix = uuid4().hex[:10]
    repo = f"component/{suffix}"
    alias = f"fc-component-{suffix}"
    clean_alias = f"{alias}-clean"
    graph_alias = f"{alias}_graph"
    endpoint = os.environ["FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL"]
    configset = os.environ.get("FETCHCORE_SOLR_CLOUD_LIFECYCLE_CONFIGSET", "fetchcore-projection-v3")
    api = UrllibSolrCloudCollectionsApi(SolrSettings.from_mapping({
        "url": endpoint, "collection": alias, "deployment_mode": "solrcloud", "configset": configset,
        "timeout_seconds": 45,
    }))
    providers = _embedding(producer)
    retrieval = _retrieval(hybrid)

    def settings(name):
        return {"url": endpoint, "collection": name, "deployment_mode": "solrcloud", "configset": configset,
                "timeout_seconds": 45, "component_snapshot_reuse": True}

    def context(name, at=revision, profile=retrieval):
        return build_index_context(workspace=root, repository=repo, branch="main", revision=at,
                                   backend="solr", backend_settings=settings(name), retrieval=profile,
                                   providers=providers)

    def config(name):
        return FetchCoreRuntimeConfig(backend="solr", backend_settings=settings(name),
                                     workspace=root, repository=repo, branch="main", revision=revision,
                                     **({"retrieval": retrieval} if retrieval else {}))

    seeds = [f"{name}-seed" for name in (alias, clean_alias)]
    try:
        for name, seed in zip((alias, clean_alias), seeds, strict=True):
            api.create_collection(seed, configset)
            api.set_alias(name, seed)
        prior = context(alias)
        prior.driver.run("rebuild")
        assert len(producer.sources) == 2
        assert sum(map(len, producer.embeddings)) == (3 if hybrid else 0)
        active = prior.driver.manager.active_collection()
        snapshot = prior.store.load_snapshot(repo)
        records = prior.store._load_projection_records(repo)
        if not hybrid:
            prior.driver.run("graph-rebuild")
            reader = service_from_runtime_config(config(alias), providers=providers)
            seed = reader.find_symbol(FindSymbolRequest("a.caller")).results[0].identity
            graph_request = NavigateGraphRequest(seed, revision=revision, relation_types=("calls",))
            graph = reader.navigate_graph(graph_request)
            assert graph.edges

        producer.csharp_version = "5:0.13.0"
        upgraded = context(alias)
        collections_before = sorted(api.list_collections())
        aliases_before = api.list_aliases()
        original_request = UrllibSolrCloudCollectionsApi._request

        with monkeypatch.context() as patch:
            def request(client, action, **parameters):
                assert action in {"LIST", "LISTALIASES", "CLUSTERSTATUS"}, action
                return original_request(client, action, **parameters)

            def update(*args, **kwargs):
                pytest.fail("compatible reuse attempted to update Solr documents")
            patch.setattr(UrllibSolrCloudCollectionsApi, "_request", request)
            patch.setattr(UrllibSolrTransport, "post", update)
            _run_reuse(upgraded.driver, producer, f"SolrCloud {hybrid=}")
        assert api.list_aliases() == aliases_before
        assert sorted(api.list_collections()) == collections_before
        assert upgraded.driver.manager.active_collection() == active
        assert upgraded.store.load_snapshot(repo) == snapshot
        assert upgraded.store._load_projection_records(repo) == records
        if retrieval is not None:
            _blocked(context(alias, profile=_different_deployment(retrieval)).driver, "embedding_deployment_changed")
        if not hybrid:
            reused_graph = reader.navigate_graph(graph_request)
            assert reused_graph.edges == graph.edges
            assert reused_graph.generation == graph.generation

        clean = context(clean_alias)
        producer.sources.clear()
        producer.embeddings.clear()
        started = perf_counter()
        rebuilt = clean.driver.run("rebuild")
        print(f"SolrCloud {hybrid=} rebuild: {(perf_counter() - started) * 1000:.1f} ms, "
              f"{len(producer.sources)} extractions, {sum(map(len, producer.embeddings))} embedding inputs, "
              f"{rebuilt['execution']['telemetry']['backend_writes']} writes")
        reference = clean.store.load_snapshot(repo)
        assert reference.corpus_checksum == snapshot.corpus_checksum
        assert reference.semantic_corpus_digest == snapshot.semantic_corpus_digest
        assert _documents(upgraded.store, repo) == _documents(clean.store, repo)
        assert _evidence(config(alias), providers) == _evidence(config(clean_alias), providers)
        if not hybrid:
            clean.driver.run("graph-rebuild")
            reference_graph = service_from_runtime_config(config(clean_alias)).navigate_graph(graph_request)
            assert reference_graph.edges == graph.edges
        producer.grammar = "0.24.0" if version("tree-sitter-c-sharp") == "0.25.0" else "0.25.0"
        _blocked(context(clean_alias).driver, "parser_runtime_changed")
        with pytest.raises(KnowledgeSearchError, match="dependencies require"):
            service_from_runtime_config(config(clean_alias), providers=providers).search(SearchRequest("component proof"))
        with pytest.raises(KnowledgeSearchError, match="snapshot indexing contract"):
            service_from_runtime_config(replace(config(clean_alias), branch=None), providers=providers).get_source(
                SourceReadRequest(format_source_ref(repo, "b.py"), revision=revision),
            )
        producer.grammar = None
        if not hybrid:
            _git(root, "-c", "user.name=Component Test", "-c", "user.email=test@example.invalid",
                 "commit", "--allow-empty", "-qm", "advance revision without touching source bytes")
            advanced = _git(root, "rev-parse", "HEAD")
            fresh = context(clean_alias, advanced)
            assert fresh.driver.run("sync")["mode"] == "incremental"
            assert any(doc.revision == revision for doc in fresh.store.load_documents(repo))
            reader = service_from_runtime_config(replace(config(clean_alias), revision=advanced, branch=None))
            assert reader.get_source(SourceReadRequest(format_source_ref(repo, "b.py"), revision=advanced)).revision == advanced
        (root / "New.cs").write_text("namespace Demo;\nclass Foo { void Bar() {} }\n", encoding="utf-8")
        current = _commit(root)
        _blocked(context(alias, current).driver, "component_reuse_requires_unchanged_revision")
        assert context(alias, current).driver.manager.active_collection() == active
    finally:
        for owned_alias in (graph_alias, f"{clean_alias}_graph", alias, clean_alias):
            if owned_alias in api.list_aliases():
                api.delete_alias(owned_alias)
        prefixes = tuple(_generation_prefix(name) for name in (alias, clean_alias, graph_alias, f"{clean_alias}_graph"))
        for collection in api.list_collections():
            if collection in seeds or collection.startswith(prefixes):
                api.delete_collection(collection)
