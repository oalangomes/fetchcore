"""Bounded federation over authorized repository retrieval bindings."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal, Protocol

from fetchcore.repository.registry import RepositoryRegistryError
from fetchcore.retrieval.contracts import (
    AllOf, Anchor, AnyOf, KnowledgeSearchError, KnowledgeSearchResponse, SearchExpression,
    SearchResult, SearchScope,
)
from fetchcore.retrieval.fusion import DEFAULT_RRF_K
from fetchcore.retrieval.source_ref import is_repository_source_ref, parse_source_ref
from fetchcore.retrieval.targeted import validate_target

from .service import SearchRequest, SourceReadRequest, SourceReadResult

MAX_FEDERATED_REPOSITORIES = 4
MAX_LOCAL_CANDIDATES = 8
MAX_FUSION_WINDOW = 24
MAX_FEDERATED_RESULTS = 12
FAN_OUT_CONCURRENCY = 2


class RepositoryRetrieval(Protocol):
    def search(self, request: SearchRequest) -> KnowledgeSearchResponse: ...
    def get_source(self, request: SourceReadRequest) -> SourceReadResult: ...


@dataclass(frozen=True)
class FederatedBinding:
    retrieval: RepositoryRetrieval
    authorize: Callable[[], None]
    workspace: Path
    knowledge_types: tuple[str, ...] = ()
    repository_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class FederationBudget:
    local_candidates: int = 6
    fusion_window: int = MAX_FUSION_WINDOW
    result_limit: int = 10

    def __post_init__(self) -> None:
        for value, bound in (
            (self.local_candidates, MAX_LOCAL_CANDIDATES),
            (self.fusion_window, MAX_FUSION_WINDOW),
            (self.result_limit, MAX_FEDERATED_RESULTS),
        ):
            if type(value) is not int or not 1 <= value <= bound:
                raise KnowledgeSearchError(
                    f"federation budget must be an integer between 1 and {bound}",
                    category="candidate_budget_exceeded",
                )


@dataclass(frozen=True)
class FederatedSearchRequest:
    repositories: tuple[str, ...]
    search: SearchRequest
    budget: FederationBudget = FederationBudget()


@dataclass(frozen=True)
class FederatedHit:
    repository: str
    local_rank: int
    result: SearchResult

    @property
    def reciprocal_rank(self) -> float:
        return 1 / (DEFAULT_RRF_K + self.local_rank)

    def to_mapping(self, global_rank: int) -> dict[str, object]:
        return {
            "identity": [self.repository, self.result.id],
            "repository": self.repository,
            "local_rank": self.local_rank,
            "global_rank": global_rank,
            "reciprocal_rank": self.reciprocal_rank,
            "result": self.result.to_mapping(),
        }


@dataclass(frozen=True)
class RepositorySearchDiagnostic:
    repository: str
    status: Literal["ignored", "failed", "empty", "searched"]
    category: str | None = None
    duration_ms: float | None = None
    candidates_received: int = 0
    backend_candidates_examined: int | None = None
    output_truncated: bool | None = None
    snapshot_revision: str | None = None
    snapshot_corpus_checksum: str | None = None
    semantic_corpus_digest: str | None = None
    intent_translation: object = None
    targeted: object = None


@dataclass(frozen=True)
class FederatedSearchResponse:
    status: Literal["success", "empty", "partial"]
    results: tuple[FederatedHit, ...]
    repositories: tuple[RepositorySearchDiagnostic, ...]
    budget: FederationBudget
    fusion_candidates: int
    fusion_ms: float
    duration_ms: float

    def to_mapping(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "status": self.status,
            "results": [hit.to_mapping(rank) for rank, hit in enumerate(self.results, 1)],
            "repositories": [asdict(repo) for repo in self.repositories],
            "budget": {
                "max_repositories": MAX_FEDERATED_REPOSITORIES,
                "max_in_flight_per_request": FAN_OUT_CONCURRENCY,
                **asdict(self.budget),
            },
            "fusion": {
                "strategy": "reciprocal_rank",
                "k": DEFAULT_RRF_K,
                "candidates": self.fusion_candidates,
                "returned": len(self.results),
                "output_truncated": self.fusion_candidates > len(self.results),
                "duration_ms": self.fusion_ms,
            },
            "duration_ms": self.duration_ms,
        }


class FederatedRetrievalService:
    """Compose independent local rankings without translating query semantics."""

    def __init__(self, bindings: Mapping[str, FederatedBinding]) -> None:
        self._bindings = dict(bindings)

    def search(self, request: FederatedSearchRequest) -> FederatedSearchResponse:
        started = time.monotonic()
        selected = request.repositories
        if (not 2 <= len(selected) <= MAX_FEDERATED_REPOSITORIES
                or len(set(selected)) != len(selected) or request.search.repository is not None):
            raise KnowledgeSearchError(
                "select two to four distinct repositories for federation",
                category="repository_scope_required",
            )
        for repo in sorted(selected):
            self._binding(repo).authorize()
        local = replace(request.search, limit=request.budget.local_candidates)
        _validate_query(local)
        plan = self._plan(tuple(sorted(selected)), local)
        if len(plan) * request.budget.local_candidates > request.budget.fusion_window:
            raise KnowledgeSearchError(
                "local budgets exceed the fusion window", category="candidate_budget_exceeded",
            )
        with ThreadPoolExecutor(max_workers=FAN_OUT_CONCURRENCY) as executor:
            pending = {
                repo: executor.submit(self._acquire, repo, replace(local, repository=repo))
                for repo in plan
            }
            acquired = {repo: future.result() for repo, future in pending.items()}
        diagnostics = tuple(
            acquired[repo][0] if repo in acquired else RepositorySearchDiagnostic(
                repo, "ignored", "source_ref_scope" if repo in selected else "not_selected",
            )
            for repo in sorted(self._bindings)
        )
        failed = sum(item.status == "failed" for item in diagnostics)
        if failed == len(plan):
            raise KnowledgeSearchError(
                "all federated searches failed", category="federation_all_failed",
                metadata={"repositories": [asdict(item) for item in diagnostics]},
            )
        fusion_started = time.monotonic()
        ranked = rank_reciprocal(tuple(hit for _, hits in acquired.values() for hit in hits))
        status: Literal["success", "empty", "partial"] = "partial" if failed else (
            "success" if ranked else "empty"
        )
        return FederatedSearchResponse(
            status, ranked[:request.budget.result_limit], diagnostics, request.budget,
            len(ranked), _ms(fusion_started), _ms(started),
        )

    def get_source(self, request: SourceReadRequest) -> SourceReadResult:
        repo = request.repository
        if is_repository_source_ref(request.source_ref):
            identity = parse_source_ref(request.source_ref, tuple(self._bindings)).repository
            if repo is not None and identity != repo:
                raise KnowledgeSearchError(
                    "source_ref conflicts with the repository", category="unauthorized_repository",
                )
            repo = identity
        if repo is None:
            raise KnowledgeSearchError(
                "relative source_ref requires its repository", category="repository_scope_required",
            )
        binding = self._binding(repo)
        binding.authorize()
        return binding.retrieval.get_source(replace(request, repository=repo))

    def _binding(self, repository: str) -> FederatedBinding:
        binding = self._bindings.get(repository)
        if binding is None:
            raise KnowledgeSearchError(
                "repository is outside the authorized federation", category="unauthorized_repository",
            )
        return binding

    def _plan(self, selected: tuple[str, ...], request: SearchRequest) -> tuple[str, ...]:
        intent = request.intent
        anchors = intent.anchors if intent else ()
        expression_refs = _source_anchors(intent.expression) if intent else ()
        required_refs = tuple(anchor for anchor in anchors if anchor.kind == "source_ref")
        refs = {}
        for anchor in (*required_refs, *expression_refs):
            target = parse_source_ref(anchor.value, selected)
            if target.repository is None:
                raise KnowledgeSearchError(
                    "source_ref anchor requires a canonical repository binding",
                    category="unauthorized_repository",
                )
            refs[anchor] = target.repository
        required_repositories = {refs[anchor] for anchor in required_refs}
        if len(required_repositories) > 1:
            raise KnowledgeSearchError(
                "required source_refs have incompatible repository bindings",
                category="unsupported_semantics",
            )
        plan = tuple(sorted(required_repositories)) or selected
        if expression_refs and (len(plan) != 1 or any(refs[x] != plan[0] for x in expression_refs)):
            raise KnowledgeSearchError(
                "repository-qualified boolean expressions require a common explicit binding",
                category="unsupported_semantics",
            )
        for repo in plan:
            binding = self._binding(repo)
            if (binding.knowledge_types
                    and not set(request.knowledge_types) <= set(binding.knowledge_types)):
                raise KnowledgeSearchError(
                    "knowledge types exceed a selected repository binding",
                    category="unauthorized_source",
                )
            scope = SearchScope(
                workspace=binding.workspace, revision=None, repository=repo,
                knowledge_types=request.knowledge_types, max_results=request.limit,
                repository_paths=binding.repository_paths,
            )
            planned_anchors = (*anchors, *_path_anchors(intent.expression)) if intent else ()
            for anchor in planned_anchors:
                if anchor.kind in ("path", "source_ref"):
                    validate_target(anchor, scope)
        return plan

    def _acquire(
        self, repository: str, request: SearchRequest,
    ) -> tuple[RepositorySearchDiagnostic, tuple[FederatedHit, ...]]:
        started = time.monotonic()
        try:
            response = self._binding(repository).retrieval.search(request)
            if response.status not in ("success", "found", "not_found", "empty"):
                raise KnowledgeSearchError(
                    "unsupported local response status", category="incomplete_local_response",
                )
            if len(response.results) > request.limit or (
                response.results and response.status in ("not_found", "empty")
            ):
                raise KnowledgeSearchError(
                    "invalid local result count", category="response_parsing_failure",
                )
            snapshot = _response_field(response, "snapshot_revision")
            hits = _local_hits(repository, response.results, snapshot)
        except (KnowledgeSearchError, RepositoryRegistryError, OSError) as exc:
            return RepositorySearchDiagnostic(
                repository, "failed", getattr(exc, "category", "backend_unavailable"),
                duration_ms=_ms(started),
                targeted=exc.metadata.get("targeted") if isinstance(exc, KnowledgeSearchError) else None,
            ), ()
        truncated = response.metadata.get("output_truncated")
        diagnostic = RepositorySearchDiagnostic(
            repository, "searched" if hits else "empty",
            duration_ms=_ms(started),
            candidates_received=len(response.results),
            backend_candidates_examined=(response.telemetry.candidates_examined if response.telemetry else None),
            output_truncated=truncated if type(truncated) is bool else None,
            snapshot_revision=snapshot,
            snapshot_corpus_checksum=_response_field(response, "snapshot_corpus_checksum"),
            semantic_corpus_digest=_response_field(response, "semantic_corpus_digest"),
            intent_translation=response.metadata.get("intent_translation"),
            targeted=response.metadata.get("targeted"),
        )
        return diagnostic, hits


def rank_reciprocal(candidates: tuple[FederatedHit, ...]) -> tuple[FederatedHit, ...]:
    """Repository-qualified identities contribute once, through their local rank."""
    return tuple(sorted(
        candidates, key=lambda hit: (-hit.reciprocal_rank, hit.repository, hit.result.id),
    ))


def _path_anchors(expression: SearchExpression | None) -> tuple[Anchor, ...]:
    if isinstance(expression, (AllOf, AnyOf)):
        return tuple(anchor for child in expression.children for anchor in _path_anchors(child))
    if isinstance(expression, Anchor) and expression.kind in ("path", "source_ref"):
        return (expression,)
    return ()


def _source_anchors(expression: SearchExpression | None) -> tuple[Anchor, ...]:
    return tuple(anchor for anchor in _path_anchors(expression) if anchor.kind == "source_ref")


def _validate_query(request: SearchRequest) -> None:
    query = request.query.strip()
    terms = any(term.strip() for term in request.exact_terms)
    intent = request.intent
    if intent is not None and (query or terms):
        raise KnowledgeSearchError(
            "intent cannot be combined with query/exact_terms", category="schema_mismatch",
        )
    if not (query or terms or (intent and (
        intent.canonical_query.strip() or intent.terms or intent.anchors or intent.expression or intent.signals
    ))):
        raise KnowledgeSearchError("search intent is empty", category="schema_mismatch")


def _local_hits(
    repo: str, results: tuple[SearchResult, ...], revision: str | None,
) -> tuple[FederatedHit, ...]:
    hits: dict[str, FederatedHit] = {}
    revisions = {result.revision for result in results if result.revision is not None}
    if revision is not None:
        revisions.add(revision)
    if len(revisions) > 1:
        raise KnowledgeSearchError(
            "local response mixes snapshot revisions", category="snapshot_revision_mismatch",
        )
    for rank, result in enumerate(results, 1):
        source = parse_source_ref(result.source_ref, (repo,))
        if (source.repository != repo or source.path != result.source
                or result.metadata.get("repository", repo) != repo or not result.id):
            raise KnowledgeSearchError(
                "local result violates repository identity", category="response_parsing_failure",
            )
        previous = hits.get(result.id)
        if previous is not None:
            result = _merge_repeated_hit(previous.result, result)
            rank = previous.local_rank
        hits[result.id] = FederatedHit(repo, rank, result)
    return tuple(hits.values())


def _merge_repeated_hit(first: SearchResult, second: SearchResult) -> SearchResult:
    def identity(result: SearchResult) -> tuple[object, ...]:
        return (
            result.source_ref, result.revision, result.line_start, result.line_end,
            result.checksum, result.metadata.get("source_checksum"), result.content,
        )

    if identity(first) != identity(second):
        raise KnowledgeSearchError(
            "local candidate ID refers to conflicting evidence", category="response_parsing_failure",
        )
    return replace(
        first,
        observations=first.observations + tuple(x for x in second.observations if x not in first.observations),
        query_matches=first.query_matches + tuple(x for x in second.query_matches if x not in first.query_matches),
        relationships=first.relationships + tuple(x for x in second.relationships if x not in first.relationships),
        matched_terms=tuple(dict.fromkeys(first.matched_terms + second.matched_terms)),
        matched_signals=first.matched_signals + tuple(x for x in second.matched_signals if x not in first.matched_signals),
        reasons=tuple(dict.fromkeys(first.reasons + second.reasons)),
    )


def _response_field(response: KnowledgeSearchResponse, field: str) -> str | None:
    value = response.metadata.get(field)
    return value if isinstance(value, str) else None


def _ms(started: float) -> float:
    return round((time.monotonic() - started) * 1000, 3)
