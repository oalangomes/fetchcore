"""Exact vec0 acquisition and transactional publication for the BENCH fixture."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict

from fetchcore.adapters.retrieval.sqlite.store import SQLiteIndexStore

from projection import VECTOR, checksum, fingerprint, load_extension, packed, scope_filter


class Vec0Store(SQLiteIndexStore):
    def __init__(self, settings, *, identity, vectors, chunk_size=1024, **binding):
        if chunk_size not in (64, 1024):
            raise ValueError("unsupported qualification chunk size")
        super().__init__(settings, **binding)
        self.chunk_size = chunk_size
        self.fingerprint = fingerprint({"storage": "sqlite-vec-0.1.9/vec0", "chunk_size": chunk_size, **identity})
        self.vectors = vectors

    @contextmanager
    def transaction(self, *, write=False, create=False):
        with super().transaction(write=write, create=create) as db:
            if write:
                load_extension(db)
                old = self.head(db)
                if old is not None and db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='qualification_vec0_head'"
                ).fetchone():
                    self.require_head(db, old)
            yield db
            if write:
                self.publish_vectors(db, asdict(self.snapshot(db)))

    def publish_vectors(self, db, snapshot):
        db.execute(f"""CREATE VIRTUAL TABLE IF NOT EXISTS qualification_vec0
                   USING vec0(embedding float[768] distance_metric=cosine, chunk_size={self.chunk_size})""")
        db.execute("""CREATE TABLE IF NOT EXISTS qualification_vec0_map (
            slot INTEGER PRIMARY KEY,
            id TEXT NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
            sha256 TEXT NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS qualification_vec0_head (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            generation TEXT NOT NULL, corpus_checksum TEXT NOT NULL, fingerprint TEXT NOT NULL
        )""")
        stale = db.execute("""SELECT rowid FROM qualification_vec0
                              WHERE rowid NOT IN (SELECT slot FROM qualification_vec0_map)""").fetchall()
        db.executemany("DELETE FROM qualification_vec0 WHERE rowid=?", stale)
        missing = db.execute("""SELECT d.rowid, d.id FROM documents d
            WHERE NOT EXISTS (SELECT 1 FROM qualification_vec0_map m WHERE m.id=d.id)
            ORDER BY d.rowid""").fetchall()
        for slot, identifier in missing:
            blob = self.vectors.get(identifier)
            if blob is None or packed(VECTOR.unpack(blob)) != blob:
                raise ValueError("missing or incompatible vec0 vector")
            db.execute("INSERT INTO qualification_vec0(rowid, embedding) VALUES (?, ?)", (slot, blob))
            db.execute("INSERT INTO qualification_vec0_map VALUES (?, ?, ?)", (slot, identifier, checksum(blob)))
        db.execute("INSERT OR REPLACE INTO qualification_vec0_head VALUES (1, ?, ?, ?)",
                   (snapshot["generation"], snapshot["corpus_checksum"], self.fingerprint))
        self.require_head(db, snapshot)

    def require_head(self, db, snapshot):
        row = db.execute("SELECT generation, corpus_checksum, fingerprint FROM qualification_vec0_head").fetchone()
        if row is None or tuple(row) != (snapshot["generation"], snapshot["corpus_checksum"], self.fingerprint):
            raise ValueError("incompatible vec0 snapshot fingerprint or generation")
        actual = db.execute("SELECT (SELECT count(*) FROM qualification_vec0), "
                            "(SELECT count(*) FROM qualification_vec0_map)").fetchone()
        if tuple(actual) != (snapshot["document_count"],) * 2:
            raise ValueError("incomplete vec0 snapshot")

    def initialize(self):
        with self.transaction(write=True):
            pass

    def inventory(self):
        with self.transaction() as db:
            load_extension(db)
            self.require_head(db, asdict(self.snapshot(db)))
            rows = db.execute("""SELECT d.id, v.embedding, m.sha256
                FROM qualification_vec0 v JOIN qualification_vec0_map m ON m.slot=v.rowid
                JOIN documents d ON d.rowid=m.slot AND d.id=m.id ORDER BY d.id""")
            found = {}
            for identifier, blob, digest in rows:
                if checksum(blob) != digest:
                    raise ValueError("vec0 payload checksum mismatch")
                found[identifier] = blob
            if len(found) != self.snapshot(db).document_count:
                raise ValueError("vec0 rows do not bind to canonical IDs")
            return found


def candidates(db, scope, query, budget):
    where, bindings = scope_filter(scope)
    statement = (
        "WITH nearest AS MATERIALIZED (SELECT rowid, distance FROM qualification_vec0 "
        "WHERE embedding MATCH ? AND k = ? "
        "AND rowid IN (SELECT d.rowid FROM documents d WHERE " + where + ") ORDER BY distance)"
        " SELECT d.id, n.distance FROM nearest n JOIN documents d ON d.rowid = n.rowid"
        " ORDER BY n.distance, d.id"
    )
    limit = budget + 1
    while limit <= 4096:
        rows = [tuple(row) for row in db.execute(statement, (query, limit, *bindings))]
        if len(rows) <= budget or rows[budget - 1][1] != rows[-1][1]:
            return rows[:budget]
        # Resolve ties by canonical ID even when the equal-distance group crosses k.
        limit *= 2
    raise ValueError("vec0 tie group exceeds the documented k limit")
