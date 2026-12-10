"""Translate FetchCore lexical intent into bound SQLite queries."""

from __future__ import annotations

from dataclasses import replace
import re
import time

from fetchcore.retrieval.config import (
    RetrievalBackendCapabilities, RetrievalConfig, RetrievalConfigurationError, validate_backend_retrieval,
)
from fetchcore.retrieval.contracts import (
    AllOf, Anchor, KnowledgeSearchError, KnowledgeSearchResponse, SearchExpression,
    SearchIntent, SearchRequirement, SearchResult, SearchScope, Term,
)
from fetchcore.retrieval.projection_matching import relationships, structural_observations
from fetchcore.retrieval.targeted import validate_target
from fetchcore.retrieval.translation import IntentTranslation, validate_intent_translation
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.telemetry import RetrievalTelemetry, elapsed_ms, returned_chars

from .store import Compiler, SQLiteIndexStore

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_CAPABILITIES = RetrievalBackendCapabilities(
    lexical=True, canonical_query=True, structured_anchors=True, boolean_expressions=True,
    targeted_lookup=True,
)


def validate_retrieval(config: RetrievalConfig) -> None:
    try:
        validate_backend_retrieval(config, backend_id="sqlite", capabilities=_CAPABILITIES)
    except RetrievalConfigurationError as exc:
        raise KnowledgeSearchError(str(exc), category=exc.category, metadata=exc.metadata) from exc
    if config.reranking.enabled:
        raise KnowledgeSearchError(
            "SQLite v1 supports lexical acquisition without reranking",
            category="unsupported_capability", metadata={"backend": "sqlite", "capability": "reranking"},
        )


def _phrase(text: str) -> str:
    if "\0" in text or len(text) > 4096:
        raise KnowledgeSearchError("SQLite lexical value exceeds supported bounds", category="unsupported_semantics")
    return '"' + text.replace('"', '""') + '"' if _WORD.search(text) else ""


def _alternatives(phrases: list[str]) -> str:
    unique = tuple(dict.fromkeys(filter(None, phrases)))
    if len(unique) > 256:
        raise KnowledgeSearchError("SQLite lexical query exceeds the term budget", category="unsupported_semantics")
    return " OR ".join(unique)


def _anchor(anchor: Anchor, scope: SearchScope) -> tuple[str, tuple[str, ...]]:
    if anchor.kind in ("path", "source_ref"):
        path = validate_target(anchor, replace(scope, repository_paths=())).path
        return "d.path = ?", (path,)
    return (
        "d.rowid IN (SELECT docid FROM keys WHERE kind = ? AND value = ?)",
        (anchor.kind, anchor.value.casefold()),
    )


def _expression(
    expression: SearchExpression, scope: SearchScope, ranking_terms: list[str],
) -> tuple[str, tuple[str, ...]]:
    if isinstance(expression, Anchor):
        return _anchor(expression, scope)
    if isinstance(expression, Term):
        phrase = _phrase(expression.value)
        if not phrase:
            raise KnowledgeSearchError(
                "SQLite cannot tokenize a required lexical phrase", category="unsupported_semantics",
            )
        match = "content : " + phrase
        ranking_terms.append(match)
        return "d.rowid IN (SELECT rowid FROM lexical WHERE lexical MATCH ?)", (match,)
    children = [_expression(child, scope, ranking_terms) for child in expression.children]
    operator = " AND " if isinstance(expression, AllOf) else " OR "
    return (
        "(" + operator.join(sql for sql, _ in children) + ")",
        tuple(value for _, values in children for value in values),
    )


def _query(intent: SearchIntent, scope: SearchScope, limit: int) -> tuple[str, tuple[object, ...]]:
    constraints: list[str] = []
    parameters: list[object] = []
    for values, column in ((scope.knowledge_types, "knowledge_type"), (scope.repository_paths, "path")):
        if len(values) > 256:
            raise KnowledgeSearchError("SQLite scope exceeds the filter budget", category="schema_mismatch")
        if not values:
            continue
        if column == "path":
            conditions = []
            for value in values:
                prefix = validate_target(Anchor("path", value.rstrip("/")), replace(scope, repository_paths=())).path
                conditions.append("(d.path = ? OR substr(d.path, 1, length(?) + 1) = ? || '/')")
                parameters.extend((prefix, prefix, prefix))
            constraints.append("(" + " OR ".join(conditions) + ")")
        else:
            constraints.append("d.knowledge_type IN (" + ", ".join("?" for _ in values) + ")")
            parameters.extend(values)

    ranking_terms: list[str] = []
    for expression in (*intent.anchors, *((intent.expression,) if intent.expression is not None else ())):
        clause, values_ = _expression(expression, scope, ranking_terms)
        constraints.append(clause)
        parameters.extend(values_)

    if len(intent.canonical_query) > 4096 or "\0" in intent.canonical_query:
        raise KnowledgeSearchError("SQLite canonical query exceeds supported bounds", category="unsupported_semantics")
    broad = _alternatives([
        *(_phrase(word) for word in _WORD.findall(intent.canonical_query)),
        *(_phrase(value) for value in intent.terms),
    ])
    if (intent.canonical_query.strip() or intent.terms) and not broad:
        raise KnowledgeSearchError("SQLite query has no lexical tokens", category="unsupported_semantics")
    if not (broad or intent.anchors or intent.expression is not None):
        raise KnowledgeSearchError("SQLite intent requires lexical text or an exact expression",
                                   category="unsupported_semantics")
    optional = [*ranking_terms, *(_phrase(item.value) for item in intent.expansions)]
    if broad and not optional:
        joined = "documents d JOIN lexical ON d.rowid = lexical.rowid"
        rank = "bm25(lexical)"
        constraints.insert(0, "lexical MATCH ?")
        parameters.insert(0, broad)
        prefix = ""
    else:
        ranking = _alternatives([broad, *optional])
        if broad:
            constraints.append("d.rowid IN (SELECT rowid FROM lexical WHERE lexical MATCH ?)")
            parameters.append(broad)
        if ranking:
            prefix = ("WITH ranked AS MATERIALIZED ("
                      "SELECT rowid, bm25(lexical) AS score FROM lexical WHERE lexical MATCH ?) ")
            joined = "documents d LEFT JOIN ranked ON d.rowid = ranked.rowid"
            rank = "COALESCE(ranked.score, 0.0)"
            parameters.insert(0, ranking)
        else:
            prefix, joined, rank = "", "documents d", "0.0"

    where = " WHERE " + " AND ".join(constraints) if constraints else ""
    return (
        f"{prefix}SELECT d.*, {rank} AS rank FROM {joined}{where} ORDER BY rank, d.id LIMIT ?",
        (*parameters, limit + 1),
    )


