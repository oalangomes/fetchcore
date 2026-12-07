"""Resolve a bounded subset of FastAPI registrations and Python receiver calls."""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from fetchcore.repository.cross_file_relations import _unique_owner
from fetchcore.repository.framework import (
    RouteEvidence, fastapi_route_evidence, python_binding_counts,
)
from fetchcore.repository.extractors.frameworks.sqlalchemy import (
    StorageFacts, StorageModule, resolve_sqlalchemy_module, storage_facts,
)
from fetchcore.repository.extractors.languages.python_corpus import (
    _document_at, _relation, _unique_symbol, module_for_import, python_dependency_root,
)
from fetchcore.repository.imports import ImportEvidence
from fetchcore.repository.indexing import KnowledgeDocument, RepositoryIndexConfig
from fetchcore.repository.route_entities import RegisteredRoute, valid_route_path
from fetchcore.repository.safe_scan import SafeSource
from fetchcore.repository.semantic import SemanticEvidenceEnvelope, SemanticRelationEvidence
from fetchcore.repository.semantic_indexing import (
    KnowledgeCorpusResolver, KnowledgeDocumentEnricher, KnowledgeSourceInterpreter,
)
from fetchcore.repository.table_entities import MappedTable

_MODULE_FACTS = "fastapi/module@2"
_ROUTE_BASIS = "fastapi-static-registration"
_CALL_BASIS = "python-static-constructed-receiver"


class _ModuleFacts(StorageFacts):
    bindings: list[str]
    receivers: dict[str, tuple[str, str | None, int]]
    instances: dict[str, str]
    methods: dict[str, list[str]]
    routes: list[dict[str, object]]
    mounts: list[tuple[str, str, str, int]]
    attribute_writes: dict[str, list[str]]


@dataclass(frozen=True)
class FastApiKnowledgePack:
    """Activate on a declared FastAPI dependency and an unambiguous source root."""

    source_root: str
    pack_id = "fetchcore.fastapi"
    version = "2"

    @classmethod
    def detect(cls, workspace: Path) -> FastApiKnowledgePack | None:
        root = python_dependency_root(workspace, "fastapi")
        return cls(root) if root is not None else None

    def matches(self, workspace: Path) -> bool:
        return True  # Created only by workspace detection.

    def configure(self, config: RepositoryIndexConfig, *, apply_defaults: bool) -> RepositoryIndexConfig:
        return config

    def source_interpreters(self) -> tuple[KnowledgeSourceInterpreter, ...]:
        return ()

    def semantic_enrichers(self) -> tuple[KnowledgeDocumentEnricher, ...]:
        return (_FastApiEnricher(),)

    def corpus_resolvers(self) -> tuple[KnowledgeCorpusResolver, ...]:
        return (_FastApiResolver(self.source_root),)


