"""Resolve a bounded subset of FastAPI registrations and Python receiver calls."""

from __future__ import annotations

import ast
import re
import tomllib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import TypedDict, cast

from fetchcore.knowledge.evidence import SymbolEvidence
from fetchcore.repository.cross_file_relations import _unique_owner
from fetchcore.repository.framework import (
    RouteEvidence, fastapi_route_evidence, python_binding_counts,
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


class _ModuleFacts(TypedDict):
    bindings: list[str]
    receivers: dict[str, tuple[str, str | None, int]]
    instances: dict[str, str]
    methods: dict[str, list[str]]
    routes: list[dict[str, object]]
    mounts: list[tuple[str, str, str, int]]
    declarative_bases: dict[str, int]
    table_models: list[tuple[str, str, str, int]]
    session_adds: list[tuple[str, str, str, int, int]]
    attribute_writes: dict[str, list[str]]


@dataclass(frozen=True)
class FastApiKnowledgePack:
    """Activate on a declared FastAPI dependency and an unambiguous source root."""

    source_root: str
    pack_id = "fetchcore.fastapi"
    version = "2"

    @classmethod
    def detect(cls, workspace: Path) -> FastApiKnowledgePack | None:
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
                r"^fastapi(?=\s|[\[<>=!~;@]|$)", item, re.IGNORECASE,
            )
            for item in dependencies
        ):
            return None
        if not isinstance(sources, list) or len(sources) != 1 or not isinstance(sources[0], str):
            return None
        root = PurePosixPath(sources[0])
        if root.is_absolute() or ".." in root.parts or "\\" in str(root):
            return None
        return cls(root.as_posix())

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
        declarative_bases: dict[str, int] = {}
        table_models: list[tuple[str, str, str, int]] = []
        session_adds: list[tuple[str, str, str, int, int]] = []
        sqlalchemy_factories = {
            item.alias or item.name for item in imports
            if item.source in {"sqlalchemy.orm", "sqlalchemy.ext.declarative"}
            and item.kind == "named" and item.name == "declarative_base"
        }
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name in stable:
                if members := _plain_methods(node):
                    methods[node.name] = members
                if table_model := _table_model(node):
                    table_models.append(table_model)
                session_adds.extend(_session_adds(node))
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
                if constructor in sqlalchemy_factories:
                    declarative_bases[target.id] = node.lineno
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
            "declarative_bases": declarative_bases,
            "table_models": table_models,
            "session_adds": session_adds,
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
        for path, module in modules.items():
            self._storage(modules, path, module, tables, relations)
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
                    target_module = self._module(modules, path, imported.source)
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

    def _storage(
        self, modules: dict[str, _Module], path: str, module: _Module,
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
                base_module = self._module(modules, path, imported.source)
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

    def _module(
        self, modules: dict[str, _Module], origin: str, imported: str,
    ) -> _Module | None:
        if imported.startswith("."):
            level = len(imported) - len(imported.lstrip("."))
            parts = PurePosixPath(origin).parent.parts
            if level > len(parts):
                return None
            base = PurePosixPath(*parts[:len(parts) - level + 1])
            imported = imported[level:]
        else:
            base = PurePosixPath(self.source_root)
        stem = base.joinpath(*imported.split("."))
        candidates = [modules[path] for path in (f"{stem}.py", str(stem / "__init__.py"))
                      if path in modules]
        return candidates[0] if len(candidates) == 1 else None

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
                target = self._module(modules, path, imported.source + separator + imported.name)
                name = attribute
            else:
                target = self._module(modules, path, imported.source)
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
