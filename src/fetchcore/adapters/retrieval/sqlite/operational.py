"""Explicit lifecycle for the embedded index."""

from __future__ import annotations

from dataclasses import replace
import re
import time

from fetchcore.application.index_store import (
    RepositoryIndexRuntimeView, branch_sync_problem, can_skip_publication, complete_corpus_observation,
)
from fetchcore.repository.incremental import GitRepositoryChangeDetector, index_repository_delta
from fetchcore.repository.indexing import KnowledgeDocument
from fetchcore.repository.sources import LocalWorkspaceSourceProvider, RepositorySourceRequest
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.telemetry import elapsed_ms

from .store import SQLiteIndexStore, SQLiteSnapshot


class SQLiteOperationalIndex:
    def __init__(self, store: SQLiteIndexStore, runtime: RepositoryIndexRuntimeView) -> None:
        self.store = store
        self.runtime = runtime

    def run(self, operation: str) -> dict[str, object]:
        if operation not in {"plan", "status", "rebuild", "sync"}:
            raise KnowledgeSearchError("SQLite operation is unavailable", category="unsupported_capability")
        timings: dict[str, int] = {}
        started = time.monotonic()
        snapshot: SQLiteSnapshot | None = None
        previous: tuple[KnowledgeDocument, ...] = ()
        issue: str | None = None
        issue_metadata: dict[str, object] = {}
        indexing_compatible: bool | None = None
        if operation == "rebuild":
            generation = self.store.generation()
            if generation is not None:
                try:
                    snapshot = self.store.load_snapshot(self.runtime.repository)
                except KnowledgeSearchError as exc:
                    if exc.category not in {"index_stale", "rebuild_required"}:
                        raise
                    issue = exc.category
        else:
            generation = None
            try:
                snapshot, previous = self.store.load_corpus()
            except KnowledgeSearchError as exc:
                if exc.category not in {"snapshot_missing", "schema_mismatch", "rebuild_required", "index_stale"}:
                    raise
                issue = exc.category
                issue_metadata = dict(exc.metadata)
                if "snapshot_indexing_fingerprint" in issue_metadata:
                    indexing_compatible = False
            if snapshot is not None:
                generation = snapshot.generation
                decision = self.store.dependency_decision(snapshot, require_manifest=True)
                indexing_compatible = decision.compatible
                if not decision.compatible:
                    issue = "rebuild_required"
                    issue_metadata = {"reason": decision.reason}
                if issue is None and self.store.vectors is not None:
                    try:
                        self.store.validate_vector_snapshot(generation=generation)
                    except KnowledgeSearchError as exc:
                        if exc.category not in {"index_stale", "rebuild_required"}:
                            raise
                        issue = exc.category
        timings["snapshot_load_ms"] = elapsed_ms(started, time.monotonic())

        report: dict[str, object] = {
            "indexed_revision": snapshot.revision if snapshot else None,
            "schema_compatible": issue != "schema_mismatch",
            "projection_compatible": (True if snapshot or "snapshot_indexing_fingerprint" in issue_metadata
                                      else False if issue == "rebuild_required" else None),
            "indexing_compatible": indexing_compatible,
            "indexing_fingerprint": self.runtime.fingerprint,
            "projection_fingerprint": self.store.projection_fingerprint,
            "snapshot_indexing_fingerprint": (snapshot.indexing_fingerprint if snapshot else
                                              issue_metadata.get("snapshot_indexing_fingerprint")),
            "snapshot_projection_fingerprint": snapshot.projection_fingerprint if snapshot else None,
            "snapshot": snapshot.to_mapping() if snapshot else None,
        }
        if issue is not None and issue != "snapshot_missing" and operation != "rebuild":
            reason = issue_metadata.get("reason", issue)
            if operation == "sync":
                raise KnowledgeSearchError("SQLite snapshot requires an explicit rebuild",
                                           category="rebuild_required", metadata={"reason": reason})
            return {**report, "mode": "rebuild_required", "currentness": "incompatible",
                    "reason": reason, "incremental_possible": False}
        if operation == "sync" and snapshot is None:
            raise KnowledgeSearchError("SQLite index is absent; run index rebuild", category="snapshot_missing")
        if operation == "status" and snapshot is None:
            return {**report, "mode": "initial", "currentness": "absent",
                    "reason": "snapshot_missing", "incremental_possible": False}

        discovery = None
        indexed = None
        started = time.monotonic()
        if snapshot is not None and operation != "rebuild":
            discovery = GitRepositoryChangeDetector().plan(
                self.runtime.workspace, previous_revision=snapshot.revision,
                current_revision=self.runtime.revision,
            )
            branch_problem = (
                "snapshot_branch_mismatch"
                if self.runtime.branch is not None and self.runtime.branch != snapshot.branch
                else branch_sync_problem(self.runtime, snapshot, discovery)
            )
            if branch_problem is not None:
                if operation == "sync":
                    raise KnowledgeSearchError("SQLite cannot prove authorized branch history",
                                               category="rebuild_required", metadata={"reason": branch_problem})
                return {**report, "mode": "rebuild_required", "currentness": "incompatible",
                        "reason": branch_problem, "incremental_possible": False}
            decision = self.store.dependency_decision(snapshot)
            if decision.reused:
                decision = decision.verify_workspace(self.runtime.indexer, self.runtime.workspace, discovery)
                if not decision.compatible:
                    if operation == "sync":
                        raise KnowledgeSearchError("SQLite component reuse requires an explicit rebuild",
                                                   category="rebuild_required", metadata={"reason": decision.reason})
                    return {**report, "mode": "rebuild_required", "currentness": "incompatible",
                            "reason": decision.reason, "indexing_compatible": False, "incremental_possible": False}
                if self.store.generation() != generation:
                    raise KnowledgeSearchError("SQLite publication changed during observation",
                                               category="concurrent_write")
                reused: dict[str, object] = {
                    **report, "mode": "noop", "currentness": "current", "reason": decision.reason,
                    "incremental_possible": False, "discovery": discovery.to_mapping(),
                    "changed_indexing_components": ["extractors.csharp.version"],
                    "stage_timings_ms": {**timings, "component_reuse_check_ms": elapsed_ms(started, time.monotonic())},
                }
                if operation == "sync":
                    reused["previous_indexed_revision"] = reused.pop("indexed_revision")
                    reused["previous_currentness"] = reused.pop("currentness")
                    reused["execution"] = {
                        "snapshot": snapshot.to_mapping(), "noop": True,
                        "added": 0, "updated": 0, "deleted": 0, "document_count": snapshot.document_count,
                    }
                if operation == "plan":
                    reused["planned_mutations"] = {
                        "added": 0, "updated": 0, "deleted": 0, "unchanged": snapshot.document_count,
                        "upsert_documents": 0, "previous_document_count": snapshot.document_count,
                        "resulting_document_count": snapshot.document_count, "replace_repository": False,
                    }
                return reused
            indexed = index_repository_delta(self.runtime.indexer, self.runtime.workspace, previous, discovery)
            if indexed is None and discovery.mode == "git-delta":
                if getattr(self.runtime, "branch_scoped", False):
                    if operation == "sync":
                        raise KnowledgeSearchError("SQLite cannot establish a safe scoped delta",
                                                   category="rebuild_required", metadata={"reason": "delta_scan_unsafe"})
                    return {**report, "mode": "rebuild_required", "currentness": "incompatible",
                            "reason": "delta_scan_unsafe", "incremental_possible": False}
                discovery = replace(discovery, mode="full-scan", reason="delta_scan_unsafe")
        if indexed is None:
            indexed = self.runtime.indexer.index(self.runtime.workspace, previous_documents=previous)
        timings["canonical_full_index_ms" if snapshot is None or operation == "rebuild"
                else "canonical_delta_index_ms"] = elapsed_ms(started, time.monotonic())
        if (indexed.repository != self.runtime.repository
                or (self.runtime.revision is not None and indexed.revision != self.runtime.revision)
                or (self.runtime.branch is not None and indexed.branch != self.runtime.branch)):
            raise KnowledgeSearchError("SQLite indexed source conflicts with the authorized binding",
                                       category="snapshot_revision_mismatch")
        noop = operation != "rebuild" and snapshot is not None and can_skip_publication(snapshot, indexed)
        complete = complete_corpus_observation(indexed)
        currentness = "current" if noop else "absent" if snapshot is None else "stale" if complete else "unknown"
        mode = "noop" if noop else "initial" if snapshot is None else "incremental"
        reason = ("canonical_noop" if noop else "unsafe_snapshot" if not complete
                  else "snapshot_missing" if snapshot is None else "canonical_changes")
        report.update(mode=mode, currentness=currentness, reason=reason,
                      incremental_possible=snapshot is not None and complete)
        report["discovery"] = (
            discovery.to_mapping() if discovery else {
                "mode": "full-scan", "reason": "explicit_rebuild" if operation == "rebuild" else reason,
            }
        )
        report["stage_timings_ms"] = timings
        if operation in {"plan", "status"}:
            if noop and self.store.generation() != generation:
                raise KnowledgeSearchError("SQLite publication changed during observation", category="concurrent_write")
            if operation == "plan":
                changes = indexed.changes
                report["planned_mutations"] = {
                    "added": len(changes.added), "updated": len(changes.updated),
                    "deleted": len(changes.removed) if snapshot else None, "unchanged": len(changes.unchanged),
                    "upsert_documents": len(changes.added) + len(changes.updated),
                    "previous_document_count": snapshot.document_count if snapshot else None,
                    "resulting_document_count": len(indexed.documents),
                    "replace_repository": snapshot is None,
                }
            return report

        revision = self.runtime.revision
        if revision is not None and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
            with LocalWorkspaceSourceProvider().materialize(
                RepositorySourceRequest(self.runtime.workspace, repository=self.runtime.repository),
            ) as current_source:
                if current_source.revision != revision:
                    raise KnowledgeSearchError("Git HEAD changed during SQLite indexing",
                                               category="snapshot_revision_mismatch")
        if noop:
            assert snapshot is not None
            if self.store.generation() != generation:
                raise KnowledgeSearchError("SQLite publication changed during sync", category="concurrent_write")
            execution: dict[str, object] = {
                "snapshot": snapshot.to_mapping(), "added": 0, "updated": 0, "deleted": 0,
                "document_count": snapshot.document_count,
            }
        else:
            started = time.monotonic()
            execution = self.store.publish(
                indexed, rebuild=operation == "rebuild", expected_generation=generation,
            ).to_mapping()
            timings["persistence_call_ms"] = elapsed_ms(started, time.monotonic())
        execution.update(noop=noop, stage_timings_ms=timings)
        report["execution"] = execution
        report["previous_indexed_revision"] = report.pop("indexed_revision")
        report["previous_currentness"] = report.pop("currentness")
        if operation == "rebuild":
            report.update(mode="rebuild", reason="explicit_rebuild")
        return report
