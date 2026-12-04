"""Regression coverage for the static FastAPI knowledge boundaries."""

from pathlib import Path

from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.knowledge.graph_projection import project_graph
from fetchcore.repository.route_entities import registered_routes


def test_registered_route_and_call_require_exact_source_bindings(tmp_path: Path) -> None:
    sources = {
        "pyproject.toml": '[project]\ndependencies = ["fastapi"]\n',
        "application.py": (
            'from fastapi import FastAPI as App\nfrom handlers import routes as router\n'
            'app = App()\napp.include_router(router, prefix="/API")\n'
        ),
        "handlers.py": (
            'from fastapi import APIRouter as Router\nfrom logic import worker as action\n'
            'routes = Router(prefix="/v1")\n@routes.post("/{item}/")\n'
            'def create(item):\n    return action.run(item)\n'
        ),
        "logic.py": (
            'class Worker:\n    def run(self, item):\n        return item\n'
            'class Homonym:\n    def run(self, item):\n        return None\n'
            'worker = Worker()\n'
        ),
    }
    for path, source in sources.items():
        (tmp_path / path).write_text(source)
    runtime = prepare_repository_index_runtime(
        tmp_path, repository="owner/repo", branch="fixture", revision="first",
    )
    indexed = runtime.indexer.index(tmp_path)
    graph = project_graph(indexed.documents, generation="g", indexing_fingerprint=runtime.fingerprint)
    route, = [
        route for document in indexed.documents for route in registered_routes(document)
    ]
    handler, = [edge for edge in graph.edges if edge.relation_kind == "handled_by"]
    delegation, = [edge for edge in graph.edges if edge.relation_kind == "calls"]
    assert route.path == "/API/v1/{item}/"
    assert route.application == "application.py:app"
    assert route.registration_line == 4
    assert handler.target_identity == delegation.source_identity
    assert delegation.target_path == "logic.py"
    assert delegation.target_identity == next(
        item.identity.key for document in indexed.documents for item in document.evidence.declarations
        if item.identity is not None and item.qualified_name == "logic.Worker.run"
    )

    (tmp_path / "logic.py").write_text(
        'class Homonym:\n    def run(self, item):\n        return None\nworker = external()\n',
    )
    changed = runtime.indexer.index(tmp_path, previous_documents=indexed.documents)
    clean = runtime.indexer.index(tmp_path)
    assert [doc.evidence for doc in changed.documents] == [doc.evidence for doc in clean.documents]
    assert not any(edge.relation_kind == "calls" for edge in project_graph(
        changed.documents, generation="g", indexing_fingerprint=runtime.fingerprint,
    ).edges)

    (tmp_path / "application.py").write_text(
        sources["application.py"].replace('prefix="/API"', 'prefix=dynamic()'),
    )
    unresolved = runtime.indexer.index(tmp_path)
    assert not any(registered_routes(document) for document in unresolved.documents)
    observed, = [item for document in unresolved.documents
                 for item in document.evidence.relations.semantic if item.kind == "route_declaration"]
    assert observed.target == "POST /{item}/"
    assert observed.resolution == "observed"


def test_declarative_table_mapping_excludes_unproven_schema(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["fastapi", "sqlalchemy"]')
    (tmp_path / "database.py").write_text(
        'from sqlalchemy.orm import declarative_base\nBase = declarative_base()\n',
    )
    (tmp_path / "data.py").write_text(
        'from database import Base\nclass Value(Base):\n    __tablename__ = "values"\n'
        'class Other(Base):\n    __tablename__ = dynamic()\n'
        'class Writer:\n    def create(self):\n        with session() as db:\n'
        '            value = Value()\n            db.add(value)\n',
    )
    runtime = prepare_repository_index_runtime(
        tmp_path, repository="owner/repo", branch=None, revision="first",
    )
    indexed = runtime.indexer.index(tmp_path)
    graph = project_graph(indexed.documents, generation="g", indexing_fingerprint=runtime.fingerprint)
    mapping, = [edge for edge in graph.edges if edge.relation_kind == "mapped_to"]
    construction, = [edge for edge in graph.edges if edge.relation_kind == "instantiates"]
    assert construction.target_identity == mapping.source_identity
    assert mapping.target_text == "values"
    assert any(item.kind == "session_add" and item.resolution == "observed"
               for doc in indexed.documents for item in doc.evidence.relations.semantic)
    assert not any(edge.relation_kind == "session_add" for edge in graph.edges)

    (tmp_path / "database.py").unlink()
    rebuilt = runtime.indexer.index(tmp_path, previous_documents=indexed.documents)
    assert not any(edge.relation_kind in {"mapped_to", "instantiates"} for edge in project_graph(
        rebuilt.documents, generation="g", indexing_fingerprint=runtime.fingerprint,
    ).edges)


def test_route_collision_observations_do_not_become_graph_edges(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["fastapi"]')
    (tmp_path / "application.py").write_text(
        'from fastapi import FastAPI\napp = FastAPI()\n'
        '@app.get("/items")\ndef first():\n    pass\n'
        '@app.get("/items")\ndef second():\n    pass\n',
    )
    runtime = prepare_repository_index_runtime(
        tmp_path, repository="owner/repo", branch=None, revision="fixture",
    )
    documents = runtime.indexer.index(tmp_path).documents
    routes = [route for document in documents for route in registered_routes(document)]
    assert {route.resolution for route in routes} == {"ambiguous"}
    assert len({route.identity(runtime.repository) for route in routes}) == 2
    graph = project_graph(documents, generation="g", indexing_fingerprint=runtime.fingerprint)
    assert not any(edge.relation_kind == "handled_by" for edge in graph.edges)
