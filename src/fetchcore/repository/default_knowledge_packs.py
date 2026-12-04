"""Built-in repository knowledge-pack registry for the runtime composition root."""

from __future__ import annotations

from pathlib import Path

from fetchcore.repository.extractors.frameworks.fastapi import FastApiKnowledgePack
from fetchcore.repository.extractors.frameworks.sap_commerce.pack import SapCommerceKnowledgePack
from fetchcore.repository.knowledge_pack import RepositoryKnowledgePack


def default_repository_knowledge_packs(workspace: Path) -> tuple[RepositoryKnowledgePack, ...]:
    """Return built-in packs without coupling RepositoryIndexer to any domain."""

    fastapi = FastApiKnowledgePack.detect(workspace)
    return (SapCommerceKnowledgePack(),) if fastapi is None else (SapCommerceKnowledgePack(), fastapi)
