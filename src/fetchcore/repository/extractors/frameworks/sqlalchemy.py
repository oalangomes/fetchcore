"""Static SQLAlchemy evidence from the canonical Python corpus."""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypedDict, cast

from fetchcore.knowledge.evidence import SymbolEvidence
from fetchcore.repository.extractors.languages.python_corpus import (
    _document_at, _relation, _unique_symbol, module_for_import, python_dependency_root,
)
from fetchcore.repository.framework import python_binding_counts
from fetchcore.repository.imports import ImportEvidence
from fetchcore.repository.indexing import KnowledgeDocument, RepositoryIndexConfig
from fetchcore.repository.safe_scan import SafeSource
from fetchcore.repository.semantic import SemanticEvidenceEnvelope, SemanticRelationEvidence
from fetchcore.repository.semantic_indexing import (
    KnowledgeCorpusResolver, KnowledgeDocumentEnricher, KnowledgeSourceInterpreter,
)
from fetchcore.repository.table_entities import MappedTable


_MODULE_FACTS = "sqlalchemy/module@1"


class StorageFacts(TypedDict):
    declarative_bases: dict[str, int]
    table_models: list[tuple[str, str, str, int]]
    session_adds: list[tuple[str, str, str, int, int]]


class _StorageSourceFacts(TypedDict):
    bindings: list[str]
    storage: StorageFacts


@dataclass(frozen=True)
class StorageModule:
    documents: list[KnowledgeDocument]
    facts: StorageFacts
    imports: dict[str, ImportEvidence]


def storage_facts(
    tree: ast.Module, stable: set[str], imports: tuple[ImportEvidence, ...],
) -> StorageFacts:
    """Observe supported model, base and session forms without an HTTP interpreter."""
    factories = {
        item.alias or item.name for item in imports
        if item.source in {"sqlalchemy.orm", "sqlalchemy.ext.declarative"}
        and item.kind == "named" and item.name == "declarative_base"
    }
    bases: dict[str, int] = {}
    models: list[tuple[str, str, str, int]] = []
    session_adds: list[tuple[str, str, str, int, int]] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name in stable:
            if model := _table_model(node):
                models.append(model)
            session_adds.extend(_session_adds(node))
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in stable
                and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                and node.value.func.id in factories and node.value.func.id in stable):
            bases[node.targets[0].id] = node.lineno
    return {"declarative_bases": bases, "table_models": models, "session_adds": session_adds}


def resolve_sqlalchemy_module(
    modules: dict[str, StorageModule], source_root: str, path: str, module: StorageModule,
    tables: dict[str, list[MappedTable]], relations: dict[str, list[SemanticRelationEvidence]],
) -> None:
    models: dict[str, tuple[KnowledgeDocument, SymbolEvidence]] = {}
    for name, base, table_name, line in module.facts["table_models"]:
        if not table_name or len(table_name) > 256 or any(ord(char) < 32 for char in table_name):
            continue
        imported = module.imports.get(base)
        if imported is not None and imported.kind == "named":
            if imported.line is None or imported.line >= line:
                continue
            base_module = module_for_import(modules, source_root, path, imported.source)
            base_name = imported.name
        else:
            base_module, base_name = module, base
        if base_module is None or base_name not in base_module.facts["declarative_bases"]:
            continue
        base_line = base_module.facts["declarative_bases"][base_name]
        if base_module is module and base_line >= line:
            continue
        base_doc = _document_at(base_module.documents, base_line)
        model = _unique_symbol(module.documents, kind="class", name=name, line=line)
        if base_doc is None or model is None:
            continue
        document, symbol = model
        assert symbol.identity is not None
        table = MappedTable(table_name, symbol.identity.key, line, base_doc.id,
                            base_doc.source_ref, base_doc.provenance.source_checksum, base_line)
        models[name] = model
        tables[document.id].append(table)
        relations[document.id].append(SemanticRelationEvidence(
            "mapped_to", table.name, "exact-unique", "sqlalchemy-declarative-mapping",
            target_document_id=document.id, target_source_ref=document.source_ref,
            target_path=document.path, source_identity=symbol.identity.key,
            target_identity=table.identity(document.repository), line=line,
        ))
    for container, method, model_name, constructor_line, add_line in module.facts["session_adds"]:
        target = models.get(model_name)
        owner = _unique_symbol(
            module.documents, kind="method", name=method, container=container,
            line=constructor_line,
        )
        if target is None or owner is None:
            continue
        document, method_symbol = owner
        assert method_symbol.identity is not None
        relations[document.id].append(_relation(
            "instantiates", model_name, "python-static-model-construction",
            method_symbol.identity.key, target, constructor_line,
        ))
        relations[document.id].append(SemanticRelationEvidence(
            "session_add", model_name, evidence_basis="python-source-syntax",
            source_identity=method_symbol.identity.key, line=add_line,
        ))


def _table_model(node: ast.ClassDef) -> tuple[str, str, str, int] | None:
    if (len(node.bases) != 1 or not isinstance(node.bases[0], ast.Name)
            or node.keywords or node.decorator_list):
        return None
    declarations = python_binding_counts(ast.Module(body=node.body, type_ignores=[]), module_scope=True)
    if declarations.get("__tablename__") != 1 or {"__table__", "__abstract__"} & declarations.keys():
        return None
    for statement in node.body:
        if (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name)
                and statement.targets[0].id == "__tablename__"
                and isinstance(statement.value, ast.Constant)
                and isinstance(statement.value.value, str)):
            return (node.name, node.bases[0].id, statement.value.value, statement.lineno)
    return None


