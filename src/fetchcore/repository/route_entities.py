"""Canonical identity and source proof for a registered HTTP route."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from fetchcore.knowledge.structure import required_text
from fetchcore.repository.semantic import SemanticEvidenceEnvelope

if TYPE_CHECKING:
    from fetchcore.repository.indexing import KnowledgeDocument

HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"})


def valid_route_path(path: str) -> bool:
    return (
        path.startswith("/") and len(path) <= 2048
        and "://" not in path and not any(character in path for character in "?#\\")
        and not any(character.isspace() or ord(character) < 32 for character in path)
    )


@dataclass(frozen=True)
class RegisteredRoute:
    """An application route statically resolved to one canonical handler."""

    method: str
    path: str
    application: str
    handler: str
    decorator_line: int
    registration_document_id: str
    registration_source_ref: str
    registration_checksum: str
    registration_line: int
    resolution: str = "resolved"

    def __post_init__(self) -> None:
        if self.method not in HTTP_METHODS or not valid_route_path(self.path):
            raise ValueError("registered route requires a valid HTTP method and path")
        if self.resolution not in {"resolved", "ambiguous"}:
            raise ValueError("registered route resolution is invalid")
        for line in (self.decorator_line, self.registration_line):
            if type(line) is not int or line < 1:
                raise ValueError("registered route requires positive source lines")

    def identity(self, repository: str) -> str:
        key = json.dumps((repository, self.application, self.handler, self.method, self.path))
        return "route:v1:sha256:" + hashlib.sha256(key.encode("utf-8")).hexdigest()

    def to_envelope(self) -> SemanticEvidenceEnvelope:
        return SemanticEvidenceEnvelope.from_payload(
            namespace="http", kind="registered_route", version="1", payload=asdict(self),
        )

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> RegisteredRoute:
        if set(payload) != set(cls.__dataclass_fields__):
            raise ValueError("registered route fields are incompatible")
        decorator = payload["decorator_line"]
        registration = payload["registration_line"]
        if type(decorator) is not int or type(registration) is not int:
            raise ValueError("registered route lines are incompatible")
        return cls(
            method=required_text(payload, "method"),
            path=required_text(payload, "path"),
            application=required_text(payload, "application"),
            handler=required_text(payload, "handler"),
            decorator_line=decorator,
            registration_document_id=required_text(payload, "registration_document_id"),
            registration_source_ref=required_text(payload, "registration_source_ref"),
            registration_checksum=required_text(payload, "registration_checksum"),
            registration_line=registration,
            resolution=required_text(payload, "resolution"),
        )

    def registration_matches(self, document: KnowledgeDocument) -> bool:
        return (
            document.id == self.registration_document_id
            and document.source_ref == self.registration_source_ref
            and document.provenance.source_checksum == self.registration_checksum
            and document.line_start <= self.registration_line <= document.line_end
        )


def registered_routes(document: KnowledgeDocument) -> tuple[RegisteredRoute, ...]:
    routes = []
    for item in document.evidence.semantic:
        if (item.namespace, item.kind) != ("http", "registered_route"):
            continue
        if item.version != "1":
            raise ValueError("registered route contract is incompatible")
        route = RegisteredRoute.from_payload(item.payload())
        if not document.line_start <= route.decorator_line <= document.line_end:
            raise ValueError("registered route decorator is outside the source chunk")
        if not any(
            item.identity is not None and item.identity.key == route.handler
            and item.line_start <= route.decorator_line <= item.line_end
            for item in document.evidence.declarations
        ):
            raise ValueError("registered route handler is absent from the source chunk")
        routes.append(route)
    return tuple(routes)
