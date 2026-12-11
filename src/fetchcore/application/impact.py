"""Bounded diff-to-impact over exact structural navigation."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Literal, cast

from fetchcore.repository.navigation import RelatedEvidence, SymbolDefinition
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.retrieval.source_ref import format_source_ref, validate_repository_path

from .navigation import FindSymbolRequest, GetRelatedRequest, NavigationResult, RELATION_CAPABILITIES


@dataclass(frozen=True)
class ChangedPath:
    """Whole repository path or inclusive 1-based span on one side of a change."""

    path: str
    line_start: int | None = None
    line_end: int | None = None
    side: Literal["before", "after"] = "after"

    def __post_init__(self) -> None:
        validate_repository_path(self.path)
        if self.side not in {"before", "after"}:
            raise ValueError("change side must be before or after")
        if (self.line_start is not None or self.line_end is not None) and (
            type(self.line_start) is not int or type(self.line_end) is not int
            or not 1 <= self.line_start <= self.line_end
        ):
            raise ValueError("change span requires two ordered positive line numbers")

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> ChangedPath:
        if (set(value) - {"path", "line_start", "line_end", "side"}
                or not isinstance(value.get("path"), str)):
            raise ValueError("expected a change with path, optional line bounds and side")
        return cls(cast(str, value["path"]), cast(int | None, value.get("line_start")),
                   cast(int | None, value.get("line_end")),
                   cast(Literal["before", "after"], value.get("side", "after")))


@dataclass(frozen=True)
class AnalyzeImpactRequest:
    repository: str
    target_revision: str | None = None
    base_revision: str | None = None
    changes: tuple[ChangedPath, ...] = ()
    relation_types: tuple[str, ...] = ("calls", "tests", "references", "implements", "extends")
    depth: int = 2
    limit: int = 30
    expansion_budget: int = 60

    def validate(self) -> None:
        if not self.repository.strip() or any(
            revision is not None and (not revision or revision != revision.strip())
            for revision in (self.base_revision, self.target_revision)
        ):
            raise ValueError("impact requires a repository and valid revision pins")
        if not self.changes and (self.target_revision is None or self.base_revision is None):
            raise ValueError("supply changed paths/spans or both revisions")
        if len(self.changes) > 100:
            raise ValueError("impact accepts up to 100 changed paths/spans")
        if any(change.side == "before" for change in self.changes) and self.base_revision is None:
            raise ValueError("before spans require a base revision")
        if not self.relation_types or set(self.relation_types) - RELATION_CAPABILITIES.keys():
            raise ValueError("impact requires supported relation types")
        for measure, value, maximum in (
            ("depth", self.depth, 3), ("limit", self.limit, 100),
            ("expansion_budget", self.expansion_budget, 200),
        ):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError(f"impact {measure} must be between 1 and {maximum}")


@dataclass(frozen=True)
class ImpactSnapshot:
    revision: str
    corpus_checksum: str
    semantic_corpus_digest: str | None


@dataclass(frozen=True)
class ImpactPath:
    seed: str
    relations: tuple[RelatedEvidence, ...]

    def to_mapping(self) -> dict[str, object]:
        return {"seed": self.seed, "relations": [relation.to_mapping() for relation in self.relations]}


@dataclass(frozen=True)
class ImpactCoverage:
    operation: str
    selector: str
    result: NavigationResult

    def to_mapping(self) -> dict[str, object]:
        return {
            "operation": self.operation, "selector": self.selector, "revision": self.result.revision,
            "status": self.result.status,
            "coverage": [item.to_mapping() for item in self.result.coverage],
            "scan_diagnostics": list(self.result.scan_diagnostics),
            "limit_reached": self.result.limit_reached,
        }


@dataclass(frozen=True)
class ImpactAnalysisResult:
    repository: str
    target: ImpactSnapshot
    requested_base_revision: str | None
    base: ImpactSnapshot | None
    changes: tuple[ChangedPath, ...]
    changed_symbols: tuple[SymbolDefinition, ...]
    previous_only_symbols: tuple[SymbolDefinition, ...]
    direct_relations: tuple[ImpactPath, ...]
    possible_impacts: tuple[ImpactPath, ...]
    related_tests: tuple[ImpactPath, ...]
    coverage: tuple[ImpactCoverage, ...]
    diagnostics: tuple[str, ...]
    truncation: tuple[str, ...]
    relation_lookups: int
    symbol_lookups: int

    def to_mapping(self) -> dict[str, object]:
        return {
            "repository": self.repository, "target": asdict(self.target),
            "requested_base_revision": self.requested_base_revision,
            "base": asdict(self.base) if self.base else None,
            "changes": [asdict(change) for change in self.changes],
            "changed_symbols": [item.to_mapping() for item in self.changed_symbols],
            "previous_only_symbols": [item.to_mapping() for item in self.previous_only_symbols],
            "direct_relations": [path.to_mapping() for path in self.direct_relations],
            "possible_impacts": [path.to_mapping() for path in self.possible_impacts],
            "related_tests": [path.to_mapping() for path in self.related_tests],
            "coverage": [item.to_mapping() for item in self.coverage],
            "diagnostics": list(self.diagnostics), "truncation": list(self.truncation),
            "relation_lookups": self.relation_lookups, "symbol_lookups": self.symbol_lookups,
        }


Navigation = Callable[[FindSymbolRequest | GetRelatedRequest], NavigationResult]


def collect_impact(
    request: AnalyzeImpactRequest, changes: tuple[ChangedPath, ...],
    target: ImpactSnapshot, target_lookup: Navigation,
    *, base: ImpactSnapshot | None = None, base_lookup: Navigation | None = None,
) -> ImpactAnalysisResult:
    coverage: list[ImpactCoverage] = []
    diagnostics: set[str] = set()
    truncation: set[str] = set()
    current: dict[str, SymbolDefinition] = {}
    previous: dict[str, SymbolDefinition] = {}
    direct: list[ImpactPath] = []
    impacts: list[ImpactPath] = []
    tests: list[ImpactPath] = []
    relation_lookups = 0
    symbol_lookups = 0
    if request.base_revision is not None and base is None:
        diagnostics.add("previous_snapshot_unavailable")
    if len(changes) > 100:
        truncation.add("changed_path_limit")
    changes = changes[:100]

    def record(operation: str, selector: str, result: NavigationResult) -> None:
        coverage.append(ImpactCoverage(operation, selector, result))
        if result.status in {"partial", "unsupported", "unknown"}:
            diagnostics.add("partial_structural_coverage")
        if result.limit_reached or not result.scan_complete:
            truncation.add("navigation_limit")

    for change in sorted(changes, key=lambda item: item.side):
        before = change.side == "before"
        lookup, snapshot, selected = (
            (base_lookup, base, previous) if before else (target_lookup, target, current)
        )
        if lookup is None or snapshot is None:
            continue
        if len(current) + len(previous) >= request.limit:
            truncation.add("symbol_limit")
            break
        result = lookup(FindSymbolRequest(
            None, request.repository, snapshot.revision, path=change.path, limit=request.limit,
            line_start=change.line_start, line_end=change.line_end,
        ))
        symbol_lookups += 1
        record("changed_symbols", change.path, result)
        if not result.results:
            diagnostics.add("no_declaration_for_changed_path_or_span")
        for symbol in result.results:
            assert isinstance(symbol, SymbolDefinition)
            if symbol.identity in selected or symbol.identity in current:
                continue
            if len(current) + len(previous) >= request.limit:
                truncation.add("symbol_limit")
                break
            if before:
                # Compare exact identities with the entire target, not only its changed spans.
                if symbol_lookups >= 200:
                    truncation.add("symbol_lookup_budget")
                    break
                found = target_lookup(FindSymbolRequest(
                    symbol.identity, request.repository, target.revision, limit=2,
                ))
                symbol_lookups += 1
                record("previous_identity", symbol.identity, found)
                if found.results or not found.scan_complete:
                    continue
            selected[symbol.identity] = symbol

    # Breadth-first, with the target and base in separate traversal states.
    pending: deque[tuple[str, str, str, tuple[RelatedEvidence, ...], frozenset[str], str]] = deque(
        (item.identity, item.identity, item.revision, (), frozenset((item.identity,)), direction)
        for item in (*current.values(), *previous.values())
        for direction in ("incoming", "outgoing")
    )
    file_kinds = tuple(kind for kind in request.relation_types if kind in {"imports", "dependencies"})
    cache: dict[tuple[str, str, str], tuple[RelatedEvidence, ...]] = {}

    def related(revision: str, selector: str, direction: str) -> tuple[RelatedEvidence, ...]:
        nonlocal relation_lookups
        key = revision, selector, direction
        if key in cache:
            return cache[key]
        if relation_lookups >= request.expansion_budget:
            truncation.add("expansion_budget")
            return ()
        lookup = target_lookup if revision == target.revision else base_lookup
        assert lookup is not None
        relation_lookups += 1
        result = lookup(GetRelatedRequest(
            selector, request.repository, revision,
            file_kinds if not selector.startswith("symbol:") else request.relation_types,
            direction, request.limit,
        ))
        record(direction, selector, result)
        edges = cast(tuple[RelatedEvidence, ...], result.results)
        cache[key] = edges
        return edges

    def append(values: list[ImpactPath], path: ImpactPath, reason: str) -> None:
        if len(values) < request.limit:
            values.append(path)
        else:
            truncation.add(reason)

    while pending:
        seed, node, revision, prefix, seen, direction = pending.popleft()
        if relation_lookups >= request.expansion_budget and (revision, node, direction) not in cache:
            truncation.add("expansion_budget")
            break
        if prefix and len(impacts) >= request.limit and len(tests) >= request.limit:
            truncation.add("impact_result_limit")
            break
        for edge in related(revision, node, direction):
            path = ImpactPath(seed, (*prefix, edge))
            if not prefix:
                append(direct, path, "direct_result_limit")
            if edge.status == "ambiguous":
                diagnostics.add("ambiguous_relations")
            if edge.status == "unresolved":
                diagnostics.add("unresolved_relations")
            if direction != "incoming" or edge.status != "resolved":
                continue
            if edge.kind == "tests":
                append(tests, path, "test_result_limit")
                continue
            if edge.source_identity in seen:
                continue
            append(impacts, path, "impact_result_limit")
            if len(path.relations) < request.depth and len(impacts) < request.limit:
                if edge.source_identity.startswith("symbol:"):
                    pending.append((seed, edge.source_identity, revision, path.relations,
                                    seen | {edge.source_identity}, direction))
                else:
                    diagnostics.add("file_relation_has_no_expandable_symbol")
            elif len(path.relations) == request.depth:
                truncation.add("depth_limit")

    # File-owned observations also matter when the path has no declarations.
    if file_kinds:
        for file_path, side in dict.fromkeys((change.path, change.side) for change in changes):
            identity = base if side == "before" else target
            if identity is None:
                continue
            source = format_source_ref(request.repository, file_path)
            try:
                for edge in related(identity.revision, source, "outgoing"):
                    append(direct, ImpactPath(source, (edge,)), "direct_result_limit")
            except KnowledgeSearchError as exc:
                if exc.category != "source_missing":
                    raise
                diagnostics.add("changed_source_not_in_snapshot")

    return ImpactAnalysisResult(
        request.repository, target, request.base_revision, base, changes,
        tuple(current.values()), tuple(previous.values()), tuple(direct), tuple(impacts), tuple(tests),
        tuple(coverage), tuple(sorted(diagnostics)), tuple(sorted(truncation)),
        relation_lookups, symbol_lookups,
    )
