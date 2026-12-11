"""Experimental SQLite projection composed with the existing SQLite BENCH copy."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, replace
from hashlib import sha256
from importlib.metadata import version
import json
import math
import sqlite3
import struct

from fetchcore.adapters.retrieval.sqlite.store import SQLiteIndexStore, SQLiteSnapshot
from fetchcore.retrieval.contracts import Anchor, SearchScope
from fetchcore.retrieval.targeted import validate_target


DIMENSIONS = 768
VECTOR = struct.Struct("<768f")


def packed(values) -> bytes:
    vector = tuple(values)
    if (
        len(vector) != DIMENSIONS
        or any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)
        or not math.isclose(math.fsum(value * value for value in vector), 1.0, abs_tol=0.002)
    ):
        raise ValueError("expected a normalized, finite embeddinggemma vector")
    return VECTOR.pack(*vector)


def checksum(payload: bytes) -> str:
    return sha256(payload).hexdigest()


def fingerprint(values: Mapping) -> str:
    return checksum(json.dumps(dict(values), sort_keys=True, separators=(",", ":")).encode())


def load_extension(db: sqlite3.Connection) -> None:
    import sqlite_vec

    if version("sqlite-vec") != "0.1.9":
        raise ValueError("the benchmark requires sqlite-vec==0.1.9")
    db.enable_load_extension(True)
    try:
        sqlite_vec.load(db)
    finally:
        db.enable_load_extension(False)
    loaded, = db.execute("SELECT vec_version()").fetchone()
    if loaded != "v0.1.9":
        raise ValueError("the loaded library does not match the pinned wheel")


class VectorStore(SQLiteIndexStore):
    """Publish vectors at the end of the existing SQLite WAL transaction."""

    def __init__(self, settings, *, identity: Mapping, vectors: Mapping[str, bytes], **binding):
        super().__init__(settings, **binding)
        self.vector_fingerprint = fingerprint(identity)
        self.new_vectors = vectors

    @contextmanager
    def transaction(self, *, write: bool = False, create: bool = False) -> Iterator[sqlite3.Connection]:
        with super().transaction(write=write, create=create) as db:
            old = self.head(db) if write else None
            if old is not None and db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name = 'bench_vector_head'"
            ).fetchone():
                self.require_head(db, old)
            yield db
            if write:
                self._publish_vectors(db, self.snapshot(db))

    def _publish_vectors(self, db: sqlite3.Connection, snapshot: SQLiteSnapshot) -> None:
        db.execute(
            """CREATE TABLE IF NOT EXISTS bench_vectors (
                id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
                embedding BLOB NOT NULL CHECK(length(embedding) = 3072),
                sha256 TEXT NOT NULL
            ) WITHOUT ROWID"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS bench_vector_head (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                generation TEXT NOT NULL,
                corpus_checksum TEXT NOT NULL,
                fingerprint TEXT NOT NULL
            )"""
        )
        missing = db.execute(
            """SELECT d.id FROM documents d
            WHERE NOT EXISTS (SELECT 1 FROM bench_vectors v WHERE v.id = d.id)
            ORDER BY d.id"""
        ).fetchall()
        for (identifier,) in missing:
            blob = self.new_vectors.get(identifier)
            if blob is None or packed(VECTOR.unpack(blob)) != blob:
                raise ValueError("vector publication lacks a compatible document embedding")
            db.execute("INSERT INTO bench_vectors VALUES (?, ?, ?)", (identifier, blob, checksum(blob)))
        db.execute(
            "INSERT OR REPLACE INTO bench_vector_head VALUES (1, ?, ?, ?)",
            (snapshot.generation, snapshot.corpus_checksum, self.vector_fingerprint),
        )
        self.require_head(db, asdict(snapshot))

    def require_head(self, db: sqlite3.Connection, snapshot: Mapping) -> None:
        head = db.execute(
            "SELECT generation, corpus_checksum, fingerprint FROM bench_vector_head WHERE singleton = 1"
        ).fetchone()
        if head is None or tuple(head) != (
            snapshot["generation"], snapshot["corpus_checksum"], self.vector_fingerprint
        ):
            raise ValueError("vector snapshot identity or fingerprint mismatch")
        count, = db.execute("SELECT count(*) FROM bench_vectors").fetchone()
        if count != snapshot["document_count"]:
            raise ValueError("vector snapshot count mismatch")

    def initialize(self) -> None:
        with self.transaction(write=True):
            pass

    def inventory(self) -> dict[str, bytes]:
        with self.transaction() as db:
            self.require_head(db, asdict(self.snapshot(db)))
            vectors = {}
            for identifier, blob, digest in db.execute("SELECT id, embedding, sha256 FROM bench_vectors ORDER BY id"):
                if checksum(blob) != digest:
                    raise ValueError("persisted vector checksum mismatch")
                vectors[identifier] = blob
            return vectors


def scope_filter(scope: SearchScope) -> tuple[str, list]:
    clauses, values = [], []
    if scope.knowledge_types:
        clauses.append("d.knowledge_type IN (" + ", ".join("?" for _ in scope.knowledge_types) + ")")
        values.extend(scope.knowledge_types)
    if scope.repository_paths:
        prefixes = [
            validate_target(Anchor("path", value.rstrip("/")), replace(scope, repository_paths=())).path
            for value in scope.repository_paths
        ]
        clauses.append("(" + " OR ".join(
            "(d.path = ? OR substr(d.path, 1, length(?) + 1) = ? || '/')" for _ in prefixes
        ) + ")")
        values.extend(value for prefix in prefixes for value in (prefix, prefix, prefix))
    return " AND ".join(clauses) or "1", values


def dense_candidates(db: sqlite3.Connection, scope: SearchScope, query: bytes, budget: int) -> list:
    where, values = scope_filter(scope)
    return [tuple(row) for row in db.execute(
        "SELECT d.id, vec_distance_cosine(v.embedding, ?) AS distance "
        "FROM documents d JOIN bench_vectors v ON v.id = d.id "
        "WHERE " + where + " ORDER BY distance, d.id LIMIT ?",
        (query, *values, budget),
    )]


def oracle(vectors, query, eligible, budget):
    q = VECTOR.unpack(query)
    q_norm = math.sqrt(math.fsum(value * value for value in q))
    ranked = []
    for identifier in eligible:
        vector = VECTOR.unpack(vectors[identifier])
        norm = math.sqrt(math.fsum(value * value for value in vector))
        cosine = math.fsum(left * right for left, right in zip(q, vector, strict=True)) / (q_norm * norm)
        ranked.append((identifier, 1.0 - cosine))
    return sorted(ranked, key=lambda item: (item[1], item[0]))[:budget]
