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

    @property
    def external_anchors(self) -> tuple[RouteSourceAnchor, ...]:
        return (RouteSourceAnchor(
            self.registration_document_id, self.registration_source_ref,
            self.registration_checksum, self.registration_line, self.registration_line,
        ),)

    @property
    def declaration_end(self) -> int:
        return self.decorator_line

    @property
    def scope(self) -> str:
        return "application"

    def matches_handler_document(self, document: KnowledgeDocument) -> bool:
        return _declares(document, self.handler, self.decorator_line, self.decorator_line)

    def matches_handler_target(self, document: KnowledgeDocument) -> bool:
        return any(
            item.identity is not None and item.identity.key == self.handler
            for item in document.evidence.declarations
        )

@dataclass(frozen=True)
class RouteSourceAnchor:
    """Bounded proof in an identified canonical document from the active snapshot."""

    document_id: str
    source_ref: str
    checksum: str
    line_start: int
    line_end: int

    def __post_init__(self) -> None:
        if (type(self.line_start) is not int or type(self.line_end) is not int
                or not 1 <= self.line_start <= self.line_end):
            raise ValueError("route proof has an invalid source span")

    @classmethod
    def from_payload(cls, raw: object) -> RouteSourceAnchor:
        if not isinstance(raw, Mapping) or set(raw) != set(cls.__dataclass_fields__):
            raise ValueError("route proof fields are incompatible")
        start, end = raw["line_start"], raw["line_end"]
        if type(start) is not int or type(end) is not int:
            raise ValueError("route proof has invalid source lines")
        return cls(
            required_text(raw, "document_id"), required_text(raw, "source_ref"),
            required_text(raw, "checksum"), start, end,
        )

    @classmethod
    def from_document(
        cls, document: KnowledgeDocument, line_start: int, line_end: int,
    ) -> RouteSourceAnchor:
        return cls(
            document.id, document.source_ref, document.provenance.source_checksum,
            line_start, line_end,
        )

    def matches(self, document: KnowledgeDocument | None) -> bool:
        return (
            document is not None and document.id == self.document_id
            and document.source_ref == self.source_ref
            and document.provenance.source_checksum == self.checksum
            and document.line_start <= self.line_start <= self.line_end <= document.line_end
        )


@dataclass(frozen=True)
class AnchoredRegisteredRoute:
    """Registered route with independent declaration, composition and handler proof."""

    method: str
    path: str
    application: str
    handler: str
    declaration: RouteSourceAnchor
    mounts: tuple[RouteSourceAnchor, ...]
    handler_source: RouteSourceAnchor
    resolution: str = "resolved"
    scope: str = "application"

    def __post_init__(self) -> None:
        if self.method not in HTTP_METHODS or not valid_route_path(self.path):
            raise ValueError("registered route requires a valid HTTP method and path")
        if self.resolution not in {"resolved", "ambiguous"} or len(self.mounts) > 16:
            raise ValueError("registered route resolution or mount count is invalid")
        if self.scope not in {"application", "router"}:
            raise ValueError("registered route scope is invalid")

    @property
    def decorator_line(self) -> int:
        return self.declaration.line_start

    @property
    def declaration_end(self) -> int:
        return self.declaration.line_end

    @property
    def external_anchors(self) -> tuple[RouteSourceAnchor, ...]:
        return (*self.mounts, self.handler_source)

    def identity(self, repository: str) -> str:
        key = json.dumps((repository, self.application, self.scope, self.handler, self.method, self.path))
        return "route:v2:sha256:" + hashlib.sha256(key.encode("utf-8")).hexdigest()

    def matches_handler_target(self, document: KnowledgeDocument) -> bool:
        return self.handler_source.matches(document) and _declares(
            document, self.handler, self.handler_source.line_start, self.handler_source.line_end,
        )

    def to_envelope(self) -> SemanticEvidenceEnvelope:
        return SemanticEvidenceEnvelope.from_payload(
            namespace="http", kind="registered_route", version="2", payload=asdict(self),
        )

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> AnchoredRegisteredRoute:
        if set(payload) != set(cls.__dataclass_fields__):
            raise ValueError("registered route fields are incompatible")
        mounts = payload["mounts"]
        if not isinstance(mounts, list):
            raise ValueError("registered route mounts require an ordered sequence")
        return cls(
            method=required_text(payload, "method"), path=required_text(payload, "path"),
            application=required_text(payload, "application"),
            handler=required_text(payload, "handler"),
            declaration=RouteSourceAnchor.from_payload(payload["declaration"]),
            mounts=tuple(RouteSourceAnchor.from_payload(item) for item in mounts),
            handler_source=RouteSourceAnchor.from_payload(payload["handler_source"]),
            resolution=required_text(payload, "resolution"),
            scope=required_text(payload, "scope"),
        )


RouteRegistration = RegisteredRoute | AnchoredRegisteredRoute


def route_proofs_match(
    route: RouteRegistration, documents: Mapping[str, KnowledgeDocument],
) -> bool:
    if not all(anchor.matches(documents.get(anchor.document_id)) for anchor in route.external_anchors):
        return False
    return not isinstance(route, AnchoredRegisteredRoute) or route.matches_handler_target(
        documents[route.handler_source.document_id],
    )


def _declares(document: KnowledgeDocument, identity: str, start: int, end: int) -> bool:
    return any(
        item.identity is not None and item.identity.key == identity
        and item.line_start <= start <= end <= item.line_end
        for item in document.evidence.declarations
    )


def registered_routes(document: KnowledgeDocument) -> tuple[RouteRegistration, ...]:
    routes = []
    for item in document.evidence.semantic:
        if (item.namespace, item.kind) != ("http", "registered_route"):
            continue
        route: RouteRegistration
        if item.version == "2":
            route = AnchoredRegisteredRoute.from_payload(item.payload())
            if not route.declaration.matches(document):
                raise ValueError("registered route declaration conflicts with its source chunk")
        elif item.version == "1":
            route = RegisteredRoute.from_payload(item.payload())
            if not route.matches_handler_document(document):
                raise ValueError("registered route handler is absent from the source chunk")
        else:
            raise ValueError("registered route contract is incompatible")
        if not document.line_start <= route.decorator_line <= route.declaration_end <= document.line_end:
            raise ValueError("registered route declaration is outside the source chunk")
        routes.append(route)
    return tuple(routes)