def _session_adds(node: ast.ClassDef) -> Iterable[tuple[str, str, str, int, int]]:
    """Observe a constructed local passed directly to an add call in the same block."""
    for method in node.body:
        if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        scope = ast.Module(body=[method], type_ignores=[])
        bindings = python_binding_counts(scope)
        for block in method.body:
            if not isinstance(block, ast.With) or len(block.items) != 1:
                continue
            binding = block.items[0].optional_vars
            if not isinstance(binding, ast.Name) or bindings.get(binding.id) != 1:
                continue
            constructed: dict[str, tuple[str, int]] = {}
            for statement in block.body:
                if (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                        and isinstance(statement.targets[0], ast.Name)
                        and bindings.get(statement.targets[0].id) == 1
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Name)
                        and statement.value.func.id not in bindings):
                    constructed[statement.targets[0].id] = (
                        statement.value.func.id, statement.lineno,
                    )
                if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
                    continue
                call = statement.value
                if (isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == binding.id and call.func.attr == "add"
                        and len(call.args) == 1 and not call.keywords
                        and isinstance(call.args[0], ast.Name) and call.args[0].id in constructed):
                    model, constructor_line = constructed[call.args[0].id]
                    yield node.name, method.name, model, constructor_line, call.lineno


class _SqlAlchemyEnricher:
    indexing_contract_id = "fetchcore.sqlalchemy.source"
    indexing_contract_version = "1"

    def enrich(self, source: SafeSource, document: KnowledgeDocument) -> KnowledgeDocument:
        if document.language != "python" or document.line_start != 1:
            return document
        try:
            tree = ast.parse(source.content)
        except (SyntaxError, ValueError):
            return document
        counts = python_binding_counts(tree, module_scope=True)
        if counts.get("*"):
            return document
        stable = {name for name, count in counts.items() if count == 1}
        imports = document.evidence.structure.imports
        facts: _StorageSourceFacts = {
            "bindings": sorted(stable & {item.alias or item.name for item in imports}),
            "storage": storage_facts(tree, stable, imports),
        }
        envelope = SemanticEvidenceEnvelope.from_payload(
            namespace="sqlalchemy", kind="module", version="1", payload=dict(facts),
        )
        return replace(document, evidence=replace(
            document.evidence, semantic=(*document.evidence.semantic, envelope),
        ))


class _SqlAlchemyResolver:
    indexing_contract_id = "fetchcore.sqlalchemy.resolution"

    def __init__(self, source_root: str) -> None:
        self.source_root = source_root
        self.indexing_contract_version = f"1:{source_root}"

    def resolve(self, documents: tuple[KnowledgeDocument, ...]) -> tuple[KnowledgeDocument, ...]:
        by_path: dict[str, list[KnowledgeDocument]] = defaultdict(list)
        for document in documents:
            by_path[document.path].append(document)
        modules: dict[str, StorageModule] = {}
        for path, local in by_path.items():
            for document in local:
                envelope = next((item for item in document.evidence.semantic
                                 if item.schema_id == _MODULE_FACTS), None)
                if envelope is None:
                    continue
                facts = cast(_StorageSourceFacts, envelope.payload())
                stable = set(facts["bindings"])
                modules[path] = StorageModule(local, facts["storage"], {
                    item.alias or item.name: item for item in document.evidence.structure.imports
                    if (item.alias or item.name) in stable
                })
        tables: dict[str, list[MappedTable]] = defaultdict(list)
        relations: dict[str, list[SemanticRelationEvidence]] = defaultdict(list)
        for path, module in modules.items():
            resolve_sqlalchemy_module(modules, self.source_root, path, module, tables, relations)
        output = []
        for document in documents:
            evidence = document.evidence
            semantic = tuple(item for item in evidence.semantic if item.schema_id != _MODULE_FACTS)
            if tables[document.id] or relations[document.id] or semantic != evidence.semantic:
                document = replace(document, evidence=replace(
                    evidence, semantic=(*semantic, *(table.to_envelope() for table in tables[document.id])),
                    relations=replace(evidence.relations, semantic=tuple(dict.fromkeys(
                        (*evidence.relations.semantic, *relations[document.id]),
                    ))),
                ))
            output.append(document)
        return tuple(output)


@dataclass(frozen=True)
class SqlAlchemyKnowledgePack:
    """Acquire SQLAlchemy facts in a workspace that declares the dependency."""

    source_root: str
    pack_id = "fetchcore.sqlalchemy"
    version = "1"

    @classmethod
    def detect(cls, workspace: Path) -> SqlAlchemyKnowledgePack | None:
        root = python_dependency_root(workspace, "sqlalchemy")
        return cls(root) if root is not None else None

    def matches(self, workspace: Path) -> bool:
        return True

    def configure(self, config: RepositoryIndexConfig, *, apply_defaults: bool) -> RepositoryIndexConfig:
        return config

    def source_interpreters(self) -> tuple[KnowledgeSourceInterpreter, ...]:
        return ()

    def semantic_enrichers(self) -> tuple[KnowledgeDocumentEnricher, ...]:
        return (_SqlAlchemyEnricher(),)

    def corpus_resolvers(self) -> tuple[KnowledgeCorpusResolver, ...]:
        return (_SqlAlchemyResolver(self.source_root),)
