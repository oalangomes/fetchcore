"""Acquire bounded Mongoose model and logical collection declarations."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import re
from typing import TYPE_CHECKING, ClassVar

from fetchcore.knowledge.evidence import SymbolEvidence
from fetchcore.knowledge.structure import DeclarationIdentity
from fetchcore.repository.cross_file_relations import _import_path
from fetchcore.repository.extractors.languages.javascript_syntax import (
    JavascriptSyntax, smallest_covering_chunk,
)
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.repository.safe_scan import SafeSource
from fetchcore.repository.semantic import SemanticEvidenceEnvelope, SemanticRelationEvidence
from fetchcore.repository.table_entities import MappedCollection

if TYPE_CHECKING:
    from fetchcore.repository.extractors.languages.javascript_syntax import Node

_OPERATIONS = frozenset({
    "aggregate", "countDocuments", "create", "deleteMany", "deleteOne", "exists",
    "find", "findById", "findByIdAndDelete", "findByIdAndUpdate", "findOne",
    "findOneAndDelete", "findOneAndUpdate", "insertMany", "replaceOne", "updateMany", "updateOne",
})


def _arguments(expression: Node) -> tuple[Node, ...]:
    args = expression.child_by_field_name("arguments")
    return tuple(arg for arg in args.named_children if arg.type != "comment") if args else ()


def _schema_collection(syntax: JavascriptSyntax, schema: Node) -> str | None:
    args = _arguments(schema)
    if len(args) != 2 or args[1].type != "object":
        return None
    keys = args[1].named_children
    if any(
        item.type != "comment" and (
            item.type != "pair" or (key := item.child_by_field_name("key")) is None
            or key.type not in {"property_identifier", "string", "number"}
        )
        for item in keys
    ):
        return None
    values = [
        syntax.literal(item.child_by_field_name("value")) for item in keys
        if (syntax.text(item.child_by_field_name("key")) == "collection"
            or syntax.literal(item.child_by_field_name("key")) == "collection")
    ]
    return values[0] if len(values) == 1 else None


def _commonjs_require(syntax: JavascriptSyntax, root: Node, writes: set[str]) -> bool:
    if "require" in writes:
        return False
    if any(node.type in {"import_statement", "export_statement"} for node in root.named_children):
        return False
    nodes = list(root.named_children)
    while nodes:
        node = nodes.pop()
        nodes.extend(node.named_children)
        if node.type in {"lexical_declaration", "variable_declaration"}:
            bindings = [item.child_by_field_name("name") for item in node.named_children]
        elif node.type in {"function_declaration", "generator_function_declaration", "class_declaration"}:
            bindings = [node.child_by_field_name("name")]
        else:
            continue
        if any(re.search(r"\brequire\b", syntax.text(name)) for name in bindings):
            return False
    return True


@dataclass(frozen=True)
class _Model:
    name: str
    binding: str
    exports: tuple[str, ...]
    declaration_line: int
    declaration_end: int
    schema_line: int
    collection: str | None
    collection_from_schema: bool


def _models(source: SafeSource) -> tuple[tuple[_Model, ...], bool]:
    syntax = JavascriptSyntax(source)
    root = syntax.tree.root_node
    if root.has_error:
        return (), False
    mongoose: set[str] = set()
    schema_factories: set[str] = set()
    factories: set[str] = set()
    variables: dict[str, Node] = {}
    exported: dict[str, str] = {}
    default_factory: Node | None = None
    writes = syntax.changed_bindings()
    configured = syntax.changed_bindings(frozenset({"set", "setOption", "plugin"}))
    commonjs = _commonjs_require(syntax, root, writes)
    for item in root.named_children:
        if item.type == "import_statement" and syntax.literal(item.child_by_field_name("source")) == "mongoose":
            clause = next((part for part in item.named_children if part.type == "import_clause"), None)
            if clause is not None:
                for part in clause.named_children:
                    if part.type == "identifier":
                        mongoose.add(syntax.text(part))
                    elif part.type == "named_imports":
                        for specifier in part.named_children:
                            name = syntax.text(specifier.child_by_field_name("name"))
                            alias = syntax.text(specifier.child_by_field_name("alias")) or name
                            if name == "Schema":
                                schema_factories.add(alias)
                            if name == "model":
                                factories.add(alias)
        declaration = item
        if item.type == "export_statement":
            value = item.child_by_field_name("value")
            if value and value.type == "identifier":
                exported["default"] = syntax.text(value)
            elif value and value.type == "call_expression":
                default_factory = value
            declaration = item.child_by_field_name("declaration") or item
        if declaration.type == "lexical_declaration" and declaration.children[0].type == "const":
            for entry in declaration.named_children:
                binding_node = entry.child_by_field_name("name")
                value = entry.child_by_field_name("value")
                if binding_node and binding_node.type == "identifier" and value:
                    variables[syntax.text(binding_node)] = value
                    if declaration is not item:
                        exported[syntax.text(binding_node)] = syntax.text(binding_node)
    if commonjs:
        for name, value in variables.items():
            if (value.type == "call_expression"
                    and syntax.text(value.child_by_field_name("function")) == "require"):
                args = _arguments(value)
                if len(args) == 1 and syntax.literal(args[0]) == "mongoose":
                    mongoose.add(name)
    plugin_configuration = bool(
        mongoose & syntax.changed_bindings(frozenset({"plugin"}))
    ) if "plugin" in source.content else False
    mongoose -= writes
    factories -= writes
    schema_factories -= writes
    schema_factories.update(
        name for name, value in variables.items()
        if (member := syntax.member(value)) is not None
        and member[0] in mongoose and member[1] == "Schema"
    )
    calls = list(variables.items())
    if default_factory is not None:
        calls.append(("", default_factory))
    models = []
    for binding, call in calls:
        if call.type != "call_expression":
            continue
        function = call.child_by_field_name("function")
        member = syntax.member(function)
        if syntax.text(function) not in factories and not (
            member is not None and member[0] in mongoose and member[1] == "model"
        ):
            continue
        args = _arguments(call)
        if len(args) not in {2, 3}:
            continue
        model_name = syntax.literal(args[0])
        if not model_name or len(model_name) > 256:
            continue
        schema_name = syntax.text(args[1]) if args[1].type == "identifier" else ""
        schema = variables.get(schema_name) if schema_name else args[1]
        if schema is None or schema.type != "new_expression" or schema.start_byte >= call.end_byte:
            continue
        ctor = schema.child_by_field_name("constructor")
        member = syntax.member(ctor)
        if syntax.text(ctor) not in schema_factories and not (
            member and member[0] in mongoose and member[1] == "Schema"
        ):
            continue
        collection = syntax.literal(args[2]) if len(args) == 3 else _schema_collection(syntax, schema)
        if binding in writes or mongoose & configured or (len(args) == 2 and schema_name in configured):
            collection = None
        exports = tuple(name for name, local in exported.items() if local == binding)
        models.append(_Model(
            model_name, binding or model_name, exports if binding else ("default",),
            syntax.line(call.start_byte), syntax.line(call.end_byte - 1),
            syntax.line(schema.start_byte), collection, len(args) == 2,
        ))
    return tuple(models), plugin_configuration


@dataclass(frozen=True)
class MongooseModelResolver:
    """Resolve model uses by import binding and acquire explicit storage mappings."""

    indexing_contract_id: ClassVar[str] = "fetchcore.mongoose-model"
    indexing_contract_version: str

    def resolve(self, documents: tuple[KnowledgeDocument, ...]) -> tuple[KnowledgeDocument, ...]:
        raise ValueError("Mongoose model resolution requires admitted sources")

    def resolve_admitted(
        self, documents: tuple[KnowledgeDocument, ...], sources: tuple[SafeSource, ...],
    ) -> tuple[KnowledgeDocument, ...]:
        by_path: dict[str, list[KnowledgeDocument]] = defaultdict(list)
        for doc in documents:
            if doc.language in {"javascript", "typescript"}:
                by_path[doc.path].append(doc)
        changed: dict[str, KnowledgeDocument] = {}
        exported: dict[tuple[str, str], list[tuple[str, SymbolEvidence]]] = defaultdict(list)
        files = {
            source.relative: _models(source) for source in sources
            if source.relative in by_path and "mongoose" in source.content
        }
        models_by_path = {path: models for path, (models, _) in files.items()}
        global_plugin = any(configured for _, configured in files.values())
        model_names = Counter(model.name for models in models_by_path.values() for model in models)
        for source_path, models in models_by_path.items():
            chunks = by_path[source_path]
            for model in models:
                if sum(item.binding == model.binding for item in models) != 1:
                    continue
                model_doc = smallest_covering_chunk(chunks, model.declaration_line, model.declaration_end)
                schema = smallest_covering_chunk(chunks, model.schema_line, model.schema_line)
                if model_doc is None or schema is None:
                    continue
                doc = changed.get(model_doc.id, model_doc)
                identity = DeclarationIdentity(
                    doc.repository, doc.path, doc.language, "model", model.binding,
                )
                symbol = SymbolEvidence(
                    model.binding, "model", model.declaration_line, model.declaration_end,
                    model.binding, identity=identity,
                )
                for export in model.exports:
                    exported[(source_path, export)].append((doc.id, symbol))
                has_explicit_collection = model.collection is not None and not (
                    model.collection_from_schema and global_plugin
                )
                collection_resolution = (
                    "ambiguous" if model_names[model.name] != 1 else
                    "explicit" if has_explicit_collection else "unresolved"
                )
                evidence = doc.evidence
                facts = [SemanticEvidenceEnvelope.from_payload(
                    namespace="mongoose", kind="model_declaration", version="1",
                    payload={
                        "name": model.name, "model": identity.key,
                        "line": model.declaration_line,
                        "schema_source_ref": schema.source_ref,
                        "schema_checksum": schema.provenance.source_checksum,
                        "schema_line": model.schema_line,
                        "collection_resolution": collection_resolution,
                    },
                )]
                relations = evidence.relations
                if model.collection is not None and collection_resolution == "explicit":
                    mapping = MappedCollection(
                        model.collection, identity.key, model.declaration_line,
                        schema.id, schema.source_ref, schema.provenance.source_checksum, model.schema_line,
                    )
                    facts.append(mapping.to_envelope())
                    relations = replace(relations, semantic=(*relations.semantic, SemanticRelationEvidence(
                        "mapped_to", mapping.name, "exact-unique", "mongoose-explicit-collection",
                        doc.id, doc.source_ref, doc.path, identity.key,
                        mapping.identity(doc.repository), mapping.line,
                    )))
                changed[doc.id] = replace(doc, evidence=replace(
                    evidence, declarations=(*evidence.declarations, symbol),
                    semantic=(*evidence.semantic, *facts), relations=relations,
                ))

        for original in documents:
            if original.path not in by_path:
                continue
            doc = changed.get(original.id, original)
            uses = []
            for call in doc.evidence.relations.calls:
                if call.resolution != "import_binding" or call.source is None:
                    continue
                receiver, _, method = call.callee.partition(".")
                if method not in _OPERATIONS:
                    continue
                path = _import_path(doc, call.source, by_path)
                if path is None:
                    continue
                bindings = {
                    "default" if item.kind == "default" else item.name
                    for item in doc.evidence.structure.imports if item.source == call.source
                    and (item.alias or item.name) == receiver and item.kind in {"default", "named"}
                }
                if len(bindings) != 1:
                    continue
                matches = exported[(path, next(iter(bindings)))]
                if len(matches) != 1:
                    continue
                target_id, symbol = matches[0]
                target = changed[target_id]
                assert symbol.identity is not None
                owner = _proven_owner(doc, call.callee, call.line, target, symbol)
                if owner is None:
                    continue
                uses.append(SemanticRelationEvidence(
                    "uses_model", call.callee, "exact-unique", "mongoose-imported-model",
                    target.id, target.source_ref, target.path, owner,
                    symbol.identity.key, call.line,
                ))
            if uses:
                evidence = doc.evidence
                changed[doc.id] = replace(doc, evidence=replace(evidence, relations=replace(
                    evidence.relations, semantic=tuple(dict.fromkeys((*evidence.relations.semantic, *uses))),
                )))
        return tuple(changed.get(doc.id, doc) for doc in documents)


def _proven_owner(
    source: KnowledgeDocument, callee: str, line: int | None,
    target: KnowledgeDocument, symbol: SymbolEvidence,
) -> str | None:
    proofs = []
    for evidence in source.evidence.semantic:
        if evidence.namespace != "typescript" or evidence.kind != "definition":
            continue
        payload = evidence.payload()
        anchor = payload.get("source")
        source_span = anchor.get("span") if isinstance(anchor, dict) else None
        if (payload.get("kind") != "calls" or payload.get("expression") != callee
                or not isinstance(source_span, list) or not source_span or source_span[0] != line):
            continue
        proofs.append(payload)
    if len(proofs) != 1:
        return None
    (proof,) = proofs
    receiver = proof.get("receiver")
    owner = proof.get("owner")
    if not isinstance(receiver, dict) or not isinstance(owner, str):
        return None
    span = receiver.get("span")
    if (
        receiver.get("source_ref") == target.source_ref
        and receiver.get("checksum") == target.provenance.source_checksum
        and isinstance(span, list) and len(span) == 4
        and type(span[0]) is int and type(span[2]) is int
        and span[0] <= symbol.line_start <= symbol.line_end <= span[2]
        and any(item.identity is not None and item.identity.key == owner
                for item in source.evidence.declarations)
    ):
        return owner
    return None
