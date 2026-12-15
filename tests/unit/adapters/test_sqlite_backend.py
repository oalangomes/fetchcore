"""Exercise the embedded adapter through the existing index and serving contracts."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from fetchcore.adapters.retrieval.sqlite.backend import SQLiteBackend
from fetchcore.adapters.retrieval.sqlite.store import SQLiteIndexStore, probe_sqlite_runtime
from fetchcore.application.composition import EmbeddingProviderRegistry
from fetchcore.application.indexing import RepositoryIndexApplicationService, build_index_context
from fetchcore.application.navigation import FindSymbolRequest, GetRelatedRequest
from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.application.repository_serving import RepositoryRetrievalApplicationService
from fetchcore.application.runtime_config import FetchCoreRuntimeConfig, service_from_runtime_config
from fetchcore.application.runtime_inspection import RuntimeInspectionService
from fetchcore.application.service import SearchRequest, SourceReadRequest
from fetchcore.repository.registry import RepositoryRegistryError
from fetchcore.retrieval.config import RetrievalConfig
from fetchcore.retrieval.contracts import AllOf, Anchor, AnyOf, KnowledgeSearchError, QueryExpansion, SearchIntent, Term
from fetchcore.serving.search_response import decode_search_response_f1, serialize_search_response


@pytest.fixture
def fixture(tmp_path: Path) -> Iterator[tuple[Path, RepositoryApplicationService, FetchCoreRuntimeConfig]]:
    repo = tmp_path.resolve() / "source"
    repo.mkdir()
    data = tmp_path.resolve() / "data"
    data.mkdir(mode=0o700)
    (repo / "service.py").write_text("import os\n\ndef sentinel():\n    return 'alpha beta'\n", encoding="utf-8")
    (repo / "alternate.py").write_text("def fallback():\n    return 'alpha gamma'\n", encoding="utf-8")
    repositories = RepositoryApplicationService(cache_root=tmp_path / "registry", allowed_roots=(repo,))
    record = repositories.add(str(repo))
    config = FetchCoreRuntimeConfig(backend="sqlite", backend_settings={"data_dir": str(data)})
    yield repo, repositories, replace(config, workspace=repo, repository=record.repository)


def _context(config: FetchCoreRuntimeConfig, *, revision: str | None = None, branch: str | None = None):
    assert config.repository is not None
    return build_index_context(
        workspace=config.workspace, repository=config.repository, branch=branch, revision=revision,
        backend=config.backend, backend_settings=dict(config.backend_settings), retrieval=config.retrieval,
    )


def _store(config: FetchCoreRuntimeConfig) -> SQLiteIndexStore:
    store = _context(config).store
    assert isinstance(store, SQLiteIndexStore)
    return store


def test_registered_lifecycle_and_serving(fixture) -> None:
    repo, repositories, config = fixture
    repository = config.repository
    writer = RepositoryIndexApplicationService(repositories, backend="sqlite", backend_settings=config.backend_settings)
    reader = RepositoryRetrievalApplicationService(repositories, config, bind_repository=repository)
    assert writer.run("plan", repository)["mode"] == "initial"
    assert writer.run("status", repository)["mode"] == "initial"
    assert not list(_store(config).directory.iterdir())
    with pytest.raises(KnowledgeSearchError) as error:
        reader.search(SearchRequest(query="alpha"))
    assert error.value.category == "snapshot_missing"
    assert not list(_store(config).directory.iterdir())
    with pytest.raises(KnowledgeSearchError) as error:
        writer.run("sync", repository)
    assert error.value.category == "snapshot_missing"

    assert writer.run("rebuild", repository)["mode"] == "rebuild"
    inspector = RuntimeInspectionService(config)
    doctor = inspector.doctor()
    assert doctor.healthy
    assert next(check for check in doctor.checks if check.name == "backend_connectivity").to_mapping() == {
        "name": "backend_connectivity", "status": "ok", "version": sqlite3.sqlite_version,
    }
    assert inspector.readiness()["ready"]
    assert writer.run("plan", repository)["mode"] == "noop"
    assert writer.run("sync", repository)["mode"] == "noop"
    assert writer.run("status", repository)["mode"] == "noop"
    assert not inspector.capabilities()["graph"]["bounded_navigation"]

    response = reader.search(SearchRequest(intent=SearchIntent(anchors=(Anchor("path", "alternate.py"),))))
    assert response.metadata["targeted"]["outcome"] == "exact_unique"
    response = reader.search(SearchRequest(query="beta"))
    hit = response.results[0]
    assert hit.observations
    encoded = serialize_search_response(response.to_mapping(), response_format="f1")
    assert decode_search_response_f1(encoded) == response.to_mapping()
    result = reader.get_source(SourceReadRequest(hit.source_ref, revision=hit.revision,
                                                checksum=hit.metadata["source_checksum"]))
    assert "def sentinel()" in result.content
    symbol = reader.find_symbol(FindSymbolRequest("service.sentinel", revision=hit.revision))
    assert symbol.results
    assert reader.find_symbol(FindSymbolRequest(" \tservice.sentinel\t ", revision=hit.revision)) == symbol
    assert reader.get_related(GetRelatedRequest(hit.source_ref, relation_types=("imports",))).results

    (repo / "service.py").write_text("def replacement():\n    return 'delta'\n", encoding="utf-8")
    (repo / "alternate.py").unlink()
    assert not inspector.readiness()["ready"]
    with pytest.raises(KnowledgeSearchError) as error:
        reader.get_source(SourceReadRequest(hit.source_ref, revision=hit.revision))
    assert error.value.category == "source_revision_mismatch"
    assert reader.search(SearchRequest(query="alpha")).results  # Prior published view.
    assert writer.run("sync", repository)["mode"] == "incremental"
    assert not reader.search(SearchRequest(query="alpha")).results
    assert not reader.find_symbol(FindSymbolRequest("sentinel")).results
    assert not reader.get_related(GetRelatedRequest(hit.source_ref, relation_types=("imports",))).results
    assert reader.search(SearchRequest(query="delta")).results


def test_boolean_exact_scope_and_literal_fts_syntax(fixture) -> None:
    _, repositories, config = fixture
    RepositoryIndexApplicationService(
        repositories, backend="sqlite", backend_settings=config.backend_settings,
    ).run("rebuild", config.repository)
    service = RepositoryRetrievalApplicationService(repositories, config, bind_repository=config.repository)
    exact = SearchIntent(expression=AnyOf((
        AllOf((Term("alpha"), Term("beta"))),
        AllOf((Anchor("qualified_symbol", "alternate.fallback"), Term("missing"))),
    )), expansions=(QueryExpansion("gamma", "optional"),))
    assert [hit.source for hit in service.search(SearchRequest(intent=exact)).results] == ["service.py"]
    both = replace(exact, expression=AnyOf((Anchor("identifier", "sentinel"), Term("alpha gamma"))))
    assert {hit.source for hit in service.search(SearchRequest(intent=both)).results} == {"service.py", "alternate.py"}
    outside = replace(config, repository_paths=("service.py",))
    scoped = RepositoryRetrievalApplicationService(repositories, outside, bind_repository=config.repository)
    assert [hit.source for hit in scoped.search(SearchRequest(query="alpha")).results] == ["service.py"]
    result = service.search(SearchRequest(intent=SearchIntent(exact_terms=('beta" OR content:*',))))
    assert not result.results
    assert len(service.search(SearchRequest(query="alpha")).results) == 2
    with pytest.raises(KnowledgeSearchError) as error:
        service.search(SearchRequest(intent=SearchIntent(expression=Term("*"))))
    assert error.value.category == "unsupported_semantics"
    with pytest.raises(KnowledgeSearchError) as error:
        service.search(SearchRequest(intent=SearchIntent(expression=Anchor("path", "../outside"))))
    assert error.value.category == "unauthorized_source"
    for selection in (
        {"dense": {"enabled": True}},
        {"reranking": {"enabled": True, "scorer": {"id": "test", "version": "1"}, "window_size": 8}},
    ):
        unsupported = replace(config, retrieval=RetrievalConfig.from_mapping(selection))
        with pytest.raises(KnowledgeSearchError) as error:
            RepositoryRetrievalApplicationService(
                repositories, unsupported, bind_repository=config.repository,
            ).search(SearchRequest(query="alpha"))
        assert error.value.category == "unsupported_capability"


@pytest.mark.parametrize("mode", ["lexical", "dense", "hybrid"])
def test_path_scoped_chunks_through_serving(fixture, mode: str) -> None:
    repo, repositories, lexical_config = fixture
    repository = lexical_config.repository
    assert repository is not None
    parts = ["def alpha():\n    return 'alpha'\n", "def beta():\n    return 'alpha beta'\n",
             "def gamma():\n    return 'alpha gamma'\n"]
    source = repo / "service.py"
    source.write_text("\n\n".join(parts), encoding="utf-8")
    (repo / "nested").mkdir()
    (repo / "nested" / "service.py").write_text(parts[0], encoding="utf-8")
    (repo / "distractor.py").write_text(
        "\n\n".join(f"def distractor_{i}():\n    return 'alpha beta gamma'\n" for i in range(81)),
        encoding="utf-8",
    )
    calls: list[tuple[str, ...]] = []

    class Provider:
        provider_id = "ollama"
        model_id = "embeddinggemma"
        document_cache_fingerprint = "scoped-test-provider"

        def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            calls.append(texts)
            # Unscoped dense ranking would fill the whole window before reaching the target.
            return tuple(
                ((0.0, 1.0) if text == "alpha beta gamma"
                 or ("distractor.py" in text and "distractor_80" not in text) else (1.0, 0.0))
                + (0.0,) * 766 for text in texts
            )

    providers = EmbeddingProviderRegistry({"ollama": lambda _embedding, _settings: Provider()})
    config = lexical_config
    if mode != "lexical":
        pytest.importorskip("sqlite_vec")
        config = replace(config, retrieval=RetrievalConfig.from_mapping({
            "dense": {"enabled": True, "embedding": {"deployment_identity": "sha256:" + "1" * 64}},
            "hybrid": {"enabled": mode == "hybrid"},
        }))
    writer = RepositoryIndexApplicationService(
        repositories, backend="sqlite", backend_settings=config.backend_settings,
        retrieval=config.retrieval, providers=providers,
    )
    writer.run("rebuild", repository)
    before = _store(config).load_snapshot(repository)
    reader = RepositoryRetrievalApplicationService(
        repositories, config, bind_repository=repository, providers=providers,
    )
    calls.clear()

    def search(path: str, *, text: str = "", limit: int = 10, kind: str = "path"):
        return reader.search(SearchRequest(
            intent=SearchIntent(canonical_query=text, anchors=(Anchor(kind, path),)), limit=limit,
        ))

    single = search("alternate.py", text="irrelevant")
    assert single.metadata["targeted"]["outcome"] == "exact_unique"
    assert single.metadata["effective_channel"] == "targeted"
    assert single.metadata["snapshot_generation"] == before.generation
    assert not calls
    plural = search("service.py")
    assert plural.metadata["targeted"]["outcome"] == "exact_ambiguous"
    assert plural.metadata["effective_channel"] == "structured"
    assert plural.metadata["snapshot_generation"] == before.generation
    assert len(plural.results) == 3
    assert not calls
    assert not search("nested").results  # Directory prefixes never widen the exact anchor.
    assert not search("absent.py").results
    assert not calls
    ref = plural.results[0].source_ref
    ranked = search(ref, text="alpha beta gamma", kind="source_ref")
    assert {hit.id for hit in ranked.results} == {hit.id for hit in plural.results}
    assert ranked.metadata["effective_channel"] == mode
    assert ranked.metadata["snapshot_generation"] == before.generation
    assert calls == ([] if mode == "lexical" else [("alpha beta gamma",)])
    if mode == "hybrid":
        assert all("lexical_rank" in hit.metadata and "dense_rank" in hit.metadata for hit in ranked.results)
    for hit in ranked.results:
        assert (hit.source, hit.source_ref, hit.revision) == ("service.py", ref, before.revision)
        assert hit.line_start and hit.line_end and hit.checksum
        assert hit.metadata["source_checksum"] == f"sha256:{sha256(source.read_bytes()).hexdigest()}"
        read = reader.get_source(SourceReadRequest(
            hit.source_ref, revision=hit.revision, checksum=hit.metadata["source_checksum"],
        ))
        assert read.path == hit.source

    bounded = search("service.py", text="alpha beta gamma", limit=1)
    assert len(bounded.results) == 1 and bounded.results[0].source_ref == ref
    assert bounded.metadata["output_truncated"] is True
    assert bounded.telemetry is not None and bounded.telemetry.budget["max_results"] == 1
    assert bounded.telemetry.candidates_examined == {"lexical": 5, "dense": 6, "hybrid": 8}[mode]
    if mode != "lexical":
        window = search("distractor.py", text="alpha beta gamma", limit=80)
        assert len(window.results) == 80
        assert window.metadata["output_truncated"] is True
        assert window.metadata["dense_window_truncated"] is True
    assert _store(config).load_snapshot(repository) == before


def test_path_scoped_identity_and_authorization(fixture) -> None:
    repo, _, config = fixture
    repository = config.repository
    assert repository is not None
    first = repo / "service.py"
    first.write_text("def alpha():\n    return 'first'\n\ndef beta():\n    return 'first'\n")
    other = repo.parent / "other"
    other.mkdir()
    (other / first.name).write_text("def alpha():\n    return 'second'\n\ndef beta():\n    return 'second'\n")
    _context(config).driver.run("rebuild")
    other_config = replace(config, repository="another/repo", workspace=other)
    _context(other_config).driver.run("rebuild")

    target = SearchRequest(intent=SearchIntent(anchors=(Anchor("path", first.name),)))
    app = service_from_runtime_config(config)
    left = app.search(target)
    right = service_from_runtime_config(other_config).search(target)
    assert len(left.results) == len(right.results) == 2
    assert {hit.source_ref for hit in left.results}.isdisjoint(hit.source_ref for hit in right.results)
    (repo / "link.py").symlink_to(first)
    for service, anchor, category in (
        (app, Anchor("source_ref", right.results[0].source_ref), "unauthorized_repository"),
        (app, Anchor("path", "../other/service.py"), "unauthorized_source"),
        (app, Anchor("path", "link.py"), "unauthorized_source"),
        (service_from_runtime_config(replace(config, revision="other")), Anchor("path", first.name),
         "snapshot_revision_mismatch"),
        (service_from_runtime_config(replace(config, repository_paths=("alternate.py",))),
         Anchor("path", first.name), "unauthorized_source"),
    ):
        with pytest.raises(KnowledgeSearchError) as error:
            service.search(replace(target, intent=SearchIntent(anchors=(anchor,))))
        assert error.value.category == category


def test_storage_identity_path_and_compatibility(fixture, tmp_path: Path) -> None:
    repo, _, config = fixture
    store = _store(config)
    driver = _context(config).driver
    assert driver is not None
    driver.run("rebuild")

    with pytest.raises(RepositoryRegistryError) as denied:
        RepositoryApplicationService(
            cache_root=tmp_path / "registry", allowed_roots=(tmp_path / "unrelated",),
        ).inspect(config.repository)
    assert denied.value.category == "unsafe_source"

    elsewhere = tmp_path / "same-name"
    elsewhere.mkdir()
    wrong_source = _store(replace(config, workspace=elsewhere))
    with pytest.raises(KnowledgeSearchError) as error:
        wrong_source.load_snapshot(config.repository)
    assert error.value.category == "repository_binding_mismatch"

    nested = repo / "data"
    nested.mkdir(mode=0o700)
    with pytest.raises(KnowledgeSearchError) as error:
        _store(replace(config, backend_settings={"data_dir": str(nested)})).validate_schema()
    assert error.value.category == "unsafe_storage_path"
    linked = tmp_path / "data-link"
    linked.symlink_to(store.directory, target_is_directory=True)
    with pytest.raises(KnowledgeSearchError) as error:
        _store(replace(config, backend_settings={"data_dir": str(linked)})).validate_schema()
    assert error.value.category == "unsafe_storage_path"
    redirected = tmp_path / "redirected"
    store.path.rename(redirected)
    store.path.symlink_to(redirected)
    with pytest.raises(KnowledgeSearchError) as error:
        store.load_snapshot(config.repository)
    assert error.value.category == "unsafe_storage_path"
    store.path.unlink()
    redirected.rename(store.path)

    with store.transaction() as db:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM snapshot")
        with pytest.raises(KnowledgeSearchError) as error:
            store.snapshot(db, revision="incompatible")
        assert error.value.category == "snapshot_revision_mismatch"

    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE snapshot SET indexing_fingerprint = 'incompatible'")
    with pytest.raises(KnowledgeSearchError) as error:
        store.load_snapshot(config.repository)
    assert error.value.category == "rebuild_required"
    assert driver.run("status")["mode"] == "rebuild_required"
    assert driver.run("rebuild")["mode"] == "rebuild"

    with sqlite3.connect(store.path) as db:
        db.execute("DELETE FROM lexical WHERE rowid = (SELECT min(rowid) FROM lexical)")
    with pytest.raises(KnowledgeSearchError) as error:
        store.load_snapshot(config.repository)
    assert error.value.category == "index_stale"
    driver.run("rebuild")
    with sqlite3.connect(store.path) as db:
        db.execute("DELETE FROM snapshot")
    assert driver.run("status")["mode"] == "rebuild_required"

    with sqlite3.connect(store.path) as db:
        db.execute("PRAGMA user_version = 999")
    with pytest.raises(KnowledgeSearchError) as error:
        driver.run("rebuild")
    assert error.value.category == "schema_mismatch"


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def test_same_head_publications_keep_search_and_source_provenance(
    fixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, repositories, config = fixture
    repository = config.repository
    assert repository is not None
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=SQLite test", "-c", "user.email=sqlite@example.test",
         "commit", "-qm", "Publishable clean workspace")
    revision = _git(repo, "rev-parse", "HEAD")
    assert not _git(repo, "status", "--porcelain")

    writer = RepositoryIndexApplicationService(
        repositories, backend="sqlite", backend_settings=config.backend_settings,
    )
    reader = RepositoryRetrievalApplicationService(repositories, config, bind_repository=repository)
    request = SearchRequest(query="sentinel")
    first = writer.run("rebuild", repository)["execution"]["snapshot"]
    published_a = reader.search(request)
    hit_a, = published_a.results
    assert hit_a.revision == revision
    assert published_a.metadata["snapshot_generation"] == first["snapshot_generation"]
    assert "snapshot_generation" not in hit_a.metadata
    read_a = SourceReadRequest(hit_a.source_ref, revision=revision, checksum=hit_a.metadata["source_checksum"])
    source_a = reader.get_source(read_a)
    assert "alpha beta" in source_a.content
    assert source_a.snapshot_generation == first["snapshot_generation"]

    (repo / "service.py").write_text("import os\n\ndef sentinel():\n    return 'dirty state'\n", encoding="utf-8")
    assert _git(repo, "rev-parse", "HEAD") == revision
    assert _git(repo, "status", "--porcelain") == "M service.py"
    with pytest.raises(KnowledgeSearchError, match="bytes no longer match") as error:
        reader.get_source(replace(read_a, checksum=None))
    assert error.value.category == "source_revision_mismatch"

    snapshot = SQLiteIndexStore.snapshot
    with monkeypatch.context() as race:
        def publish_during_search(store, db, **selection):
            observed = snapshot(store, db, **selection)
            race.undo()
            assert writer.run("sync", repository)["mode"] == "incremental"
            return observed

        race.setattr(SQLiteIndexStore, "snapshot", publish_during_search)
        in_flight = reader.search(request)
    assert in_flight.results == published_a.results
    assert in_flight.metadata == published_a.metadata

    published_b = reader.search(request)
    hit_b, = published_b.results
    assert hit_b.revision == revision and hit_b.source_ref == hit_a.source_ref
    assert "dirty state" in hit_b.content
    assert hit_b.checksum != hit_a.checksum
    assert hit_b.metadata["source_checksum"] != hit_a.metadata["source_checksum"]
    second_generation = published_b.metadata["snapshot_generation"]
    assert second_generation != first["snapshot_generation"]
    assert published_b.metadata["snapshot_corpus_checksum"] != published_a.metadata["snapshot_corpus_checksum"]
    assert published_b.metadata["semantic_corpus_digest"] != published_a.metadata["semantic_corpus_digest"]
    assert writer.run("status", repository)["snapshot"]["snapshot_generation"] == second_generation
    readiness = RuntimeInspectionService(config).readiness()
    assert readiness["ready"]
    assert readiness["observations"]["snapshot_generation"] == second_generation

    with pytest.raises(KnowledgeSearchError, match="checksum does not match") as error:
        reader.get_source(read_a)
    assert error.value.category == "source_revision_mismatch"
    read_b = replace(read_a, checksum=hit_b.metadata["source_checksum"])
    source_b = reader.get_source(read_b)
    assert "dirty state" in source_b.content and source_b.snapshot_generation == second_generation
    with pytest.raises(KnowledgeSearchError, match="revision") as error:
        reader.get_source(replace(read_b, revision="a" * 40))
    assert error.value.category == "source_revision_mismatch"
    noop = writer.run("sync", repository)["execution"]
    assert noop["noop"] and noop["snapshot"]["snapshot_generation"] == second_generation
    assert reader.search(request).metadata == published_b.metadata


@pytest.mark.parametrize("backend", ["sqlite", "local-semantic"])
def test_publication_provenance_transport_round_trip(fixture, backend: str) -> None:
    import asyncio
    import json

    import yaml
    from click.testing import CliRunner

    from fetchcore.cli import main
    from fetchcore.serving.mcp import create_mcp_server

    repo, repositories, sqlite_config = fixture
    repository = sqlite_config.repository
    assert repository is not None
    config = sqlite_config
    generation = None
    if backend == "sqlite":
        writer = RepositoryIndexApplicationService(
            repositories, backend=backend, backend_settings=config.backend_settings,
        )
        generation = writer.run("rebuild", repository)["execution"]["snapshot"]["snapshot_generation"]
    else:
        config = replace(config, backend=backend, backend_settings={})
    service = RepositoryRetrievalApplicationService(repositories, config)
    config_path = repo.parent / "client.yml"
    config_path.write_text(yaml.safe_dump({
        "version": 1, "runtime": {"backend": backend}, "backends": {backend: config.backend_settings},
    }), encoding="utf-8")
    flags = [
        "--repo", repository, "--config", str(config_path), "--cache-root", str(repo.parent / "registry"),
        "--allowed-root", str(repo),
    ]
    runner = CliRunner()
    server = create_mcp_server(service)

    def cli(*args: str):
        output = runner.invoke(main, [*args, *flags, "--json"])
        assert output.exit_code == 0, (output.output, output.exception)
        return json.loads(output.output)

    def mcp(name: str, **arguments):
        result = asyncio.run(server.call_tool(name, {"repository": repository, **arguments}))
        assert not result.is_error, result.content
        return result.structured_content

    sdk = service.search(SearchRequest(query="beta", repository=repository, limit=1))
    hit, = sdk.results
    expected = json.loads(json.dumps(sdk.to_mapping()))
    for response_format in ("full", "f1"):
        cli_response = cli("search", "beta", "--limit", "1", "--response-format", response_format)["result"]
        mcp_response = mcp("search", query="beta", limit=1, response_format=response_format)
        if response_format == "f1":
            cli_response = decode_search_response_f1(cli_response)
            mcp_response = decode_search_response_f1(mcp_response)
        for reply in (cli_response, mcp_response):
            assert reply["results"] == expected["results"]
            assert reply["metadata"] == expected["metadata"]
            assert reply["metadata"].get("snapshot_generation") == generation
            assert ("snapshot_generation" in reply["metadata"]) is (backend == "sqlite")

    checksum = f"sha256:{sha256((repo / hit.source).read_bytes()).hexdigest()}"
    source = service.get_source(SourceReadRequest(hit.source_ref, repository=repository, checksum=checksum))
    assert cli("source", hit.source_ref, "--checksum", checksum)["result"] == source.to_mapping()
    assert mcp("get_source", source_ref=hit.source_ref, checksum=checksum) == source.to_mapping()
    assert ("snapshot_generation" in source.to_mapping()) is (backend == "sqlite")
    assert source.snapshot_generation == generation
    readiness = cli("readiness")["result"]
    assert ("snapshot_generation" in readiness["observations"]) is (backend == "sqlite")
    if backend == "sqlite":
        assert readiness["observations"]["snapshot_generation"] == generation
        status = runner.invoke(main, ["index", *flags[2:], "status", repository, "--json"])
        assert status.exit_code == 0, (status.output, status.exception)
        assert json.loads(status.output)["result"]["snapshot"]["snapshot_generation"] == generation


def test_path_scoped_probe_identifies_a_different_generation(
    fixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, repositories, config = fixture
    repository = config.repository
    assert repository is not None
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=SQLite test", "-c", "user.email=sqlite@example.test",
         "commit", "-qm", "Initial workspace")
    revision = _git(repo, "rev-parse", "HEAD")
    writer = RepositoryIndexApplicationService(
        repositories, backend="sqlite", backend_settings=config.backend_settings,
    )
    first = writer.run("rebuild", repository)["execution"]["snapshot"]["snapshot_generation"]
    reader = RepositoryRetrievalApplicationService(repositories, config, bind_repository=repository)
    request = SearchRequest(intent=SearchIntent(anchors=(Anchor("path", "new.py"),)))
    lookup = SQLiteBackend.lookup_exact

    with monkeypatch.context() as race:
        def lookup_then_publish(backend, anchor, scope):
            probe = lookup(backend, anchor, scope)
            assert probe.metadata["snapshot_generation"] == first
            assert not probe.results
            source = repo / "new.py"
            source.write_text("def one():\n    return 1\n\ndef two():\n    return 2\n", encoding="utf-8")
            _git(repo, "add", "--intent-to-add", source.name)
            assert writer.run("sync", repository)["mode"] == "incremental"
            return probe

        race.setattr(SQLiteBackend, "lookup_exact", lookup_then_publish)
        response = reader.search(request)

    assert _git(repo, "rev-parse", "HEAD") == revision
    assert len(response.results) == 2
    assert all(hit.source == "new.py" and hit.revision == revision for hit in response.results)
    second = _store(config).load_snapshot(repository).generation
    assert response.metadata["snapshot_generation"] == second != first
    assert response.metadata["targeted"]["outcome"] == "not_found"
    assert response.metadata["targeted"]["lookup_snapshot_generation"] == first
    encoded = serialize_search_response(response.to_mapping(), response_format="f1")
    assert decode_search_response_f1(encoded) == response.to_mapping()

    same_generation = reader.search(request)
    assert same_generation.metadata["targeted"]["outcome"] == "exact_ambiguous"
    assert "lookup_snapshot_generation" not in same_generation.metadata["targeted"]


def test_git_delta_matches_rebuild_and_reopens_in_another_process(fixture) -> None:
    repo, _, config = fixture
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "SQLite test")
    _git(repo, "config", "user.email", "sqlite@example.test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "Initial source")
    first = _git(repo, "rev-parse", "HEAD")
    driver = _context(config, revision=first, branch="main").driver
    assert driver is not None
    driver.run("rebuild")
    (repo / "service.py").write_text("def sentinel():\n    return 'replacement'\n", encoding="utf-8")
    (repo / "alternate.py").unlink()
    (repo / "new.py").write_text("def fresh():\n    return 'fresh'\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "Update, remove and add")
    second = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(KnowledgeSearchError) as error:
        driver.run("rebuild")
    assert error.value.category == "snapshot_revision_mismatch"
    driver = _context(config, revision=second, branch="main").driver
    assert driver is not None
    synced = driver.run("sync")
    assert synced["discovery"]["mode"] == "git-delta"
    assert synced["execution"]["deleted"] >= 1
    delta = synced["execution"]["snapshot"]
    assert driver.run("sync")["mode"] == "noop"

    program = """
