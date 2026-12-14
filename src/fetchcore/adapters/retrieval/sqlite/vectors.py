"""Optional, exact vec0 projection within a canonical SQLite publication."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from importlib import metadata
import json
import math
from pathlib import Path
import struct
import sys
import time
from typing import TYPE_CHECKING

from fetchcore.projection import ProjectionV3Compiler
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.retrieval.config import EmbeddingConfig
from fetchcore.retrieval.contracts import KnowledgeSearchError, SearchIntent
from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache, embed_document_batch
from fetchcore.retrieval.embedding import EmbeddingProvider, ProjectionV3EmbeddingSerializer
from fetchcore.telemetry import IndexEmbeddingTelemetry

if TYPE_CHECKING:
    import sqlite3

    from .store import SQLiteIndexStore, SQLiteSnapshot


VEC_VERSION = "0.1.9"
VECTOR_DIMENSIONS = 768
CANDIDATE_WINDOW = 80
_MAX_VEC0_K = 4096
_VECTOR = struct.Struct("<768f")
_COMPILER = ProjectionV3Compiler()
_SERIALIZER = ProjectionV3EmbeddingSerializer()
_TABLE = """CREATE VIRTUAL TABLE vector_entries USING vec0(
    embedding float[768] distance_metric=cosine, chunk_size=64
)"""
_MAP = """CREATE TABLE vector_bindings (
    slot INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
    input_sha256 BLOB NOT NULL,
    vector_sha256 BLOB NOT NULL
)"""
_HEAD = """CREATE TABLE vector_snapshot (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    generation TEXT NOT NULL, corpus_checksum TEXT NOT NULL, fingerprint TEXT NOT NULL
)"""
_INPUT_INDEX = "CREATE INDEX vector_bindings_by_input ON vector_bindings(input_sha256)"
_SCHEMA = {
    "vector_entries": _TABLE,
    "vector_bindings": _MAP,
    "vector_snapshot": _HEAD,
    "vector_bindings_by_input": _INPUT_INDEX,
}


def _error(message: str, category: str, *, reason: str | None = None) -> KnowledgeSearchError:
    return KnowledgeSearchError(
        message, category=category, metadata={"reason": reason} if reason is not None else None,
    )


@lru_cache(maxsize=1)
def _library() -> Path:
    try:
        package = metadata.distribution("sqlite-vec")
    except metadata.PackageNotFoundError as exc:
        raise _error(
            "SQLite vector retrieval requires the fetchcore[sqlite-vector] extra",
            "sqlite_vector_extension_missing",
        ) from exc
    if package.version != VEC_VERSION or sys.byteorder != "little":
        raise _error("SQLite vector retrieval requires sqlite-vec 0.1.9 and little-endian float32",
                     "sqlite_vector_extension_incompatible")
    native = [
        file for file in package.files or ()
        if file.parent.as_posix() == "sqlite_vec" and file.name in {"vec0.so", "vec0.dylib", "vec0.dll"}
    ]
    if len(native) != 1 or native[0].hash is None:
        raise _error("The installed sqlite-vec wheel does not identify its native library",
                     "sqlite_vector_extension_incompatible")
    path = Path(str(package.locate_file(native[0])))
    expected = native[0].hash
    try:
        import base64

        actual = base64.urlsafe_b64encode(hashlib.sha256(path.read_bytes()).digest()).decode().rstrip("=")
        if path.is_symlink() or expected.mode != "sha256" or actual != expected.value:
            raise _error("The native sqlite-vec library differs from its wheel record",
                         "sqlite_vector_extension_incompatible")
    except OSError as exc:
        raise _error("Cannot read the native sqlite-vec library", "sqlite_vector_extension_incompatible") from exc
    return path.resolve(strict=True)


def load_vector_extension(db: sqlite3.Connection) -> None:
    """Load the fixed wheel library, with SQL extension loading disabled afterward."""
    import sqlite3

    library = _library()
    try:
        db.enable_load_extension(True)
        try:
            db.load_extension(str(library))
        finally:
            db.enable_load_extension(False)
        if db.execute("SELECT vec_version()").fetchone()[0] != f"v{VEC_VERSION}":
            raise _error("The native sqlite-vec version differs from the package pin",
                         "sqlite_vector_extension_incompatible")
    except (AttributeError, sqlite3.Error) as exc:
        raise _error("SQLite cannot load the qualified sqlite-vec extension",
                     "sqlite_vector_extension_incompatible") from exc


@lru_cache(maxsize=1)
def probe_vector_extension() -> str:
    from contextlib import closing
    import sqlite3

    try:
        with closing(sqlite3.connect(":memory:")) as db:
            load_vector_extension(db)
            db.execute(_TABLE)
            query = encode_vector((1.0, *(0.0 for _ in range(VECTOR_DIMENSIONS - 1))))
            db.execute("INSERT INTO vector_entries(rowid, embedding) VALUES (1, ?)", (query,))
            found = db.execute(
                "SELECT rowid FROM vector_entries WHERE embedding MATCH ? AND k=1 AND rowid IN (SELECT 1)", (query,),
            ).fetchall()
            if found != [(1,)]:
                raise _error("SQLite cannot perform scoped vec0 acquisition", "sqlite_vector_extension_incompatible")
    except sqlite3.Error as exc:
        raise _error("SQLite cannot perform scoped vec0 acquisition",
                     "sqlite_vector_extension_incompatible") from exc
    return VEC_VERSION


def encode_vector(vector: tuple[float, ...]) -> bytes:
    if (
        len(vector) != VECTOR_DIMENSIONS
        or any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)
        or not math.isclose(math.fsum(value * value for value in vector), 1.0, abs_tol=0.002)
    ):
        raise _error("SQLite vector retrieval requires a finite, unit-normalized 768-dimensional embedding",
                     "embedding_protocol_error")
    return _VECTOR.pack(*vector)


@dataclass(frozen=True)
class VectorEntry:
    input_sha256: bytes
    payload: bytes

    def checksum(self, identifier: str) -> bytes:
        return hashlib.sha256(identifier.encode() + self.input_sha256 + self.payload).digest()


@dataclass(frozen=True)
class VectorPublication:
    entries: Mapping[str, VectorEntry]
    fingerprint: str
    telemetry: IndexEmbeddingTelemetry


class SQLiteVectorIndex:
    def __init__(
        self, config: EmbeddingConfig, provider_factory: Callable[[], EmbeddingProvider],
        cache: DocumentEmbeddingCache | None = None,
    ) -> None:
        self.config = config
        self.provider_factory = provider_factory
        self.cache = cache

    def provider(self) -> EmbeddingProvider:
        provider = self.provider_factory()
        if (provider.provider_id, provider.model_id) != (self.config.provider, self.config.model):
            raise _error("SQLite embedding provider does not match the configured identity", "schema_mismatch")
        return provider

    def fingerprint(self, provider: EmbeddingProvider) -> str:
        identity = {
            "format": "sqlite-vec0-exact-f32-cosine-v1",
            "version": VEC_VERSION,
            "chunk_size": 64,
            "dimensions": VECTOR_DIMENSIONS,
            "serializer": _SERIALIZER.serializer_fingerprint,
            "projection": _SERIALIZER.projection_fingerprint,
            "provider": provider.provider_id,
            "model": provider.model_id,
            "wire": getattr(provider, "document_cache_fingerprint", None),
            "deployment": self.config.vector_deployment,
        }
        return "sha256:" + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()

    def encode_query(self, provider: EmbeddingProvider, intent_text: str) -> bytes:
        vectors = provider.embed((intent_text,))
        if len(vectors) != 1:
            raise _error("SQLite embedding provider returned an unexpected query vector count",
                         "embedding_protocol_error")
        return encode_vector(vectors[0])

    @staticmethod
    def _schema_matches(db: sqlite3.Connection) -> bool:
        return dict(db.execute(
            "SELECT name, sql FROM sqlite_schema WHERE name IN (?, ?, ?, ?)", tuple(_SCHEMA),
        )) == _SCHEMA

    @staticmethod
    def require_snapshot(db: sqlite3.Connection, snapshot: SQLiteSnapshot, fingerprint: str) -> None:
        if not SQLiteVectorIndex._schema_matches(db):
            raise _error("SQLite vector projection requires an explicit index rebuild", "rebuild_required",
                         reason="sqlite_vector_schema")
        row = db.execute("SELECT generation, corpus_checksum, fingerprint FROM vector_snapshot").fetchone()
        if row is None or tuple(row) != (snapshot.generation, snapshot.corpus_checksum, fingerprint):
            raise _error("SQLite vector projection does not match the active snapshot or embedding identity",
                         "rebuild_required", reason="sqlite_vector_identity")
        count = db.execute(
            "SELECT (SELECT count(*) FROM vector_bindings), (SELECT count(*) FROM vector_entries)",
        ).fetchone()
        if tuple(count) != (snapshot.document_count,) * 2:
            raise _error("SQLite vector projection is incomplete", "index_stale", reason="sqlite_vector_count")

    def prepare(
        self, store: SQLiteIndexStore, documents: tuple[KnowledgeDocument, ...], *,
        rebuild: bool, expected_generation: str | None,
    ) -> VectorPublication:
        probe_vector_extension()
        provider = self.provider()
        identity = self.fingerprint(provider)
        stats = IndexEmbeddingTelemetry()
        texts = {doc.id: _SERIALIZER.serialize_record(_COMPILER.compile(doc)) for doc in documents}
        hashes = {text: hashlib.sha256(text.encode()).digest() for text in texts.values()}
        reused: dict[bytes, bytes] = {}
        if expected_generation is not None:
            with store.transaction() as db:
                prior = store.head(db)
                if prior is None or prior["generation"] != expected_generation:
                    raise _error("SQLite publication changed during vector preparation", "concurrent_write")
                load_vector_extension(db)
                try:
                    self.require_snapshot(db, store.snapshot(db), identity)
                except KnowledgeSearchError as exc:
                    if not rebuild or exc.category not in {"index_stale", "rebuild_required"}:
                        raise
                    # A lexical-only publication invalidates the vector header.
                    # Surviving bindings can still prove individual embedding reuse.
                    compatible = self._schema_matches(db) and db.execute(
                        "SELECT 1 FROM vector_snapshot WHERE fingerprint=?", (identity,),
                    ).fetchone() is not None
                else:
                    compatible = True
                if compatible and hashes:
                    reused = self._read_vectors(db, set(hashes.values()))
        elif not rebuild:
            raise _error("SQLite vector projection requires an explicit index rebuild", "rebuild_required")
        missing = tuple(text for text, digest in hashes.items() if digest not in reused)
        stats.persisted_reused = sum(hashes[text] in reused for text in texts.values())
        for start in range(0, len(missing), 64):
            batch = missing[start:start + 64]
            created = embed_document_batch(
                batch, provider=provider, dimensions=VECTOR_DIMENSIONS, serializer=_SERIALIZER,
                repository=store.repository, timer=time.monotonic, metrics=stats, cache=self.cache,
            )
            reused.update((hashes[text], encode_vector(vector)) for text, vector in zip(batch, created, strict=True))
        entries = {identifier: VectorEntry(hashes[text], reused[hashes[text]]) for identifier, text in texts.items()}
        return VectorPublication(entries, identity, stats)

    @staticmethod
    def _read_vectors(db: sqlite3.Connection, hashes: set[bytes]) -> dict[bytes, bytes]:
        # Scan the small binding index once. Point-load only vectors whose exact serializer input is reusable.
        matches: dict[bytes, bytes] = {}
        for slot, identifier, digest, stored in db.execute(
            """SELECT b.slot, b.id, b.input_sha256, b.vector_sha256
               FROM vector_bindings b JOIN documents d ON d.rowid=b.slot AND d.id=b.id ORDER BY b.slot"""
        ):
            if digest not in hashes or digest in matches:
                continue
            row = db.execute("SELECT embedding FROM vector_entries WHERE rowid=?", (slot,)).fetchone()
            if row is None or VectorEntry(digest, row[0]).checksum(identifier) != stored:
                raise _error("SQLite persisted vector checksum or row binding is invalid", "index_stale")
            matches[digest] = row[0]
        return matches

    @staticmethod
    def publish(
        db: sqlite3.Connection, snapshot: SQLiteSnapshot, publication: VectorPublication, *,
        rebuild: bool, removed_slots: Iterable[int],
    ) -> None:
        if rebuild:
            for name in ("vector_bindings", "vector_entries", "vector_snapshot"):
                db.execute(f"DROP TABLE IF EXISTS {name}")
            for statement in _SCHEMA.values():
                db.execute(statement)
        db.executemany("DELETE FROM vector_entries WHERE rowid=?", ((slot,) for slot in removed_slots))
        for identifier, entry in publication.entries.items():
            row = db.execute("SELECT rowid FROM documents WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise _error("SQLite vector entry is missing its canonical document", "index_stale")
            slot = row[0]
            db.execute("INSERT INTO vector_entries(rowid, embedding) VALUES (?, ?)", (slot, entry.payload))
            db.execute(
                "INSERT INTO vector_bindings VALUES (?, ?, ?, ?)",
                (slot, identifier, entry.input_sha256, entry.checksum(identifier)),
            )
        db.execute("INSERT OR REPLACE INTO vector_snapshot VALUES (1, ?, ?, ?)",
                   (snapshot.generation, snapshot.corpus_checksum, publication.fingerprint))
        SQLiteVectorIndex.require_snapshot(db, snapshot, publication.fingerprint)

    @staticmethod
    def acquire(
        db: sqlite3.Connection, query: bytes, where: str, parameters: tuple[object, ...], budget: int,
    ) -> tuple[tuple[tuple[sqlite3.Row, float], ...], bool]:
        sql = (
            "WITH nearest AS MATERIALIZED (SELECT rowid, distance FROM vector_entries"
            " WHERE embedding MATCH ? AND k = ? AND rowid IN"
            " (SELECT d.rowid FROM documents d WHERE " + where + ") ORDER BY distance)"
            " SELECT d.id, d.path, n.distance AS vector_distance, b.id AS bound_id"
            " FROM nearest n LEFT JOIN documents d ON d.rowid = n.rowid"
            " LEFT JOIN vector_bindings b ON b.slot = n.rowid ORDER BY n.distance, d.id"
        )
        limit = budget + 1
        while True:
            rows = db.execute(sql, (query, limit, *parameters)).fetchall()
            if any(row["id"] is None or row["id"] != row["bound_id"] for row in rows):
                raise _error("SQLite vector result conflicts with its canonical row binding", "index_stale")
            if len(rows) <= budget or rows[budget - 1]["vector_distance"] != rows[-1]["vector_distance"]:
                return tuple((row, float(row["vector_distance"])) for row in rows[:budget]), len(rows) > budget
            if limit == _MAX_VEC0_K:
                raise _error("SQLite vector tie exceeds the exact candidate limit", "candidate_budget_exceeded")
            limit = min(limit * 2, _MAX_VEC0_K)


def serialize_query(intent: SearchIntent) -> str:
    return _SERIALIZER.serialize_query(intent)
