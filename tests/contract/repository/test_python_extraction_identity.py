from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.knowledge.graph_projection import project_graph
from fetchcore.repository.calls import extract_call_evidence
from fetchcore.repository.imports import ImportEvidence
from fetchcore.repository.lexical import analyze_lexical_source
from fetchcore.repository.references import extract_reference_evidence


def test_python_runtime_policy_preserves_canonical_provenance(tmp_path: Path) -> None:
    consumer = (
        "from helpers import café, ghost\n\n"
        "def render():\n"
        "    one = f'ghost() {café(1)}'\n"
        '    two = f"ghost() {f\'{café(2)}\'}"\n'
        "    three = f'''ghost()\n"
        "    {café(3)}\n"
        "    ghost()'''\n"
        "    résumé = café(4)  # ghost()\n"
        "    return one, two, three, résumé, 'ghost() café'\n"
    )
    (tmp_path / "consumer.py").write_text(consumer, encoding="utf-8")
    (tmp_path / "helpers.py").write_text(
        "def café(value):\n    return value\n\ndef ghost():\n    return 0\n", encoding="utf-8",
    )
    runtime = prepare_repository_index_runtime(
        tmp_path, repository="example/repo", branch="main", revision="fixture",
    )
    result = runtime.indexer.index(tmp_path)
    document, = (doc for doc in result.documents if doc.path == "consumer.py" and "render" in doc.symbols)
    source_checksum = "sha256:" + hashlib.sha256(consumer.encode()).hexdigest()
    assert document.provenance.source_checksum == source_checksum
    assert document.checksum == "sha256:" + hashlib.sha256(document.content.encode()).hexdigest()
    assert (document.line_start, document.line_end) == (3, 10)
    assert document.content == "".join(consumer.splitlines(keepends=True)[2:])

    graph = project_graph(result.documents, generation="fixture", indexing_fingerprint=runtime.fingerprint)
    calls = tuple(
        e for e in graph.edges if e.relation_kind == "calls" and e.source_document_id == document.id
    )
    expected_lines = {9} if sys.version_info[:2] == (3, 11) else {4, 5, 7, 9}
    assert len(calls) == len(expected_lines)
    assert {edge.line for edge in calls} == expected_lines
    assert all(edge.source_checksum == source_checksum for edge in calls)
    assert len({edge.target_document_id for edge in calls}) == 1
    assert any(doc.id == calls[0].target_document_id and "café" in doc.symbols for doc in result.documents)


@pytest.mark.parametrize(
    ("source", "first", "last", "expected"),
    [
        ("text = f'''head\nghost.member() {{ghost()}}\n{café(3)}\n'''\n", 2, 3,
         () if sys.version_info[:2] == (3, 11) else (3,)),
        ("text = '''head\nghost.member()\ncafé(3)\n'''\n", 2, 3, ()),
        ("if True:\n    café(1)\n  ghost.member()\n  café(2)\n", 3, 4, ()),
        ("if True:\n    café(1)\n  ghost.member()\n  café(2)\n", 1, 4, (2,)),
        ("café(1)\ntext = '''ghost.member()\ncafé(2)\n", 1, 3, (1,)),
        ("value = (\n    café(1)  # ghost.member()\n)\n", 2, 3, (2,)),
        ("value = f'{{ghost()}} {1:\\N{SNOWMAN}} {café(1)}'\n", 1, 1,
         () if sys.version_info[:2] == (3, 11) else (1,)),
    ],
)
def test_projected_python_chunks_preserve_provable_prefix_and_exclude_ghosts(
    source: str, first: int, last: int, expected: tuple[int, ...],
) -> None:
    chunk = "".join(source.splitlines(keepends=True)[first - 1:last])
    lexical = analyze_lexical_source("python", source)
    assert lexical is not None
    projected = lexical.project(line_start=first, line_end=last, content=chunk)
    assert len(projected.masked_content) == len(chunk)
    assert projected.masked_content.count("\n") == chunk.count("\n")
    assert "ghost" not in projected.identifiers
    bindings = tuple(
        ImportEvidence(name=name, source="helpers", kind="named", line=1)
        for name in ("café", "ghost")
    )
    calls = extract_call_evidence(
        "python", chunk, bindings, source_symbol="render", line_start=first,
        lexical_content=projected.masked_content,
    )
    references = extract_reference_evidence(
        "python", chunk, bindings, source_symbol="render", line_start=first,
        lexical_content=projected.masked_content,
    )
    assert tuple((call.callee, call.line, call.resolution) for call in calls) == tuple(
        ("café", line, "import_binding") for line in expected
    )
    assert tuple((ref.name, ref.line, ref.resolution) for ref in references) == tuple(
        ("café", line, "import_binding") for line in expected
    )
