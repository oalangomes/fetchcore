"""Developer Local composition for the federated retrieval pilot."""

from collections.abc import Iterable
from functools import partial
from pathlib import Path

from fetchcore.repository.registry import RegisteredRepository, local_source_path
from fetchcore.retrieval.contracts import KnowledgeSearchError

from .federation import FederatedBinding, FederatedRetrievalService
from .repositories import RepositoryApplicationService
from .repository_serving import RepositoryRetrievalApplicationService
from .runtime_config import load_runtime_config


def federation_from_profiles(
    profiles: Iterable[tuple[str, Path]],
    *,
    cache_root: Path | None = None,
    allowed_roots: tuple[Path, ...] | None = None,
) -> FederatedRetrievalService:
    """Authorize explicit registry IDs with their existing local runtime profiles."""
    registry = RepositoryApplicationService(cache_root=cache_root, allowed_roots=allowed_roots)
    records = {record.repository: record for record in registry.list()}
    bindings: dict[str, FederatedBinding] = {}

    def authorize(record: RegisteredRepository) -> None:
        if record not in registry.list():
            raise KnowledgeSearchError(
                "federated registration changed", category="unauthorized_repository",
            )
        assert record.workspace is not None
        path = local_source_path(record.workspace, registry.allowed_roots)
        if str(path) != record.workspace:
            raise KnowledgeSearchError(
                "registered workspace was redirected", category="unauthorized_source",
            )

    for repository, path in profiles:
        if repository in bindings:
            raise KnowledgeSearchError("duplicate federation profile", category="schema_mismatch")
        record = records.get(repository)
        if record is None:
            raise KnowledgeSearchError(
                "federation profile requires a registered canonical repository",
                category="unauthorized_repository",
            )
        runtime = load_runtime_config(path=path)
        if (record.provider != "local-workspace" or record.sync_branch is not None
                or runtime.backend != "sqlite"):
            raise KnowledgeSearchError(
                "federation profiles require registered local SQLite workspaces",
                category="unsupported_capability",
            )
        authorize(record)
        assert record.workspace is not None
        workspace = Path(record.workspace)
        if (runtime.repository not in (None, repository)
                or ("runtime.workspace" in runtime.sources and runtime.workspace.resolve() != workspace)):
            raise KnowledgeSearchError(
                "runtime profile conflicts with the registered workspace",
                category="unauthorized_repository",
            )
        bindings[repository] = FederatedBinding(
            retrieval=RepositoryRetrievalApplicationService(registry, runtime, bind_repository=record),
            authorize=partial(authorize, record),
            workspace=workspace,
            knowledge_types=runtime.knowledge_types,
            repository_paths=runtime.repository_paths,
        )
    return FederatedRetrievalService(bindings)