class _FastApiEnricher:
    indexing_contract_id = "fetchcore.fastapi.source"
    indexing_contract_version = "3"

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
        attribute_writes: dict[str, list[str]] = defaultdict(list)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and isinstance(node.ctx, (ast.Store, ast.Del))):
                attribute_writes[node.value.id].append(node.attr)
        factories = {
            item.alias or item.name: item.name for item in imports
            if item.source == "fastapi" and item.kind == "named"
            and item.name in {"FastAPI", "APIRouter"}
        }
        receivers: dict[str, tuple[str, str | None, int]] = {}
        instances: dict[str, str] = {}
        methods: dict[str, list[str]] = {}
        mounts: list[tuple[str, str, str, int]] = []
        for node in tree.body:
            if (isinstance(node, ast.ClassDef) and node.name in stable
                    and (members := _plain_methods(node))):
                methods[node.name] = members
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if not isinstance(target, ast.Name) or target.id not in stable:
                continue
            if not isinstance(node.value, ast.Call) or not isinstance(node.value.func, ast.Name):
                continue
            constructor = node.value.func.id
            if constructor not in stable:
                continue
            if constructor in factories:
                kind = factories[constructor]
                prefix = None if node.value.args else _literal_prefix(node.value)
                if kind == "FastAPI" and prefix is not None:
                    prefix = ""
                receivers[target.id] = (kind, prefix, node.lineno)
            else:
                instances[target.id] = constructor
        for node in tree.body:
            if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
                continue
            call = node.value
            if not isinstance(call.func, ast.Attribute) or call.func.attr != "include_router":
                continue
            owner = call.func.value
            if not isinstance(owner, ast.Name) or owner.id not in receivers:
                continue
            kind, app_prefix, creation_line = receivers[owner.id]
            if (kind != "FastAPI" or app_prefix is None or node.lineno <= creation_line or len(call.args) != 1
                    or "include_router" in attribute_writes.get(owner.id, [])):
                continue
            prefix = _literal_prefix(call)
            if prefix is None:
                continue
            child = call.args[0]
            if isinstance(child, ast.Name) or (
                isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name)
            ):
                mounts.append((owner.id, ast.unparse(child), prefix, node.lineno))
        routes = fastapi_route_evidence(
            tree, source_symbol=None, line_start=1, scopes=(), lexical_content=None,
            proven_receivers=tuple(receivers),
        ) if receivers else ()
        facts: _ModuleFacts = {
            "bindings": sorted(stable & {item.alias or item.name for item in imports}),
            "receivers": receivers, "instances": instances, "methods": methods,
            "routes": [
                item.to_mapping() for item in routes
                if item.resolution == "proven_binding" and item.mechanism is not None
                and item.mechanism.rsplit(".", 1)[1] not in attribute_writes.get(
                    item.mechanism[1:].split(".", 1)[0], [],
                )
            ],
            "mounts": mounts,
            **storage_facts(tree, stable, imports),
            "attribute_writes": dict(attribute_writes),
        }
        envelope = SemanticEvidenceEnvelope.from_payload(
            namespace="fastapi", kind="module", version="2", payload=dict(facts),
        )
        return replace(document, evidence=replace(
            document.evidence, semantic=(*document.evidence.semantic, envelope),
        ))


def _literal_prefix(call: ast.Call) -> str | None:
    """Use the empty default only when unpacking cannot supply a prefix."""
    if any(item.arg is None for item in call.keywords):
        return None
    value = next((item.value for item in call.keywords if item.arg == "prefix"), None)
    if value is None:
        return ""
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        prefix = value.value
        if not prefix or (valid_route_path(prefix) and not prefix.endswith("/")):
            return prefix
    return None


def _plain_methods(node: ast.ClassDef) -> list[str]:
    if node.bases or node.keywords or node.decorator_list:
        return []
    member_counts = python_binding_counts(ast.Module(body=node.body, type_ignores=[]))
    if {"__new__", "__getattribute__", "__getattr__", "__setattr__"} & member_counts.keys():
        return []
    overwritten = {
        item.attr for item in ast.walk(node)
        if isinstance(item, ast.Attribute) and isinstance(item.ctx, (ast.Store, ast.Del))
    }
    return [
        item.name for item in node.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not item.decorator_list and member_counts.get(item.name) == 1
        and item.name not in overwritten
    ]


@dataclass(frozen=True)
class _Module:
    documents: list[KnowledgeDocument]
    facts: _ModuleFacts
    imports: dict[str, ImportEvidence]


