"""Translate FetchCore retrieval intent into bound SQLite queries."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
import re
import time
from typing import TYPE_CHECKING

from fetchcore.retrieval.config import (
    RetrievalBackendCapabilities, RetrievalConfig, RetrievalConfigurationError, validate_backend_retrieval,
)
from fetchcore.retrieval.contracts import (
    AllOf, Anchor, KnowledgeSearchError, KnowledgeSearchResponse, SearchExpression,
    SearchIntent, SearchRequirement, SearchResult, SearchScope, Term,
)
from fetchcore.retrieval.embedding import EmbeddingProvider
from fetchcore.retrieval.fusion import (
    DEFAULT_RRF_K, FusedCandidate, FusionCandidate, FusionChannelSignal, FusionInput, FusionKernel, FusionRequest,
)
from fetchcore.retrieval.projection_matching import relationships, structural_observations
from fetchcore.retrieval.targeted import targetable_anchors, validate_target
from fetchcore.retrieval.translation import IntentTranslation, validate_intent_translation
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.telemetry import RetrievalStageTelemetry, RetrievalTelemetry, elapsed_ms, returned_chars

from .store import Compiler, SQLiteIndexStore
from .vectors import CANDIDATE_WINDOW, VECTOR_DIMENSIONS, SQLiteVectorIndex, load_vector_extension, serialize_query

if TYPE_CHECKING:
    from sqlite3 import Row

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_CAPABILITIES = RetrievalBackendCapabilities(
    lexical=True, canonical_query=True, structured_anchors=True, boolean_expressions=True,
    targeted_lookup=True, dense=True, hybrid=True, dense_path_anchors=True,
)


def validate_retrieval(config: RetrievalConfig) -> None:
    try:
        validate_backend_retrieval(config, backend_id="sqlite", capabilities=_CAPABILITIES)
    except RetrievalConfigurationError as exc:
        raise KnowledgeSearchError(str(exc), category=exc.category, metadata=exc.metadata) from exc
    if config.reranking.enabled:
        raise KnowledgeSearchError(
            "SQLite does not support reranking",
            category="unsupported_capability", metadata={"backend": "sqlite", "capability": "reranking"},
        )

    if config.mode != "lexical":
        embedding = config.dense.embedding
        if embedding.dimensions not in (None, VECTOR_DIMENSIONS):
            raise KnowledgeSearchError("SQLite requires 768-dimensional embeddings", category="schema_mismatch")
        if embedding.vector_deployment is None:
            raise KnowledgeSearchError(
                "SQLite vector retrieval requires an immutable deployment_identity",
                category="unsupported_capability", metadata={"backend": "sqlite", "capability": "embedding_identity"},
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


def _filters(intent: SearchIntent, scope: SearchScope) -> tuple[list[str], list[object], list[str]]:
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

    return constraints, parameters, ranking_terms


def _query(intent: SearchIntent, scope: SearchScope, limit: int) -> tuple[str, tuple[object, ...]]:
    constraints, parameters, ranking_terms = _filters(intent, scope)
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
            scoped = bool(targetable_anchors(intent))
            ranking_source = "lexical JOIN documents d ON d.rowid = lexical.rowid" if scoped else "lexical"
            ranking_filter = " AND " + " AND ".join(constraints) if scoped else ""
            prefix = (
                f"WITH ranked AS MATERIALIZED (SELECT lexical.rowid, bm25(lexical) AS score "
                f"FROM {ranking_source} WHERE lexical MATCH ?{ranking_filter}) "
            )
            joined = "documents d LEFT JOIN ranked ON d.rowid = ranked.rowid"
            rank = "COALESCE(ranked.score, 0.0)"
            parameters = [ranking, *(parameters if scoped else ()), *parameters]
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

    def __init__(self, *, embedding_factory: Callable[[RetrievalConfig], EmbeddingProvider] | None = None) -> None:
        self.embedding_factory = embedding_factory

    def lookup_exact(self, anchor: Anchor, scope: SearchScope) -> KnowledgeSearchResponse:
        if anchor.kind not in ("path", "source_ref"):
            raise KnowledgeSearchError("SQLite exact lookup requires a path or source ref",
                                       category="unsupported_capability")
        return self._search(SearchIntent(anchors=(anchor,)), replace(scope, retrieval=None), limit=2, exact=True)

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
        anchors = targetable_anchors(intent)
        for anchor in anchors:
            validate_target(anchor, scope)
        path_only = bool(anchors) and len(anchors) == len(intent.anchors) and not (
            intent.canonical_query.strip() or intent.terms or intent.expression is not None
            or intent.signals or intent.hints or intent.expansions
        )
        if scope.retrieval is not None:
            validate_retrieval(scope.retrieval)
            if scope.retrieval.mode != "lexical":
                if limit > CANDIDATE_WINDOW:
                    raise KnowledgeSearchError(
                        "SQLite vector results are limited to 80", category="candidate_budget_exceeded",
                    )
                if not path_only:
                    return self._vector_search(intent, scope, scope.retrieval, limit, started)
        validate_intent_translation(intent, channel="lexical", capabilities=self.retrieval_capabilities)
        sql, parameters = _query(intent, scope, limit)
        store = self._store(scope, scope.repository)
        with store.transaction() as db:
            snapshot = store.snapshot(db, revision=scope.revision, branch=scope.branch)
            rows = db.execute(sql, parameters).fetchall()
            results = tuple(
                _result(store.document(row), snapshot.revision, row["rank"], exact=exact or path_only)
                for row in rows[:limit]
            )

        unsupported = tuple(
            name for name, values in (("hints", intent.hints), ("signals", intent.signals)) if values
        )
        channel = "structured" if path_only and not exact else "lexical"
        observation = IntentTranslation(
            channel, "partially_unsupported" if unsupported else "preserved",
            ("optional_semantics_not_consumed",) if unsupported else (), unsupported,
        )
        duration = elapsed_ms(started, time.monotonic())
        return KnowledgeSearchResponse(
            backend=self.backend_id, status="success", results=results, duration_ms=duration,
            metadata={
                "output_truncated": len(rows) > limit, "intent_translation": [observation.to_mapping()],
                "snapshot_revision": snapshot.revision, "snapshot_corpus_checksum": snapshot.corpus_checksum,
                "snapshot_generation": snapshot.snapshot_generation,
                "semantic_corpus_digest": snapshot.semantic_corpus_digest,
                **({"effective_channel": "targeted" if exact else channel} if anchors else {}),
            },
            telemetry=RetrievalTelemetry(
                mode=channel, duration_ms=duration, candidates_examined=len(rows),
                candidates_returned=len(results), returned_chars=returned_chars(item.content for item in results),
                budget={"max_results": limit} if anchors and not exact else {},
            ),
        )

    @staticmethod
    def _store(scope: SearchScope, repository: str) -> SQLiteIndexStore:
        from fetchcore.application.index_operations import prepare_repository_index_runtime

        runtime = prepare_repository_index_runtime(
            scope.workspace, repository=repository, branch=scope.branch, revision=scope.revision,
        )
        source_scope = scope.settings.get("_source_scope")
        return SQLiteIndexStore(
            scope.settings, repository=repository, workspace=scope.workspace,
            indexing_fingerprint=runtime.fingerprint, source_scope=source_scope if isinstance(source_scope, str) else None,
            indexer=runtime.indexer,
        )

    def _vector_search(
        self, intent: SearchIntent, scope: SearchScope, config: RetrievalConfig, limit: int, started: float,
    ) -> KnowledgeSearchResponse:
        factory = self.embedding_factory
        if factory is None:
            raise KnowledgeSearchError("SQLite has no configured embedding provider", category="provider_unavailable")
        if len(intent.canonical_query) > 4096 or "\0" in intent.canonical_query:
            raise KnowledgeSearchError("SQLite canonical query exceeds supported bounds", category="unsupported_semantics")
        validate_intent_translation(intent, channel="dense", capabilities=self.retrieval_capabilities)
        constraints, filter_parameters, _ = _filters(intent, scope)
        # Required anchors are enforced by the SQL predicates, outside the embedding text.
        query_text = serialize_query(replace(intent, anchors=()) if intent.anchors else intent)
        path_scoped = bool(intent.anchors)
        hybrid = config.mode == "hybrid"
        lexical_sql = _query(intent, scope, limit) if hybrid else None
        vector = SQLiteVectorIndex(config.dense.embedding, lambda: factory(config))
        provider = vector.provider()
        fingerprint = vector.fingerprint(provider)
        assert scope.repository is not None
        store = self._store(scope, scope.repository)
        with store.transaction() as db:
            snapshot = store.snapshot(db, revision=scope.revision, branch=scope.branch)
            load_vector_extension(db)
            vector.require_snapshot(db, snapshot, fingerprint)

            stage = time.monotonic()
            query = vector.encode_query(provider, query_text)
            embedding_ms = elapsed_ms(stage, time.monotonic())
            stage = time.monotonic()
            ranked, dense_window_truncated = vector.acquire(
                db, query, " AND ".join(constraints) or "1", tuple(filter_parameters), CANDIDATE_WINDOW,
            )
            dense_ms = elapsed_ms(stage, time.monotonic())
            dense_rows = {str(row["id"]): row for row, _ in ranked[:limit]}
            dense_scores = {str(row["id"]): max(0.0, min(1.0, 1.0 - distance / 2))
                            for row, distance in ranked[:limit]}

            def dense_result(identifier: str) -> SearchResult:
                row = db.execute("SELECT * FROM documents WHERE id=?", (identifier,)).fetchone()
                if row is None:
                    raise KnowledgeSearchError("SQLite vector result has no canonical document", category="index_stale")
                return replace(
                    _result(store.document(row), snapshot.revision, -dense_scores[identifier], exact=False),
                    reasons=("sqlite_vec0_exact",),
                )

            stage = time.monotonic()
            lexical_rows = (
                db.execute(*lexical_sql).fetchmany(limit + int(path_scoped)) if lexical_sql is not None else []
            )
            lexical = tuple(
                _result(store.document(row), snapshot.revision, row["rank"], exact=False)
                for row in lexical_rows[:limit]
            )
            lexical_ms = elapsed_ms(stage, time.monotonic())
            stage = time.monotonic()
            fused = _fuse(lexical, dense_rows, dense_scores, limit) if hybrid else ()
            fusion_ms = elapsed_ms(stage, time.monotonic())
            stage = time.monotonic()
            lexical_hits = {hit.id: hit for hit in lexical}
            if hybrid:
                fused_hits = []
                for item in fused:
                    hit = lexical_hits.get(item.candidate_id) or dense_result(item.candidate_id)
                    ranks = {
                        name: rank for name, rank in (("lexical_rank", item.lexical_rank), ("dense_rank", item.dense_rank))
                        if rank is not None
                    }
                    reasons = (*hit.reasons, "sqlite_vec0_exact") if len(ranks) == 2 else hit.reasons
                    fused_hits.append(replace(
                        hit, score=item.fused_score, reasons=reasons, metadata={**hit.metadata, **ranks},
                    ))
                results = tuple(fused_hits)
            else:
                results = tuple(dense_result(identifier) for identifier in dense_rows)
            response_ms = elapsed_ms(stage, time.monotonic())

        duration = elapsed_ms(started, time.monotonic())
        observations = [
            IntentTranslation(
                "dense", "partially_unsupported" if intent.hints or intent.signals or intent.expansions else "preserved",
                ("optional_semantics_not_consumed",) if intent.hints or intent.signals or intent.expansions else (),
                tuple(name for name, items in (("hints", intent.hints), ("signals", intent.signals),
                                              ("expansions", intent.expansions)) if items),
            ).to_mapping()
        ]
        output_truncated = len(ranked) > limit
        if path_scoped:
            output_truncated |= (
                dense_window_truncated
                or len(lexical_rows) > limit
                or len(dense_rows.keys() | lexical_hits.keys()) > limit
            )
            if hybrid:
                observations.append(IntentTranslation(
                    "lexical", "partially_unsupported" if intent.hints or intent.signals else "preserved",
                    ("optional_semantics_not_consumed",) if intent.hints or intent.signals else (),
                    tuple(name for name, items in (("hints", intent.hints), ("signals", intent.signals)) if items),
                ).to_mapping())
        return KnowledgeSearchResponse(
            backend=self.backend_id, status="success", results=results, duration_ms=duration,
            metadata={
                "output_truncated": output_truncated, "intent_translation": observations,
                "snapshot_revision": snapshot.revision, "snapshot_corpus_checksum": snapshot.corpus_checksum,
                "snapshot_generation": snapshot.snapshot_generation,
                "semantic_corpus_digest": snapshot.semantic_corpus_digest,
                **({"effective_channel": config.mode, "dense_window_truncated": dense_window_truncated}
                   if path_scoped else {}),
            },
            telemetry=RetrievalTelemetry(
                mode=config.mode, duration_ms=duration, candidates_examined=len(ranked) + len(lexical_rows),
                candidates_returned=len(results), returned_chars=returned_chars(item.content for item in results),
                stages=(
                    RetrievalStageTelemetry("embedding", embedding_ms),
                    RetrievalStageTelemetry("dense", dense_ms, candidates_out=len(ranked)),
                    *((RetrievalStageTelemetry("lexical", lexical_ms, candidates_out=len(lexical)),
                       RetrievalStageTelemetry("fusion", fusion_ms)) if hybrid else ()),
                    RetrievalStageTelemetry("response", response_ms),
                ),
                fingerprints={"vector": fingerprint},
                budget={"max_results": limit, "dense_candidate_window": CANDIDATE_WINDOW},
            ),
        )


def _fuse(
    lexical: tuple[SearchResult, ...], dense_rows: Mapping[str, Row], dense_scores: Mapping[str, float], limit: int,
) -> tuple[FusedCandidate, ...]:
    lexical_signals = {
        hit.id: FusionChannelSignal(rank, 0.0, hit.score) for rank, hit in enumerate(lexical, 1)
    }
    lexical_sources = {hit.id: hit.source for hit in lexical}
    dense_signals = {
        identifier: FusionChannelSignal(rank, score) for rank, (identifier, score) in enumerate(dense_scores.items(), 1)
    }
    channels = tuple(
        FusionCandidate(identifier,
                        lexical_sources[identifier] if identifier in lexical_sources else dense_rows[identifier]["path"],
                        lexical_signals.get(identifier), dense_signals.get(identifier))
        for identifier in sorted(lexical_signals.keys() | dense_signals.keys())
    )
    return FusionKernel().fuse(
        FusionRequest(FusionInput(channels, limit), strategy="rrf", parameters={"k": DEFAULT_RRF_K}),
    ).candidates[:limit]
