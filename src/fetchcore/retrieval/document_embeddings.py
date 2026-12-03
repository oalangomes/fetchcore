"""Document-only embedding batches and an optional bounded local vector cache."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import struct
from collections.abc import Iterator

from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.retrieval.embedding import EmbeddingProvider, ProjectionV3EmbeddingSerializer
from fetchcore.telemetry import IndexEmbeddingTelemetry

Vector = tuple[float, ...]
_CACHE_VERSION = 1
_MAX_DIMENSIONS = 4096
_MAX_ENTRIES = 2048
_MAX_DATABASE_BYTES = 128 * 1024 * 1024


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _valid_numbers(vector: Vector) -> bool:
    try:
        return all(type(value) in (int, float) and math.isfinite(value) for value in vector)
    except OverflowError:
        return False


class DocumentEmbeddingCache:
    """Local SQLite cache scoped by repository and source, with FIFO eviction."""

    def __init__(
        self, directory: Path, *, source_scope: str, deployment_identity: str,
        max_entries: int | None = None, max_mib: int | None = None,
    ) -> None:
        self.directory = directory
        self.source_scope = source_scope
        self.deployment_identity = deployment_identity
        self.max_entries = _MAX_ENTRIES if max_entries is None else max_entries
        self.max_database_bytes = _MAX_DATABASE_BYTES if max_mib is None else max_mib * 1024**2
        if not 1 <= self.max_entries <= 65_536 or not 1 <= self.max_database_bytes <= 1024**3:
            raise ValueError("document embedding cache limits are out of range")

    def key(
        self, text: str, *, repository: str, provider: EmbeddingProvider,
        serializer: ProjectionV3EmbeddingSerializer, dimensions: int,
        provider_fingerprint: str,
    ) -> str:
        return _digest({
            "version": _CACHE_VERSION,
            "purpose": "document",
            "scope": [repository, self.source_scope],
            "input_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "serializer": serializer.serializer_fingerprint,
            "projection": serializer.projection_fingerprint,
            "provider": provider.provider_id,
            "model": provider.model_id,
            "provider_fingerprint": provider_fingerprint,
            "deployment": self.deployment_identity,
            "dimensions": dimensions,
        })

    def require_deployment(self, expected: str | None) -> None:
        if self.deployment_identity != expected:
            raise KnowledgeSearchError(
                "document cache and vector generation require the same deployment identity",
                category="schema_mismatch",
            )

    @staticmethod
    def _check_private(path: Path, *, directory: bool) -> None:
        info = path.lstat()
        expected = stat.S_ISDIR if directory else stat.S_ISREG
        if (
            not expected(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or (not directory and info.st_nlink != 1)
        ):
            raise PermissionError("embedding cache requires private, user-owned storage")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if not self.directory.is_absolute() or not hasattr(os, "O_NOFOLLOW"):
            raise PermissionError("embedding cache requires an absolute private POSIX directory")
        try:
            parent = self.directory.parent.resolve(strict=True)
        except RuntimeError as exc:
            raise OSError("embedding cache directory could not be resolved") from exc
        for ancestor in (parent, *parent.parents):
            info = ancestor.stat()
            if info.st_uid not in {0, os.geteuid()} or (
                info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX
            ):
                raise PermissionError("embedding cache directory has an untrusted parent")
        directory = parent / self.directory.name
        directory.mkdir(mode=0o700, exist_ok=True)
        self._check_private(directory, directory=True)
        path = directory / "document-embeddings-v1.sqlite3"
        # Pre-create the main file privately, even under a permissive umask.
        fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDONLY, 0o600)
        os.close(fd)
        self._check_private(path, directory=False)
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                self._check_private(path.with_name(path.name + suffix), directory=False)
            except FileNotFoundError:
                pass
        connection = sqlite3.connect(path, timeout=0.25)
        try:
            page_size = connection.execute("PRAGMA page_size").fetchone()[0]
            limit = self.max_database_bytes // page_size
            actual_limit = connection.execute(f"PRAGMA max_page_count={limit}").fetchone()[0]
            if actual_limit > limit:
                raise OSError("embedding cache database exceeds its size limit")
            with connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS vectors ("
                    "sequence INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, "
                    "payload BLOB NOT NULL, checksum BLOB NOT NULL)"
                )
                yield connection
        finally:
            connection.close()

    def read(
        self, keys: tuple[str, ...], dimensions: int, metrics: IndexEmbeddingTelemetry,
    ) -> dict[str, Vector]:
        found: dict[str, Vector] = {}
        with self._connect() as connection:
            for key in keys:
                row = connection.execute(
                    "SELECT payload, checksum FROM vectors WHERE key=?", (key,),
                ).fetchone()
                if row is None:
                    continue
                payload, checksum = row
                if (
                    not isinstance(payload, bytes) or len(payload) > _MAX_DIMENSIONS * 8
                    or hashlib.sha256(key.encode() + payload).digest() != checksum
                ):
                    metrics.cache_corrupt_entries += 1
                    continue
                if len(payload) != dimensions * 8:
                    metrics.cache_incompatible_entries += 1
                    continue
                vector = struct.unpack(f">{dimensions}d", payload)
                if not _valid_numbers(vector):
                    metrics.cache_corrupt_entries += 1
                    continue
                found[key] = vector
        return found

    def write(self, entries: Mapping[str, Vector]) -> int:
        """Commit a bounded FIFO batch and return the number of evictions."""
        latest = tuple(entries.items())[-self.max_entries:]
        evicted = 0
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
            if count > self.max_entries:
                evicted = connection.execute(
                    "DELETE FROM vectors WHERE sequence IN "
                    "(SELECT sequence FROM vectors ORDER BY sequence LIMIT ?)",
                    (count - self.max_entries,),
                ).rowcount
                count -= evicted
            page_size = connection.execute("PRAGMA page_size").fetchone()[0]
            page_limit = self.max_database_bytes // page_size
            for key, vector in latest:
                payload = struct.pack(f">{len(vector)}d", *vector)
                checksum = hashlib.sha256(key.encode() + payload).digest()
                updated = connection.execute(
                    "UPDATE vectors SET payload=?, checksum=? WHERE key=?",
                    (payload, checksum, key),
                )
                if updated.rowcount:
                    continue
                # Leave room for row and index B-tree growth as well as the blob.
                required_pages = (len(payload) + page_size - 1) // page_size + 8
                while count >= self.max_entries or (
                    connection.execute("PRAGMA page_count").fetchone()[0]
                    - connection.execute("PRAGMA freelist_count").fetchone()[0]
                    + required_pages > page_limit
                ):
                    if not count:
                        raise OSError("document embedding does not fit the SQLite page budget")
                    connection.execute("DELETE FROM vectors WHERE sequence=(SELECT MIN(sequence) FROM vectors)")
                    count -= 1
                    evicted += 1
                connection.execute(
                    "INSERT INTO vectors(key, payload, checksum) VALUES (?, ?, ?)",
                    (key, payload, checksum),
                )
                count += 1
        return evicted


def embed_document_batch(
    texts: tuple[str, ...], *, provider: EmbeddingProvider,
    dimensions: int | None, serializer: ProjectionV3EmbeddingSerializer,
    repository: str, timer: Callable[[], float], metrics: IndexEmbeddingTelemetry,
    cache: DocumentEmbeddingCache | None,
) -> tuple[Vector, ...]:
    """Return vectors in input order, validating a complete provider response before writing."""
    if not texts:
        return ()
    metrics.inputs += len(texts)
    unique = tuple(dict.fromkeys(texts))
    metrics.batch_deduplicated += len(texts) - len(unique)
    found: dict[str, Vector] = {}
    keys: dict[str, str] = {}
    if cache is not None:
        metrics.cache_capacity_entries = cache.max_entries
        fingerprint = getattr(provider, "document_cache_fingerprint", None)
        if (
            not isinstance(fingerprint, str) or not fingerprint.strip()
            or dimensions is None or not 0 < dimensions <= _MAX_DIMENSIONS
        ):
            metrics.cache_unavailable += 1
        else:
            keys = {
                text: cache.key(
                    text, repository=repository, provider=provider, serializer=serializer,
                    dimensions=dimensions, provider_fingerprint=fingerprint,
                )
                for text in unique
            }
            started = timer()
            try:
                by_key = cache.read(tuple(keys.values()), dimensions, metrics)
            except (OSError, sqlite3.Error):
                metrics.cache_unavailable += 1
                keys = {}
            else:
                found = {text: by_key[key] for text, key in keys.items() if key in by_key}
                metrics.cache_hits += len(found)
                metrics.cache_misses += len(unique) - len(found)
            finally:
                metrics.cache_lookup_seconds += timer() - started

    misses = tuple(text for text in unique if text not in found)
    if misses:
        started = timer()
        vectors = provider.embed(misses)
        metrics.provider_seconds += timer() - started
        metrics.requests += 1
        if not isinstance(vectors, (tuple, list)) or len(vectors) != len(misses):
            raise KnowledgeSearchError(
                "embedding provider returned an incomplete document batch",
                category="embedding_failed",
            )
        if any(
            not isinstance(vector, (tuple, list)) or not vector or not _valid_numbers(vector)
            for vector in vectors
        ):
            raise KnowledgeSearchError(
                "embedding provider returned an invalid document vector",
                category="embedding_failed",
            )
        expected = len(vectors[0]) if dimensions is None else dimensions
        if any(len(vector) != expected for vector in vectors):
            raise KnowledgeSearchError(
                "document embedding dimensions do not match the vector schema",
                category="schema_mismatch",
                metadata={
                    "expected_dimensions": expected,
                    "actual_dimensions": next(len(v) for v in vectors if len(v) != expected),
                    "rebuild_required": True,
                },
            )
        generated = {text: tuple(vector) for text, vector in zip(misses, vectors, strict=True)}
        metrics.generated += len(generated)
        if cache is not None and keys:
            started = timer()
            try:
                metrics.cache_evictions += cache.write({keys[text]: vector for text, vector in generated.items()})
            except (OSError, sqlite3.Error):
                metrics.cache_unavailable += 1
            finally:
                metrics.cache_write_seconds += timer() - started
        found.update(generated)
    return tuple(found[text] for text in texts)
