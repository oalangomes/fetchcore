"""Versioned identity of canonical repository facts, independent of projection."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from fetchcore.repository.indexing import KnowledgeDocument

SEMANTIC_CORPUS_DIGEST_FIELD = "semantic_corpus_digest"
_V1_PREFIX = "v1:sha256:"
_V1_DIGEST = re.compile(r"v1:sha256:[0-9a-f]{64}")


def is_semantic_corpus_digest_v1(value: object) -> bool:
    return isinstance(value, str) and _V1_DIGEST.fullmatch(value) is not None


def _canonical_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"),
    )


def _sort_facts(mapping: dict[str, object], *keys: str) -> None:
    for key in keys:
        if key in mapping:
            mapping[key] = sorted(cast(list[object], mapping[key]), key=_canonical_json)


def _semantic_record(document: KnowledgeDocument) -> dict[str, object]:
    record = document.to_mapping()
    # Delta can retain when a fact was observed. The snapshot owns active scope.
    for key in ("indexed_at", "revision", "branch"):
        del record[key]
    del cast(dict[str, object], record["provenance"])["revision"]

    evidence = cast(dict[str, object], record["evidence"])
    _sort_facts(evidence, "semantic", "declarations", "documentation")
    _sort_facts(cast(dict[str, object], evidence["relations"]),
                "dependencies", "references", "calls", "test_targets", "semantic")
    _sort_facts(cast(dict[str, object], evidence["behavior"]),
                "methods", "routes", "events_produced", "events_consumed", "config_keys")
    _sort_facts(cast(dict[str, object], evidence["lexical"]), "exact_identifiers")
    # Keep order inside facts and pack-owned payloads, including parameters,
    # decorators, heading ancestry, and any schema-specific proof sequence.
    return record


def semantic_corpus_digest_v1(documents: Iterable[KnowledgeDocument]) -> str:
    """Hash canonical UTF-8 JSON records framed by newlines and a versioned domain."""
    digest = hashlib.sha256(b"fetchcore:semantic-corpus:v1\n")
    previous_id: str | None = None
    for document in sorted(documents, key=lambda item: item.id):
        if document.id == previous_id:
            raise ValueError("semantic corpus contains duplicate document IDs")
        previous_id = document.id
        digest.update(_canonical_json(_semantic_record(document)).encode("utf-8"))
        digest.update(b"\n")
    return _V1_PREFIX + digest.hexdigest()