class _FastApiResolver:
    indexing_contract_id = "fetchcore.fastapi.resolution"

    def __init__(self, source_root: str) -> None:
        self.source_root = source_root
        self.indexing_contract_version = f"3:{source_root}"

    def resolve(self, documents: tuple[KnowledgeDocument, ...]) -> tuple[KnowledgeDocument, ...]:
        by_path: dict[str, list[KnowledgeDocument]] = defaultdict(list)
        for document in documents:
            by_path[document.path].append(document)
        modules: dict[str, _Module] = {}
        for path, local_documents in by_path.items():
            for document in local_documents:
                envelope = next((item for item in document.evidence.semantic
                                 if item.schema_id == _MODULE_FACTS), None)
                if envelope is None:
                    continue
                facts = cast(_ModuleFacts, envelope.payload())
                stable = set(facts["bindings"])
                modules[path] = _Module(local_documents, facts, {
                    item.alias or item.name: item for item in document.evidence.structure.imports
                    if (item.alias or item.name) in stable
                })

        relations: dict[str, list[SemanticRelationEvidence]] = defaultdict(list)
        routes: dict[str, list[RegisteredRoute]] = defaultdict(list)
        tables: dict[str, list[MappedTable]] = defaultdict(list)
        storage_modules = {
            path: StorageModule(module.documents, module.facts, module.imports)
            for path, module in modules.items()
        }
        for path, module in modules.items():
            # Keep the legacy composition fingerprint and emitted fact ordering.
            resolve_sqlalchemy_module(
                storage_modules, self.source_root, path, storage_modules[path], tables, relations,
            )
            for application, expression, prefix, line in module.facts["mounts"]:
                resolved = self._mounted_router(modules, path, module, expression, line)
                registration = _document_at(module.documents, line)
                if resolved is not None and registration is not None:
                    child, router = resolved
                    self._routes(
                        child, router, prefix, application, registration, line, routes, relations,
                        before_line=line if child is module else None,
                    )
            for receiver, (kind, _, line) in module.facts["receivers"].items():
                if kind == "FastAPI" and (registration := _document_at(module.documents, line)):
                    self._routes(module, receiver, "", receiver, registration, line, routes, relations)
            for document in module.documents:
                for call in document.evidence.relations.calls:
                    receiver, separator, method = call.callee.partition(".")
                    if not separator or "." in method or call.resolution != "import_binding":
                        continue
                    imported = module.imports.get(receiver)
                    owner = _unique_owner(document, call.source_symbol, call.line)
                    if imported is None or imported.kind != "named" or owner is None or owner.identity is None:
                        continue
                    target_module = module_for_import(modules, self.source_root, path, imported.source)
                    if target_module is None:
                        continue
                    class_name = target_module.facts["instances"].get(imported.name)
                    if class_name is None or method not in target_module.facts["methods"].get(class_name, []):
                        continue
                    writes = target_module.facts["attribute_writes"]
                    if (method in writes.get(class_name, []) or method in writes.get(imported.name, [])
                            or method in module.facts["attribute_writes"].get(receiver, [])):
                        continue
                    target = _unique_symbol(
                        target_module.documents, kind="method", container=class_name, name=method,
                    )
                    if target:
                        relations[document.id].append(_relation(
                            "calls", call.target, _CALL_BASIS, owner.identity.key, target, call.line,
                        ))
        for module in modules.values():
            for raw in module.facts["routes"]:
                observation = RouteEvidence.from_mapping(raw)
                if observation.line is None:
                    continue
                found = _unique_symbol(module.documents, kind="function", line=observation.line)
                if found is None:
                    continue
                document, symbol = found
                if any(item.decorator_line == observation.line for item in routes[document.id]):
                    continue
                assert symbol.identity is not None
                receiver = (observation.mechanism or "").removeprefix("@").partition(".")[0]
                binding = module.facts["receivers"].get(receiver)
                basis = (
                    "fastapi-constructor-prefix-unproven" if binding is not None and binding[1] is None
                    else "fastapi-router-local-declaration"
                )
                relations[document.id].append(SemanticRelationEvidence(
                    "route_declaration", f"{observation.http_method} {observation.path}",
                    evidence_basis=basis,
                    source_identity=symbol.identity.key, line=observation.line,
                ))

        colliding_routes = _route_collisions(routes, documents[0].repository) if documents else set()
        return tuple(_enrich_resolved(
            document, routes[document.id], tables[document.id], relations[document.id], colliding_routes,
        )
                     for document in documents)

    def _mounted_router(
        self, modules: dict[str, _Module], path: str, module: _Module, expression: str, line: int,
    ) -> tuple[_Module, str] | None:
        base, _, attribute = expression.partition(".")
        target: _Module | None
        if not attribute and base in module.facts["receivers"]:
            target, name = module, base
        else:
            imported = module.imports.get(base)
            if imported is None or imported.line is None or imported.line >= line:
                return None
            if attribute and imported.kind == "named":
                separator = "" if imported.source.endswith(".") else "."
                target = module_for_import(modules, self.source_root, path, imported.source + separator + imported.name)
                name = attribute
            else:
                target = module_for_import(modules, self.source_root, path, imported.source)
                name = attribute or imported.name
            if target is None:
                return None
        receiver = target.facts["receivers"].get(name)
        return (target, name) if receiver is not None and receiver[0] == "APIRouter" else None

    @staticmethod
    def _routes(
        module: _Module, receiver: str, prefix: str, application: str,
        registration: KnowledgeDocument, line: int,
        routes: dict[str, list[RegisteredRoute]], relations: dict[str, list[SemanticRelationEvidence]],
        *, before_line: int | None = None,
    ) -> None:
        _, router_prefix, receiver_line = module.facts["receivers"][receiver]
        if router_prefix is None:
            return
        for data in module.facts["routes"]:
            fact = RouteEvidence.from_mapping(data)
            if (
                fact.line is None or fact.line <= receiver_line or fact.http_method is None
                or not (fact.mechanism or "").startswith(f"@{receiver}.")
                # An inclusion copies the routes registered at that point in the module.
                or (before_line is not None and fact.line >= before_line)
            ):
                continue
            path = prefix + router_prefix + fact.path
            if not valid_route_path(path):
                continue
            handler = _unique_symbol(module.documents, kind="function", line=fact.line)
            if handler is None:
                continue
            document, symbol = handler
            assert symbol.identity is not None
            route = RegisteredRoute(
                fact.http_method, path, f"{registration.path}:{application}", symbol.identity.key,
                fact.line, registration.id, registration.source_ref,
                registration.provenance.source_checksum, line,
            )
            routes[document.id].append(route)
            relations[document.id].append(_relation(
                "handled_by", symbol.qualified_name or symbol.name, _ROUTE_BASIS,
                route.identity(document.repository), handler, fact.line,
            ))


