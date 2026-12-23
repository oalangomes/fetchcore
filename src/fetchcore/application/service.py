"""Backend-neutral application boundary for FetchCore retrieval serving."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
import hashlib
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from fetchcore.retrieval import RetrievalConfig
from fetchcore.retrieval.source_ref import (
    format_source_ref, is_repository_source_ref, parse_source_ref, validate_repository_path,
)
from fetchcore.repository.api_artifact_policy import blocked_api_artifact_kind
from .targeted import search_with_targeted
from .impact import AnalyzeImpactRequest, ChangedPath, ImpactAnalysisResult, ImpactSnapshot, collect_impact
from .navigation import (
    FindSymbolRequest, GetRelatedRequest, NavigationResult,
    RELATION_CAPABILITIES, RepositoryKnowledgeNavigationService,
    navigation_result, validate_navigation_request,
)
from .graph_navigation import (
    GRAPH_RELATION_TYPES, GraphNavigationResult, GraphWalk, NavigateGraphRequest,
    RouteLookupStore, RouteSelector, _path_allowed, compose_graph_map, walk_graph,
)
from fetchcore.repository.navigation import NavigationDirection, RelatedEvidence, StructuralNavigationError, SymbolDefinition
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.repository.incremental import committed_repository_paths
from fetchcore.repository.snapshot_dependencies import SnapshotDependencyContext
from fetchcore.repository.route_entities import RouteRegistration, registered_routes, route_proofs_match
from fetchcore.repository.table_entities import mapped_storage
from fetchcore.knowledge.graph_projection import ROUTE_GRAPH_PROJECTION_VERSION
from fetchcore.repository.structure_lookup import structural_coverage_from_summary
from fetchcore.knowledge.structure import StructuralCapability, StructuralCoverage
from fetchcore.application.index_store import IndexSnapshot, OperationalIndexStore
from fetchcore.application.index_store import StructuralSelector
from fetchcore.repository.sources import LocalWorkspaceSourceProvider, RepositorySourceRequest
from fetchcore.retrieval.contracts import (
    KnowledgeSearchError,
    KnowledgeSearchResponse,
    SearchIntent,
    SearchMode,
    SearchScope,
    require_snapshot_branch,
)

if TYPE_CHECKING:
    from .graph_publication import GraphPublicationService
    from .index_operations import RepositoryIndexRuntime


MAX_SEARCH_LIMIT = 100
MAX_SOURCE_LINES = 400


def _at_snapshot_revision(document: KnowledgeDocument, revision: str) -> KnowledgeDocument:
    """Expose unchanged source evidence at the verified active corpus revision."""

    if document.revision == revision:
        return document
    return replace(
        document, revision=revision,
        provenance=replace(document.provenance, revision=revision),
    )
MAX_SOURCE_BYTES = 1_000_000


@dataclass(frozen=True)
class ServingLimits:
    """Caller-selected safety bounds for retrieval and source serving."""

    search_results: int = MAX_SEARCH_LIMIT
    source_lines: int = MAX_SOURCE_LINES
    source_bytes: int = MAX_SOURCE_BYTES
    context_lines: int = 100

    def __post_init__(self) -> None:
        if min(self.search_results, self.source_lines, self.source_bytes) < 1:
            raise ValueError("serving limits must be positive")
        if self.context_lines < 0:
            raise ValueError("serving context_lines must be non-negative")

from .composition import BackendRegistry


@dataclass(frozen=True)
class RepositoryBinding:
    """Authorized repository scope exposed by a serving application."""

    repository: str
    workspace: Path
    backend: str
    revision: str | None = None
    settings: dict[str, object] = field(default_factory=dict)
    retrieval: RetrievalConfig | None = None
    knowledge_types: tuple[str, ...] = ()
    repository_paths: tuple[str, ...] = ()
    branch: str | None = None

    def __post_init__(self) -> None:
        if not self.repository.strip():
            raise ValueError("repository binding requires repository")
        if not self.backend.strip():
            raise ValueError("repository binding requires backend")


@dataclass(frozen=True)
class _NavigationView:
    store: OperationalIndexStore
    snapshot: IndexSnapshot
    indexing_fingerprint: str


def _same_snapshot(left: IndexSnapshot, right: IndexSnapshot) -> bool:
    fields = ("repository", "branch", "revision", "corpus_checksum", "semantic_corpus_digest",
              "projection_fingerprint", "indexing_fingerprint", "indexed_at", "generation", "indexing_dependencies")
    return all(getattr(left, field, None) == getattr(right, field, None) for field in fields)


def _component_reuse_enabled(binding: RepositoryBinding) -> bool:
    return binding.settings.get("component_snapshot_reuse") is True and (
        binding.backend == "sqlite" or
        (binding.backend == "solr" and binding.settings.get("deployment_mode") == "solrcloud")
    )


def _serving_indexing_fingerprint(
    binding: RepositoryBinding, snapshot: IndexSnapshot, runtime: RepositoryIndexRuntime,
) -> str:
    fingerprint = getattr(snapshot, "indexing_fingerprint", None)
    compatible = (
        SnapshotDependencyContext.from_indexer(runtime.indexer).check(snapshot, runtime.fingerprint).compatible
        if _component_reuse_enabled(binding) else fingerprint == runtime.fingerprint
    )
    if not compatible or not isinstance(fingerprint, str):
        raise KnowledgeSearchError("snapshot indexing contract is incompatible",
                                   category="schema_mismatch", metadata={"rebuild_required": True})
    return fingerprint


@dataclass(frozen=True)
class SearchRequest:
    """Consumer-neutral request accepted by the retrieval application service."""

    query: str = ""
    repository: str | None = None
    limit: int = 10
    exact_terms: tuple[str, ...] = ()
    knowledge_types: tuple[str, ...] = ()
    mode: SearchMode = "discovery"
    intent: SearchIntent | None = None


@dataclass(frozen=True)
class SourceReadRequest:
    """Bounded source read; optional revision requires an exact materialized match."""

    source_ref: str
    repository: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    context_lines: int = 0
    revision: str | None = None
    checksum: str | None = None


@dataclass(frozen=True)
class SourceReadResult:
    """Bounded source payload returned to CLI/MCP/API adapters."""

    repository: str
    source_ref: str
    path: str
    revision: str | None
    content: str
    line_start: int
    line_end: int
    total_lines: int
    truncated: bool
    snapshot_generation: str | None = None

    def to_mapping(self) -> dict[str, object]:
        return {
            "repository": self.repository,
            "source_ref": self.source_ref,
            "path": self.path,
            "revision": self.revision,
            "content": self.content,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "total_lines": self.total_lines,
            "truncated": self.truncated,
            **({"snapshot_generation": self.snapshot_generation} if self.snapshot_generation is not None else {}),
        }


class RetrievalApplicationService:
    """Serve retrieval and source access under explicit repository authority."""

    def __init__(
        self,
        bindings: Mapping[str, RepositoryBinding],
        *,
        backends: BackendRegistry | None = None,
        limits: ServingLimits | None = None,
        navigation_store: Callable[[RepositoryBinding], OperationalIndexStore] | None = None,
        graph_publication: Callable[[RepositoryBinding], GraphPublicationService] | None = None,
    ) -> None:
        if not bindings:
            raise ValueError("at least one repository binding is required")
        self._bindings = dict(bindings)
        for key, binding in self._bindings.items():
            if key != binding.repository:
                raise ValueError("repository binding key must equal binding.repository")
        self._backends = backends or BackendRegistry()
        self._limits = limits or ServingLimits()
        self._navigation_store = navigation_store
        self._graph_publication = graph_publication

    @property
    def repositories(self) -> tuple[str, ...]:
        return tuple(sorted(self._bindings))

    def search(self, request: SearchRequest) -> KnowledgeSearchResponse:
        query = request.query.strip()
        exact_terms = tuple(item.strip() for item in request.exact_terms if item.strip())
        if request.intent is not None and (query or exact_terms):
            raise KnowledgeSearchError("intent cannot be combined with query/exact_terms",
                                       category="schema_mismatch")
        if not query and not exact_terms and request.intent is None:
            raise KnowledgeSearchError(
                "search requires query or exact_terms",
                category="schema_mismatch",
            )
        if not 1 <= request.limit <= self._limits.search_results:
            raise KnowledgeSearchError(
                f"search limit must be between 1 and {self._limits.search_results}",
                category="schema_mismatch",
                metadata={"limit": request.limit},
            )
        binding = self._binding(request.repository)
        backend = self._backends.create(binding.backend)
        knowledge_types = request.knowledge_types or binding.knowledge_types
        if binding.knowledge_types and not set(knowledge_types) <= set(binding.knowledge_types):
            raise KnowledgeSearchError("knowledge types exceed repository binding",
                                       category="unauthorized_source")
        intent = request.intent or SearchIntent(
            exact_terms=exact_terms,
            canonical_query=request.query,
        )
        scope = SearchScope(
            workspace=binding.workspace,
            revision=binding.revision,
            branch=binding.branch,
            repository=binding.repository,
            knowledge_types=knowledge_types,
            max_results=request.limit,
            mode=request.mode,
            repository_paths=binding.repository_paths,
            result_namespace="fetchcore-serving",
            settings=dict(binding.settings),
            retrieval=binding.retrieval,
        )
        if not (intent.canonical_query.strip() or intent.terms or intent.anchors
                or intent.expression or intent.signals):
            raise KnowledgeSearchError("search intent is empty", category="schema_mismatch")
        if any(anchor.kind in ("path", "source_ref") for anchor in intent.anchors):
            scope = replace(scope, settings={**scope.settings,
                "targeted_max_lines": min(self._limits.source_lines,
                    int(str(scope.settings.get("targeted_max_lines", self._limits.source_lines)))),
                "targeted_max_bytes": self._limits.source_bytes,
            })
        return search_with_targeted(backend, intent, scope)

    def find_symbol(self, request: FindSymbolRequest) -> NavigationResult:
        """Find exact declarations without invoking a retrieval backend."""
        return self._navigate(request)

    def get_related(self, request: GetRelatedRequest) -> NavigationResult:
        """Read bounded directed observations by logical identity or source_ref."""
        return self._navigate(request)

    def analyze_impact(
        self, request: AnalyzeImpactRequest, *,
        base_service: RetrievalApplicationService | None = None,
    ) -> ImpactAnalysisResult:
        """Return bounded potential impacts from the selected canonical snapshots."""
        try:
            request.validate()
            binding = self._binding(request.repository)
            changes = request.changes
            if not changes:
                assert request.base_revision is not None and request.target_revision is not None
                paths = committed_repository_paths(
                    binding.workspace, request.base_revision, request.target_revision,
                )
                if paths is None:
                    raise KnowledgeSearchError("Git comparison is unavailable", category="diff_unavailable")
                changed, before = paths
                changes = (
                    *(ChangedPath(path) for path in changed if _path_allowed(
                        path, binding.repository, binding.repository_paths,
                    )),
                    *(ChangedPath(path, side="before") for path in before
                      if _path_allowed(path, binding.repository, binding.repository_paths)),
                )
            elif any(not _path_allowed(change.path, binding.repository, binding.repository_paths)
                     for change in changes):
                raise KnowledgeSearchError("changed path is outside the authorized scope",
                                           category="unauthorized_source")

            with ExitStack() as stack:
                view = stack.enter_context(self._impact_view(binding))
                target = self._impact_snapshot(binding, view, request.target_revision)
                prior_view = None
                prior = None
                if request.base_revision == target.revision:
                    base_service, prior_view, prior = self, view, target
                elif base_service is not None and request.base_revision is not None:
                    base_binding = base_service._binding(binding.repository)
                    if (base_binding.repository_paths != binding.repository_paths
                            or base_binding.knowledge_types != binding.knowledge_types):
                        raise KnowledgeSearchError("base scope does not match target scope",
                                                   category="unauthorized_source")
                    prior_view = stack.enter_context(base_service._impact_view(base_binding))
                    prior = self._impact_snapshot(base_binding, prior_view, request.base_revision)

                def target_lookup(item: FindSymbolRequest | GetRelatedRequest) -> NavigationResult:
                    return self._navigate(item, view=view)

                def base_lookup(item: FindSymbolRequest | GetRelatedRequest) -> NavigationResult:
                    assert base_service is not None and prior_view is not None
                    return base_service._navigate(item, view=prior_view)

                result = collect_impact(
                    request, changes, target, target_lookup, base=prior,
                    base_lookup=base_lookup if prior_view is not None else None,
                )
            return result
        except KnowledgeSearchError:
            raise
        except (StructuralNavigationError, ValueError) as exc:
            raise KnowledgeSearchError(str(exc), category=getattr(exc, "category", "schema_mismatch")) from exc

    @contextmanager
    def _impact_view(self, binding: RepositoryBinding) -> Iterator[_NavigationView]:
        from .index_operations import prepare_repository_index_runtime

        runtime = prepare_repository_index_runtime(
            binding.workspace, repository=binding.repository, branch=None, revision=None,
        )
        with self._structural_read(binding) as store:
            snapshot = store.load_snapshot(binding.repository)
            view = _NavigationView(store, snapshot, _serving_indexing_fingerprint(binding, snapshot, runtime))
            yield view
            if not _same_snapshot(snapshot, store.load_snapshot(binding.repository)):
                raise KnowledgeSearchError("impact snapshot changed during analysis",
                                           category="snapshot_revision_mismatch")

    @staticmethod
    def _impact_snapshot(
        binding: RepositoryBinding, view: _NavigationView, revision: str | None,
    ) -> ImpactSnapshot:
        snapshot = view.snapshot
        require_snapshot_branch(binding.branch, snapshot.branch)
        if snapshot.repository != binding.repository or getattr(snapshot, "indexing_fingerprint", None) != view.indexing_fingerprint:
            raise KnowledgeSearchError("impact snapshot indexing contract is incompatible",
                                       category="schema_mismatch")
        if any(pin is not None and pin != snapshot.revision for pin in (binding.revision, revision)):
            raise KnowledgeSearchError("impact revision does not match the authorized snapshot",
                                       category="source_revision_mismatch")
        return ImpactSnapshot(snapshot.revision, snapshot.corpus_checksum, snapshot.semantic_corpus_digest)

    def navigate_graph(self, request: NavigateGraphRequest) -> GraphNavigationResult:
        """Compose a bounded knowledge map from one exact canonical seed."""

        from .index_operations import prepare_repository_index_runtime
        from fetchcore.adapters.retrieval.solr.backend import SolrIndexSnapshot

        deadline = time.monotonic() + request.timeout_seconds

        def remaining() -> float:
            seconds = deadline - time.monotonic()
            if seconds <= 0.05:
                raise KnowledgeSearchError("graph navigation timed out", category="timeout")
            return seconds

        binding = self._binding(request.repository)
        if binding.backend != "solr":
            raise KnowledgeSearchError("graph capability is unavailable for this backend",
                                       category="unsupported_capability")
        if set(request.relation_types) - (RELATION_CAPABILITIES.keys() | GRAPH_RELATION_TYPES):
            raise KnowledgeSearchError("graph relation type is unsupported",
                                       category="unsupported_capability")
        runtime = prepare_repository_index_runtime(
            binding.workspace, repository=binding.repository, branch=None, revision=None,
        )
        store = self._navigation_store(binding) if self._navigation_store else self._default_navigation_store(binding)
        snapshot = store.load_snapshot(binding.repository)
        require_snapshot_branch(binding.branch, getattr(snapshot, "branch", None))
        _serving_indexing_fingerprint(binding, snapshot, runtime)
        for expected in (binding.revision, request.revision):
            if expected is not None and expected != snapshot.revision:
                raise KnowledgeSearchError("graph revision conflicts with materialized knowledge",
                                           category="source_revision_mismatch")
        summary = getattr(snapshot, "structural_coverage", None)
        if not isinstance(summary, str):
            raise KnowledgeSearchError("graph requires structural coverage metadata",
                                       category="schema_mismatch")
        seed_id = request.seed
        seed_document_id = ""
        if request.route is None:
            seed_result = self.find_symbol(FindSymbolRequest(
                request.seed, repository=binding.repository, revision=snapshot.revision, limit=2,
            ))
            if not seed_result.results:
                raise KnowledgeSearchError("graph seed is absent from the selected snapshot",
                                           category="source_missing")
            if len(seed_result.results) != 1:
                raise KnowledgeSearchError("graph seed is ambiguous in the selected snapshot",
                                           category="ambiguous_source")
            seed = seed_result.results[0]
            assert isinstance(seed, SymbolDefinition)
            seed_document_id = seed.document_id
        remaining()
        publisher = (self._graph_publication(binding) if self._graph_publication
                     else self._default_graph_publication(binding))
        capabilities: tuple[StructuralCapability, ...] = tuple(dict.fromkeys(
            RELATION_CAPABILITIES[kind] for kind in request.relation_types
            if kind in RELATION_CAPABILITIES
        )) if request.relation_types else (
            "calls_observed", "references_observed", "tests_observed",
            "imports", "inheritance", "cross_file_resolution",
        )
        coverage = tuple(structural_coverage_from_summary(summary, capability)
                         for capability in capabilities)
        with publisher.read_active(binding.repository, snapshot.revision,
                                   cast(SolrIndexSnapshot, snapshot)) as session:
            if request.route is not None:
                if session.manifest.projection_version != ROUTE_GRAPH_PROJECTION_VERSION:
                    raise KnowledgeSearchError("registered route navigation is unavailable",
                                               category="unsupported_capability")
                match = self._graph_route_seed(
                    store, binding, snapshot.revision, request.route,
                    limit=request.expansion_budget, timeout_seconds=remaining(),
                )
                if match is None:
                    walk = GraphWalk((), (), (), ("route_lookup_budget_reached",), 0, 0, 0, 1, None)
                    return compose_graph_map(
                        request, walk, (), repository=binding.repository,
                        revision=snapshot.revision, generation=session.manifest.generation,
                        coverage=coverage,
                    )
                seed_id, seed_document_id = match
            traversal_request = replace(request, timeout_seconds=remaining())
            walk = walk_graph(
                session.store, session.graph_collection, binding.repository,
                snapshot.revision, session.manifest.generation, traversal_request,
                allowed_paths=binding.repository_paths, seed_identity=seed_id,
            )
            if request.route is not None:
                walk = replace(walk, backend_queries=walk.backend_queries + 1)
            remaining()
            identifiers = tuple(sorted({seed_document_id} | {
                document_id for edge in walk.edges
                for document_id in (edge.source_document_id, edge.target_document_id)
            }))
            hydrated: dict[str, KnowledgeDocument] = {}
            for offset in range(0, len(identifiers), 64):
                batch = identifiers[offset:offset + 64]
                for document in store.load_structural_targets(
                    binding.repository, snapshot.revision, batch,
                ):
                    hydrated[document.id] = _at_snapshot_revision(document, snapshot.revision)
            if set(identifiers) != hydrated.keys():
                raise KnowledgeSearchError("graph canonical hydration is incomplete",
                                           category="snapshot_revision_mismatch")
            visited = set(walk.node_ids)
            try:
                proof_ids = {
                    anchor.document_id
                    for document in hydrated.values() for route in registered_routes(document)
                    if route.identity(binding.repository) in visited
                    for anchor in route.external_anchors
                } | {
                    table.base_document_id
                    for document in hydrated.values() for table in mapped_storage(document)
                    if table.identity(binding.repository) in visited
                }
                proof_ids -= hydrated.keys()
            except ValueError as exc:
                raise KnowledgeSearchError("graph route proof is incompatible",
                                           category="schema_mismatch") from exc
            if len(proof_ids) > request.max_edges:
                raise KnowledgeSearchError("graph route proof exceeds hydration budget",
                                           category="output_budget_exceeded")
            remaining()
            if proof_ids:
                for document in store.load_structural_targets(
                    binding.repository, snapshot.revision, tuple(sorted(proof_ids)),
                ):
                    hydrated[document.id] = _at_snapshot_revision(document, snapshot.revision)
                if not proof_ids <= hydrated.keys():
                    raise KnowledgeSearchError("graph route proof is absent",
                                               category="snapshot_revision_mismatch")
            if binding.knowledge_types and any(
                doc.knowledge_type not in binding.knowledge_types for doc in hydrated.values()
            ):
                raise KnowledgeSearchError("graph edge crosses authorized knowledge types",
                                           category="unauthorized_source")
            if binding.repository_paths and any(
                not any(doc.path == prefix or doc.path.startswith(prefix.rstrip("/") + "/")
                        for prefix in binding.repository_paths)
                for doc in hydrated.values()
            ):
                raise KnowledgeSearchError("graph edge crosses authorized source paths",
                                           category="unauthorized_source")
            result = compose_graph_map(
                request, walk, tuple(hydrated.values()), repository=binding.repository,
                revision=snapshot.revision, generation=session.manifest.generation,
                coverage=coverage, seed_identity=seed_id,
            )
            remaining()
            current = store.load_snapshot(binding.repository)
            if ((_component_reuse_enabled(binding) and not _same_snapshot(snapshot, current))
                    or current.revision != snapshot.revision
                    or current.corpus_checksum != snapshot.corpus_checksum
                    or getattr(current, "semantic_corpus_digest", None)
                    != getattr(snapshot, "semantic_corpus_digest", None)
                    or getattr(current, "projection_fingerprint", None)
                    != getattr(snapshot, "projection_fingerprint", None)):
                raise KnowledgeSearchError("graph knowledge snapshot changed during navigation",
                                           category="snapshot_revision_mismatch")
        remaining()
        return result

    @staticmethod
    def _graph_route_seed(
        store: OperationalIndexStore, binding: RepositoryBinding, revision: str,
        selector: RouteSelector, *, limit: int, timeout_seconds: float,
    ) -> tuple[str, str] | None:
        if not callable(getattr(store, "lookup_route_documents", None)):
            raise KnowledgeSearchError("registered route lookup is unavailable",
                                       category="unsupported_capability")
        page = cast(RouteLookupStore, store).lookup_route_documents(
            binding.repository, revision, method=selector.method, path=selector.path,
            source_ref=selector.source_ref, paths=binding.repository_paths,
            knowledge_types=binding.knowledge_types, limit=limit, timeout_seconds=timeout_seconds,
        )
        candidates: list[tuple[KnowledgeDocument, RouteRegistration]] = []
        try:
            for document in page.documents:
                if document.repository != binding.repository:
                    raise KnowledgeSearchError("route lookup escaped repository binding",
                                               category="schema_mismatch")
                if not _path_allowed(document.path, binding.repository, binding.repository_paths):
                    continue
                if binding.knowledge_types and document.knowledge_type not in binding.knowledge_types:
                    continue
                for route in registered_routes(document):
                    if selector.matches(route, document) and all(
                        _path_allowed(anchor.source_ref, binding.repository, binding.repository_paths)
                        for anchor in route.external_anchors
                    ):
                        candidates.append((document, route))
        except KnowledgeSearchError:
            raise
        except ValueError as exc:
            raise KnowledgeSearchError("registered route evidence is incompatible",
                                       category="schema_mismatch") from exc
        if binding.knowledge_types:
            proof_ids = tuple(sorted({
                anchor.document_id for _, route in candidates for anchor in route.external_anchors
            }))
            if len(proof_ids) > limit:
                return None
            proofs = {item.id: item for item in store.load_structural_targets(
                binding.repository, revision, proof_ids,
            )}
            if set(proof_ids) != proofs.keys() or any(
                not route_proofs_match(route, proofs)
                for _, route in candidates
            ):
                raise KnowledgeSearchError("route registration proof is inconsistent",
                                           category="schema_mismatch")
            candidates = [
                (document, route) for document, route in candidates
                if all(proofs[anchor.document_id].knowledge_type in binding.knowledge_types
                       for anchor in route.external_anchors)
            ]
        matches = {
            route.identity(binding.repository): document.id for document, route in candidates
        }
        if len(matches) > 1 or any(route.resolution == "ambiguous" for _, route in candidates):
            raise KnowledgeSearchError("route selector matches more than one identity",
                                       category="ambiguous_source")
        if page.has_more:
            return None
        if not matches:
            raise KnowledgeSearchError("registered route is absent from this scope",
                                       category="source_missing")
        return next(iter(matches.items()))

    @staticmethod
    def _default_graph_publication(binding: RepositoryBinding) -> GraphPublicationService:
        from .indexing import SolrCloudOperationalIndex, build_index_context
        from .graph_publication import GraphPublicationService
        from fetchcore.adapters.retrieval.solr.backend import SolrSettings

        settings = SolrSettings.from_mapping(binding.settings)
        if settings.deployment_mode != "solrcloud":
            raise KnowledgeSearchError("graph requires SolrCloud", category="unsupported_capability")
        context = build_index_context(
            workspace=binding.workspace, repository=binding.repository,
            branch=None, revision=None, backend="solr", backend_settings=binding.settings,
            retrieval=binding.retrieval,
        )
        if not isinstance(context.driver, SolrCloudOperationalIndex):
            raise KnowledgeSearchError("graph generation manager is unavailable",
                                       category="unsupported_capability")
        return GraphPublicationService(
            context.driver.manager,
            replace(settings, collection=settings.collection + "_graph",
                    configset="fetchcore-graph-v1"),
        )

    def _navigate(
        self, request: FindSymbolRequest | GetRelatedRequest, *, view: _NavigationView | None = None,
    ) -> NavigationResult:
        from .index_operations import prepare_repository_index_runtime

        stack = ExitStack()
        try:
            validate_navigation_request(request)
            # Match canonical exact-name normalization before selecting index keys.
            if isinstance(request, FindSymbolRequest) and request.name is not None:
                request = replace(request, name=request.name.strip())
            binding = self._binding(request.repository)
            path = request.path if isinstance(request, FindSymbolRequest) else None
            source = request.source if isinstance(request, GetRelatedRequest) else None
            if source is not None and not source.startswith("symbol:v1:sha256:"):
                source = format_source_ref(binding.repository, parse_source_ref(source, (binding.repository,)).path)
            if path is not None:
                path = (parse_source_ref(path, (binding.repository,)).path if is_repository_source_ref(path)
                        else validate_repository_path(path, canonical=False))
            if view is None:
                runtime = prepare_repository_index_runtime(
                    binding.workspace, repository=binding.repository, branch=None, revision=None,
                )
                store = stack.enter_context(self._structural_read(binding))
                snapshot = store.load_snapshot(binding.repository)
                fingerprint = _serving_indexing_fingerprint(binding, snapshot, runtime)
            else:
                store, snapshot, fingerprint = view.store, view.snapshot, view.indexing_fingerprint
            require_snapshot_branch(binding.branch, getattr(snapshot, "branch", None))
            observed_fingerprint = getattr(snapshot, "indexing_fingerprint", None)
            if observed_fingerprint != fingerprint:
                raise KnowledgeSearchError(
                    "navigation snapshot indexing contract is incompatible",
                    category="schema_mismatch",
                    metadata={"rebuild_required": True},
                )
            coverage_summary = getattr(snapshot, "structural_coverage", None)
            if not isinstance(coverage_summary, str):
                raise KnowledgeSearchError(
                    "navigation snapshot has no structural coverage projection",
                    category="schema_mismatch", metadata={"rebuild_required": True},
                )
            for expected in (binding.revision, request.revision):
                if expected is not None and expected != snapshot.revision:
                    raise KnowledgeSearchError(
                        "navigation revision does not match the materialized source",
                        category="source_revision_mismatch",
                    )
            selectors: tuple[tuple[StructuralSelector, str], ...]
            if isinstance(request, FindSymbolRequest):
                if path is not None:
                    selectors = (("source_ref", format_source_ref(binding.repository, path)),)
                elif request.name is not None and request.name.startswith("symbol:v1:sha256:"):
                    selectors = (("identity", request.name),)
                else:
                    assert request.name is not None
                    selectors = (("name", request.name), ("qualified_name", request.name))
            else:
                assert source is not None
                if request.direction == "incoming" and not source.startswith("symbol:v1:sha256:"):
                    raise StructuralNavigationError(
                        "incoming navigation requires a symbol identity",
                        category="unsupported_capability",
                    )
                selector: StructuralSelector = "identity" if source.startswith(
                    "symbol:v1:sha256:"
                ) else "source_ref"
                selectors = ((selector, source),)
            budget = max(128, request.limit * 4)
            pages = tuple(store.lookup_structural_documents(
                binding.repository, snapshot.revision,
                selector=selector, value=value, limit=budget,
            ) for selector, value in selectors)
            materialized = tuple({doc.id: doc for page in pages
                                  for doc in page.documents}.values())
            if any(doc.repository != binding.repository
                   for doc in materialized):
                raise KnowledgeSearchError("navigation candidate conflicts with active snapshot",
                                           category="schema_mismatch")
            materialized = tuple(_at_snapshot_revision(doc, snapshot.revision)
                                 for doc in materialized)
            documents = tuple(doc for doc in materialized if (
                (not binding.knowledge_types or doc.knowledge_type in binding.knowledge_types)
                and (not binding.repository_paths or any(
                    doc.path == prefix or doc.path.startswith(prefix.rstrip("/") + "/")
                    for prefix in binding.repository_paths
                ))
            ))
            scan_diagnostics: tuple[str, ...] = ("structural_candidate_budget_exhausted",) if any(
                page.has_more for page in pages
            ) else ()
            navigation = RepositoryKnowledgeNavigationService(documents)
            results: tuple[SymbolDefinition, ...] | tuple[RelatedEvidence, ...] = ()
            if isinstance(request, FindSymbolRequest):
                coverage: tuple[StructuralCoverage, ...] = (
                    structural_coverage_from_summary(
                        coverage_summary, "declarations", request.language,
                    ) if path is None else navigation.coverage(
                        language=request.language, path=path,
                    ),
                )
                try:
                    results = navigation.find_symbol(
                        request.name, language=request.language, kind=request.kind,
                        path=path, limit=request.limit,
                        line_start=request.line_start, line_end=request.line_end,
                    )
                except StructuralNavigationError as exc:
                    if exc.category != "unsupported_capability":
                        raise
            else:
                assert source is not None
                selected = None
                if source.startswith("symbol:v1:sha256:"):
                    definitions = navigation.find_symbol(source, limit=2)
                    if not definitions:
                        raise StructuralNavigationError(
                            "symbol is absent from the selected snapshot", category="source_missing",
                        )
                    selected = definitions[0]
                    path = selected.path
                capabilities: tuple[StructuralCapability, ...] = tuple(dict.fromkeys(
                    RELATION_CAPABILITIES[kind] for kind in request.relation_types
                )) if request.relation_types else (
                    ("calls_observed", "references_observed", "tests_observed")
                    if selected else ("imports",)
                )
                if request.require_resolution:
                    capabilities += ("cross_file_resolution",)
                if request.direction == "incoming":
                    assert selected is not None
                    incoming_page = store.lookup_structural_documents(
                        binding.repository, snapshot.revision,
                        selector="incoming_identity", value=selected.identity, limit=budget,
                    )
                    if incoming_page.has_more:
                        scan_diagnostics += ("structural_candidate_budget_exhausted",)
                    if any(doc.repository != binding.repository for doc in incoming_page.documents):
                        raise KnowledgeSearchError("incoming candidate conflicts with repository",
                                                   category="schema_mismatch")
                    incoming_documents = tuple(_at_snapshot_revision(doc, snapshot.revision)
                                               for doc in incoming_page.documents if (
                        doc.repository == binding.repository
                        and (not binding.knowledge_types or doc.knowledge_type in binding.knowledge_types)
                        and (not binding.repository_paths or any(
                            doc.path == prefix or doc.path.startswith(prefix.rstrip("/") + "/")
                            for prefix in binding.repository_paths
                        ))
                    ))
                    navigation = RepositoryKnowledgeNavigationService(incoming_documents)
                    coverage = (structural_coverage_from_summary(
                        coverage_summary, "cross_file_resolution",
                    ),)
                else:
                    coverage = tuple(navigation.coverage(capability, path=path)
                                     for capability in capabilities)
                try:
                    results = navigation.get_related(
                        selected or source, relation_types=request.relation_types,
                        direction=cast(NavigationDirection, request.direction), limit=request.limit,
                        require_resolution=request.require_resolution,
                    )
                    target_ids = tuple(sorted({item.target_document_id for item in results
                                               if item.target_document_id is not None}))
                    targets = {doc.id: _at_snapshot_revision(doc, snapshot.revision)
                               for doc in store.load_structural_targets(
                        binding.repository, snapshot.revision, target_ids,
                    )}
                    if set(target_ids) != targets.keys():
                        raise KnowledgeSearchError(
                            "resolved relation target is absent from the snapshot",
                            category="schema_mismatch",
                        )
                    hydrated: list[RelatedEvidence] = []
                    for item in results:
                        target = targets.get(item.target_document_id or "")
                        if target is not None and (
                            item.target_path not in (None, target.path)
                            or item.target_source_ref not in (None, target.source_ref)
                        ):
                            raise KnowledgeSearchError(
                                "resolved relation target provenance conflicts",
                                category="schema_mismatch",
                            )
                        target_path = target.path if target is not None else item.target_path
                        path_allowed = not binding.repository_paths or (
                            target_path is not None and any(
                                target_path == prefix
                                or target_path.startswith(prefix.rstrip("/") + "/")
                                for prefix in binding.repository_paths
                            )
                        )
                        type_allowed = not binding.knowledge_types or (
                            target is not None
                            and target.knowledge_type in binding.knowledge_types
                        )
                        if (item.target_path or item.target_source_ref
                                or item.target_document_id) and not (path_allowed and type_allowed):
                            item = replace(
                                item, target_document_id=None, target_source_ref=None,
                                target_path=None, target_revision=None, target_checksum=None,
                            )
                        elif target is not None:
                            item = replace(item, target_revision=target.revision,
                                           target_checksum=target.provenance.source_checksum)
                        hydrated.append(item)
                    results = tuple(hydrated)
                except StructuralNavigationError as exc:
                    if exc.category != "unsupported_capability":
                        raise
            if view is None and not _same_snapshot(snapshot, store.load_snapshot(binding.repository)):
                raise KnowledgeSearchError(
                    "navigation snapshot changed during structural lookup",
                    category="snapshot_revision_mismatch",
                )
            return navigation_result(
                binding.repository, snapshot.revision, results, coverage, request.limit,
                scan_diagnostics=scan_diagnostics,
            )
        except StructuralNavigationError as exc:
            raise KnowledgeSearchError(str(exc), category=exc.category) from exc
        except KnowledgeSearchError:
            raise
        except ValueError as exc:
            raise KnowledgeSearchError(str(exc), category="schema_mismatch") from exc
        except OSError as exc:
            raise KnowledgeSearchError("canonical source could not be read",
                                       category="source_missing") from exc
        finally:
            stack.close()

    def _structural_read(self, binding: RepositoryBinding) -> AbstractContextManager[OperationalIndexStore]:
        store = self._navigation_store(binding) if self._navigation_store else self._default_navigation_store(binding)
        read_view = getattr(store, "read_view", None)
        if callable(read_view):
            return cast(AbstractContextManager[OperationalIndexStore], read_view())
        return nullcontext(store)

    @staticmethod
    def _default_navigation_store(binding: RepositoryBinding) -> OperationalIndexStore:
        from .indexing import build_index_context
        from fetchcore.adapters.retrieval.solr.index_contract import bind_indexing_contract_store
        from fetchcore.adapters.retrieval.solr.backend import SolrIndexStore

        source_scope = binding.settings.get("_source_scope")
        context = build_index_context(
            workspace=binding.workspace, repository=binding.repository,
            branch=None, revision=None, backend=binding.backend,
            source_scope=source_scope if isinstance(source_scope, str) else None,
            backend_settings=binding.settings, retrieval=binding.retrieval,
        )
        if isinstance(context.store, SolrIndexStore):
            return bind_indexing_contract_store(context.store, context.runtime.indexer)
        return context.store

    def get_source(self, request: SourceReadRequest) -> SourceReadResult:
        if not request.source_ref.strip():
            raise KnowledgeSearchError(
                "source_ref must not be empty",
                category="schema_mismatch",
            )
        if not 0 <= request.context_lines <= self._limits.context_lines:
            raise KnowledgeSearchError(
                f"context_lines must be between 0 and {self._limits.context_lines}",
                category="schema_mismatch",
            )

        reference = parse_source_ref(request.source_ref, tuple(self._bindings))
        if reference.repository is not None and request.repository not in (None, reference.repository):
            raise KnowledgeSearchError("requested repository does not match source_ref",
                                       category="unauthorized_repository")
        binding = self._binding(reference.repository or request.repository)
        repository, relative_path = binding.repository, reference.path
        line_start, line_end = reference.line_range(request.line_start, request.line_end)
        authorized_checksums: set[str] | None = None
        snapshot_generation: str | None = None
        if binding.repository_paths and not any(
            relative_path == prefix or relative_path.startswith(prefix.rstrip("/") + "/")
            for prefix in binding.repository_paths
        ):
            raise KnowledgeSearchError(
                "source path is outside the authorized repository scope",
                category="unauthorized_source",
            )
        if (binding.knowledge_types or binding.branch is not None or binding.backend == "sqlite"
                or _component_reuse_enabled(binding)):
            with self._structural_read(binding) as store:
                binding, authorized_checksums, snapshot_generation = self._source_snapshot(
                    store, binding, request, relative_path,
                )
        if binding.revision is None and request.revision is not None:
            with LocalWorkspaceSourceProvider().materialize(
                RepositorySourceRequest(binding.workspace, repository=repository)
            ) as source:
                revision = source.revision
            if revision is None:
                store = self._navigation_store(binding) if self._navigation_store else self._default_navigation_store(binding)
                revision = store.load_snapshot(repository).revision
            binding = replace(binding, revision=revision)
        if blocked_api_artifact_kind(relative_path) is not None:
            raise KnowledgeSearchError(
                "raw API artifact serving is blocked pending sanitized extraction",
                category="unsafe_source",
            )
        if request.revision is not None and request.revision != binding.revision:
            raise KnowledgeSearchError(
                "source revision does not match the authorized materialization",
                category="source_revision_mismatch",
            )
        root = binding.workspace.resolve()
        try:
            candidate = (root / relative_path).resolve()
            resolved_relative = candidate.relative_to(root).as_posix()
        except (ValueError, OSError, RuntimeError) as exc:
            raise KnowledgeSearchError(
                "source_ref escapes the authorized repository workspace",
                category="unauthorized_source",
                metadata={"repository": repository, "source_ref": request.source_ref},
            ) from exc
        if binding.repository_paths and not any(
            resolved_relative == prefix or resolved_relative.startswith(prefix.rstrip("/") + "/")
            for prefix in binding.repository_paths
        ):
            raise KnowledgeSearchError(
                "resolved source path is outside the authorized repository scope",
                category="unauthorized_source",
            )
        if not candidate.is_file():
            raise KnowledgeSearchError(
                "source_ref does not resolve to a readable file",
                category="source_missing",
                metadata={"repository": repository, "path": relative_path},
            )
        size = candidate.stat().st_size
        if size > self._limits.source_bytes:
            raise KnowledgeSearchError(
                "source file exceeds the serving byte limit",
                category="source_too_large",
                metadata={
                    "repository": repository,
                    "path": relative_path,
                    "size_bytes": size,
                    "max_bytes": self._limits.source_bytes,
                },
            )

        with candidate.open("rb") as stream:
            payload = stream.read(self._limits.source_bytes + 1)
        if len(payload) > self._limits.source_bytes:
            raise KnowledgeSearchError(
                "source file exceeds the serving byte limit",
                category="source_too_large",
                metadata={"repository": repository, "path": relative_path,
                          "max_bytes": self._limits.source_bytes},
            )
        actual_checksum = "sha256:" + hashlib.sha256(payload).hexdigest()
        if authorized_checksums is not None and actual_checksum not in authorized_checksums:
            raise KnowledgeSearchError(
                "source bytes no longer match authorized knowledge",
                category="source_revision_mismatch",
            )
        if request.checksum is not None and request.checksum != actual_checksum:
            raise KnowledgeSearchError(
                "source checksum does not match the requested evidence",
                category="source_revision_mismatch",
                metadata={"repository": repository, "path": relative_path},
            )
        text = payload.decode("utf-8", errors="replace")
        if blocked_api_artifact_kind(relative_path, text) is not None:
            raise KnowledgeSearchError(
                "raw API artifact serving is blocked pending sanitized extraction",
                category="unsafe_source",
            )
        lines = text.splitlines()
        total_lines = len(lines)
        if reference.lines is not None and reference.lines[1] > total_lines:
            raise KnowledgeSearchError("source_ref fragment extends beyond the source file",
                                       category="schema_mismatch")
        if total_lines == 0:
            if line_start is not None or line_end is not None:
                raise KnowledgeSearchError("line range is outside the empty source file",
                                           category="schema_mismatch")
            return SourceReadResult(
                repository=repository,
                source_ref=request.source_ref,
                path=relative_path,
                revision=binding.revision,
                content="",
                line_start=1,
                line_end=0,
                total_lines=0,
                truncated=False,
                snapshot_generation=snapshot_generation,
            )

        start, end = _source_window(
            total_lines,
            line_start=line_start,
            line_end=line_end,
            context_lines=request.context_lines,
            max_source_lines=self._limits.source_lines,
        )
        bounded_end = min(end, start + self._limits.source_lines - 1)
        truncated = bounded_end < end or start > 1 or bounded_end < total_lines
        return SourceReadResult(
            repository=repository,
            source_ref=request.source_ref,
            path=relative_path,
            revision=binding.revision,
            content="\n".join(lines[start - 1 : bounded_end]),
            line_start=start,
            line_end=bounded_end,
            total_lines=total_lines,
            truncated=truncated,
            snapshot_generation=snapshot_generation,
        )

    @staticmethod
    def _source_snapshot(
        store: OperationalIndexStore, binding: RepositoryBinding,
        request: SourceReadRequest, relative_path: str,
    ) -> tuple[RepositoryBinding, set[str] | None, str | None]:
        repository = binding.repository
        authorized_checksums: set[str] | None = None
        snapshot_generation: str | None = None
        snapshot = store.load_snapshot(repository)
        component_reuse = _component_reuse_enabled(binding)
        if component_reuse:
            from .index_operations import prepare_repository_index_runtime

            runtime = prepare_repository_index_runtime(binding.workspace, repository=repository, branch=None, revision=None)
            _serving_indexing_fingerprint(binding, snapshot, runtime)
        if binding.branch is not None:
            require_snapshot_branch(binding.branch, getattr(snapshot, "branch", None))
            if binding.revision is not None and binding.revision != snapshot.revision:
                raise KnowledgeSearchError("source binding is stale", category="snapshot_revision_mismatch")
            with LocalWorkspaceSourceProvider().materialize(
                RepositorySourceRequest(binding.workspace, repository=repository)
            ) as source:
                if source.revision != snapshot.revision:
                    raise KnowledgeSearchError(
                        "source workspace does not match the authorized branch snapshot",
                        category="source_revision_mismatch",
                    )
            binding = replace(binding, revision=snapshot.revision)
        if binding.backend == "sqlite" or component_reuse:
            if any(revision is not None and revision != snapshot.revision
                   for revision in (binding.revision, request.revision)):
                raise KnowledgeSearchError("source revision differs from the selected snapshot",
                                           category="source_revision_mismatch")
            binding = replace(binding, revision=snapshot.revision)
        if binding.knowledge_types or binding.backend == "sqlite" or component_reuse:
            if not isinstance(getattr(snapshot, "structural_coverage", None), str):
                raise KnowledgeSearchError(
                    "source authorization requires a compatible structural projection",
                    category="schema_mismatch", metadata={"rebuild_required": True},
                )
            page = store.lookup_structural_documents(
                repository, snapshot.revision, selector="source_ref",
                value=format_source_ref(repository, relative_path), limit=512,
            )
            if page.has_more:
                raise KnowledgeSearchError(
                    "source authorization exceeded the structural candidate budget",
                    category="candidate_limit_exceeded",
                )
            current = store.load_snapshot(repository)
            generation = getattr(snapshot, "snapshot_generation", None)
            if ((component_reuse and not _same_snapshot(snapshot, current))
                    or current.revision != snapshot.revision
                    or current.corpus_checksum != snapshot.corpus_checksum
                    or getattr(current, "semantic_corpus_digest", None)
                    != getattr(snapshot, "semantic_corpus_digest", None)
                    or getattr(current, "snapshot_generation", None) != generation
                    or (binding.branch is not None and current.branch != snapshot.branch)):
                raise KnowledgeSearchError(
                    "source authorization snapshot changed during lookup",
                    category="snapshot_revision_mismatch",
                )
            authorized_checksums = {
                document.provenance.source_checksum
                for document in page.documents
                if (
                    document.repository == repository
                    and (binding.backend == "sqlite" or component_reuse or document.revision == snapshot.revision)
                    and document.path == relative_path
                    and (not binding.knowledge_types or document.knowledge_type in binding.knowledge_types)
                )
            }
            if not authorized_checksums:
                raise KnowledgeSearchError(
                    "source type is outside the authorized repository scope",
                    category="unauthorized_source",
                )
            # For SQLite the lookup and publication identity share one read view.
            # The file read must still match one of its authorized checksums.
            if isinstance(generation, str):
                snapshot_generation = generation
        return binding, authorized_checksums, snapshot_generation

    def _binding(self, repository: str | None) -> RepositoryBinding:
        if repository is None:
            if len(self._bindings) != 1:
                raise KnowledgeSearchError(
                    "repository must be specified when multiple repositories are configured",
                    category="repository_scope_required",
                    metadata={"repositories": sorted(self._bindings)},
                )
            return next(iter(self._bindings.values()))
        binding = self._bindings.get(repository)
        if binding is None:
            raise KnowledgeSearchError(
                "repository is outside the authorized serving scope",
                category="unauthorized_repository",
                metadata={
                    "repository": repository,
                    "repositories": sorted(self._bindings),
                },
            )
        return binding


def _source_window(
    total_lines: int,
    *,
    line_start: int | None,
    line_end: int | None,
    context_lines: int,
    max_source_lines: int = MAX_SOURCE_LINES,
) -> tuple[int, int]:
    if line_start is None and line_end is not None:
        raise KnowledgeSearchError(
            "line_end requires line_start",
            category="schema_mismatch",
        )
    if line_start is None:
        return 1, min(total_lines, max_source_lines)
    if line_start < 1 or line_start > total_lines:
        raise KnowledgeSearchError(
            "line_start is outside the source file",
            category="schema_mismatch",
            metadata={"line_start": line_start, "total_lines": total_lines},
        )
    effective_end = line_start if line_end is None else line_end
    if effective_end < line_start:
        raise KnowledgeSearchError(
            "line_end must be greater than or equal to line_start",
            category="schema_mismatch",
        )
    effective_end = min(effective_end, total_lines)
    return max(1, line_start - context_lines), min(
        total_lines,
        effective_end + context_lines,
    )
