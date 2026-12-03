from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sqlite3
import subprocess
import sys
from time import monotonic

import pytest

from fetchcore.retrieval import document_embeddings
from fetchcore.retrieval.config import EmbeddingConfig, RetrievalConfigurationError
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.retrieval.document_embeddings import (
    DocumentEmbeddingCache,
    embed_document_batch,
)
from fetchcore.retrieval.embedding import ProjectionV3EmbeddingSerializer
from fetchcore.telemetry import IndexEmbeddingTelemetry


class RecordingProvider:
    provider_id = "fixture"
    model_id = "v1"
    document_cache_fingerprint = "fixture/wire/v1"

    def __init__(self, dimensions: int = 2) -> None:
        self.dimensions = dimensions
        self.calls: list[tuple[str, ...]] = []
        self.response: tuple[tuple[float, ...], ...] | None = None

    def embed(self, texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
        self.calls.append(texts)
        if self.response is not None:
            return self.response
        return tuple((float(len(text)),) * self.dimensions for text in texts)


def _cache(tmp_path: Path, **overrides: str) -> DocumentEmbeddingCache:
    return DocumentEmbeddingCache(
        tmp_path / "vectors",
        **({"source_scope": "fixture://one", "deployment_identity": "deployment-1"} | overrides),
    )


def _run(
    provider: RecordingProvider,
    cache: DocumentEmbeddingCache | None,
    texts: tuple[str, ...] = ("a", "bb", "a"),
    *,
    serializer: ProjectionV3EmbeddingSerializer | None = None,
    repository: str = "fixture",
) -> tuple[tuple[tuple[float, ...], ...], IndexEmbeddingTelemetry]:
    telemetry = IndexEmbeddingTelemetry()
    output = embed_document_batch(
        texts, provider=provider, dimensions=provider.dimensions,
        serializer=serializer or ProjectionV3EmbeddingSerializer(), repository=repository,
        metrics=telemetry, timer=monotonic, cache=cache,
    )
    return output, telemetry


def test_duplicate_positions_scope_and_persistence(tmp_path: Path) -> None:
    provider = RecordingProvider()
    expected, cold = _run(provider, _cache(tmp_path))
    assert expected == ((1.0, 1.0), (2.0, 2.0), (1.0, 1.0))
    assert provider.calls == [("a", "bb")]
    assert (cold.inputs, cold.generated, cold.cache_misses, cold.batch_deduplicated) == (3, 2, 2, 1)

    reopened = RecordingProvider()
    output, warm = _run(reopened, _cache(tmp_path))
    assert output == expected
    assert not reopened.calls
    assert (warm.cache_hits, warm.batch_deduplicated, warm.generated) == (2, 1, 0)
    assert warm.to_mapping()["embedding_vectors_reused"] == 3
    assert _run(reopened, _cache(tmp_path), repository="other")[1].cache_hits == 0
    assert _run(reopened, _cache(tmp_path, source_scope="fixture://two"))[1].cache_hits == 0

    # Verify the data is actually visible to another process through the same cache API.
    cache = _cache(tmp_path)
    key = cache.key(
        "a", repository="fixture", provider=provider,
        serializer=ProjectionV3EmbeddingSerializer(), dimensions=2,
        provider_fingerprint=provider.document_cache_fingerprint,
    )
    subprocess.run([
        sys.executable, "-c", """
from pathlib import Path
import sys
from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache
from fetchcore.telemetry import IndexEmbeddingTelemetry
cache = DocumentEmbeddingCache(Path(sys.argv[1]), source_scope='fixture://one',
                               deployment_identity='deployment-1')
assert cache.read((sys.argv[2],), 2, IndexEmbeddingTelemetry()) == {sys.argv[2]: (1.0, 1.0)}
""", str(cache.directory), key,
    ], check=True)


@pytest.mark.parametrize(
    "part", ["model", "provider", "dimensions", "serializer", "projection", "deployment", "route"],
)
def test_identity_changes_miss(tmp_path: Path, part: str) -> None:
    provider = RecordingProvider()
    _run(provider, _cache(tmp_path))
    changed = RecordingProvider(3 if part == "dimensions" else 2)
    if part == "model":
        changed.model_id = "v2"
    if part == "provider":
        changed.provider_id = "another"
    if part == "route":
        changed.document_cache_fingerprint = "different-endpoint/wire/v1"
    cache = _cache(tmp_path, deployment_identity="deployment-2" if part == "deployment" else "deployment-1")
    serializer = ProjectionV3EmbeddingSerializer(mode="raw" if part == "serializer" else "projection-v3")
    if part == "projection":
        serializer.projection_fingerprint = "changed-projection-fingerprint"
    _, metrics = _run(changed, cache, serializer=serializer)
    assert metrics.cache_hits == 0
    assert metrics.generated == metrics.cache_misses == 2


@pytest.mark.parametrize("invalid", ["checksum", "dimension", "nonfinite"])
def test_invalid_entry_is_replaced(tmp_path: Path, invalid: str) -> None:
    provider = RecordingProvider()
    cache = _cache(tmp_path)
    expected, _ = _run(provider, cache)
    db = cache.directory / "document-embeddings-v1.sqlite3"
    with sqlite3.connect(db) as connection:
        key = connection.execute("SELECT key FROM vectors ORDER BY sequence LIMIT 1").fetchone()[0]
        payload = {
            "checksum": b"junk",
            "dimension": bytes(8),
            "nonfinite": bytes.fromhex("7ff8000000000000") + bytes(8),
        }[invalid]
        checksum = b"bogus" if invalid == "checksum" else hashlib.sha256(key.encode() + payload).digest()
        connection.execute("UPDATE vectors SET payload=?, checksum=? WHERE key=?", (payload, checksum, key))
    output, metrics = _run(provider, cache)
    assert output == expected
    assert metrics.generated == metrics.cache_hits == 1
    assert metrics.cache_corrupt_entries == (invalid != "dimension")
    assert metrics.cache_incompatible_entries == (invalid == "dimension")
    assert _run(provider, cache)[1].cache_hits == 2


@pytest.mark.parametrize("response", [(), ((1.0, 2.0),), ((1.0, 2.0), ()), ((1.0, 2.0), (float("inf"), 2.0))])
def test_provider_failure_never_writes_partial_batch(
    tmp_path: Path, response: tuple[tuple[float, ...], ...],
) -> None:
    provider = RecordingProvider()
    provider.response = response
    cache = _cache(tmp_path)
    with pytest.raises(KnowledgeSearchError):
        _run(provider, cache)
    provider.response = None
    assert _run(provider, cache)[1].cache_misses == 2


def test_unavailable_and_unattested_routes_are_observable(tmp_path: Path) -> None:
    provider = RecordingProvider()
    cache = _cache(tmp_path)
    cache.directory.mkdir(mode=0o755)
    cache.directory.chmod(0o755)
    _, insecure = _run(provider, cache)
    assert (insecure.cache_unavailable, insecure.cache_hits, insecure.generated) == (1, 0, 2)
    assert not tuple(cache.directory.iterdir())
    provider.document_cache_fingerprint = ""
    cache.directory.chmod(0o700)
    assert _run(provider, cache)[1].cache_unavailable == 1
    assert not tuple(cache.directory.iterdir())


def test_bounded_fifo_and_concurrent_writers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(document_embeddings, "_MAX_ENTRIES", 2)
    cache = _cache(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(lambda text: _run(RecordingProvider(), cache, (text,)), ("a", "bb")))
    assert all(metrics.generated == 1 and metrics.cache_unavailable == 0 for _, metrics in runs)
    assert _run(RecordingProvider(), cache, ("a", "bb"))[1].cache_hits == 2
    _run(RecordingProvider(), cache, ("ccc",))
    assert _run(RecordingProvider(), cache, ("ccc",))[1].cache_hits == 1
    with sqlite3.connect(cache.directory / "document-embeddings-v1.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM vectors").fetchone() == (2,)
    assert _run(RecordingProvider(), cache, ("a", "bb"))[1].cache_misses == 1


def test_configuration_requires_an_immutable_deployment_digest(tmp_path: Path) -> None:
    settings = {
        "model": "named-route",
        "document_cache_directory": str(tmp_path / "vectors"),
        "document_cache_deployment": "sha256:" + "a" * 64,
    }
    assert EmbeddingConfig.from_mapping(settings).to_mapping() == {"provider": "ollama", **settings}
    with pytest.raises(RetrievalConfigurationError):
        EmbeddingConfig.from_mapping({**settings, "document_cache_deployment": "latest"})


def test_eviction_precedes_new_writes_under_page_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(document_embeddings, "_MAX_ENTRIES", 4)
    monkeypatch.setattr(document_embeddings, "_MAX_DATABASE_BYTES", 200 * 1024)
    cache = _cache(tmp_path)
    provider = RecordingProvider(dimensions=4096)
    old = ("one", "two", "three", "four")
    new = ("five", "six", "seven", "eight")
    assert _run(provider, cache, old)[1].cache_unavailable == 0
    _, report = _run(provider, cache, new)
    assert (report.cache_misses, report.cache_unavailable) == (4, 0)
    assert _run(provider, cache, new)[1].cache_hits == 4
    assert _run(provider, cache, old)[1].cache_hits == 0


def test_entry_capacity_and_byte_budget_each_evict(tmp_path: Path) -> None:
    tight = DocumentEmbeddingCache(
        tmp_path / "small", source_scope="fixture", deployment_identity="fixture",
        max_entries=200, max_mib=1,
    )
    inputs = tuple(f"document {i}" for i in range(48))
    _, constrained = _run(RecordingProvider(4096), tight, inputs)
    assert constrained.cache_evictions > 0
    assert constrained.cache_unavailable == 0
    assert (tight.directory / "document-embeddings-v1.sqlite3").stat().st_size <= 1024**2

    sufficient = DocumentEmbeddingCache(
        tmp_path / "large", source_scope="fixture", deployment_identity="fixture",
        max_entries=len(inputs) + 1,
    )
    _, cold = _run(RecordingProvider(), sufficient, inputs)
    assert cold.generated == len(inputs) and cold.cache_evictions == 0
    _, warm = _run(RecordingProvider(), sufficient, inputs[::-1])
    assert warm.generated == 0 and warm.cache_hits == len(inputs)
