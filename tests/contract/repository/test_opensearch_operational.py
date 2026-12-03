"""OpenSearch operational adapter behavior without an external cluster."""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import pytest

from fetchcore.adapters.retrieval.opensearch.backend import (
    OpenSearchBackend,
    OpenSearchIndexStore,
    OpenSearchKnowledgeIndex,
    OpenSearchSettings,
)
from fetchcore.adapters.retrieval.opensearch.backend import _prepare_dense_query
from fetchcore.application import indexing
from fetchcore.application.indexing import IndexContext
from fetchcore.application.reconciliation import reconcile_index_context
from fetchcore.application.runtime_config import ReconciliationSettings
from fetchcore.adapters.retrieval.opensearch.operational import OpenSearchOperationalIndex
from fetchcore.application import (
    FindSymbolRequest, GetRelatedRequest, RepositoryBinding,
    RetrievalApplicationService, SourceReadRequest,
)
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.repository.indexing import RepositoryIndexConfig, RepositoryIndexer
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.retrieval.contracts import SearchIntent
from fetchcore.retrieval.config import RetrievalConfig
from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache


class MemoryOpenSearch:
    def __init__(self) -> None:
        self.indices: dict[str, dict[str, dict[str, object]]] = {}
        self.mappings: dict[str, dict[str, object]] = {}
        self.settings: dict[str, dict[str, object]] = {}
        self.aliases: dict[str, str] = {}
        self.writes: list[tuple[str, str]] = []
        self.fail_bulk_once = False
        self.fail_alias_after_once = False
        self.fail_alias_call_before: int | None = None
        self.alias_calls = 0
        self.fail_bulk_call: int | None = None
        self.bulk_calls = 0
        self.last_reindex: dict[str, object] = {}

    def request(
        self,
        method: str,
        path: str,
        payload: object | bytes | None = None,
        *,
        content_type: str = "application/json",
    ) -> dict[str, object]:
        if (
            method in {"PUT", "DELETE"}
            or method == "POST"
            and path in {"_bulk", "_aliases", "_reindex?wait_for_completion=false&refresh=true"}
        ):
            self.writes.append((method, path))
        if method == "GET" and path == "_cluster/health":
            return {"status": "green"}
        if method == "GET" and path.startswith("_alias/"):
            alias = path.split("/", 1)[1]
            if alias not in self.aliases:
                raise KnowledgeSearchError("missing alias", category="index_missing")
            return {self.aliases[alias]: {"aliases": {alias: {}}}}
        if method == "GET" and path.endswith("/_mapping"):
            index = path.split("/", 1)[0]
            return {index: {"mappings": self.mappings[index]}}
        if method == "GET" and path.endswith("/_settings"):
            index = path.split("/", 1)[0]
            return {index: {"settings": {"index": self.settings[index]}}}
        if method == "PUT":
            if path in self.indices:
                raise KnowledgeSearchError("index exists", category="schema_mismatch")
            assert isinstance(payload, dict)
            self.indices[path] = {}
            self.mappings[path] = copy.deepcopy(payload["mappings"])
            settings = copy.deepcopy(payload.get("settings", {}))
            nested_index = settings.pop("index", {})
            self.settings[path] = {**settings, **nested_index}
            return {"acknowledged": True}
        if method == "DELETE":
            if path not in self.indices:
                raise KnowledgeSearchError("missing index", category="index_missing")
            del self.indices[path]
            del self.mappings[path]
            del self.settings[path]
            return {"acknowledged": True}
        if method == "POST" and path == "_bulk":
            assert isinstance(payload, bytes)
            self.bulk_calls += 1
            if self.fail_bulk_once or self.fail_bulk_call == self.bulk_calls:
                self.fail_bulk_once = False
                self.fail_bulk_call = None
                return {"errors": True}
            lines = [json.loads(line) for line in payload.decode().splitlines()]
            offset = 0
            while offset < len(lines):
                action = lines[offset]
                if "index" in action:
                    item = action["index"]
                    self.indices[item["_index"]][item["_id"]] = lines[offset + 1]
                    offset += 2
                else:
                    item = action["delete"]
                    self.indices[item["_index"]].pop(item["_id"])
                    offset += 1
            return {"errors": False}
        if method == "POST" and path == "_reindex?wait_for_completion=false&refresh=true":
            assert isinstance(payload, dict)
            source = payload["source"]["index"]
            target = payload["dest"]["index"]
            self.indices[target] = copy.deepcopy(self.indices[source])
            self.last_reindex = {
                "created": len(self.indices[target]),
                "failures": [],
                "timed_out": False,
            }
            return {"task": "memory:1"}
        if method == "GET" and path == "_tasks/memory:1":
            return {"completed": True, "response": self.last_reindex}
        if method == "POST" and path == "_aliases":
            assert isinstance(payload, dict)
            self.alias_calls += 1
            if self.fail_alias_call_before == self.alias_calls:
                raise KnowledgeSearchError("alias update rejected", category="unavailable")
            for action in payload["actions"]:
                if "remove" in action:
                    self.aliases.pop(action["remove"]["alias"])
                else:
                    self.aliases[action["add"]["alias"]] = action["add"]["index"]
            if self.fail_alias_after_once:
                self.fail_alias_after_once = False
                raise KnowledgeSearchError("ambiguous alias response", category="timeout")
            return {"acknowledged": True}
        if method == "POST" and path.endswith("/_refresh"):
            return {"_shards": {"successful": 1}}
        if method == "POST" and path.endswith("/_count"):
            index = path.split("/", 1)[0]
            if "match_all" in payload["query"]:
                return {"count": len(self.indices[index])}
            if "repository" in payload["query"].get("term", {}):
                repository = payload["query"]["term"]["repository"]
                return {
                    "count": sum(
                        item["repository"] == repository for item in self.indices[index].values()
                    )
                }
            return {
                "count": sum(
                    item["record_kind"] == "knowledge" for item in self.indices[index].values()
                )
            }
        if method == "POST" and path.endswith("/_search"):
            assert isinstance(payload, dict)
            index = path.split("/", 1)[0]
            index = self.aliases.get(index, index)
            if index not in self.indices:
                raise KnowledgeSearchError("missing index", category="index_missing")
            filters = payload["query"]["bool"]["filter"]
            terms = {key: value for item in filters for key, value in item.get("term", {}).items()}
            allowed = {key: value for item in filters for key, value in item.get("terms", {}).items()}
            rows = [
                copy.deepcopy(item)
                for item in self.indices[index].values()
                if all(
                    value in item.get(key, []) if isinstance(item.get(key), list)
                    else item.get(key) == value
                    for key, value in terms.items()
                ) and all(item.get(key) in values for key, values in allowed.items())
            ]
            rows.sort(key=lambda item: str(item["id"]))
            after = payload.get("search_after")
            if isinstance(after, list):
                rows = [item for item in rows if str(item["id"]) > str(after[0])]
            rows = rows[: payload["size"]]
            return {
                "hits": {
                    "total": {"value": len(rows)},
                    "hits": [
                        {"_source": item, "_score": 1.0, "sort": [item["id"]]} for item in rows
                    ],
                }
            }
        raise AssertionError((method, path, content_type))


