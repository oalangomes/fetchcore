"""Acquisition composition, provenance and non-regression for the optional producer."""

from pathlib import Path
import os

import pytest

from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.knowledge.graph_projection import project_graph
from fetchcore.knowledge.semantic_digest import semantic_corpus_digest_v1
from fetchcore.repository.extractors.typescript_service import TypeScriptRelationResolver
from fetchcore.retrieval.contracts import KnowledgeSearchError

_REPOSITORY = "local/example"


def _workspace(root: Path) -> None:
    (root / "service.js").write_text(
        "export function run() {}\n"
        "const service = {\n"
        "  run() { return 1; },\n"
        "};\n"
        "export default service;\n",
    )
    (root / "direct.js").write_text("export function direct() {}\n")
    (root / "caller.js").write_text(
        'import service from "./service.js";\n'
        'import { direct } from "./direct.js";\n'
        'import { other } from "unavailable";\n'
        "export function start() {\n"
        '  const label = "😀";\n'
        "  service.run();\n"
        "  direct();\n"
        "  other.run();\n"
        "}\n",
    )


def _runtime(root: Path):
    return prepare_repository_index_runtime(
        root, repository=_REPOSITORY, branch="master", revision="pinned",
    )


def test_authorization_does_not_consult_project_config(tmp_path, monkeypatch):
    _workspace(tmp_path)
    (tmp_path / "tsconfig.json").write_text('{"compilerOptions":{"allowJs":true}}')
    monkeypatch.delenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", raising=False)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", str(tmp_path / "missing.js"))
    baseline = _runtime(tmp_path)
    assert not any("typescript" in key for key, _ in baseline.active_knowledge_packs)

    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    with pytest.raises(KnowledgeSearchError) as error:
        _runtime(tmp_path)
    assert error.value.category == "semantic_producer_unavailable"


def test_invalid_producer_output_fails_closed(tmp_path, monkeypatch):
    _workspace(tmp_path)
    baseline = _runtime(tmp_path)
    resolver = TypeScriptRelationResolver(tmp_path, tmp_path, "test", "test", "test")
    baseline.indexer.corpus_resolvers = (resolver,)
    monkeypatch.setattr(TypeScriptRelationResolver, "_acquire", lambda *args: [{
        "path": "caller.js", "checksum": "wrong", "span": [5, 2, 5, 13],
        "expression": "service.run", "kind": "calls", "resolution": "unresolved",
    }])
    with pytest.raises(KnowledgeSearchError) as error:
        baseline.indexer.index(tmp_path)
    assert error.value.category == "semantic_producer_invalid"


@pytest.fixture
def compiler() -> str:
    path = os.environ.get("FETCHCORE_TEST_TYPESCRIPT_COMPILER")
    if not path:
        if os.environ.get("FETCHCORE_REQUIRE_TYPESCRIPT_TESTS") == "1":
            pytest.fail("required TypeScript producer has no compiler")
        pytest.skip("set FETCHCORE_TEST_TYPESCRIPT_COMPILER to an installed compiler")
    return path


def test_member_resolution_preserves_direct_calls_and_replays_dependencies(tmp_path, monkeypatch, compiler):
    _workspace(tmp_path)
    monkeypatch.delenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", raising=False)
    baseline = _runtime(tmp_path)
    baseline_result = baseline.indexer.index(tmp_path)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    runtime = _runtime(tmp_path)
    assert runtime.fingerprint != baseline.fingerprint
    assert runtime.fingerprint == _runtime(tmp_path).fingerprint
    old = runtime.indexer.index(tmp_path)
    assert runtime.indexer.requires_full_scan_for_paths(("service.js",))
    edges = project_graph(old.documents, generation="test", indexing_fingerprint=runtime.fingerprint)
    assert edges.semantic_corpus_digest == semantic_corpus_digest_v1(old.documents)
    by_id = {doc.id: doc for doc in old.documents}
    exact = {
        (
            edge.line, symbol.qualified_name,
        )
        for edge in edges.edges for symbol in by_id[edge.target_document_id].evidence.declarations
        if edge.relation_kind == "calls" and symbol.identity
        and symbol.identity.key == edge.target_identity and edge.source_ref.endswith("/caller.js")
    }
    assert exact == {(6, "service.service.run"), (7, "direct.direct")}
    assert any(
        fact.payload()["resolution"] == "unresolved"
        for doc in old.documents for fact in doc.evidence.semantic if fact.namespace == "typescript"
    )
    (tmp_path / "service.js").write_text(
        'export function run() {}\nconst service = { stop() {} };\nexport default service;\n',
    )
    changed = runtime.indexer.index(tmp_path, previous_documents=old.documents)
    rebuilt = runtime.indexer.index(tmp_path)
    assert semantic_corpus_digest_v1(changed.documents) == semantic_corpus_digest_v1(rebuilt.documents)
    assert any(item.document.path == "caller.js" for item in changed.changes.updated)
    assert not any(
        rel.evidence_basis == "typescript-language-service"
        for doc in changed.documents for rel in doc.evidence.relations.semantic
    )
    assert all(
        (doc.id, doc.checksum) in {(value.id, value.checksum) for value in old.documents}
        for doc in baseline_result.documents
    )


