"""Opt-in, fingerprinted OpenAPI/Swagger KnowledgeSourceInterpreter integration.

A safe scanner pre-claims raw API files and exposes only sanitized structural
units. Generic text scanning and raw source serving retain S0 quarantine.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from fetchcore.repository.api_contracts import (
    ApiEvidenceV1,
    ApiSourceLocatorV1,
    attach_api_evidence,
)
from fetchcore.repository.indexing import (
    KnowledgeDocument,
    RepositoryIndexConfig,
    RepositoryIndexResult,
)
from fetchcore.repository.openapi_extraction import sanitize_openapi
from fetchcore.repository.safe_scan import SafeSource
from fetchcore.repository.semantic_indexing import (
    KnowledgeSourceUnit,
    SemanticDocumentRepositoryIndexer,
)


class OpenApiSourceInterpreter:
    """Claim only sanitized OpenAPI/Swagger units for exactly one format."""

    indexing_contract_version = "2"

    def __init__(self, api_format: str) -> None:
        if api_format not in {"openapi", "swagger"}:
            raise ValueError("OpenAPI interpreter format is unsupported")
        self.api_format = api_format
        self.indexing_contract_id = f"fetchcore.api-contract.{api_format}"

    def interpret(self, source: SafeSource) -> tuple[KnowledgeSourceUnit, ...] | None:
        if not source.api_units or source.api_units[0].format != self.api_format:
            return None
        return tuple(
            KnowledgeSourceUnit(
                discriminator=f"{unit.kind}:{unit.pointer}",
                content=unit.content,
                line_start=1,
                line_end=max(1, source.original_line_count),
                language="openapi",
                knowledge_type="configuration",
                strategy="sanitized-api-contract",
            )
            for unit in source.api_units
        )


class OpenApiEvidenceEnricher:
    """Attach only source-observed v1 facts to their canonical indexed units."""

    indexing_contract_id = "fetchcore.api-contract.evidence"
    indexing_contract_version = "1"

    def enrich(self, source: SafeSource, document: KnowledgeDocument) -> KnowledgeDocument:
        if not source.api_units:
            return document
        discriminator = document.metadata.get("chunk_discriminator")
        matched = [
            unit for unit in source.api_units
            if f"{unit.kind}:{unit.pointer}" == discriminator
        ]
        if len(matched) != 1:
            raise ValueError("sanitized API source unit identity must match exactly once")
        unit = matched[0]
        fact = ApiEvidenceV1(
            kind=unit.kind,  # type: ignore[arg-type]
            format=unit.format,  # type: ignore[arg-type]
            format_version=unit.format_version,
            locator=ApiSourceLocatorV1(path=source.relative, pointer=unit.pointer),
            method=unit.method, route=unit.route, name=unit.name, target=unit.target,
        )
        return attach_api_evidence(document, fact)


class OpenApiRepositoryIndexer(SemanticDocumentRepositoryIndexer):
    """Explicit safe-mode entrypoint for OpenAPI/Swagger typed indexing.

    Source admission is opt-in to preserve S0 for existing installations. A
    versioned interpreter contract enters the normal indexing fingerprint.
    No extra persistence/index authority or backend adapter is introduced.
    """

    def __init__(self, config: RepositoryIndexConfig | None = None) -> None:
        super().__init__(
            config,
            source_interpreters=(
                OpenApiSourceInterpreter("openapi"),
                OpenApiSourceInterpreter("swagger"),
            ),
            semantic_enrichers=(OpenApiEvidenceEnricher(),),
        )
        self._api_sanitizer = sanitize_openapi

    def _index_source_local_delta(
        self,
        workspace: Path,
        previous: tuple[KnowledgeDocument, ...],
        *,
        changed_paths: tuple[str, ...],
        removed_paths: tuple[str, ...],
    ) -> RepositoryIndexResult | None:
        # The standalone stack interprets and enriches each API file independently.
        # Other compositions may resolve references or admit document sources.
        if (
            type(self) is not OpenApiRepositoryIndexer
            or not changed_paths
            or removed_paths
            or self.corpus_resolvers
            or self.document_policy.enabled
            or tuple(type(item) for item in self.source_interpreters)
            != (OpenApiSourceInterpreter, OpenApiSourceInterpreter)
            or tuple(type(item) for item in self.semantic_enrichers) != (OpenApiEvidenceEnricher,)
        ):
            return None

        by_path: dict[str, list[KnowledgeDocument]] = defaultdict(list)
        for document in previous:
            if (
                document.source_type == "repository"
                and document.metadata.get("chunk_strategy") == "sanitized-api-contract"
            ):
                by_path[document.path].append(document)
        if any(path not in by_path for path in changed_paths):
            return None

        def reuse(source: SafeSource) -> tuple[KnowledgeDocument, ...] | None:
            retained = by_path.get(source.relative)
            if not source.api_units or not retained or len(retained) != len(source.api_units):
                return None
            expected = {f"{unit.kind}:{unit.pointer}": unit.content for unit in source.api_units}
            observed = {
                str(document.metadata.get("chunk_discriminator")): document.content
                for document in retained
                if document.provenance.source_checksum == source.checksum
            }
            return tuple(retained) if len(expected) == len(retained) and observed == expected else None

        result = self._index(workspace, previous_documents=previous, reuse_source=reuse)
        if not result.changes.removal_detection_complete or not result.telemetry.scan_traversal_complete:
            return None
        return result