import sys
from pathlib import Path
from fetchcore.application.runtime_config import FetchCoreRuntimeConfig, service_from_runtime_config
from fetchcore.application.service import SearchRequest
config = FetchCoreRuntimeConfig(backend='sqlite', workspace=Path(sys.argv[1]), repository=sys.argv[2],
                                backend_settings={'data_dir': sys.argv[3]})
hit, = service_from_runtime_config(config).search(SearchRequest(query='replacement')).results
print(hit.revision, hit.source)
"""
    reopened = subprocess.check_output([
        sys.executable, "-c", program, str(repo), config.repository, str(_store(config).directory),
    ], text=True)
    assert reopened.strip() == f"{second} service.py"
    rebuilt = driver.run("rebuild")["execution"]["snapshot"]
    assert (delta["document_count"], delta["corpus_checksum"], delta["semantic_corpus_digest"]) == (
        rebuilt["document_count"], rebuilt["corpus_checksum"], rebuilt["semantic_corpus_digest"],
    )


def test_reader_writer_isolation_and_unclean_exit(fixture) -> None:
    repo, _, config = fixture
    context = _context(config)
    assert context.driver is not None
    context.driver.run("rebuild")
    store = _store(config)
    first = store.load_snapshot(config.repository)
    (repo / "service.py").write_text("def sentinel():\n    return 'updated'\n", encoding="utf-8")

    with store.read_view() as reader:
        assert reader.load_snapshot(config.repository) == first
        with store.transaction(write=True) as writer:
            writer.execute("DELETE FROM lexical")
            assert reader.load_snapshot(config.repository) == first
            with pytest.raises(KnowledgeSearchError) as error:
                context.driver.run("sync")
            assert error.value.category == "concurrent_write"
            writer.rollback()
        assert context.driver.run("sync")["mode"] == "incremental"
        assert reader.load_snapshot(config.repository) == first
    second = store.load_snapshot(config.repository)
    assert second != first
    with pytest.raises(KnowledgeSearchError) as error:
        store.publish(context.runtime.indexer.index(repo), rebuild=True, expected_generation=first.generation)
    assert error.value.category == "concurrent_write"

    program = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute('BEGIN IMMEDIATE')
db.execute('DELETE FROM lexical')
db.execute('DELETE FROM snapshot')
os._exit(31)
"""
    result = subprocess.run([sys.executable, "-c", program, str(store.path)], check=False)
    assert result.returncode == 31
    assert store.load_snapshot(config.repository) == second
    assert store.load_documents(config.repository)


