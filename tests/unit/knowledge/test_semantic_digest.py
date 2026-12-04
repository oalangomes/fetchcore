from dataclasses import replace

import pytest

from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.knowledge.semantic_digest import semantic_corpus_digest_v1
from fetchcore.projection import (
    ProjectionV3CanonicalDocumentReader, ProjectionV3Compiler, corpus_checksum,
)
from fetchcore.repository.route_entities import RegisteredRoute
from fetchcore.repository.semantic import SemanticEvidenceEnvelope, SemanticRelationEvidence
from fetchcore.repository.table_entities import MappedTable


@pytest.fixture
def document(tmp_path):
    (tmp_path / "code.py").write_text("def function(a, b):\n    return a + b\n")
    runtime = prepare_repository_index_runtime(
        tmp_path, repository="example/repo", branch="main", revision="one",
    )
    original = runtime.indexer.index(tmp_path).documents[0]
    relation = SemanticRelationEvidence(
        "calls", "target", "resolved", target_document_id="target-1", target_identity="symbol-1", line=2,
    )
    proof = SemanticEvidenceEnvelope.from_payload(
        namespace="example", kind="anchored", version="1",
        payload={"proof": {"source_ref": original.source_ref, "line": 2}, "chain": ["first", "second"]},
    )
    evidence = replace(original.evidence, semantic=(proof,), relations=replace(
        original.evidence.relations, semantic=(relation,),
    ))
    return replace(original, evidence=evidence)


def test_v1_changes_when_content_identity_does_not(document):
    evidence = document.evidence
    relations = evidence.relations
    relation = relations.semantic[0]
    envelope = evidence.semantic[0]

    def with_relation(value):
        return replace(document, evidence=replace(evidence, relations=replace(relations, semantic=(value,))))

    def with_proof(**payload):
        return replace(document, evidence=replace(evidence, semantic=(
            SemanticEvidenceEnvelope.from_payload(
                namespace=envelope.namespace, kind=envelope.kind, version=envelope.version,
                payload={**envelope.payload(), **payload},
            ),
        )))

    variants = (
        with_relation(replace(relation, kind="references")),
        with_relation(replace(relation, target_document_id="target-2", target_identity="symbol-2")),
        with_relation(replace(relation, resolution="ambiguous", target_identity=None)),
        with_relation(replace(relation, line=1)),
        replace(document, knowledge_type="different"),
        replace(document, line_end=document.line_end + 1),
        replace(document, provenance=replace(document.provenance, source_checksum="changed")),
        replace(document, provenance=replace(document.provenance, line_start=2)),
        replace(document, evidence=replace(evidence, semantic=(replace(envelope, version="2"),))),
        with_proof(proof={"source_ref": document.source_ref, "line": 1}),
        with_proof(chain=["second", "first"]),
    )
    original_checksum = corpus_checksum((document,))
    original_digest = semantic_corpus_digest_v1((document,))
    for variant in variants:
        assert corpus_checksum((variant,)) == original_checksum
        assert semantic_corpus_digest_v1((variant,)) != original_digest


def test_fact_order_and_observation_timestamps_are_neutral(document):
    first, second = document.evidence.relations.semantic * 2
    second = replace(second, line=1)
    envelopes = (*document.evidence.semantic, replace(document.evidence.semantic[0], version="2"))
    left = replace(document, evidence=replace(document.evidence, semantic=envelopes, relations=replace(
        document.evidence.relations, semantic=(first, second),
    )))
    right = replace(left, indexed_at="different", branch="other", revision="two",
                    provenance=replace(left.provenance, revision="two"),
                    evidence=replace(left.evidence, semantic=envelopes[::-1], relations=replace(
                        left.evidence.relations, semantic=(second, first),
                    )))
    companion = replace(document, id="extra")
    assert semantic_corpus_digest_v1((left, companion)) == semantic_corpus_digest_v1((companion, right))
    with pytest.raises(ValueError, match="duplicate"):
        semantic_corpus_digest_v1((left, right))


def test_lexical_observation_preserves_first_seen_order(document):
    lexical = document.evidence.lexical
    assert len(lexical.exact_identifiers) > 1
    reordered = replace(document, evidence=replace(document.evidence, lexical=replace(
        lexical, exact_identifiers=lexical.exact_identifiers[::-1],
    )))
    assert semantic_corpus_digest_v1((document,)) != semantic_corpus_digest_v1((reordered,))


def test_http_and_table_proof_are_in_digest_and_round_trip(document):
    identity = document.evidence.declarations[0].identity.key
    route = RegisteredRoute("GET", "/route", "application", identity, 1, document.id,
                            document.source_ref, document.provenance.source_checksum, 1)
    table = MappedTable("records", identity, 1, document.id, document.source_ref,
                        document.provenance.source_checksum, 1)
    typed = replace(document, evidence=replace(
        document.evidence, semantic=(route.to_envelope(), table.to_envelope()),
    ))
    revised = replace(typed, evidence=replace(typed.evidence, semantic=(
        replace(route, registration_line=2).to_envelope(), table.to_envelope(),
    )))
    changed_base = replace(typed, evidence=replace(typed.evidence, semantic=(
        route.to_envelope(), replace(table, base_line=2).to_envelope(),
    )))
    digest = semantic_corpus_digest_v1((typed,))
    assert digest != semantic_corpus_digest_v1((revised,))
    assert digest != semantic_corpus_digest_v1((changed_base,))
    compiled = ProjectionV3Compiler().compile(typed)
    reader = ProjectionV3CanonicalDocumentReader()
    assert semantic_corpus_digest_v1((reader.read(compiled.to_solr()),)) == digest
