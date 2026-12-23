"""SQLite owns persistence of one canonical corpus and its derived indexes."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from copy import copy
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from functools import cache
import hashlib
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from fetchcore.application.index_store import (
    StructuralDocumentPage, StructuralSelector, complete_corpus_observation,
    require_semantic_corpus_digest, validate_semantic_corpus,
)
from fetchcore.knowledge.semantic_digest import semantic_corpus_digest_v1
from fetchcore.projection import (
    PROJECTION_VERSION, ProjectionError, ProjectionV3CanonicalDocumentReader,
    ProjectionV3Compiler, corpus_checksum,
)
from fetchcore.repository.indexing import KnowledgeDocument, RepositoryIndexer, RepositoryIndexResult
from fetchcore.repository.registry import validate_reference
from fetchcore.repository.snapshot_dependencies import DependencyDecision, SnapshotDependencyContext
from fetchcore.repository.structure_lookup import (
    structural_coverage_summary, structural_lookup_fingerprint,
    structural_lookup_keys,
)
from fetchcore.retrieval.contracts import KnowledgeSearchError, require_snapshot_branch
from fetchcore.telemetry import IndexEmbeddingTelemetry

from .vectors import SQLiteVectorIndex, load_vector_extension

if TYPE_CHECKING:
    import sqlite3

_SCHEMA_VERSION = 1
_APPLICATION_ID = 0x46434B31
_MINIMUM_SQLITE = (3, 35, 0)
_LEXICAL_SCHEMA = "CREATE VIRTUAL TABLE lexical USING fts5(content, identifiers, structure, path)"
_SCHEMA = (
    """CREATE TABLE snapshot (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        repository TEXT NOT NULL, source_identity TEXT NOT NULL,
        generation TEXT NOT NULL, branch TEXT, revision TEXT NOT NULL,
        corpus_checksum TEXT NOT NULL, semantic_corpus_digest TEXT NOT NULL,
        document_count INTEGER NOT NULL CHECK (document_count >= 0),
        projection_version TEXT NOT NULL, projection_fingerprint TEXT NOT NULL,
        indexing_fingerprint TEXT NOT NULL, lookup_fingerprint TEXT NOT NULL,
        structural_coverage TEXT NOT NULL, indexed_at TEXT NOT NULL
    )""",
    """CREATE TABLE documents (
        rowid INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, path TEXT NOT NULL,
        source_ref TEXT NOT NULL, knowledge_type TEXT NOT NULL, payload TEXT NOT NULL
    )""",
    "CREATE INDEX documents_by_path ON documents(path, id)",
    "CREATE INDEX documents_by_source ON documents(source_ref, id)",
    """CREATE TABLE keys (
        kind TEXT NOT NULL, value TEXT NOT NULL,
        docid INTEGER NOT NULL REFERENCES documents(rowid) ON DELETE CASCADE,
        PRIMARY KEY (kind, value, docid)
    ) WITHOUT ROWID""",
    "CREATE INDEX keys_by_document ON keys(docid)",
    _LEXICAL_SCHEMA,
)
_DB_OBJECTS = ("snapshot", "documents", "documents_by_path", "documents_by_source",
               "keys", "keys_by_document", "lexical")
_DEPENDENCIES_SCHEMA = (
    "CREATE TABLE indexing_dependencies (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), payload TEXT NOT NULL)"
)
Compiler = ProjectionV3Compiler()
Reader = ProjectionV3CanonicalDocumentReader()


def _error(message: str, category: str) -> KnowledgeSearchError:
    return KnowledgeSearchError(message, category=category)


def sqlite_runtime_version() -> str | None:
    """Report the library linked to Python's sqlite3 module."""
    try:
        import sqlite3
    except ImportError:
        return None
    return sqlite3.sqlite_version