def test_express_map_binds_independent_declaration_mounts_and_handler(tmp_path, monkeypatch, compiler):
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    (tmp_path / "application.js").write_text(
        'import express from "express";\n'
        'import api from "./api.js";\n'
        'const app = express();\n'
        'app.use("/api", api);\n',
    )
    (tmp_path / "api.js").write_text(
        'import express from "express";\n'
        'import records from "./records.js";\n'
        'const api = express.Router();\n'
        'api.use("/v1", records);\n'
        'export default api;\n',
    )
    (tmp_path / "records.js").write_text(
        'import express from "express";\n'
        'import handler from "./handler.js";\n'
        'const router = express.Router();\n'
        'router.post("/records", middleware, handler.create);\n'
        'router.get(prefix + "/dynamic", handler.create);\n'
        'export default router;\n',
    )
    (tmp_path / "handler.js").write_text(
        "const handler = {\n  create() { return 1; }\n};\nexport default handler;\n",
    )
    from fetchcore.repository.route_entities import registered_routes, route_proofs_match

    runtime = _runtime(tmp_path)
    result = runtime.indexer.index(tmp_path)
    (source, route), = [
        (doc, route) for doc in result.documents for route in registered_routes(doc)
    ]
    assert (route.method, route.path) == ("POST", "/api/v1/records")
    by_id = {doc.id: doc for doc in result.documents}
    assert source.path == "records.js"
    assert [by_id[anchor.document_id].path for anchor in route.external_anchors] == [
        "application.js", "api.js", "handler.js",
    ]
    assert route_proofs_match(route, by_id)
    projection = project_graph(result.documents, generation="test", indexing_fingerprint=runtime.fingerprint)
    edge, = [edge for edge in projection.edges if edge.relation_kind == "handled_by"]
    assert by_id[edge.target_document_id].path == "handler.js"
    assert edge.line == 4

    (tmp_path / "application.js").write_text(
        'import express from "express";\n'
        'import api from "./api.js";\n'
        'const app = express();\n'
        'app.use(process.env.API_ROOT, api);\n',
    )
    result = runtime.indexer.index(tmp_path)
    (source, relative), = [
        (doc, route) for doc in result.documents for route in registered_routes(doc)
    ]
    from fetchcore.application.graph_navigation import RouteSelector

    assert relative.scope == "router"
    assert relative.path == "/v1/records"
    assert not RouteSelector("POST", relative.path).matches(relative, source)
    assert RouteSelector("POST", relative.path, application=relative.application).matches(
        relative, source,
    )


def test_mongoose_explicit_collection_and_shadowed_model_without_express(tmp_path, monkeypatch, compiler):
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    (tmp_path / "model.js").write_text(
        'import mongoose from "mongoose";\n'
        'const schema = new mongoose.Schema({}, { collection: "records" });\n'
        'export const Record = mongoose.model("Record", schema);\n'
        'export default Record;\n',
    )
    (tmp_path / "writer.js").write_text(
        'import { Record } from "./model.js";\n'
        'export function persist(input) {\n'
        '  return Record.create(input);\n'
        '}\n'
        'export function shadowed(Record) {\n'
        '  return Record.create({});\n'
        '}\n',
    )
    runtime = _runtime(tmp_path)
    result = runtime.indexer.index(tmp_path)
    graph = project_graph(result.documents, generation="test", indexing_fingerprint=runtime.fingerprint)
    model_use, = [edge for edge in graph.edges if edge.relation_kind == "uses_model"]
    collection, = [edge for edge in graph.edges if edge.relation_kind == "mapped_to"]
    assert model_use.line == 3
    assert model_use.target_identity == collection.source_identity
    assert collection.target_identity.startswith("collection:v1:")
    assert collection.target_text == "records"
    assert any(
        edge.relation_kind == "imports" and edge.target_path == "model.js"
        and edge.evidence_basis == "import-path-and-declaration"
        for edge in graph.edges
    )

    (tmp_path / "model.js").write_text(
        'import mongoose from "mongoose";\n'
        'const schema = new mongoose.Schema({});\n'
        'export const Record = mongoose.model("Record", schema);\n'
        'export default Record;\n',
    )
    result = runtime.indexer.index(tmp_path)
    graph = project_graph(result.documents, generation="test", indexing_fingerprint=runtime.fingerprint)
    assert any(edge.relation_kind == "uses_model" for edge in graph.edges)
    assert not any(edge.relation_kind == "mapped_to" for edge in graph.edges)
    assert any(
        evidence.payload()["collection_resolution"] == "unresolved"
        for doc in result.documents for evidence in doc.evidence.semantic
        if evidence.kind == "model_declaration"
    )


