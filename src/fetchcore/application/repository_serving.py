"""Repository-registry composition for repository-scoped serving operations."""

from __future__ import annotations

from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from collections.abc import Iterator

from fetchcore.repository.registry import RegisteredRepository, RepositoryRegistryError, validate_sync_revision
from fetchcore.repository.sources import (
    LocalWorkspaceSourceProvider,
    MaterializedRepository,
    RepositorySourceRequest,
)
from fetchcore.retrieval.contracts import KnowledgeSearchError, KnowledgeSearchResponse
from fetchcore.retrieval.source_ref import is_repository_source_ref, resolve_source_ref_repository_matches

from .composition import BackendRegistry, EmbeddingProviderRegistry
from .repositories import RepositoryApplicationService
from .navigation import FindSymbolRequest, GetRelatedRequest, NavigationResult
from .impact import AnalyzeImpactRequest, ImpactAnalysisResult
from .graph_navigation import NavigateGraphRequest, GraphNavigationResult
from .runtime_config import (
    FetchCoreRuntimeConfig,
    load_runtime_config,
    service_from_runtime_config,
)
from .service import (
    RetrievalApplicationService,
    SearchRequest,
    SourceReadRequest,
    SourceReadResult,
)


class RepositoryRetrievalApplicationService:
    """Compose registered repository identity with operator-owned serving config."""

    def __init__(
        self,
        repositories: RepositoryApplicationService,
        runtime: FetchCoreRuntimeConfig,
        *,
        backends: BackendRegistry | None = None,
        providers: EmbeddingProviderRegistry | None = None,
        bind_repository: str | RegisteredRepository | None = None,
    ) -> None:
        self._repositories = repositories
        self._runtime = runtime
        self._backends = backends
        self._providers = providers
        self._bound: RegisteredRepository | None = None
        if bind_repository is not None:
            registered = (self._resolve_repository(bind_repository) if isinstance(bind_repository, str)
                          else bind_repository)
            if registered.provider != "local-workspace" or registered.sync_branch is not None:
                raise KnowledgeSearchError(
                    "registered serving requires a local workspace without a branch binding",
                    category="unsupported_capability",
                )
            assert registered.workspace is not None
            if ("runtime.workspace" in runtime.sources
                    and runtime.workspace.resolve() != Path(registered.workspace)):
                raise KnowledgeSearchError(
                    "runtime workspace conflicts with the registered workspace",
                    category="unauthorized_source",
                )
            self._bound = registered

    @classmethod
    def from_sources(
        cls,
        *,
        config_path: Path | None = None,
        cache_root: Path | None = None,
        allowed_roots: tuple[Path, ...] | None = None,
        bind_repository: str | None = None,
    ) -> RepositoryRetrievalApplicationService:
        """Resolve #65 runtime config and the canonical #68 repository registry."""
        return cls(
            RepositoryApplicationService(
                cache_root=cache_root,
                allowed_roots=allowed_roots,
            ),
            load_runtime_config(path=config_path),
            bind_repository=bind_repository,
        )

    def search(self, request: SearchRequest) -> KnowledgeSearchResponse:
        registered = self._require_repository(request.repository)
        needs_workspace = (
            registered.provider == "local-workspace"
            or registered.sync_branch is not None
            or self._runtime.backend in {"local-semantic", "sqlite"}
        )
        with self._retrieval_service(registered, materialize=needs_workspace) as service:
            return service.search(replace(request, repository=registered.repository))

    def resolve_repository(self, reference: str) -> RegisteredRepository:
        """Resolve a canonical identity or unique leaf through the existing registry."""
        return self._resolve_repository(reference)

    def find_symbol(self, request: FindSymbolRequest) -> NavigationResult:
        registered = self._require_repository(request.repository)
        with self._retrieval_service(
            registered, materialize=True, expected_revision=request.revision,
        ) as service:
            return service.find_symbol(replace(request, repository=registered.repository))

    def get_related(self, request: GetRelatedRequest) -> NavigationResult:
        registered = (
            self._require_repository(request.repository)
            if request.repository is not None or request.source.startswith("symbol:")
            else self._resolve_source_repository(SourceReadRequest(request.source))
        )
        with self._retrieval_service(
            registered, materialize=True, expected_revision=request.revision,
        ) as service:
            return service.get_related(replace(request, repository=registered.repository))

    def analyze_impact(
        self, request: AnalyzeImpactRequest, *,
        base_service: RetrievalApplicationService | None = None,
    ) -> ImpactAnalysisResult:
        registered = self._require_repository(request.repository)
        with self._retrieval_service(
            registered, materialize=True, expected_revision=request.target_revision,
        ) as service:
            return service.analyze_impact(
                replace(request, repository=registered.repository), base_service=base_service,
            )

    def navigate_graph(self, request: NavigateGraphRequest) -> GraphNavigationResult:
        registered = self._require_repository(request.repository)
        with self._retrieval_service(
            registered, materialize=True, expected_revision=request.revision,
        ) as service:
            return service.navigate_graph(replace(request, repository=registered.repository))

    def _require_repository(self, reference: str | None) -> RegisteredRepository:
        if self._bound is not None:
            return self._resolve_repository(
                self._bound.repository if reference is None else reference
            )
        if reference is None:
            raise KnowledgeSearchError("repository must be specified",
                                       category="repository_scope_required")
        return self._resolve_repository(reference)

    def get_source(self, request: SourceReadRequest) -> SourceReadResult:
        registered = self._resolve_source_repository(request)
        with self._retrieval_service(
            registered,
            materialize=True,
            expected_revision=request.revision,
        ) as service:
            return service.get_source(replace(request, repository=registered.repository))

    def _resolve_repository(self, reference: str) -> RegisteredRepository:
        if self._bound is not None and reference != self._bound.repository:
            raise KnowledgeSearchError(
                "repository is outside the authorized serving scope",
                category="unauthorized_repository",
            )
        registered = self._repositories.inspect(reference)
        if self._bound is not None and registered != self._bound:
            raise KnowledgeSearchError(
                "registration changed; restart the serving process",
                category="unauthorized_source",
            )
        configured_reference = self._runtime.repository
        if configured_reference is not None:
            configured = self._repositories.inspect(configured_reference)
            if configured.repository != registered.repository:
                raise KnowledgeSearchError(
                    "runtime repository conflicts with the selected repository",
                    category="unauthorized_repository",
                )
        return registered

    def _resolve_source_repository(
        self,
        request: SourceReadRequest,
    ) -> RegisteredRepository:
        if self._bound is not None:
            return self._require_repository(request.repository)
        if request.repository is not None:
            return self._resolve_repository(request.repository)

        records = self._repositories.list()
        matches = resolve_source_ref_repository_matches(
            request.source_ref,
            tuple(record.repository for record in records),
        )
        if not matches:
            if is_repository_source_ref(request.source_ref):
                raise RepositoryRegistryError(
                    "repository_not_found",
                    "Repository in source_ref is not registered",
                )
            raise KnowledgeSearchError(
                "repository must be specified for a relative source_ref",
                category="repository_scope_required",
            )
        if len(matches) != 1:
            raise RepositoryRegistryError(
                "ambiguous_repository",
                "Source reference matches multiple registered repositories",
            )
        return self._resolve_repository(matches[0])

    @contextmanager
    def _retrieval_service(
        self,
        registered: RegisteredRepository,
        *,
        materialize: bool,
        expected_revision: str | None = None,
    ) -> Iterator[RetrievalApplicationService]:
        with self._repository_runtime(
            registered, materialize=materialize, expected_revision=expected_revision,
        ) as runtime:
            yield service_from_runtime_config(
                runtime, backends=self._backends, providers=self._providers,
            )

    def bound_runtime(self) -> AbstractContextManager[FetchCoreRuntimeConfig]:
        """Inspect the same authorized workspace configuration used for serving."""
        if self._bound is None:
            raise KnowledgeSearchError(
                "a registered workspace binding is required", category="repository_scope_required",
            )
        return self._repository_runtime(self._require_repository(None), materialize=True)

    @contextmanager
    def _repository_runtime(
        self,
        registered: RegisteredRepository,
        *,
        materialize: bool,
        expected_revision: str | None = None,
    ) -> Iterator[FetchCoreRuntimeConfig]:
        with ExitStack() as stack:
            branch = self._runtime.branch
            context: AbstractContextManager[MaterializedRepository] | None
            if registered.sync_branch is not None:
                if self._runtime.backend == "local-semantic":
                    raise KnowledgeSearchError(
                        "Branch-scoped serving requires a persisted backend", category="unsupported_capability",
                    )
                if branch is not None and branch != registered.sync_branch:
                    raise KnowledgeSearchError(
                        "runtime branch conflicts with the authorized branch",
                        category="branch_not_authorized",
                    )
                branch = registered.sync_branch
                revision_pin = self._runtime.revision or expected_revision
                if revision_pin is None:
                    raise KnowledgeSearchError(
                        "Set runtime.revision to the published commit for branch-scoped serving",
                        category="snapshot_revision_required",
                    )
                validate_sync_revision(revision_pin)
                request = RepositorySourceRequest(
                    source=registered.source, repository=registered.repository,
                    branch=branch, revision=revision_pin,
                )
                context = self._repositories.git.materialize(request, refresh=False)
            else:
                context = self._materialization(registered) if materialize else None
            if materialize:
                try:
                    assert context is not None
                    source = stack.enter_context(context)
                except (OSError, ValueError) as exc:
                    raise RepositoryRegistryError(
                        "materialization_failure",
                        "Registered source could not be materialized",
                    ) from exc
                workspace = source.workspace
                revision = source.revision
                if source.repository != registered.repository:
                    raise RepositoryRegistryError(
                        "registry_persistence_failure",
                        "Materialized repository identity does not match registration",
                    )
            else:
                workspace = Path(registered.cache_path or registered.workspace or "")
                revision = registered.revision

            if (expected_revision is not None and expected_revision != revision
                    and not (self._runtime.backend == "sqlite" and revision is None)):
                raise KnowledgeSearchError(
                    "source revision does not match the authorized materialization",
                    category="source_revision_mismatch",
                )
            if self._runtime.revision is not None and self._runtime.revision != revision:
                raise KnowledgeSearchError(
                    "runtime revision conflicts with the registered source revision",
                    category="schema_mismatch",
                )

            yield replace(
                self._runtime,
                workspace=workspace,
                repository=registered.repository,
                revision=revision,
                branch=branch,
                source_scope=registered.source,
            )

    def _materialization(
        self,
        registered: RegisteredRepository,
    ) -> AbstractContextManager[MaterializedRepository]:
        request: RepositorySourceRequest = registered.source_request()
        if registered.provider == "git":
            return self._repositories.git.materialize(request, refresh=False)
        return LocalWorkspaceSourceProvider().materialize(request)