@pytest.fixture
def uncached_sqlite_probe() -> Iterator[None]:
    probe_sqlite_runtime.cache_clear()
    yield
    probe_sqlite_runtime.cache_clear()


def test_sqlite_probe_rejects_old_library(fixture, uncached_sqlite_probe, monkeypatch) -> None:
    _, _, config = fixture
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.34.1")
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
    store = _store(config)
    with (
        pytest.raises(KnowledgeSearchError, match=r"SQLite 3\.34\.1.*3\.35\.0") as error,
        store.transaction(write=True, create=True),
    ):
        pytest.fail("incompatible runtime opened an index")
    assert error.value.category == "sqlite_runtime_incompatible"
    assert not store.path.exists()
    report = RuntimeInspectionService(config).doctor()
    assert not report.healthy
    assert next(check for check in report.checks if check.name == "backend_connectivity").to_mapping() == {
        "name": "backend_connectivity", "status": "failed",
        "category": "sqlite_runtime_incompatible", "version": "3.34.1",
    }


@pytest.mark.parametrize(("operation", "category"), [
    ("CREATE VIRTUAL TABLE", "fts5_unavailable"),
    ("PRAGMA journal_mode = WAL", "sqlite_runtime_incompatible"),
    ("MATERIALIZED", "sqlite_runtime_incompatible"),
    ("RETURNING", "sqlite_runtime_incompatible"),
])
def test_sqlite_probe_rejects_missing_operations(
    operation, category, uncached_sqlite_probe, monkeypatch,
) -> None:
    connect = sqlite3.connect

    class IncompatibleConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if operation == "PRAGMA journal_mode = WAL" and operation in sql:
                return super().execute("PRAGMA journal_mode = DELETE")
            if operation in sql:
                raise sqlite3.OperationalError(f"SQLite does not support {operation}")
            return super().execute(sql, parameters)

    def connect_incompatible(*args, **kwargs):
        return connect(*args, **kwargs, factory=IncompatibleConnection)

    monkeypatch.setattr(sqlite3, "connect", connect_incompatible)
    with pytest.raises(KnowledgeSearchError, match=sqlite3.sqlite_version) as error:
        probe_sqlite_runtime()
    assert error.value.category == category