def _graph(root: Path):
    runtime = _runtime(root)
    result = runtime.indexer.index(root)
    return result, project_graph(
        result.documents, generation="test", indexing_fingerprint=runtime.fingerprint,
    )


@pytest.mark.parametrize("mutation", [
    "service.run = replacement;",
    "if (enabled) { const alias = service; alias[method] = replacement; }",
    'Object.defineProperty(service, "run", { value: replacement });',
    'delete service["run"];',
])
def test_member_definition_is_inconclusive_after_admitted_mutation(
    tmp_path, monkeypatch, compiler, mutation,
):
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    _workspace(tmp_path)
    (tmp_path / "write.js").write_text(
        'import service from "./service.js";\n'
        'function replacement() {}\n' + mutation + "\n",
    )
    result, graph = _graph(tmp_path)
    assert not any(edge.target_text == "service.run" for edge in graph.edges)
    fact, = [
        item.payload() for doc in result.documents if doc.path == "caller.js"
        for item in doc.evidence.semantic if item.namespace == "typescript"
        and item.payload()["expression"] == "service.run"
    ]
    assert (fact["resolution"], fact["target"], fact["receiver"]) == ("unresolved", None, None)
    assert fact["reason"] == "observed_mutation"
    assert any(edge.relation_kind == "calls" and edge.target_path == "direct.js" for edge in graph.edges)


def test_homonym_mutation_and_union_have_distinct_outcomes(tmp_path, monkeypatch, compiler):
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    _workspace(tmp_path)
    (tmp_path / "other.ts").write_text(
        'import service from "./service.js";\n'
        'function scratch() { const service = { run() {} }; service.run = () => {}; }\n'
        'class Left { run() {} }\nclass Right { run() {} }\n'
        'export function ambiguous(receiver: Left | Right) { receiver.run(); }\n'
    )
    result, graph = _graph(tmp_path)
    assert any(edge.target_text == "service.run" and edge.target_path == "service.js" for edge in graph.edges)
    assert not any(edge.target_text == "receiver.run" for edge in graph.edges)
    assert any(
        item.payload()["resolution"] == "ambiguous"
        for doc in result.documents for item in doc.evidence.semantic
        if item.namespace == "typescript" and item.payload()["expression"] == "receiver.run"
    )


@pytest.mark.parametrize(("registration", "mutation"), [
    ('app.get("/items", handler);', "if (enabled) { handler = replacement; }"),
    ('app.get("/items", handler);', 'if (enabled) { const alias = app; alias["get"] = replacement; }'),
    ('app.get("/items", handler);', 'Object.defineProperty(app, "get", { value: replacement });'),
    ('app.get(process.env.SUFFIX, handler);', ""),
    ('app.get("/items", handler); app.get("/items", replacement);', ""),
])
def test_express_rejects_replaced_handlers_and_nonunique_registrations(
    tmp_path, monkeypatch, compiler, registration, mutation,
):
    from fetchcore.repository.route_entities import registered_routes

    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    (tmp_path / "application.js").write_text(
        'import express from "express";\n'
        'const app = express();\n'
        'function handler() {}\nfunction replacement() {}\n'
        + mutation + "\n" + registration + "\n",
    )
    result, graph = _graph(tmp_path)
    assert not any(edge.relation_kind == "handled_by" for edge in graph.edges)
    if registration.count("app.get") == 2:
        routes = [route for doc in result.documents for route in registered_routes(doc)]
        assert len(routes) == 2 and {route.resolution for route in routes} == {"ambiguous"}