def indexer(revision: str) -> RepositoryIndexer:
    return RepositoryIndexer(RepositoryIndexConfig(repository="acme/widgets", revision=revision))


def store(transport: MemoryOpenSearch) -> OpenSearchIndexStore:
    result = OpenSearchIndexStore(
        transport,
        OpenSearchSettings(index="fetchcore-test"),
        clock=lambda: "2026-10-17T00:00:00+00:00",
    )
    result.repository = "acme/widgets"
    result.indexing_fingerprint = "test-indexing-contract"
    return result


def test_safe_auto_rebuilds_old_mapping_and_keeps_previous_index(tmp_path: Path) -> None:
    (tmp_path / "service.py").write_text("def exact_name():\n    return 1\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=Test",
                    "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture"],
                   check=True)
    revision = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
                                       text=True).strip()
    runtime = prepare_repository_index_runtime(
        tmp_path, repository="acme/widgets", branch=None, revision=revision,
    )
    transport = MemoryOpenSearch()
    persistence = store(transport)
    driver = OpenSearchOperationalIndex(persistence, runtime)
    persistence.full_rebuild(runtime.indexer.index(tmp_path))
    alias = next(iter(transport.aliases))
    previous = transport.aliases[alias]
    cast_mapping = transport.mappings[previous]["properties"]
    assert isinstance(cast_mapping, dict)
    cast_mapping.pop("structural_names")
    context = IndexContext(tmp_path, "opensearch", runtime, persistence, driver=driver)
    policy = ReconciliationSettings(mode="safe-auto", managed=True)
    report = reconcile_index_context(context, policy)
    assert report["action"] == "rebuild"
    assert report["ready"] is True
    assert report["schema_differences"]["missing_fields"] == ["structural_names"]
    assert transport.aliases[alias] != previous
    assert previous in transport.indices
    writes = len(transport.writes)
    repeated = reconcile_index_context(context, policy)
    assert repeated["action"] == "none"
    assert len(transport.writes) == writes