@cache
def probe_sqlite_runtime() -> None:
    """Verify the linked library against the adapter's read and write operations."""
    try:
        import sqlite3
    except ImportError as exc:
        raise _error("The Python runtime does not provide SQLite", "fts5_unavailable") from exc
    version = sqlite3.sqlite_version
    if sqlite3.sqlite_version_info < _MINIMUM_SQLITE:
        raise _error(
            f"SQLite {version} is incompatible; SQLite 3.35.0 or later is required",
            "sqlite_runtime_incompatible",
        )

    step = "a temporary database"
    try:
        with TemporaryDirectory(prefix="fetchcore-sqlite-probe-") as directory:
            path = Path(directory) / "probe.sqlite3"
            with closing(sqlite3.connect(path, isolation_level=None)) as db:
                step = "WAL"
                if db.execute("PRAGMA journal_mode = WAL").fetchone() != ("wal",):
                    raise sqlite3.OperationalError("journal mode did not become WAL")
                db.execute("PRAGMA synchronous = FULL")
                step = "transactional schema and foreign keys"
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("PRAGMA trusted_schema = OFF")
                db.execute("BEGIN IMMEDIATE")
                for statement in _SCHEMA[:-1]:
                    db.execute(statement)
                db.execute(
                    "INSERT INTO documents VALUES (1, 'probe', 'probe', 'probe', 'probe', 'probe')",
                )
                db.execute("INSERT INTO keys VALUES ('name', 'probe', 1)")
                step = "FTS5 CREATE, INSERT, MATCH and BM25"
                try:
                    db.execute(_LEXICAL_SCHEMA)
                    db.execute(
                        "INSERT INTO lexical(rowid, content) VALUES (1, ?)", ("fetchcoreprobe",),
                    )
                    match = ('"fetchcoreprobe"',)
                    if db.execute(
                        "SELECT rowid, bm25(lexical) FROM lexical WHERE lexical MATCH ?", match,
                    ).fetchone() is None:
                        raise sqlite3.OperationalError("FTS5 returned no match")
                except sqlite3.Error as exc:
                    raise _error(f"SQLite {version} requires functional {step}", "fts5_unavailable") from exc
                db.commit()

                step = "read-only WAL access and MATERIALIZED BM25"
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as reader:
                    reader.execute("PRAGMA trusted_schema = OFF")
                    reader.execute("BEGIN")
                    found = reader.execute(
                        "WITH ranked AS MATERIALIZED (SELECT rowid, bm25(lexical) AS score "
                        "FROM lexical WHERE lexical MATCH ?) "
                        "SELECT d.id FROM documents d JOIN ranked ON d.rowid = ranked.rowid "
                        "ORDER BY ranked.score, d.id", match,
                    ).fetchone()
                    if found != ("probe",):
                        raise sqlite3.OperationalError("ranked probe returned an invalid result")

                step = "DELETE RETURNING and foreign-key cascade"
                db.execute("BEGIN IMMEDIATE")
                deleted = db.execute("DELETE FROM documents WHERE id = 'probe' RETURNING rowid").fetchone()
                if deleted != (1,) or db.execute("SELECT 1 FROM keys").fetchone() is not None:
                    raise sqlite3.OperationalError("delete or foreign-key cascade produced an invalid result")
                db.execute("DELETE FROM lexical WHERE rowid = ?", deleted)
                db.commit()
    except sqlite3.Error as exc:
        raise _error(f"SQLite {version} could not complete the {step} probe", "sqlite_runtime_incompatible") from exc
    except OSError as exc:
        raise _error("SQLite runtime probe requires a writable temporary directory", "backend_unavailable") from exc


def data_directory(settings: Mapping[str, object]) -> Path:
    value = settings.get("data_dir")
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise _error("SQLite requires backends.sqlite.data_dir", "schema_mismatch")
    directory = Path(value).expanduser()
    if not directory.is_absolute() or ".." in directory.parts:
        raise _error("SQLite data_dir must be an absolute operator-managed path", "unsafe_storage_path")
    return directory


@dataclass(frozen=True)
class SQLiteSnapshot:
    repository: str
    source_identity: str
    generation: str
    branch: str | None
    revision: str
    corpus_checksum: str
    semantic_corpus_digest: str
    document_count: int
    projection_version: str
    projection_fingerprint: str
    indexing_fingerprint: str
    lookup_fingerprint: str
    structural_coverage: str
    indexed_at: str
    indexing_dependencies: str | None = None

    @property
    def status(self) -> str:
        return "ready"

    @property
    def snapshot_generation(self) -> str:
        return self.generation

    def to_mapping(self) -> dict[str, object]:
        result = asdict(self)
        for key in ("source_identity", "generation", "structural_coverage", "indexing_dependencies"):
            result.pop(key)
        return {**result, "status": self.status, "snapshot_generation": self.snapshot_generation}


