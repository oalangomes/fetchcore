"""Canonical lookup helpers for source-only Python producers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
import re
import tomllib
from typing import TypeVar

from fetchcore.knowledge.evidence import SymbolEvidence
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.repository.semantic import SemanticRelationEvidence


_ModuleT = TypeVar("_ModuleT")


def python_dependency_root(workspace: Path, dependency: str) -> str | None:
    """Detect an explicit dependency and its statically identified source root."""
    manifest = workspace / "pyproject.toml"
    if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 1_000_000:
        return None
    try:
        config = tomllib.loads(manifest.read_text(encoding="utf-8"))
        dependencies = config.get("project", {}).get("dependencies", [])
        sources = (
            config.get("tool", {}).get("hatch", {}).get("build", {})
            .get("targets", {}).get("wheel", {}).get("sources", ["."])
        )
    except (AttributeError, OSError, ValueError):
        return None
    if not isinstance(dependencies, list) or not any(
        isinstance(item, str) and re.match(
            rf"^{re.escape(dependency)}(?=\s|[\[<>=!~;@]|$)", item, re.IGNORECASE,
        )
        for item in dependencies
    ):
        return None
    if not isinstance(sources, list) or len(sources) != 1 or not isinstance(sources[0], str):
        return None
    root = PurePosixPath(sources[0])
    if root.is_absolute() or ".." in root.parts or "\\" in str(root):
        return None
    return root.as_posix()


def module_for_import(
    modules: Mapping[str, _ModuleT], source_root: str, origin: str, imported: str,
) -> _ModuleT | None:
    if imported.startswith("."):
        level = len(imported) - len(imported.lstrip("."))
        parts = PurePosixPath(origin).parent.parts
        if level > len(parts):
            return None
        base = PurePosixPath(*parts[:len(parts) - level + 1])
        imported = imported[level:]
    else:
        base = PurePosixPath(source_root)
    stem = base.joinpath(*imported.split("."))
    candidates = [modules[path] for path in (f"{stem}.py", str(stem / "__init__.py"))
                  if path in modules]
    return candidates[0] if len(candidates) == 1 else None


def _unique_symbol(
    documents: Iterable[KnowledgeDocument], *, kind: str, name: str | None = None,
    container: str | None = None, line: int | None = None,
) -> tuple[KnowledgeDocument, SymbolEvidence] | None:
    matches: dict[str, tuple[KnowledgeDocument, SymbolEvidence]] = {}
    for doc in documents:
        for item in doc.evidence.declarations:
            if (item.identity is not None and item.kind == kind
                    and item.container == container and (name is None or item.name == name)
                    and (line is None or doc.line_start <= line <= doc.line_end
                         and item.line_start <= line <= item.line_end)):
                matches.setdefault(item.identity.key, (doc, item))
    return next(iter(matches.values())) if len(matches) == 1 else None


def _document_at(documents: Iterable[KnowledgeDocument], line: int) -> KnowledgeDocument | None:
    return next((doc for doc in documents if doc.line_start <= line <= doc.line_end), None)


def _relation(
    kind: str, text: str, basis: str, source: str,
    target: tuple[KnowledgeDocument, SymbolEvidence], line: int | None,
) -> SemanticRelationEvidence:
    doc, symbol = target
    assert symbol.identity is not None
    return SemanticRelationEvidence(
        kind, text, resolution="exact-unique", evidence_basis=basis, line=line,
        source_identity=source, target_identity=symbol.identity.key, target_document_id=doc.id,
        target_source_ref=doc.source_ref, target_path=doc.path,
    )
