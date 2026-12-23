"""Stable canonical indexing identity, independent of backend storage."""

from __future__ import annotations

import hashlib
import json
import platform
import sys
from collections.abc import Mapping
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, version

from fetchcore.repository.indexing import RepositoryIndexer
from fetchcore.repository.structure_lookup import structural_lookup_fingerprint


INDEXING_CONTRACT_VERSION = "31"
PYTHON_EXTRACTION_POLICY = "native-ast-and-tokenizer-v1"

_PARSER_DISTRIBUTIONS = (
    "PyYAML",
    "tree-sitter",
    "tree-sitter-language-pack",
    "tree-sitter-c-sharp",
    "tree-sitter-embedded-template",
    "tree-sitter-yaml",
)


def _python_extraction_identity() -> dict[str, object]:
    # Native AST, tokenize and their recovery behavior can change in patch
    # releases too. A shared release is required until equivalence is qualified.
    implementation = sys.implementation.version
    return {
        "policy": PYTHON_EXTRACTION_POLICY,
        "implementation": sys.implementation.name,
        "implementation_release": list(implementation),
        "language_release": list(sys.version_info),
    }


def _extractor_contracts(indexer: RepositoryIndexer) -> dict[str, dict[str, object]]:
    return {
        language: {
            "type": f"{type(extractor).__module__}.{type(extractor).__qualname__}",
            "version": str(getattr(extractor, "indexing_contract_version", "1")),
            "capabilities": list(getattr(extractor, "structural_capabilities", ("source_only",))),
        }
        for language, extractor in sorted(indexer.symbol_extractors.items())
    }


def extraction_runtime_manifest(indexer: RepositoryIndexer) -> dict[str, object]:
    """Diagnose the current producer without making environment details a cache key."""

    parsers: dict[str, str | None] = {}
    for distribution in _PARSER_DISTRIBUTIONS:
        try:
            parsers[distribution] = version(distribution)
        except PackageNotFoundError:
            parsers[distribution] = None
    return {
        "schema_version": 1,
        "indexing_contract_version": INDEXING_CONTRACT_VERSION,
        "python": {
            "version": platform.python_version(),
            "extraction_identity": _python_extraction_identity(),
        },
        "parsers": parsers,
        "extractors": _extractor_contracts(indexer),
    }


def indexing_contract_components(indexer: RepositoryIndexer) -> dict[str, object]:
    """Fingerprint corpus-producing policy without repository identity/revision.

    Semantic implementation changes that are not represented by configuration
    or extractor identity must bump ``INDEXING_CONTRACT_VERSION``.  Repository
    policy added in later deliveries is automatically included when it becomes
    part of ``RepositoryIndexConfig``.
    """

    config = asdict(indexer.config)
    for identity_field in ("repository", "branch", "revision"):
        config.pop(identity_field, None)
    raw_document_contract = getattr(indexer, "document_indexing_contract", None)
    document_contract = (
        dict(raw_document_contract)
        if isinstance(raw_document_contract, Mapping)
        else None
    )
    return {
        "contract_version": INDEXING_CONTRACT_VERSION,
        "config": config,
        "extractors": _extractor_contracts(indexer),
        # Python lexical analysis also runs without a registered Python symbol extractor.
        "python_extraction": _python_extraction_identity(),
        "document_sources": document_contract,
        "structural_lookup": structural_lookup_fingerprint(),
    }


def indexing_contract_fingerprint(indexer: RepositoryIndexer) -> str:
    """Hash the established canonical producer contract."""
    return indexing_components_fingerprint(indexing_contract_components(indexer))


def indexing_components_fingerprint(components: Mapping[str, object]) -> str:
    rendered = json.dumps(components, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def extraction_dependencies_fingerprint(components: Mapping[str, object], parsers: object) -> str:
    return indexing_components_fingerprint({"components": components, "parsers": parsers})