@dataclass(frozen=True)
class SQLiteSyncResult:
    snapshot: SQLiteSnapshot
    added: int
    updated: int
    deleted: int
    embedding: IndexEmbeddingTelemetry | None = None

    def to_mapping(self) -> dict[str, object]:
        return {
            "snapshot": self.snapshot.to_mapping(),
            "added": self.added, "updated": self.updated, "deleted": self.deleted,
            "document_count": self.snapshot.document_count,
            **({"embedding": self.embedding.to_mapping()} if self.embedding is not None else {}),
        }


def _keys(document: KnowledgeDocument, fields: Mapping[str, object]) -> set[tuple[str, str]]:
    structural = structural_lookup_keys(document)
    return {
        *(("name", item) for item in structural.names),
        *(("qualified_name", item) for item in structural.qualified_names),
        *(("identity", item) for item in structural.identities),
        *(("incoming_identity", item) for item in structural.incoming_identities),
        *(("qualified_symbol", item.casefold()) for item in (*structural.qualified_names, *document.symbols)),
        *(("identifier", item) for field in ("identifiers_exact", "content_identifiers_exact")
          for item in cast(list[str], fields[field])),
        *(("route", item.casefold()) for item in cast(list[str], fields["route_paths"])),
    }


class SQLiteIndexStore:
    projection_fingerprint = Compiler.projection_fingerprint

    def __init__(
        self, settings: Mapping[str, object], *, repository: str, workspace: Path,
        indexing_fingerprint: str, source_scope: str | None = None,
        vectors: SQLiteVectorIndex | None = None,
        indexer: RepositoryIndexer | None = None,
    ) -> None:
        validate_reference(repository)
        self.repository = repository
        self.workspace = workspace.resolve(strict=True)
        self.source_identity = hashlib.sha256(
            (source_scope if source_scope is not None else str(self.workspace)).encode(),
        ).hexdigest()
        self.indexing_fingerprint = indexing_fingerprint
        component_reuse = settings.get("component_snapshot_reuse", False)
        if not isinstance(component_reuse, bool) or (component_reuse and indexer is None):
            raise _error("SQLite component_snapshot_reuse requires a boolean and a bound indexer", "schema_mismatch")
        self.dependencies = (SnapshotDependencyContext.from_indexer(indexer)
                             if component_reuse and indexer is not None else None)
        self.vectors = vectors
        self.source_path = Path(source_scope).resolve() if source_scope and Path(source_scope).is_absolute() else None
        self.directory = data_directory(settings)
        self._read_connection: sqlite3.Connection | None = None
        self.path = self.directory / (hashlib.sha256(repository.encode()).hexdigest() + ".sqlite3")

    def _check_path(self) -> None:
        try:
            for directory in reversed((self.directory, *self.directory.parents)):
                info = directory.lstat()
                if (not stat.S_ISDIR(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        or (os.name != "nt" and directory != self.directory
                            and info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
                    raise _error("SQLite data_dir cannot traverse symlinks or files", "unsafe_storage_path")
            if (self.directory.is_relative_to(self.workspace) or (self.source_path is not None
                    and self.directory.is_relative_to(self.source_path))):
                raise _error("SQLite data_dir must be outside the indexed corpus", "unsafe_storage_path")
            info = self.directory.stat()
            if os.name != "nt" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
                raise _error("SQLite data_dir requires private owner permissions", "unsafe_storage_path")
            for suffix in ("", "-journal", "-wal", "-shm"):
                try:
                    entry = self.path.with_name(self.path.name + suffix).lstat()
                except FileNotFoundError:
                    continue
                if (not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1
                        or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        or (os.name != "nt" and (entry.st_uid != os.geteuid() or entry.st_mode & 0o077))):
                    raise _error("Unsafe SQLite database or journal path", "unsafe_storage_path")
        except FileNotFoundError as exc:
            raise _error("Provision SQLite data_dir before use", "unsafe_storage_path") from exc

    @contextmanager
    def transaction(
        self, *, write: bool = False, create: bool = False,
    ) -> Iterator[sqlite3.Connection]:
        if self._read_connection is not None:
            if write:
                raise _error("SQLite read view does not allow publication", "unsupported_capability")
            yield self._read_connection
            return
        probe_sqlite_runtime()
        import sqlite3

        self._check_path()
        if create:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        elif not self.path.exists():
            raise _error("SQLite index is absent; run index rebuild", "snapshot_missing")
        db: sqlite3.Connection | None = None
        try:
            mode = "rw" if write else "ro"
            db = sqlite3.connect(
                self.path.as_uri() + "?mode=" + mode, uri=True,
                isolation_level=None, timeout=0 if write else 2,
            )
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA trusted_schema = OFF")
            if (
                create
                and db.execute("PRAGMA application_id").fetchone()[0] == 0
                and db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is None
                and db.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal"
            ):
                raise _error("SQLite data_dir must support WAL journal mode", "backend_unavailable")
            if write:
                db.execute("PRAGMA synchronous = FULL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if not self._schema(db, allow_empty=create):
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
                db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            yield db
            db.commit()
        except sqlite3.Error as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xff
            if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                category = "concurrent_write" if write else "backend_unavailable"
            elif code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_SCHEMA):
                category = "schema_mismatch"
            elif code in (sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_READONLY):
                category = "backend_unavailable"
            else:
                category = "sqlite_operation_failed"
            raise _error("SQLite transaction could not be completed", category) from exc
        finally:
            if db is not None:
                db.close()  # Roll back any uncommitted transaction on all failure paths.

    @staticmethod
    def _schema(db: sqlite3.Connection, *, allow_empty: bool) -> bool:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        application = db.execute("PRAGMA application_id").fetchone()[0]
        if version == application == 0 and db.execute(
            "SELECT 1 FROM sqlite_schema LIMIT 1",
        ).fetchone() is None:
            if allow_empty:
                return False
            raise _error("SQLite index has no published snapshot", "snapshot_missing")
        if (version, application) != (_SCHEMA_VERSION, _APPLICATION_ID):
            raise _error("SQLite schema version is incompatible", "schema_mismatch")
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            raise _error("SQLite v1 requires WAL journal mode", "schema_mismatch")
        placeholders = ", ".join("?" for _ in _DB_OBJECTS)
        observed = dict(db.execute(
            f"SELECT name, sql FROM sqlite_schema WHERE name IN ({placeholders})", _DB_OBJECTS,
        ))
        if observed != dict(zip(_DB_OBJECTS, _SCHEMA, strict=True)) or db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'trigger' LIMIT 1",
        ).fetchone():
            raise _error("SQLite schema objects are incompatible", "schema_mismatch")
        return True

    @contextmanager
    def read_view(self) -> Iterator[SQLiteIndexStore]:
        """Pin all lookups for one serving request to the same read transaction."""
        with self.transaction() as db:
            view = copy(self)
            view._read_connection = db
            yield view

    def validate_schema(self, *, require_vectors: bool = False) -> None:
        if require_vectors:
            self.validate_vector_snapshot()
            return
        with self.transaction():
            pass

    def validate_vector_snapshot(self, *, generation: str | None = None) -> None:
        if self.vectors is None:
            raise _error("SQLite vector retrieval is not configured", "unsupported_capability")
        with self.transaction() as db:
            snapshot = self.snapshot(db)
            if generation is not None and generation != snapshot.generation:
                raise _error("SQLite publication changed during observation", "concurrent_write")
            load_vector_extension(db)
            self.vectors.require_snapshot(db, snapshot, self.vectors.fingerprint(self.vectors.provider()))

    def _require_identity(self, repository: str) -> None:
        if repository != self.repository:
            raise _error("SQLite repository conflicts with the authorized identity", "repository_binding_mismatch")

    def head(self, db: sqlite3.Connection) -> sqlite3.Row | None:
        row: sqlite3.Row | None = db.execute("SELECT * FROM snapshot WHERE singleton = 1").fetchone()
        if row is not None:
            self._require_identity(row["repository"])
            if row["source_identity"] != self.source_identity:
                raise _error("SQLite repository belongs to another source", "repository_binding_mismatch")
        return row

    def generation(self) -> str | None:
        """Read the publication token even when an explicit rebuild is needed."""
        try:
            with self.transaction() as db:
                row = self.head(db)
                if row is None:
                    raise _error("SQLite snapshot is incomplete", "schema_mismatch")
                return cast(str, row["generation"])
        except KnowledgeSearchError as exc:
            if exc.category == "snapshot_missing":
                return None
            raise

    def snapshot(
        self, db: sqlite3.Connection, *, revision: str | None = None,
        branch: str | None = None,
    ) -> SQLiteSnapshot:
        row = self.head(db)
        if row is None:
            raise _error("SQLite snapshot is incomplete", "schema_mismatch")
        values = dict(row)
        values.pop("singleton")
        snapshot = SQLiteSnapshot(**values)
        for name, value in values.items():
            if name == "branch" and value is None:
                continue
            if name == "document_count":
                valid = type(value) is int and value >= 0
            else:
                valid = isinstance(value, str) and bool(value)
            if not valid:
                raise _error("SQLite snapshot is incomplete", "schema_mismatch")
        require_semantic_corpus_digest(snapshot.semantic_corpus_digest)
        if not re.fullmatch(r"[0-9a-f]{64}", snapshot.corpus_checksum):
            raise _error("SQLite snapshot corpus checksum is invalid", "schema_mismatch")
        dependencies = (db.execute(
            "SELECT sql FROM sqlite_schema WHERE name = 'indexing_dependencies'",
        ).fetchone() if self.dependencies is not None else None)
        if dependencies is not None:
            if dependencies["sql"] != _DEPENDENCIES_SCHEMA:
                raise _error("SQLite dependency manifest schema is incompatible", "schema_mismatch")
            record = db.execute("SELECT payload FROM indexing_dependencies WHERE singleton = 1").fetchone()
            snapshot = replace(snapshot, indexing_dependencies="" if record is None else record["payload"])
        if (snapshot.projection_version != PROJECTION_VERSION
                or snapshot.projection_fingerprint != self.projection_fingerprint
                or snapshot.lookup_fingerprint != structural_lookup_fingerprint()):
            raise _error("SQLite snapshot fingerprints require an explicit rebuild", "rebuild_required")
        decision = self.dependency_decision(snapshot)
        if not decision.compatible:
            raise KnowledgeSearchError(
                "SQLite indexing dependencies require an explicit rebuild", category="rebuild_required",
                metadata={"reason": decision.reason, "snapshot_indexing_fingerprint": snapshot.indexing_fingerprint},
            )
        require_snapshot_branch(branch, snapshot.branch)
        if revision is not None and revision != snapshot.revision:
            raise _error("SQLite snapshot does not match the requested revision", "snapshot_revision_mismatch")
        counts = db.execute(
            "SELECT (SELECT count(*) FROM documents), (SELECT count(*) FROM lexical)",
        ).fetchone()
        if (counts[0], counts[1]) != (snapshot.document_count, snapshot.document_count):
            raise _error("SQLite snapshot has incomplete documents or lexical rows", "index_stale")
        return snapshot

    def dependency_decision(self, snapshot: SQLiteSnapshot, *, require_manifest: bool = False) -> DependencyDecision:
        if self.dependencies is None:
            return DependencyDecision("exact" if snapshot.indexing_fingerprint == self.indexing_fingerprint
                                      else "indexing_contract_changed")
        return self.dependencies.check(snapshot, self.indexing_fingerprint, require_manifest=require_manifest)

    def document(self, row: sqlite3.Row) -> KnowledgeDocument:
        try:
            document = Reader.read({
                "record_kind": "knowledge", "projection_version": PROJECTION_VERSION,
                "projection_fingerprint": self.projection_fingerprint, "canonical_payload": row["payload"],
            })
        except ProjectionError as exc:
            raise _error("SQLite canonical payload cannot be read", "schema_mismatch") from exc
        expected_checksum = "sha256:" + hashlib.sha256(document.content.encode()).hexdigest()
        if (document.repository != self.repository or document.checksum != expected_checksum
                or (document.id, document.path, document.source_ref, document.knowledge_type)
                != (row["id"], row["path"], row["source_ref"], row["knowledge_type"])):
            raise _error("SQLite document conflicts with its projection", "index_stale")
        return document

    def load_snapshot(self, repository: str) -> SQLiteSnapshot:
        self._require_identity(repository)
        with self.transaction() as db:
            return self.snapshot(db)

    def load_corpus(self) -> tuple[SQLiteSnapshot, tuple[KnowledgeDocument, ...]]:
        with self.transaction() as db:
            snapshot = self.snapshot(db)
            documents = tuple(self.document(row) for row in db.execute("SELECT * FROM documents ORDER BY id"))
            validate_semantic_corpus(snapshot, documents, required=True)
            if (corpus_checksum(documents) != snapshot.corpus_checksum
                    or structural_coverage_summary(documents) != snapshot.structural_coverage):
                raise _error("SQLite corpus differs from its snapshot", "index_stale")
            return snapshot, documents

    def load_documents(self, repository: str) -> tuple[KnowledgeDocument, ...]:
        self._require_identity(repository)
        return self.load_corpus()[1]

    def lookup_structural_documents(
        self, repository: str, revision: str, *, selector: StructuralSelector, value: str, limit: int,
    ) -> StructuralDocumentPage:
        self._require_identity(repository)
        if not 1 <= limit <= 1024:
            raise _error("Invalid structural candidate limit", "schema_mismatch")
        with self.transaction() as db:
            self.snapshot(db, revision=revision)
            if selector == "source_ref":
                rows = db.execute(
                    "SELECT * FROM documents WHERE source_ref = ? ORDER BY id LIMIT ?", (value, limit + 1),
                ).fetchall()
            else:
                rows = db.execute(
                    """SELECT d.* FROM keys k JOIN documents d ON d.rowid = k.docid
                       WHERE k.kind = ? AND k.value = ? ORDER BY d.id LIMIT ?""",
                    (selector, value, limit + 1),
                ).fetchall()
            documents = tuple(self.document(row) for row in rows[:limit])
            if selector != "source_ref":
                for document in documents:
                    fields = Compiler.compile(document).to_mapping()
                    if (selector, value) not in _keys(document, fields):
                        raise _error("SQLite structural key conflicts with canonical evidence", "index_stale")
            return StructuralDocumentPage(documents, len(rows) > limit)

    def load_structural_targets(
        self, repository: str, revision: str, identifiers: tuple[str, ...],
    ) -> tuple[KnowledgeDocument, ...]:
        self._require_identity(repository)
        if not identifiers:
            return ()
        if len(identifiers) > 512:
            raise _error("Invalid structural target limit", "schema_mismatch")
        with self.transaction() as db:
            self.snapshot(db, revision=revision)
            placeholders = ", ".join("?" for _ in identifiers)
            return tuple(self.document(row) for row in db.execute(
                f"SELECT * FROM documents WHERE id IN ({placeholders}) ORDER BY id", identifiers,
            ))

    def full_rebuild(self, result: RepositoryIndexResult) -> SQLiteSyncResult:
        return self.publish(result, rebuild=True, expected_generation=self.generation())

    def incremental_sync(self, result: RepositoryIndexResult) -> SQLiteSyncResult:
        snapshot = self.load_snapshot(self.repository)
        return self.publish(result, rebuild=False, expected_generation=snapshot.generation)

    def publish(
        self, result: RepositoryIndexResult, *, rebuild: bool, expected_generation: str | None,
    ) -> SQLiteSyncResult:
        self._require_identity(result.repository)
        if not complete_corpus_observation(result):
            raise _error("SQLite requires a complete corpus observation", "unsafe_snapshot")
        if not rebuild:
            decision = self.dependency_decision(self.load_snapshot(self.repository), require_manifest=True)
            if not decision.compatible or decision.reused:
                raise _error("SQLite incremental publication requires the exact producer contract", "rebuild_required")
        snapshot = SQLiteSnapshot(
            repository=self.repository, source_identity=self.source_identity, generation=uuid4().hex,
            branch=result.branch, revision=result.revision, corpus_checksum=corpus_checksum(result.documents),
            semantic_corpus_digest=semantic_corpus_digest_v1(result.documents),
            document_count=len(result.documents), projection_version=PROJECTION_VERSION,
            projection_fingerprint=self.projection_fingerprint, indexing_fingerprint=self.indexing_fingerprint,
            lookup_fingerprint=structural_lookup_fingerprint(),
            structural_coverage=structural_coverage_summary(result.documents), indexed_at=datetime.now(UTC).isoformat(),
        )
        if self.dependencies is not None:
            snapshot = replace(snapshot, indexing_dependencies=self.dependencies.encode(snapshot, result))
        changes = result.changes
        if rebuild:
            upserts = result.documents
            removals: tuple[str, ...] = ()
        else:
            upserts = (*changes.added, *(update.document for update in changes.updated))
            removals = (*(item.id for item in changes.removed),
                        *(update.previous_document_id for update in changes.updated))
        publication = (
            self.vectors.prepare(self, upserts, rebuild=rebuild, expected_generation=expected_generation)
            if self.vectors is not None else None
        )
        with self.transaction(write=True, create=rebuild) as db:
            prior = self.head(db)
            if expected_generation != (prior["generation"] if prior is not None else None):
                raise _error("SQLite publication changed during indexing", "concurrent_write")
            if publication is not None:
                load_vector_extension(db)
            removed_slots: list[int] = []
            if rebuild:
                db.execute("DELETE FROM lexical")
                db.execute("DELETE FROM documents")
            else:
                active = self.snapshot(db)
                decision = self.dependency_decision(active, require_manifest=True)
                if not decision.compatible or decision.reused:
                    raise _error("SQLite incremental publication requires the exact producer contract", "rebuild_required")
                if publication is not None:
                    SQLiteVectorIndex.require_snapshot(db, active, publication.fingerprint)
                for identifier in removals:
                    row = db.execute("DELETE FROM documents WHERE id = ? RETURNING rowid", (identifier,)).fetchone()
                    if row is None:
                        raise _error("SQLite delta does not match the published corpus", "index_stale")
                    removed_slots.append(row["rowid"])
                    db.execute("DELETE FROM lexical WHERE rowid = ?", (row["rowid"],))
            for document in upserts:
                self._insert(db, document)
            # Immutable schema, bound values and one commit cover canonical, derivative and head rows.
            db.execute("DELETE FROM snapshot")
            head_values = asdict(snapshot)
            head_values.pop("indexing_dependencies")
            db.execute(
                "INSERT INTO snapshot VALUES (1, " + ", ".join("?" for _ in head_values) + ")",
                tuple(head_values.values()),
            )
            if snapshot.indexing_dependencies is not None:
                db.execute(_DEPENDENCIES_SCHEMA.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS", 1))
                db.execute("INSERT OR REPLACE INTO indexing_dependencies VALUES (1, ?)",
                           (snapshot.indexing_dependencies,))
            else:
                db.execute("DROP TABLE IF EXISTS indexing_dependencies")
            self.snapshot(db)
            if publication is not None:
                SQLiteVectorIndex.publish(db, snapshot, publication, rebuild=rebuild, removed_slots=removed_slots)
        return SQLiteSyncResult(
            snapshot, len(result.documents) if rebuild else len(changes.added),
            0 if rebuild else len(changes.updated),
            (prior["document_count"] if prior is not None else 0) if rebuild else len(changes.removed),
            publication.telemetry if publication is not None else None,
        )

    def _insert(self, db: sqlite3.Connection, document: KnowledgeDocument) -> None:
        self._require_identity(document.repository)
        fields = Compiler.compile(document).to_mapping()
        rowid = db.execute(
            """INSERT INTO documents(id, path, source_ref, knowledge_type, payload)
               VALUES (?, ?, ?, ?, ?)""",
            (document.id, document.path, document.source_ref, document.knowledge_type, fields["canonical_payload"]),
        ).lastrowid
        assert rowid is not None
        identifiers = " ".join(
            item for name in ("symbol_tokens", "identifiers_exact")
            for item in cast(list[str], fields[name])
        )
        structure = " ".join(
            item for name in ("structural_tokens", "route_paths", "relation_tokens", "documentation_text")
            for item in cast(list[str], fields[name])
        )
        db.execute(
            "INSERT INTO lexical(rowid, content, identifiers, structure, path) VALUES (?, ?, ?, ?, ?)",
            (rowid, document.content, identifiers, structure, document.path),
        )
        db.executemany("INSERT INTO keys VALUES (?, ?, ?)", (
            (kind, value, rowid) for kind, value in sorted(_keys(document, fields))
        ))