def _result(document: KnowledgeDocument, revision: str, raw_rank: float, *, exact: bool) -> SearchResult:
    fields = Compiler.compile(document).to_mapping()
    return SearchResult(
        id=document.id, source=document.path, source_ref=document.source_ref,
        knowledge_type=document.knowledge_type, content=document.content, score=-raw_rank,
        reasons=("sqlite_exact" if exact else "sqlite_fts5_bm25",),
        line_start=document.line_start, line_end=document.line_end, revision=revision,
        checksum=document.checksum, source_type=document.source_type,
        observations=structural_observations(fields, source_ref=document.source_ref, revision=revision),
        relationships=relationships(fields),
        metadata={"repository": document.repository, "chunk_ref": document.chunk_ref,
                  "source_checksum": document.provenance.source_checksum, "document_checksum": document.checksum},
    )


class SQLiteBackend:
    backend_id = "sqlite"
    retrieval_capabilities = _CAPABILITIES

    def lookup_exact(self, anchor: Anchor, scope: SearchScope) -> KnowledgeSearchResponse:
        if anchor.kind not in ("path", "source_ref"):
            raise KnowledgeSearchError("SQLite exact lookup requires a path or source ref",
                                       category="unsupported_capability")
        validate_target(anchor, scope)
        return self._search(SearchIntent(anchors=(anchor,)), scope, limit=2, exact=True)

    def search(
        self, intent: SearchIntent, scope: SearchScope, requirements: tuple[SearchRequirement, ...],
    ) -> KnowledgeSearchResponse:
        return self._search(intent, scope, limit=scope.max_results, exact=False)

    def _search(
        self, intent: SearchIntent, scope: SearchScope, *, limit: int, exact: bool,
    ) -> KnowledgeSearchResponse:
        started = time.monotonic()
        if not scope.repository:
            raise KnowledgeSearchError("SQLite requires a repository binding", category="repository_scope_required")
        if not 1 <= limit <= 512:
            raise KnowledgeSearchError("SQLite search limit must be between 1 and 512", category="schema_mismatch")
        if scope.retrieval is not None:
            validate_retrieval(scope.retrieval)
        validate_intent_translation(intent, channel="lexical", capabilities=self.retrieval_capabilities)
        sql, parameters = _query(intent, scope, limit)

        from fetchcore.application.index_operations import prepare_repository_index_runtime

        runtime = prepare_repository_index_runtime(
            scope.workspace, repository=scope.repository, branch=scope.branch, revision=scope.revision,
        )
        source_scope = scope.settings.get("_source_scope")
        store = SQLiteIndexStore(
            scope.settings, repository=scope.repository, workspace=scope.workspace,
            indexing_fingerprint=runtime.fingerprint, source_scope=source_scope if isinstance(source_scope, str) else None,
        )
        with store.transaction() as db:
            snapshot = store.snapshot(db, revision=scope.revision, branch=scope.branch)
            rows = db.execute(sql, parameters).fetchall()
            results = tuple(
                _result(store.document(row), snapshot.revision, row["rank"], exact=exact)
                for row in rows[:limit]
            )

        unsupported = tuple(
            name for name, values in (("hints", intent.hints), ("signals", intent.signals)) if values
        )
        observation = IntentTranslation(
            "lexical", "partially_unsupported" if unsupported else "preserved",
            ("optional_semantics_not_consumed",) if unsupported else (), unsupported,
        )
        duration = elapsed_ms(started, time.monotonic())
        return KnowledgeSearchResponse(
            backend=self.backend_id, status="success", results=results, duration_ms=duration,
            metadata={
                "output_truncated": len(rows) > limit, "intent_translation": [observation.to_mapping()],
                "snapshot_revision": snapshot.revision, "snapshot_corpus_checksum": snapshot.corpus_checksum,
                "semantic_corpus_digest": snapshot.semantic_corpus_digest,
            },
            telemetry=RetrievalTelemetry(
                mode="lexical", duration_ms=duration, candidates_examined=len(rows),
                candidates_returned=len(results), returned_chars=returned_chars(item.content for item in results),
            ),
        )