def _enrich_resolved(
    document: KnowledgeDocument, routes: list[RegisteredRoute], tables: list[MappedTable],
    relations: list[SemanticRelationEvidence], collisions: set[str],
) -> KnowledgeDocument:
    evidence = document.evidence
    semantic = tuple(item for item in evidence.semantic if item.schema_id != _MODULE_FACTS)
    if not routes and not tables and not relations and semantic == evidence.semantic:
        return document
    route_evidence = tuple(
        (replace(route, resolution="ambiguous") if route.identity(document.repository) in collisions
         else route).to_envelope()
        for route in routes
    )
    observations = tuple(
        replace(relation, resolution="ambiguous", target_identity=None)
        if relation.kind == "handled_by" and relation.source_identity in collisions else relation
        for relation in relations
    )
    return replace(document, evidence=replace(
        evidence,
        semantic=tuple(dict.fromkeys((
            *semantic, *route_evidence, *(table.to_envelope() for table in tables),
        ))),
        relations=replace(evidence.relations, semantic=tuple(dict.fromkeys((
            *evidence.relations.semantic, *observations,
        )))),
    ))


def _route_collisions(routes: dict[str, list[RegisteredRoute]], repository: str) -> set[str]:
    by_operation: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for local in routes.values():
        for route in local:
            by_operation[route.application, route.method, route.path].add(route.identity(repository))
    return {identity for group in by_operation.values() if len(group) > 1 for identity in group}