@pytest.mark.parametrize("configuration", [
    'if (enabled) { const alias = schema; alias.options.collection = process.env.DESTINATION; }',
    'if (enabled) { schema.set("collection", process.env.DESTINATION); }',
    'schema.plugin(dynamicPlugin);',
])
def test_mongoose_retains_model_but_excludes_dynamic_schema_mapping(
    tmp_path, monkeypatch, compiler, configuration,
):
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    (tmp_path / "model.js").write_text(
        'import mongoose from "mongoose";\n'
        'const schema = new mongoose.Schema({}, { collection: "reference" });\n'
        + configuration + '\nexport const Record = mongoose.model("Record", schema);\n',
    )
    result, graph = _graph(tmp_path)
    assert not any(edge.relation_kind == "mapped_to" for edge in graph.edges)
    assert any(
        item.payload()["collection_resolution"] == "unresolved"
        for doc in result.documents for item in doc.evidence.semantic if item.kind == "model_declaration"
    )


def test_model_method_replacement_and_duplicate_registration_do_not_invent_edges(
    tmp_path, monkeypatch, compiler,
):
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    for file, collection in (("model.js", "records"), ("other.js", "other")):
        (tmp_path / file).write_text(
            'import mongoose from "mongoose";\nconst schema = new mongoose.Schema({});\n'
            f'export const Record = mongoose.model("Record", schema, "{collection}");\n',
        )
    (tmp_path / "writer.js").write_text(
        'import { Record } from "./model.js";\n'
        'Reflect.set(Record, "create", replacement);\n'
        'export function persist(input) { return Record.create(input); }\n',
    )
    result, graph = _graph(tmp_path)
    assert not any(edge.relation_kind in {"uses_model", "mapped_to"} for edge in graph.edges)
    assert [
        item.payload()["collection_resolution"]
        for doc in result.documents for item in doc.evidence.semantic if item.kind == "model_declaration"
    ] == ["ambiguous", "ambiguous"]


def test_express_unresolved_handler_still_counts_as_competing_registration(
    tmp_path, monkeypatch, compiler,
):
    from fetchcore.repository.route_entities import registered_routes

    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    (tmp_path / "app.js").write_text(
        'import express from "express";\nconst app = express();\n'
        'function known() {}\n'
        'app.get("/items", known);\n'
        'app.get("/items", chooseHandler());\n',
    )
    result, graph = _graph(tmp_path)
    route, = [route for doc in result.documents for route in registered_routes(doc)]
    assert route.resolution == "ambiguous"
    assert not any(edge.relation_kind == "handled_by" for edge in graph.edges)


@pytest.mark.parametrize("shadow", [
    "", "function require(name) { return localFactory(name); }\n",
    "if (enabled) { var require = localFactory; }\n",
])
def test_commonjs_mongoose_requires_an_unshadowed_import(tmp_path, monkeypatch, compiler, shadow):
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    (tmp_path / "model.cjs").write_text(
        shadow + 'const mongoose = require("mongoose");\n'
        'const schema = new mongoose.Schema({}, { collection: "declared" });\n'
        'const Record = mongoose.model("Record", schema, "explicit_override");\n'
        'module.exports = Record;\n',
    )
    _, graph = _graph(tmp_path)
    mappings = [edge.target_text for edge in graph.edges if edge.relation_kind == "mapped_to"]
    assert mappings == ([] if shadow else ["explicit_override"])


def test_global_mongoose_plugin_can_change_schema_collection_but_not_explicit_argument(
    tmp_path, monkeypatch, compiler,
):
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_REPOSITORIES", _REPOSITORY)
    monkeypatch.setenv("FETCHCORE_TYPESCRIPT_COMPILER", compiler)
    (tmp_path / "setup.js").write_text(
        'import mongoose from "mongoose";\n'
        'mongoose.plugin(schema => schema.set("collection", process.env.TARGET));\n',
    )
    (tmp_path / "model.js").write_text(
        'import mongoose from "mongoose";\n'
        'const schema = new mongoose.Schema({}, { collection: "declared" });\n'
        'export const First = mongoose.model("First", schema);\n'
        'export const Second = mongoose.model("Second", schema, "override");\n',
    )
    result, graph = _graph(tmp_path)
    assert [edge.target_text for edge in graph.edges if edge.relation_kind == "mapped_to"] == ["override"]
    assert {
        item.payload()["name"]: item.payload()["collection_resolution"]
        for doc in result.documents for item in doc.evidence.semantic if item.kind == "model_declaration"
    } == {"First": "unresolved", "Second": "explicit"}
