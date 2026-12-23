"""Proof for reusing a publication after a known source-local producer change."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
import re

from fetchcore.repository.cross_file_relations import ImportBoundRelationResolver
from fetchcore.repository.extractors.languages.tree_sitter import TreeSitterStructuralExtractor
from fetchcore.repository.extractors.registry import default_repository_extractors
from fetchcore.repository.index_fingerprint import (
    extraction_dependencies_fingerprint,
    extraction_runtime_manifest,
    indexing_components_fingerprint,
    indexing_contract_components,
)
from fetchcore.repository.incremental import GitDeltaPlan, GitRepositoryChangeDetector
from fetchcore.repository.indexing import RepositoryIndexer, RepositoryIndexResult, _source_admission
from fetchcore.repository.safe_scan import scan_repository_text
from fetchcore.repository.semantic_indexing import SemanticDocumentRepositoryIndexer


_BINDING_FIELDS = (
    "repository", "branch", "revision", "indexed_at", "generation", "source_identity",
    "corpus_checksum", "semantic_corpus_digest", "document_count", "indexing_fingerprint",
    "projection_version", "projection_fingerprint", "lookup_fingerprint",
    "embedding_deployment", "embedding_serializer_fingerprint", "structural_coverage", "status",
)
_EXTRACTOR = "fetchcore.repository.extractors.languages.tree_sitter.TreeSitterStructuralExtractor"
UNUSED_CSHARP = "unused_csharp_extractor"
_EXACT = "exact"
_COMPATIBLE = {_EXACT, UNUSED_CSHARP}


def _binding(snapshot: object) -> dict[str, object]:
    return {field: getattr(snapshot, field, None) for field in _BINDING_FIELDS}


@dataclass(frozen=True)
class SnapshotDependencyContext:
    components: dict[str, object]
    parsers: object
    source_local_csharp: bool

    @classmethod
    def from_indexer(cls, indexer: RepositoryIndexer) -> SnapshotDependencyContext:
        # The built-in resolver consumes indexed Python/JS/TS facts and cannot
        # invoke the C# producer. Extensions have no such dependency guarantee.
        source_local = (
            type(indexer) is SemanticDocumentRepositoryIndexer
            and not indexer.document_policy.enabled
            and not indexer.source_interpreters
            and not indexer.semantic_enrichers
            and len(indexer.corpus_resolvers) == 1
            and type(indexer.corpus_resolvers[0]) is ImportBoundRelationResolver
            and type(indexer.symbol_extractors.get("csharp")) is TreeSitterStructuralExtractor
            and _builtin_extractors(indexer)
        )
        return cls(
            json.loads(json.dumps(indexing_contract_components(indexer), default=str)),
            extraction_runtime_manifest(indexer)["parsers"],
            source_local,
        )

    def encode(self, snapshot: object, result: RepositoryIndexResult) -> str:
        admission = result.source_admission
        proof = (
            (admission.checksum, admission.languages)
            if self.source_local_csharp and admission is not None
            and admission.producer == extraction_dependencies_fingerprint(self.components, self.parsers)
            else None
        )
        body = {
            "version": 1,
            "publication": _binding(snapshot),
            "components": self.components,
            "parsers": self.parsers,
            "source_admission": proof,
        }
        # Round trip before hashing so tuple/list representation is irrelevant.
        return json.dumps({"body": body, "checksum": indexing_components_fingerprint(body)},
                          sort_keys=True, separators=(",", ":"))

    def check(self, snapshot: object, expected: str, *, require_manifest: bool = False) -> DependencyDecision:
        fingerprint = getattr(snapshot, "indexing_fingerprint", None)
        raw = getattr(snapshot, "indexing_dependencies", None)
        if raw is None:
            return DependencyDecision(
                _EXACT if fingerprint == expected and not require_manifest else "dependency_manifest_missing",
            )
        if not isinstance(raw, str):
            return DependencyDecision("dependency_manifest_invalid")
        try:
            envelope = json.loads(raw)
            body = envelope["body"]
            components = body["components"]
            old_extractors = components["extractors"]
            current_extractors = self.components["extractors"]
            admission = body["source_admission"]
            if (
                type(body["version"]) is not int or body["version"] != 1
                or envelope["checksum"] != indexing_components_fingerprint(body)
                or body["publication"] != _binding(snapshot)
                or indexing_components_fingerprint(components) != fingerprint
                or indexing_components_fingerprint(self.components) != expected
            ):
                return DependencyDecision("dependency_manifest_invalid")
        except (ValueError, TypeError, AttributeError, KeyError):
            return DependencyDecision("dependency_manifest_invalid")
        if body.get("parsers") != self.parsers:
            return DependencyDecision("parser_runtime_changed")
        if admission is not None and not _valid_admission(admission):
            return DependencyDecision("dependency_manifest_invalid")
        if fingerprint == expected:
            return DependencyDecision(_EXACT)
        revision = getattr(snapshot, "revision", None)
        if (not self.source_local_csharp or not _valid_admission(admission) or not isinstance(revision, str)
                or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision) is None):
            return DependencyDecision("indexing_contract_changed")
        assert isinstance(old_extractors, dict) and isinstance(current_extractors, dict)
        if not _known_csharp_delta(components, self.components, old_extractors, current_extractors):
            return DependencyDecision("indexing_contract_changed")
        if "csharp" in admission[1]:
            return DependencyDecision("csharp_extractor_used")
        return DependencyDecision(UNUSED_CSHARP, admission[0])


@dataclass(frozen=True)
class DependencyDecision:
    reason: str
    admission_checksum: str | None = None

    @property
    def compatible(self) -> bool:
        return self.reason in _COMPATIBLE

    @property
    def reused(self) -> bool:
        return self.reason == UNUSED_CSHARP

    def verify_workspace(
        self, indexer: RepositoryIndexer, workspace: Path, discovery: GitDeltaPlan,
    ) -> DependencyDecision:
        """Check the same Git revision and its admitted bytes without invoking producers."""
        if not self.reused:
            return self
        if (discovery.mode != "git-delta" or discovery.base_revision != discovery.current_revision
                or discovery.targeted_paths):
            return DependencyDecision("component_reuse_requires_unchanged_revision")
        config = indexer.config
        scan = scan_repository_text(
            workspace, include_patterns=config.include_patterns, exclude_patterns=config.exclude_patterns,
            max_files=config.max_files, max_file_bytes=config.max_file_bytes, max_total_bytes=config.max_total_bytes,
        )
        observation = _source_admission(scan)
        if observation is None or observation[0] != self.admission_checksum or "csharp" in observation[1]:
            return DependencyDecision("component_reuse_requires_unchanged_admission")
        latest = GitRepositoryChangeDetector().plan(
            workspace, previous_revision=discovery.base_revision, current_revision=discovery.current_revision,
        )
        if latest.mode != "git-delta" or latest.targeted_paths:
            return DependencyDecision("component_reuse_requires_unchanged_revision")
        return self


def _valid_admission(value: object) -> bool:
    return (
        isinstance(value, list) and len(value) == 2
        and isinstance(value[0], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value[0]) is not None
        and isinstance(value[1], list) and all(isinstance(language, str) for language in value[1])
        and value[1] == sorted(set(value[1]))
    )


def _builtin_extractors(indexer: RepositoryIndexer) -> bool:
    builtins = default_repository_extractors()
    return all(
        type(extractor) is type(builtins.get(language))
        and getattr(extractor, "language", None) == getattr(builtins.get(language), "language", None)
        for language, extractor in indexer.symbol_extractors.items()
    )


def _known_csharp_delta(
    prior: dict[str, object], current: dict[str, object],
    prior_extractors: dict[str, object], current_extractors: dict[str, object],
) -> bool:
    previous = prior_extractors.get("csharp")
    expected = current_extractors.get("csharp")
    return (
        isinstance(previous, dict) and isinstance(expected, dict)
        and previous.get("type") == _EXTRACTOR and previous.get("version") == "4:0.13.0"
        and expected == {**previous, "version": "5:0.13.0"}
        and {**prior, "extractors": {**prior_extractors, "csharp": expected}} == current
    )