def test_initial_incremental_delete_noop_and_provenance(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    with pytest.raises(KnowledgeSearchError, match="alias"):
        persistence.validate_schema()
    (tmp_path / "first.py").write_text("value = 1\n")
    (tmp_path / "gone.py").write_text("old = True\n")
    first = indexer("rev-1").index(tmp_path)
    persistence.full_rebuild(first)
    persistence.validate_schema()
    assert (
        persistence.load_snapshot("acme/widgets").indexing_fingerprint == "test-indexing-contract"
    )
    before = persistence.load_documents("acme/widgets")
    assert {item.path for item in before} == {"first.py", "gone.py"}
    writes = len(transport.writes)
    assert (
        OpenSearchKnowledgeIndex(persistence, indexer("rev-1"))
        .sync(tmp_path)
        .telemetry.backend_writes
        == 0
    )
    assert len(transport.writes) == writes

    (tmp_path / "first.py").write_text("value = 2\n")
    (tmp_path / "gone.py").rename(tmp_path / "renamed.py")
    second = indexer("rev-2").index(tmp_path, previous_documents=before)
    outcome = persistence.incremental_sync(second)
    assert outcome.updated >= 1
    assert outcome.deleted >= 1
    assert outcome.telemetry.embedding_vectors == 0
    after = persistence.load_documents("acme/widgets")
    assert {item.path for item in after} == {"first.py", "renamed.py"}
    assert persistence.load_snapshot("acme/widgets").revision == "rev-2"
    assert all(item.provenance.repository == "acme/widgets" for item in after)


def test_structural_lookup_reads_bounded_candidates_without_corpus_load(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "first.py").write_text("def exact_name():\n    return 1\n")
    (tmp_path / "other.py").write_text("def other_name():\n    return 2\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    persistence.load_documents = lambda _repository: pytest.fail("full corpus read")  # type: ignore[method-assign]
    first = persistence.lookup_structural_documents(
        "acme/widgets", "rev-1", selector="name", value="exact_name", limit=2,
    )
    assert {item.path for item in first.documents} == {"first.py"}
    assert not first.has_more
    found = persistence.load_structural_targets(
        "acme/widgets", "rev-1", tuple(item.id for item in first.documents),
    )
    assert found == first.documents
    assert persistence.lookup_structural_documents(
        "acme/widgets", "rev-1", selector="source_ref",
        value="repository://acme/widgets/first.py", limit=2,
    ).documents == first.documents


def test_persisted_navigation_and_source_use_targeted_opensearch_reads(tmp_path: Path) -> None:
    (tmp_path / "module.py").write_text("import os\ndef exact_name():\n    return os.getcwd()\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=Test",
                    "-c", "user.email=test@example.test", "commit", "-qm", "fixture"], check=True)
    runtime = prepare_repository_index_runtime(
        tmp_path, repository="acme/widgets", branch=None, revision=None,
    )
    transport = MemoryOpenSearch()
    persistence = store(transport)
    persistence.indexing_fingerprint = runtime.fingerprint
    persistence.full_rebuild(runtime.indexer.index(tmp_path))
    persistence.load_documents = lambda _repository: pytest.fail("full corpus read")  # type: ignore[method-assign]
    binding = RepositoryBinding(
        "acme/widgets", tmp_path, "opensearch", knowledge_types=("code",),
    )
    application = RetrievalApplicationService(
        {binding.repository: binding}, navigation_store=lambda _binding: persistence,
    )
    found = application.find_symbol(FindSymbolRequest("exact_name"))
    assert found.results and found.results[0].path == "module.py"
    related = application.get_related(GetRelatedRequest(
        "repository://acme/widgets/module.py", relation_types=("imports",),
    ))
    assert related.results
    source = application.get_source(SourceReadRequest(
        "repository://acme/widgets/module.py",
        checksum=found.results[0].checksum,
    ))
    assert "def exact_name" in source.content
    assert application.find_symbol(FindSymbolRequest("exact_name")).results == found.results


def test_bulk_failure_keeps_alias_and_retry_is_deterministic(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    previous = persistence.load_documents("acme/widgets")
    previous_alias = dict(transport.aliases)
    (tmp_path / "file.py").write_text("value = 2\n")
    changed = indexer("rev-2").index(tmp_path, previous_documents=previous)
    transport.fail_bulk_once = True
    with pytest.raises(KnowledgeSearchError, match="bulk"):
        persistence.incremental_sync(changed)
    assert transport.aliases == previous_alias
    assert persistence.load_snapshot("acme/widgets").revision == "rev-1"
    persistence.incremental_sync(changed)
    assert persistence.load_snapshot("acme/widgets").revision == "rev-2"
    assert {item.content for item in persistence.load_documents("acme/widgets")} == {
        item.content for item in changed.documents
    }


def test_writer_lock_rejects_competing_writer(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    with persistence._write_lock("acme/widgets"), pytest.raises(KnowledgeSearchError) as error:
        persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    assert error.value.category == "concurrent_write"
    assert not transport.aliases


def test_failed_delete_does_not_publish_snapshot(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    (tmp_path / "removed.py").write_text("old = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    previous = persistence.load_documents("acme/widgets")
    (tmp_path / "removed.py").unlink()
    changed = indexer("rev-2").index(tmp_path, previous_documents=previous)
    transport.fail_bulk_call = transport.bulk_calls + 1
    with pytest.raises(KnowledgeSearchError):
        persistence.incremental_sync(changed)
    assert persistence.load_snapshot("acme/widgets").revision == "rev-1"
    persistence.incremental_sync(changed)
    assert persistence.load_snapshot("acme/widgets").revision == "rev-2"


def test_ambiguous_alias_response_can_be_recovered_by_read(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    previous = persistence.load_documents("acme/widgets")
    (tmp_path / "file.py").write_text("value = 2\n")
    changed = indexer("rev-2").index(tmp_path, previous_documents=previous)
    transport.fail_alias_after_once = True
    with pytest.raises(KnowledgeSearchError):
        persistence.incremental_sync(changed)
    assert persistence.load_snapshot("acme/widgets").revision == "rev-1"
    assert transport.aliases[next(iter(transport.aliases))] in transport.indices
    persistence.incremental_sync(changed)
    assert persistence.load_snapshot("acme/widgets").revision == "rev-2"


def test_post_promotion_validation_failure_restores_prior_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    alias, prior = next(iter(transport.aliases.items()))
    (tmp_path / "file.py").write_text("value = 2\n")
    original = persistence.load_snapshot

    def fail_new(repository: str):
        if transport.aliases[alias] != prior:
            raise KnowledgeSearchError("post-promotion validation failed",
                                       category="index_update_failure")
        return original(repository)

    monkeypatch.setattr(persistence, "load_snapshot", fail_new)
    with pytest.raises(KnowledgeSearchError, match="post-promotion"):
        persistence.full_rebuild(indexer("rev-2").index(tmp_path))
    monkeypatch.setattr(persistence, "load_snapshot", original)
    assert transport.aliases[alias] == prior
    assert persistence.load_snapshot("acme/widgets").revision == "rev-1"
    assert len(transport.indices) >= 2  # prior and failed stage are retained


def test_failed_alias_rollback_is_explicitly_indeterminate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    alias, prior = next(iter(transport.aliases.items()))
    (tmp_path / "file.py").write_text("value = 2\n")
    original = persistence.load_snapshot

    def fail_new(repository: str):
        if transport.aliases[alias] != prior:
            raise KnowledgeSearchError("post-promotion validation failed",
                                       category="index_update_failure")
        return original(repository)

    monkeypatch.setattr(persistence, "load_snapshot", fail_new)
    transport.fail_alias_call_before = transport.alias_calls + 2
    with pytest.raises(KnowledgeSearchError) as failed:
        persistence.full_rebuild(indexer("rev-2").index(tmp_path))
    monkeypatch.setattr(persistence, "load_snapshot", original)
    assert failed.value.category == "publication_indeterminate"
    assert transport.aliases[alias] != prior
    assert prior in transport.indices
    assert persistence.load_snapshot("acme/widgets").revision == "rev-2"


def test_competing_alias_change_blocks_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    alias, prior = next(iter(transport.aliases.items()))
    (tmp_path / "file.py").write_text("value = 2\n")
    foreign = "external-concurrent-generation"
    original = persistence.load_snapshot

    def change_alias(repository: str):
        if transport.aliases[alias] != prior:
            transport.aliases[alias] = foreign
            raise KnowledgeSearchError("concurrent alias change", category="concurrent_write")
        return original(repository)

    monkeypatch.setattr(persistence, "load_snapshot", change_alias)
    with pytest.raises(KnowledgeSearchError) as failed:
        persistence.full_rebuild(indexer("rev-2").index(tmp_path))
    assert failed.value.category == "publication_indeterminate"
    assert transport.aliases[alias] == foreign
    assert prior in transport.indices


def test_retrieval_rejects_incompatible_published_snapshot(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("def exact_name():\n    return 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    active = next(iter(transport.aliases.values()))
    snapshot = next(record for record in transport.indices[active].values()
                    if record.get("record_kind") == "snapshot")
    snapshot["projection_fingerprint"] = "sha256:" + "0" * 64
    application = RetrievalApplicationService(
        {"acme/widgets": RepositoryBinding("acme/widgets", tmp_path, "opensearch")},
        navigation_store=lambda _binding: persistence,
    )
    with pytest.raises(KnowledgeSearchError) as failed:
        application.find_symbol(FindSymbolRequest("exact_name", "acme/widgets"))
    assert failed.value.category == "schema_mismatch"


def test_mapping_and_indexing_identity_fail_closed(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    active = next(iter(transport.aliases.values()))
    transport.mappings[active]["properties"]["canonical_payload"]["type"] = "keyword"
    with pytest.raises(KnowledgeSearchError) as error:
        persistence.validate_schema()
    assert error.value.category == "schema_mismatch"
    transport.mappings[active]["properties"]["canonical_payload"]["type"] = "text"
    previous = persistence.load_documents("acme/widgets")
    (tmp_path / "file.py").write_text("value = 2\n")
    changed = indexer("rev-2").index(tmp_path, previous_documents=previous)
    persistence.indexing_fingerprint = "different"
    with pytest.raises(KnowledgeSearchError) as error:
        persistence.incremental_sync(changed)
    assert error.value.category == "rebuild_required"
    assert persistence.load_snapshot("acme/widgets").revision == "rev-1"


def test_explicit_rebuild_accepts_owned_legacy_generation(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    old_index = next(iter(transport.aliases.values()))
    del transport.mappings[old_index]["_meta"]
    (tmp_path / "file.py").write_text("value = 2\n")
    persistence.full_rebuild(indexer("rev-2").index(tmp_path))
    assert persistence.load_snapshot("acme/widgets").revision == "rev-2"
    assert old_index in transport.indices


def test_rebuild_refuses_foreign_alias_owner(tmp_path: Path) -> None:
    transport = MemoryOpenSearch()
    persistence = store(transport)
    (tmp_path / "file.py").write_text("value = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    old_index = next(iter(transport.aliases.values()))
    transport.mappings[old_index]["_meta"]["repository"] = "other/repository"
    with pytest.raises(KnowledgeSearchError) as error:
        persistence.full_rebuild(indexer("rev-2").index(tmp_path))
    assert error.value.category == "ownership_unverified"
    assert transport.aliases[next(iter(transport.aliases))] == old_index


def test_dense_query_rejects_configured_dimensions_before_embedding() -> None:
    class Provider:
        provider_id = "ollama"
        model_id = "embeddinggemma"

        def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            pytest.fail("dimension mismatch must fail before embedding")

    backend = OpenSearchBackend(embedding_factory=lambda config: Provider())
    retrieval = RetrievalConfig.from_mapping({
        "dense": {"enabled": True, "embedding": {"dimensions": 8}},
    })
    with pytest.raises(KnowledgeSearchError) as error:
        _prepare_dense_query(
            backend=backend, intent=SearchIntent(canonical_query="widget"),
            snapshot=object(), retrieval=retrieval,  # type: ignore[arg-type]
        )
    assert error.value.category == "schema_mismatch"
    assert error.value.metadata["expected_dimensions"] == 768
    assert error.value.metadata["actual_dimensions"] == 8


def test_dense_mapping_and_embedding_identity(tmp_path: Path) -> None:
    class Provider:
        provider_id = "ollama"
        model_id = "embeddinggemma"
        document_cache_fingerprint = "fixture-wire-v1"

        def __init__(self) -> None:
            self.calls = 0

        def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            self.calls += 1
            return tuple((1.0,) * 768 for _ in texts)

    transport = MemoryOpenSearch()
    provider = Provider()
    persistence = OpenSearchIndexStore(
        transport,
        OpenSearchSettings(index="fetchcore-test"),
        clock=lambda: "2026-10-17T00:00:00+00:00",
        embedding_provider=provider,
        embedding_deployment="sha256:" + "a" * 64,
        document_embedding_cache=DocumentEmbeddingCache(
            tmp_path / "vectors", source_scope="test-opensearch", deployment_identity="sha256:" + "a" * 64,
        ),
    )
    persistence.repository = "acme/widgets"
    persistence.indexing_fingerprint = "test-indexing-contract"
    (tmp_path / "file.py").write_text("value = 1\n")
    persistence.full_rebuild(indexer("rev-1").index(tmp_path))
    persistence.validate_schema(require_vectors=True)
    snapshot = persistence.load_snapshot("acme/widgets")
    assert persistence.embedding_snapshot_matches(snapshot)
    assert snapshot.vector_dimensions == 768
    calls = provider.calls
    assert (
        OpenSearchKnowledgeIndex(persistence, indexer("rev-1"))
        .sync(tmp_path)
        .telemetry.embedding_vectors
        == 0
    )
    assert provider.calls == calls
    changed = tmp_path / "file.py"
    changed.write_text("value = 2\n")
    writer = OpenSearchKnowledgeIndex(persistence, indexer("rev-2"))
    assert writer.sync(tmp_path).telemetry.embedding_vectors == 1
    changed.write_text("value = 1\n")
    restored = OpenSearchKnowledgeIndex(persistence, indexer("rev-3")).sync(tmp_path)
    assert restored.telemetry.to_mapping()["embedding_cache_hits"] == 1
    rebuilt = OpenSearchKnowledgeIndex(persistence, indexer("rev-3")).rebuild(tmp_path)
    assert rebuilt.telemetry.to_mapping()["embedding_cache_hits"] == 1
    assert provider.calls == calls + 1
    active = next(iter(transport.aliases.values()))
    method = transport.mappings[active]["properties"]["embedding_vector"]["method"]
    method["parameters"] = {}  # OpenSearch 3.8 normalizes this on GET _mapping.
    persistence.validate_schema(require_vectors=True)
    method["parameters"] = {"ef_construction": 128}
    with pytest.raises(KnowledgeSearchError) as error:
        persistence.validate_schema(require_vectors=True)
    assert error.value.category == "schema_mismatch"
    method["parameters"] = {}
    transport.settings[active]["knn"] = False
    with pytest.raises(KnowledgeSearchError) as error:
        persistence.validate_schema(require_vectors=True)
    assert error.value.category == "schema_mismatch"


def test_registered_application_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    subprocess.run(["git", "-C", str(workspace), "config", "user.name", "Test"], check=True)
    subprocess.run(
        ["git", "-C", str(workspace), "config", "user.email", "test@example.test"], check=True
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(workspace),
            "remote",
            "add",
            "origin",
            "https://example.test/acme/widgets.git",
        ],
        check=True,
    )
    (workspace / "file.py").write_text("value = 1\n")
    subprocess.run(["git", "-C", str(workspace), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(workspace), "commit", "-qm", "first"], check=True)
    repositories = RepositoryApplicationService(
        cache_root=tmp_path / "cache",
        allowed_roots=(tmp_path,),
    )
    registered = repositories.add(str(workspace), provider="local-workspace")
    transport = MemoryOpenSearch()
    monkeypatch.setattr(indexing, "UrllibOpenSearchTransport", lambda settings: transport)
    service = indexing.RepositoryIndexApplicationService(
        repositories,
        backend="opensearch",
        backend_settings={"index": "fetchcore-test"},
    )
    initial_plan = service.run("plan", registered.repository)
    assert initial_plan["mode"] == "initial"
    assert "canonical_full_index_ms" in initial_plan["stage_timings_ms"]
    assert "persistence_call_ms" not in initial_plan["stage_timings_ms"]
    assert transport.writes == []
    assert service.run("status", registered.repository)["currentness"] == "absent"
    assert transport.writes == []
    rebuilt = service.run("rebuild", registered.repository)
    assert rebuilt["execution"]["snapshot"]["revision"]
    assert set(rebuilt["execution"]["stage_timings_ms"]) == {
        "canonical_full_index_ms", "persistence_call_ms",
    }
    assert service.run("status", registered.repository)["currentness"] == "current"
    writes = len(transport.writes)
    noop_plan = service.run("plan", registered.repository)
    assert noop_plan["mode"] == "noop"
    assert "previous_documents_load_ms" in noop_plan["stage_timings_ms"]
    assert "canonical_delta_index_ms" in noop_plan["stage_timings_ms"]
    noop_sync = service.run("sync", registered.repository)["execution"]
    assert noop_sync["noop"] is True
    assert set(noop_sync["stage_timings_ms"]) == {
        "snapshot_load_ms", "previous_documents_load_ms", "canonical_delta_index_ms",
    }
    assert len(transport.writes) == writes
    (workspace / "file.py").write_text("value = 2\n")
    assert service.run("status", registered.repository)["currentness"] == "stale"
    changed_plan = service.run("plan", registered.repository)
    assert changed_plan["mode"] == "incremental"
    assert set(changed_plan["stage_timings_ms"]) == {
        "snapshot_load_ms", "previous_documents_load_ms", "canonical_delta_index_ms",
    }
    dirty = service.run("sync", registered.repository)
    assert set(dirty["execution"]["stage_timings_ms"]) == {
        "snapshot_load_ms", "previous_documents_load_ms",
        "canonical_delta_index_ms", "persistence_call_ms",
    }
    assert dirty["mode"] == "incremental"
    (workspace / "file.py").write_text("value = 1\n")
    assert service.run("plan", registered.repository)["mode"] == "incremental"
    assert service.run("status", registered.repository)["currentness"] == "stale"
    restored = service.run("sync", registered.repository)
    assert restored["mode"] == "incremental"
    assert restored["execution"]["snapshot"]["corpus_checksum"] == rebuilt["execution"]["snapshot"]["corpus_checksum"]
    assert service.run("status", registered.repository)["currentness"] == "current"
    (workspace / "file.py").write_text("value = 2\n")
    assert service.run("sync", registered.repository)["mode"] == "incremental"
    writes = len(transport.writes)
    assert service.run("plan", registered.repository)["mode"] == "noop"
    assert service.run("sync", registered.repository)["execution"]["noop"] is True
    assert len(transport.writes) == writes
    subprocess.run(["git", "-C", str(workspace), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(workspace), "commit", "-qm", "second"], check=True)
    assert service.run("plan", registered.repository)["mode"] == "incremental"
    synced = service.run("sync", registered.repository)
    assert synced["execution"]["snapshot"]["revision"] == synced["target_revision"]
    assert synced["execution"]["telemetry"]["embedding_vectors"] == 0
    assert synced["discovery"]["mode"] == "git-delta"
    assert service.run("status", registered.repository)["currentness"] == "current"


def test_opensearch_blocks_mixed_deployments_even_in_safe_auto(tmp_path: Path) -> None:
    class Provider:
        provider_id = "ollama"
        model_id = "embeddinggemma"

        def __init__(self, value: float) -> None:
            self.value = value
            self.calls = 0

        def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
            self.calls += 1
            return tuple((self.value,) * 768 for _ in texts)

    (tmp_path / "service.py").write_text("value = 1\n")
    repository = "acme/widgets"
    runtime = prepare_repository_index_runtime(
        tmp_path, repository=repository, branch=None, revision=None,
    )
    transport = MemoryOpenSearch()
    settings = OpenSearchSettings(index="fetchcore-test")
    a, b = Provider(0.25), Provider(0.75)
    pins = ("sha256:" + "a" * 64, "sha256:" + "b" * 64)
    original, changed = (
        OpenSearchOperationalIndex(
            OpenSearchIndexStore(transport, settings, clock=lambda: "test",
                                 embedding_provider=provider, embedding_deployment=pin),
            runtime,
        )
        for provider, pin in zip((a, b), pins, strict=True)
    )
    original.store.full_rebuild(runtime.indexer.index(tmp_path))
    active_alias = dict(transport.aliases)
    for operation in ("plan", "status"):
        assert changed.run(operation)["reason"] == "embedding_deployment_changed"
    with pytest.raises(KnowledgeSearchError, match="Explicit rebuild required"):
        changed.run("sync")
    report = reconcile_index_context(
        IndexContext(tmp_path, "opensearch", runtime, changed.store, driver=changed),
        ReconciliationSettings(mode="safe-auto", managed=True),
    )
    assert report["blocked_reason"] == "explicit_embedding_deployment_rebuild_required"
    assert transport.aliases == active_alias
    retrieval = RetrievalConfig.from_mapping({
        "dense": {"enabled": True, "embedding": {"deployment_identity": pins[1]}},
    })
    with pytest.raises(KnowledgeSearchError) as stale:
        _prepare_dense_query(
            backend=OpenSearchBackend(embedding_factory=lambda _: b),
            intent=SearchIntent(canonical_query="value"),
            snapshot=changed.store.load_snapshot(repository), retrieval=retrieval,
        )
    assert stale.value.category == "index_stale"
    assert b.calls == 0
    changed.store.full_rebuild(runtime.indexer.index(tmp_path))
    assert changed.store.load_snapshot(repository).embedding_deployment == pins[1]
    assert b.calls == 1
