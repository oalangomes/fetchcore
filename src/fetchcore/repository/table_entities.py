"""Logical SQLAlchemy table mappings declared by canonical Python models."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, ClassVar, Self

from fetchcore.knowledge.structure import required_text
from fetchcore.repository.semantic import SemanticEvidenceEnvelope

if TYPE_CHECKING:
    from fetchcore.repository.indexing import KnowledgeDocument


@dataclass(frozen=True)
class MappedTable:
    """A model's declared table name, scoped to that mapping."""

    name: str
    model: str
    line: int
    base_document_id: str
    base_source_ref: str
    base_checksum: str
    base_line: int
    entity_kind: ClassVar[str] = "table"
    owner_kind: ClassVar[str] = "class"
    namespace: ClassVar[str] = "sqlalchemy"

    def __post_init__(self) -> None:
        if (not self.name or len(self.name) > 256
                or any(ord(character) < 32 for character in self.name)):
            raise ValueError("mapped table name is invalid")
        if type(self.line) is not int or type(self.base_line) is not int or min(self.line, self.base_line) < 1:
            raise ValueError("mapped table sources require positive line numbers")

    def identity(self, repository: str) -> str:
        key = json.dumps((repository, self.model, self.name))
        return f"{self.entity_kind}:v1:sha256:" + hashlib.sha256(key.encode("utf-8")).hexdigest()

    def to_envelope(self) -> SemanticEvidenceEnvelope:
        return SemanticEvidenceEnvelope.from_payload(
            namespace=self.namespace, kind=f"mapped_{self.entity_kind}", version="1",
            payload=asdict(self),
        )

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> Self:
        if set(payload) != {"name", "model", "line", "base_document_id", "base_source_ref",
                            "base_checksum", "base_line"}:
            raise ValueError("mapped table fields are incompatible")
        line, base_line = payload["line"], payload["base_line"]
        if type(line) is not int or type(base_line) is not int:
            raise ValueError("mapped table lines are invalid")
        return cls(
            required_text(payload, "name"), required_text(payload, "model"), line,
            required_text(payload, "base_document_id"), required_text(payload, "base_source_ref"),
            required_text(payload, "base_checksum"), base_line,
        )

    def base_matches(self, document: KnowledgeDocument) -> bool:
        return (
            document.id == self.base_document_id
            and document.source_ref == self.base_source_ref
            and document.provenance.source_checksum == self.base_checksum
            and document.line_start <= self.base_line <= document.line_end
        )


class MappedCollection(MappedTable):
    """A model's explicitly declared logical collection and schema proof."""

    entity_kind = "collection"
    owner_kind = "model"
    namespace = "mongoose"


def mapped_storage(document: KnowledgeDocument) -> tuple[MappedTable, ...]:
    tables = []
    for item in document.evidence.semantic:
        if (item.namespace, item.kind) == ("sqlalchemy", "mapped_table"):
            entity = MappedTable
        elif (item.namespace, item.kind) == ("mongoose", "mapped_collection"):
            entity = MappedCollection
        else:
            continue
        if item.version != "1":
            raise ValueError("mapped table contract is incompatible")
        table = entity.from_payload(item.payload())
        if not document.line_start <= table.line <= document.line_end or not any(
            model.identity is not None and model.identity.key == table.model
            and model.kind == table.owner_kind and model.line_start <= table.line <= model.line_end
            for model in document.evidence.declarations
        ):
            raise ValueError("mapped table owner is absent from its canonical source")
        tables.append(table)
    return tuple(tables)


def mapped_tables(document: KnowledgeDocument) -> tuple[MappedTable, ...]:
    """Return the existing SQLAlchemy table view."""
    return tuple(entity for entity in mapped_storage(document) if entity.entity_kind == "table")
