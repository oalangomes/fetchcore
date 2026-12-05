"""Resolve static Express router declarations and their literal mounting chains."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import re
from typing import TYPE_CHECKING, ClassVar

from fetchcore.knowledge.evidence import SymbolEvidence
from fetchcore.repository.cross_file_relations import _import_path
from fetchcore.repository.extractors.languages.javascript_syntax import (
    JavascriptSyntax, smallest_covering_chunk,
)
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.repository.route_entities import (
    HTTP_METHODS, AnchoredRegisteredRoute, RouteSourceAnchor, valid_route_path,
)
from fetchcore.repository.safe_scan import SafeSource
from fetchcore.repository.semantic import SemanticRelationEvidence

if TYPE_CHECKING:
    from fetchcore.repository.extractors.languages.javascript_syntax import Node

_LITERAL_PATH = re.compile(r"(?:/[A-Za-z0-9_-]*|:[A-Za-z_][A-Za-z0-9_]*|[A-Za-z0-9_-])+")


@dataclass(frozen=True)
class _Argument:
    kind: str
    expression: str
    line: int
    column: int
    literal: str | None


@dataclass(frozen=True)
class _Call:
    receiver: str
    member: str
    callee: str
    arguments: tuple[_Argument, ...]
    line: int
    column: int
    end: int


@dataclass(frozen=True)
class _Module:
    path: str
    applications: frozenset[str]
    routers: frozenset[str]
    exports: dict[str, str]
    imports: dict[str, tuple[str, str]]
    calls: tuple[_Call, ...]


def _module(source: SafeSource) -> _Module | None:
    syntax = JavascriptSyntax(source)
    root = syntax.tree.root_node
    if root.has_error:
        return None
    imports: dict[str, tuple[str, str]] = {}
    assignments: dict[str, Node] = {}
    exports: dict[str, str] = {}
    calls: list[_Call] = []
    written = syntax.changed_bindings()
    for statement in root.named_children:
        if statement.type == "import_statement":
            package = syntax.literal(statement.child_by_field_name("source"))
            clause = next((node for node in statement.named_children if node.type == "import_clause"), None)
            if package is None or clause is None:
                continue
            for node in clause.named_children:
                if node.type == "identifier":
                    imports[syntax.text(node)] = package, "default"
                elif node.type == "named_imports":
                    for specifier in node.named_children:
                        name = syntax.text(specifier.child_by_field_name("name"))
                        alias = syntax.text(specifier.child_by_field_name("alias")) or name
                        if name:
                            imports[alias] = package, name
        declaration = statement
        if statement.type == "export_statement":
            default = statement.child_by_field_name("value")
            if default is not None and default.type == "identifier":
                exports["default"] = syntax.text(default)
            nested = statement.child_by_field_name("declaration")
            if nested is not None:
                declaration = nested
        if declaration.type == "lexical_declaration" and declaration.children[0].type == "const":
            for item in declaration.named_children:
                name_node = item.child_by_field_name("name")
                value = item.child_by_field_name("value")
                if name_node is None or name_node.type != "identifier" or value is None:
                    continue
                name = syntax.text(name_node)
                assignments[name] = value
                if declaration is not statement:
                    exports[name] = name
        if statement.type == "expression_statement" and len(statement.named_children) == 1:
            expression, = statement.named_children
            if expression.type == "call_expression":
                function = expression.child_by_field_name("function")
                member = syntax.member(function)
                args = expression.child_by_field_name("arguments")
                if member and args is not None and function is not None:
                    calls.append(_Call(
                        *member, syntax.text(function), tuple(
                            _Argument(
                                arg.type, syntax.text(arg), syntax.line(arg.start_byte),
                                syntax.utf16_column(arg.start_byte), syntax.literal(arg),
                            )
                            for arg in args.named_children if arg.type != "comment"
                        ),
                        syntax.line(function.start_byte), syntax.utf16_column(function.start_byte),
                        syntax.line(expression.end_byte - 1),
                    ))
    applications: set[str] = set()
    routers: set[str] = set()
    for name, value in assignments.items():
        if value.type != "call_expression" or name in written:
            continue
        factory = value.child_by_field_name("function")
        member = syntax.member(factory)
        if (syntax.text(factory) not in written
                and imports.get(syntax.text(factory)) == ("express", "default")):
            applications.add(name)
        elif ((syntax.text(factory) not in written
               and imports.get(syntax.text(factory)) == ("express", "Router"))
              or (member is not None and member[0] not in written and member[1] == "Router"
                  and imports.get(member[0]) == ("express", "default"))):
            routers.add(name)
    if not applications and not routers:
        return None
    return _Module(source.relative, frozenset(applications), frozenset(routers), exports, imports,
                   tuple(call for call in calls if call.receiver in applications | routers))


def _registered_path(prefix: str, local: str) -> str:
    return (prefix.rstrip("/") + local) if local != "/" else (prefix or "/")


def _static_path(argument: _Argument) -> str | None:
    value = argument.literal
    if value is not None and valid_route_path(value) and _LITERAL_PATH.fullmatch(value):
        return value
    return None


def _handler(
    module: _Module, call: _Call, documents: dict[str, list[KnowledgeDocument]],
    by_id: dict[str, KnowledgeDocument],
) -> tuple[KnowledgeDocument, SymbolEvidence] | None:
    callback = call.arguments[-1]
    expression = callback.expression
    chunks = documents[module.path]
    if callback.kind not in {"member_expression", "identifier"}:
        return None
    facts = [
        fact.payload() for doc in chunks for fact in doc.evidence.semantic
        if fact.namespace == "typescript" and fact.kind == "definition"
        and fact.payload().get("kind") == "references"
        and fact.payload().get("expression") == expression
        and _starts_at(fact.payload().get("source"), callback.line, callback.column)
    ]
    if len(facts) != 1 or facts[0].get("resolution") != "exact-unique":
        return None
    matches = {
        (rel.target_identity, rel.target_document_id)
        for doc in chunks for rel in doc.evidence.relations.semantic
        if rel.kind == "references" and rel.resolution == "exact-unique"
        and rel.target == expression and rel.line == callback.line
    }
    if len(matches) != 1:
        return None
    identity, target_id = next(iter(matches))
    if target_id is None or target_id not in by_id:
        return None
    target = by_id[target_id]
    symbol = next((item for item in target.evidence.declarations
                   if item.identity is not None and item.identity.key == identity), None)
    return (target, symbol) if symbol is not None else None


def _stable_receiver(chunks: list[KnowledgeDocument], call: _Call) -> bool:
    evidence = []
    for doc in chunks:
        for fact in doc.evidence.semantic:
            if fact.namespace != "typescript" or fact.kind != "definition":
                continue
            payload = fact.payload()
            if (payload.get("kind") == "calls" and payload.get("expression") == call.callee
                    and _starts_at(payload.get("source"), call.line, call.column)):
                evidence.append(payload.get("receiver"))
    return len(evidence) == 1 and isinstance(evidence[0], dict)


def _starts_at(source: object, line: int, column: int) -> bool:
    span = source.get("span") if isinstance(source, dict) else None
    return isinstance(span, list) and span[:2] == [line, column]


@dataclass(frozen=True)
class _Mount:
    router: tuple[str, str]
    prefix: str
    anchor: RouteSourceAnchor


@dataclass(frozen=True)
class ExpressRouteResolver:
    """Compose statically registered routes using canonical handler references."""

    indexing_contract_id: ClassVar[str] = "fetchcore.express-registration"
    indexing_contract_version: str

    def resolve(self, documents: tuple[KnowledgeDocument, ...]) -> tuple[KnowledgeDocument, ...]:
        raise ValueError("Express route resolution requires admitted sources")

    def resolve_admitted(
        self, documents: tuple[KnowledgeDocument, ...], sources: tuple[SafeSource, ...],
    ) -> tuple[KnowledgeDocument, ...]:
        by_path: dict[str, list[KnowledgeDocument]] = defaultdict(list)
        for doc in documents:
            if doc.language in {"javascript", "typescript"}:
                by_path[doc.path].append(doc)
        modules = {}
        for admitted in sources:
            if admitted.relative in by_path and "express" in admitted.content:
                module = _module(admitted)
                if module is not None:
                    chunks = by_path[admitted.relative]
                    modules[admitted.relative] = replace(
                        module, calls=tuple(call for call in module.calls if _stable_receiver(chunks, call)),
                    )
        mounts: dict[tuple[str, str], list[_Mount]] = defaultdict(list)
        for module in modules.values():
            chunks = by_path[module.path]
            for call in module.calls:
                if call.member != "use" or len(call.arguments) not in {1, 2}:
                    continue
                prefix = "" if len(call.arguments) == 1 else _static_path(call.arguments[0])
                used = call.arguments[-1]
                name = used.expression
                if prefix is None or used.kind != "identifier":
                    continue
                imported = module.imports.get(name)
                target_module = module
                if imported is not None:
                    specifier, exported = imported
                    path = _import_path(chunks[0], specifier, by_path)
                    if path is None or path not in modules:
                        continue
                    target_module = modules[path]
                    name = target_module.exports.get(exported, "")
                match = smallest_covering_chunk(chunks, call.line, call.end)
                if name in target_module.routers and match is not None:
                    mounts[(module.path, call.receiver)].append(_Mount(
                        (target_module.path, name), prefix,
                        RouteSourceAnchor.from_document(match, call.line, call.end),
                    ))

        by_id = {doc.id: doc for doc in documents}
        routes: dict[tuple[str, str, str], list[tuple[str, AnchoredRegisteredRoute]]] = defaultdict(list)
        claims: Counter[tuple[str, str, str]] = Counter()
        mounted_routers = {mount.router for entries in mounts.values() for mount in entries}
        for module in modules.values():
            roots = [(app, "application") for app in sorted(module.applications)]
            roots.extend(
                (router, "router") for router in sorted(module.routers)
                if (module.path, router) not in mounted_routers
            )
            for root, scope in roots:
                application = f"{by_path[module.path][0].source_ref}#{root}"
                stack: list[tuple[
                    tuple[str, str], str, tuple[RouteSourceAnchor, ...], frozenset[tuple[str, str]]
                ]] = [((module.path, root), "", (), frozenset())]
                visited = 0
                while stack and visited < 2048:
                    key, prefix, anchors, ancestors = stack.pop()
                    if key in ancestors or len(anchors) >= 16:
                        continue
                    visited += 1
                    for mount in mounts[key]:
                        stack.append((mount.router, _registered_path(prefix, mount.prefix),
                                      (*anchors, mount.anchor), ancestors | {key}))
                    for call in modules[key[0]].calls:
                        method = call.member.upper()
                        if call.receiver != key[1] or method not in HTTP_METHODS or len(call.arguments) < 2:
                            continue
                        local = _static_path(call.arguments[0])
                        if local is None:
                            continue
                        path = _registered_path(prefix, local)
                        if not valid_route_path(path):
                            continue
                        claims[(application, method, path)] += 1
                        route_doc = smallest_covering_chunk(by_path[key[0]], call.line, call.end)
                        target = _handler(modules[key[0]], call, by_path, by_id)
                        if route_doc is None or target is None:
                            continue
                        target_doc, symbol = target
                        assert symbol.identity is not None
                        route = AnchoredRegisteredRoute(
                            method, path, application, symbol.identity.key,
                            RouteSourceAnchor.from_document(route_doc, call.line, call.end),
                            anchors,
                            RouteSourceAnchor.from_document(
                                target_doc, symbol.line_start, symbol.line_end,
                            ),
                            scope=scope,
                        )
                        routes[(application, method, path)].append((route_doc.id, route))
                if stack:
                    raise ValueError("Express registration exceeded the static mount budget")

        changed: dict[str, KnowledgeDocument] = {}
        for operation, entries in routes.items():
            for source_id, route in entries:
                source = changed.get(source_id, by_id[source_id])
                evidence = source.evidence
                if claims[operation] > 1:
                    route = replace(route, resolution="ambiguous")
                else:
                    target_doc = by_id[route.handler_source.document_id]
                    edge = SemanticRelationEvidence(
                        "handled_by", route.handler, "exact-unique", "express-static-registration",
                        target_doc.id, target_doc.source_ref, target_doc.path,
                        route.identity(source.repository), route.handler, route.decorator_line,
                    )
                    evidence = replace(evidence, relations=replace(
                        evidence.relations, semantic=(*evidence.relations.semantic, edge),
                    ))
                changed[source_id] = replace(source, evidence=replace(
                    evidence, semantic=(*evidence.semantic, route.to_envelope()),
                ))
        return tuple(changed.get(doc.id, doc) for doc in documents)