def test_vector_lifecycle_and_legacy_read_paths(fixture, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("sqlite_vec")
    from fetchcore.adapters.retrieval.sqlite import vectors

    repo, repositories, lexical_config = fixture
    repository = lexical_config.repository
    assert repository is not None
    calls: list[tuple[str, ...]] = []

    class Provider:
        provider_id = "ollama"
        document_cache_fingerprint = "local-test-provider"

        def __init__(self, model: str) -> None:
            self.model_id = model

        def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            calls.append(texts)
            return tuple(
                ((0.0, 1.0) if "alternate.py" in text or text == "alpha" else (1.0, 0.0)) + (0.0,) * 766
                for text in texts
            )

    providers = EmbeddingProviderRegistry({"ollama": lambda embedding, _settings: Provider(embedding.model)})
    config = replace(lexical_config, retrieval=RetrievalConfig.from_mapping({
        "dense": {"enabled": True, "embedding": {"deployment_identity": "sha256:" + "1" * 64}},
        "hybrid": {"enabled": True},
    }))

    def writer(profile: FetchCoreRuntimeConfig) -> RepositoryIndexApplicationService:
        return RepositoryIndexApplicationService(
            repositories, backend="sqlite", backend_settings=profile.backend_settings,
            retrieval=profile.retrieval, providers=providers,
        )

    def reader(profile: FetchCoreRuntimeConfig) -> RepositoryRetrievalApplicationService:
        return RepositoryRetrievalApplicationService(
            repositories, profile, bind_repository=repository, providers=providers,
        )

    writer(lexical_config).run("rebuild", repository)
    control = reader(lexical_config).search(SearchRequest(query="alpha")).results
    with pytest.raises(KnowledgeSearchError) as disabled:
        writer(config).run("sync", repository)
    assert disabled.value.category == "rebuild_required"
    assert not calls
    with pytest.raises(KnowledgeSearchError) as unavailable:
        reader(config).search(SearchRequest(query="alpha"))
    assert unavailable.value.category == "rebuild_required"
    assert not calls
    seeded = writer(config).run("rebuild", repository)["execution"]
    assert seeded["embedding"]["embedding_vectors_generated"] > 0
    assert reader(lexical_config).search(SearchRequest(query="alpha")).results == control
    assert writer(config).run("sync", repository)["mode"] == "noop"
    calls.clear()
    explicit_rebuild = writer(config).run("rebuild", repository)["execution"]
    assert explicit_rebuild["embedding"]["embedding_vectors_generated"] == 0 and not calls
    assert reader(config).search(SearchRequest(query="alpha")).telemetry.mode == "hybrid"
    assert config.retrieval is not None
    dense_config = replace(config, retrieval=replace(config.retrieval, hybrid=replace(config.retrieval.hybrid, enabled=False)))
    dense = reader(dense_config).search(SearchRequest(query="alpha", limit=1))
    assert [hit.source for hit in dense.results] == ["alternate.py"]
    scoped = reader(replace(dense_config, repository_paths=("service.py",)))
    assert [hit.source for hit in scoped.search(SearchRequest(query="alpha", limit=1)).results] == ["service.py"]
    anchored = SearchIntent(canonical_query="alpha", expression=AllOf((Term("beta"), Anchor("path", "service.py"))))
    with pytest.raises(KnowledgeSearchError) as unsupported_predicates:
        reader(dense_config).search(SearchRequest(intent=anchored, limit=1))
    assert unsupported_predicates.value.category == "unsupported_semantics"
    checked = RuntimeInspectionService(config, providers=providers)
    assert checked.doctor().healthy
    assert checked.readiness()["ready"]

    calls.clear()
    def missing_extension() -> Path:
        raise KnowledgeSearchError("test removed native extension", category="sqlite_vector_extension_missing")

    with monkeypatch.context() as scoped_patch:
        scoped_patch.setattr(vectors, "_library", missing_extension)
        assert reader(lexical_config).search(SearchRequest(query="alpha")).results == control
        targeted = reader(config).search(SearchRequest(intent=SearchIntent(anchors=(Anchor("path", "alternate.py"),))))
        assert targeted.metadata["targeted"]["outcome"] == "exact_unique"
        assert reader(config).find_symbol(FindSymbolRequest("service.sentinel")).results
        assert not calls
    store = _store(lexical_config)
    (repo / "service.py").write_text("def replacement():\n    return 'delta'\n", encoding="utf-8")
    (repo / "third.py").write_text("def third():\n    return 'epsilon'\n", encoding="utf-8")

    original_publish = vectors.SQLiteVectorIndex.publish

    def fail_after_publish(*args, **kwargs):
        original_publish(*args, **kwargs)
        raise RuntimeError("after vector writes")

    with store.transaction() as concurrent:
        before = store.snapshot(concurrent)
        vectors.load_vector_extension(concurrent)
        old_head = concurrent.execute("SELECT generation FROM vector_snapshot").fetchone()[0]
        provider = Provider("embeddinggemma")
        fingerprint = vectors.SQLiteVectorIndex(config.retrieval.dense.embedding, lambda: provider).fingerprint(provider)
        with monkeypatch.context() as scoped_patch:
            scoped_patch.setattr(vectors.SQLiteVectorIndex, "publish", staticmethod(fail_after_publish))
            with pytest.raises(RuntimeError, match="after vector writes"):
                writer(config).run("sync", repository)
        assert store.load_snapshot(repository).generation == before.generation
        assert reader(lexical_config).search(SearchRequest(query="alpha")).results == control
        calls.clear()
        applied = writer(config).run("sync", repository)["execution"]
        assert applied["embedding"]["embedding_vectors_generated"] > 0
        assert all("alternate.py" not in text for batch in calls for text in batch)
        assert concurrent.execute("SELECT generation FROM vector_snapshot").fetchone()[0] == old_head
        vectors.SQLiteVectorIndex.require_snapshot(concurrent, store.snapshot(concurrent), fingerprint)
    reopened = reader(config).search(SearchRequest(query="delta"))
    assert reopened.results and any(hit.source == "service.py" for hit in reopened.results)
    rebuilt = writer(config).run("rebuild", repository)["execution"]
    assert rebuilt["embedding"]["embedding_vectors_generated"] == 0
    assert reader(config).search(SearchRequest(query="delta")).results == reopened.results

    replacement = replace(config, retrieval=replace(
        config.retrieval, dense=replace(
            config.retrieval.dense, embedding=replace(config.retrieval.dense.embedding, model="different-test-model"),
        ),
    ))
    calls.clear()
    with pytest.raises(KnowledgeSearchError) as incompatibility:
        reader(replacement).search(SearchRequest(query="delta"))
    assert incompatibility.value.category == "rebuild_required" and not calls
    with pytest.raises(KnowledgeSearchError) as unsafe_sync:
        writer(replacement).run("sync", repository)
    assert unsafe_sync.value.category == "rebuild_required" and not calls
    assert writer(replacement).run("rebuild", repository)["execution"]["embedding"]["embedding_vectors_generated"] > 0
    with pytest.raises(KnowledgeSearchError) as prior_model:
        reader(config).search(SearchRequest(query="delta"))
    assert prior_model.value.category == "rebuild_required"


    (repo / "third.py").write_text("def updated_third():\n    return 'zeta'\n", encoding="utf-8")
    with monkeypatch.context() as scoped_patch:
        scoped_patch.setattr(vectors, "_library", missing_extension)
        assert writer(lexical_config).run("sync", repository)["mode"] == "incremental"
        assert reader(lexical_config).search(SearchRequest(query="zeta")).results
    with pytest.raises(KnowledgeSearchError) as stale_vectors:
        reader(replacement).search(SearchRequest(query="zeta"))
    assert stale_vectors.value.category == "rebuild_required"
    calls.clear()
    resumed = writer(replacement).run("rebuild", repository)["execution"]
    assert resumed["embedding"]["embedding_vectors_reused_from_projection"] > 0
    assert all("alternate.py" not in text for batch in calls for text in batch)


def test_impact_uses_pinned_incremental_and_previous_evidence(fixture) -> None:
    from hashlib import sha256

    from fetchcore.application import AnalyzeImpactRequest, ChangedPath
    from fetchcore.application.runtime_config import service_from_runtime_config

    repo, repositories, config = fixture
    repository = config.repository
    assert repository is not None
    source = repo / "service.py"
    source.write_text(
        "def leaf():\n    return 'old'\n\n"
        "def middle():\n    return leaf()\n\n"
        "def root():\n    return middle()\n",
        encoding="utf-8",
    )
    (repo / "alternate.py").write_text("def leaf():\n    return 'homonym'\n", encoding="utf-8")
    (repo / "removed.py").write_text(
        "def removed():\n    return 'old'\n\ndef old_caller():\n    return removed()\n",
        encoding="utf-8",
    )
    (repo / "tests").mkdir()
    (repo / "lib.js").write_text("export function unit() { return 1; }\n", encoding="utf-8")
    (repo / "tests" / "unit.test.js").write_text(
        "export async function check() {\n"
        "  const subject = await import('../lib.js');\n"
        "  return subject.unit();\n}\n",
        encoding="utf-8",
    )
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Impact test")
    _git(repo, "config", "user.email", "impact@example.test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "Base")
    base = _git(repo, "rev-parse", "HEAD")
    previous_data = repo.parent / "previous-data"
    previous_data.mkdir(mode=0o700)
    previous_config = replace(config, backend_settings={"data_dir": str(previous_data)})
    previous_driver = _context(previous_config, revision=base, branch="main").driver
    first = _context(config, revision=base, branch="main").driver
    assert previous_driver is not None and first is not None
    previous_driver.run("rebuild")
    first.run("rebuild")
    previous = service_from_runtime_config(previous_config)

    source.write_text(source.read_text().replace("'old'", "'new'"), encoding="utf-8")
    (repo / "removed.py").unlink()
    (repo / "alternate.py").rename(repo / "renamed.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "Update, remove and rename")
    target = _git(repo, "rev-parse", "HEAD")

    driver = _context(config, revision=target, branch="main").driver
    assert driver is not None
    synced = driver.run("sync")
    assert synced["discovery"]["mode"] == "git-delta"
    service = RepositoryRetrievalApplicationService(repositories, config)
    request = AnalyzeImpactRequest(
        repository, target, base,
        (ChangedPath("service.py", 2, 2), ChangedPath("removed.py", 2, 2, "before"),
         ChangedPath("lib.js")),
        relation_types=("calls", "tests"), depth=2,
    )
    result = service.analyze_impact(request, base_service=previous)
    assert [symbol.name for symbol in result.changed_symbols] == ["leaf", "unit"]
    assert [symbol.name for symbol in result.previous_only_symbols] == ["removed"]
    assert {(path.relations[-1].target, len(path.relations)) for path in result.possible_impacts} == {
        ("leaf", 1), ("middle", 2), ("removed", 1),
    }
    assert [path.relations[-1].path for path in result.related_tests] == ["tests/unit.test.js"]
    assert result.target.revision == target and result.base is not None and result.base.revision == base
    assert result.changed_symbols[0].checksum == f"sha256:{sha256(source.read_bytes()).hexdigest()}"
    assert all(len({edge.revision for edge in path.relations}) == 1 for path in result.possible_impacts)
    assert "depth_limit" in result.truncation
    assert "previous_snapshot_unavailable" in service.analyze_impact(request).diagnostics
    git_result = service.analyze_impact(replace(request, changes=()), base_service=previous)
    assert {(x.path, x.side) for x in git_result.changes} == {
        ("service.py", "after"), ("renamed.py", "after"), ("service.py", "before"),
        ("alternate.py", "before"), ("removed.py", "before"),
    }
    assert {x.path for x in git_result.previous_only_symbols} == {"removed.py", "alternate.py"}

    limited = service.analyze_impact(replace(request, expansion_budget=1))
    assert limited.relation_lookups == 1
    assert "expansion_budget" in limited.truncation
    assert all(len(path.relations) == 1 for path in limited.possible_impacts)
    with pytest.raises(KnowledgeSearchError, match="revision"):
        service.analyze_impact(replace(request, target_revision=base))
    rebuilt = driver.run("rebuild")["execution"]["snapshot"]
    assert result.target.semantic_corpus_digest == rebuilt["semantic_corpus_digest"]
    assert service.analyze_impact(request, base_service=previous).to_mapping() == result.to_mapping()


def test_impact_transport_parity_through_registered_sqlite(fixture) -> None:
    import asyncio
    import json

    from click.testing import CliRunner

    from fetchcore.application import AnalyzeImpactRequest, ChangedPath
    from fetchcore.cli import main
    from fetchcore.serving.mcp import create_mcp_server

    repo, repositories, config = fixture
    repository = config.repository
    assert repository is not None
    (repo / "service.py").write_text(
        "def leaf():\n    return 1\n\ndef caller():\n    return leaf()\n",
        encoding="utf-8",
    )
    driver = _context(config).driver
    assert driver is not None
    driver.run("rebuild")
    service = RepositoryRetrievalApplicationService(repositories, config)
    data = config.backend_settings["data_dir"]
    settings = repo.parent / "client.yml"
    settings.write_text(
        f"version: 1\nruntime:\n  backend: sqlite\nbackends:\n  sqlite:\n    data_dir: {data}\n",
        encoding="utf-8",
    )
    expected = service.analyze_impact(AnalyzeImpactRequest(
        repository, changes=(ChangedPath("service.py", 2, 2),),
        relation_types=("calls",), limit=10,
    )).to_mapping()
    assert len(expected["possible_impacts"]) == 1
    command = CliRunner().invoke(main, [
        "analyze-impact", "--repo", repository, "--span", "service.py", "2", "2",
        "--relation-type", "calls", "--limit", "10", "--json",
        "--config", str(settings), "--cache-root", str(repo.parent / "registry"),
        "--allowed-root", str(repo),
    ])
    assert command.exit_code == 0, (command.output, command.exception)
    assert json.loads(command.output)["result"] == expected

    server = create_mcp_server(service)
    response = asyncio.run(server.call_tool("analyze_impact", {
        "repository": repository, "changes": [{"path": "service.py", "line_start": 2, "line_end": 2}],
        "relation_types": ["calls"], "limit": 10,
    }))
    assert not response.is_error
    assert response.structured_content == expected
