"""Built-in repository knowledge-pack registry for the runtime composition root."""

from __future__ import annotations

from pathlib import Path

from fetchcore.repository.extractors.frameworks.fastapi import FastApiKnowledgePack
from fetchcore.repository.extractors.frameworks.sap_commerce.pack import SapCommerceKnowledgePack
from fetchcore.repository.extractors.frameworks.sqlalchemy import SqlAlchemyKnowledgePack
from fetchcore.repository.extractors.typescript_service import TypeScriptKnowledgePack
from fetchcore.repository.knowledge_pack import RepositoryKnowledgePack


def default_repository_knowledge_packs(
    workspace: Path, *, repository: str,
) -> tuple[RepositoryKnowledgePack, ...]:
    """Return built-in packs without coupling RepositoryIndexer to any domain."""

    fastapi = FastApiKnowledgePack.detect(workspace)
    typescript = TypeScriptKnowledgePack.authorized(workspace, repository)
    packs: list[RepositoryKnowledgePack] = [SapCommerceKnowledgePack()]
    if fastapi is not None:
        packs.append(fastapi)
    elif (sqlalchemy := SqlAlchemyKnowledgePack.detect(workspace)) is not None:
        packs.append(sqlalchemy)
    if typescript is not None:
        packs.append(typescript)
    return tuple(packs)
