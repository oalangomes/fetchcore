"""Git-aware incremental repository indexing with conservative full-scan fallback."""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from fetchcore.repository.indexing import (
    KnowledgeDocument,
    RepositoryIndexer,
    RepositoryIndexResult,
    _diff_documents,
    _validate_document_uniqueness,
)
from fetchcore.repository.safe_scan import SafeSource


@dataclass(frozen=True)
class GitDeltaPlan:
    """A proven repository delta, or an explicit reason to use a full scan."""

    mode: str
    base_revision: str | None
    current_revision: str | None
    changed_paths: tuple[str, ...] = ()
    removed_paths: tuple[str, ...] = ()
    reason: str = "safe_git_delta"
    discovery_duration_ms: int | None = None
    git_diff_duration_ms: int | None = None

    @property
    def targeted_paths(self) -> int:
        """Return the number of unique repository paths targeted by this delta."""
        return len(set(self.changed_paths) | set(self.removed_paths))

    def to_mapping(self) -> dict[str, object]:
        """Return a stable mapping representation of the Git delta plan."""
        payload: dict[str, object] = {
            "mode": self.mode,
            "reason": self.reason,
            "base_revision": self.base_revision,
            "current_revision": self.current_revision,
            "changed_paths": len(self.changed_paths),
            "removed_paths": len(self.removed_paths),
            "targeted_paths": self.targeted_paths,
        }
        if self.discovery_duration_ms is not None:
            payload["discovery_duration_ms"] = self.discovery_duration_ms
        if self.git_diff_duration_ms is not None:
            payload["git_diff_duration_ms"] = self.git_diff_duration_ms
        return payload


def index_repository_delta(
    indexer: RepositoryIndexer,
    workspace: Path,
    previous: tuple[KnowledgeDocument, ...],
    plan: GitDeltaPlan,
) -> RepositoryIndexResult | None:
    """Reuse canonical facts from a compatible snapshot when the delta is safe."""
    if plan.mode != "git-delta":
        return None
    if indexer.requires_full_scan_for_paths(plan.changed_paths, plan.removed_paths):
        return indexer._index_source_local_delta(
            workspace, previous,
            changed_paths=plan.changed_paths, removed_paths=plan.removed_paths,
        )

    by_path: dict[str, list[KnowledgeDocument]] = defaultdict(list)
    for document in previous:
        by_path[document.path].append(document)

    def reuse(source: SafeSource) -> tuple[KnowledgeDocument, ...] | None:
        retained = by_path.get(source.relative)
        if retained and all(
            document.provenance.source_checksum == source.checksum for document in retained
        ):
            return tuple(retained)
        return None

    # Git describes changes, while the configured scanner decides admission.
    # Run it across the workspace so unchanged and quarantined bytes still
    # consume the same global budgets as a clean rebuild.
    result = indexer._index(
        workspace, reuse_source=reuse, refresh_reused_observation=False,
    )
    if not result.changes.removal_detection_complete or not result.telemetry.scan_traversal_complete:
        return None
    if any(document.repository != result.repository for document in previous):
        raise ValueError("previous documents belong to another repository")
    _validate_document_uniqueness(previous, repository=result.repository, corpus="previous")
    documents = indexer.resolve_delta_corpus(result.documents)
    changes = _diff_documents(documents, previous, removal_detection_complete=True)
    telemetry = replace(
        result.telemetry,
        files_changed=len({
            *(item.path for item in changes.added),
            *(item.document.path for item in changes.updated),
            *(item.path for item in changes.removed),
        }),
        added=len(changes.added),
        updated=len(changes.updated),
        removed=len(changes.removed),
        unchanged=len(changes.unchanged),
    )
    return replace(result, documents=documents, changes=changes, telemetry=telemetry)


class GitRepositoryChangeDetector:
    """Use Git history and working-tree state only when the delta can be proven safe."""

    def __init__(self, *, timer: Callable[[], float] = time.monotonic) -> None:
        self.timer = timer

    def plan(
        self,
        workspace: Path,
        *,
        previous_revision: str | None,
        current_revision: str | None,
    ) -> GitDeltaPlan:
        """Plan a safe repository delta from Git history and working-tree state."""
        started = self.timer()
        result = self._plan(workspace, previous_revision=previous_revision,
                            current_revision=current_revision)
        return replace(result, discovery_duration_ms=_elapsed_ms(started, self.timer()))

    def _plan(
        self,
        workspace: Path,
        *,
        previous_revision: str | None,
        current_revision: str | None,
    ) -> GitDeltaPlan:
        root = workspace.resolve(strict=True)
        if not root.is_dir():
            return _full_scan(previous_revision, current_revision, "workspace_not_directory")
        if not previous_revision:
            return _full_scan(previous_revision, current_revision, "previous_revision_missing")
        if not current_revision:
            return _full_scan(previous_revision, current_revision, "current_revision_missing")
        if previous_revision.startswith("tree:") or current_revision.startswith("tree:"):
            return _full_scan(previous_revision, current_revision, "non_git_revision")

        head = _git_text(root, ("rev-parse", "HEAD"))
        if head is None:
            return _full_scan(previous_revision, current_revision, "git_head_unavailable")
        if head != current_revision:
            return _full_scan(previous_revision, current_revision, "current_revision_not_head")
        if not _git_commit_exists(root, previous_revision):
            return _full_scan(previous_revision, current_revision, "previous_revision_unavailable")
        if not _git_commit_exists(root, current_revision):
            return _full_scan(previous_revision, current_revision, "current_revision_unavailable")
        if previous_revision != current_revision:
            ancestor_status = _git_returncode(
                root,
                ("merge-base", "--is-ancestor", previous_revision, current_revision),
            )
            if ancestor_status != 0:
                reason = "history_not_ancestor" if ancestor_status == 1 else "ancestor_check_failed"
                return _full_scan(previous_revision, current_revision, reason)

        changed: set[str] = set()
        removed: set[str] = set()
        git_diff_seconds = 0.0
        if previous_revision != current_revision:
            diff_started = self.timer()
            committed = _committed_name_status(root, previous_revision, current_revision)
            git_diff_seconds += max(0.0, self.timer() - diff_started)
            if committed is None:
                return _full_scan(previous_revision, current_revision, "commit_delta_unavailable")
            changed.update(committed[0])
            removed.update(committed[1])

        diff_started = self.timer()
        working = _git_name_status(
            root,
            ("diff", "--name-status", "-z", "--find-renames", current_revision),
        )
        git_diff_seconds += max(0.0, self.timer() - diff_started)
        if working is None:
            return _full_scan(previous_revision, current_revision, "working_tree_delta_unavailable")
        changed.update(working[0])
        removed.update(working[1])

        untracked_raw = _git_bytes(
            root,
            ("ls-files", "--others", "--exclude-standard", "-z"),
        )
        if untracked_raw is None:
            return _full_scan(previous_revision, current_revision, "untracked_delta_unavailable")
        untracked = _nul_paths(untracked_raw)
        if untracked is None:
            return _full_scan(previous_revision, current_revision, "untracked_path_invalid")
        changed.update(untracked)

        changed.difference_update(removed)
        if any(not _safe_relative_path(path) for path in changed | removed):
            return _full_scan(previous_revision, current_revision, "unsafe_delta_path")

        return GitDeltaPlan(
            mode="git-delta",
            base_revision=previous_revision,
            current_revision=current_revision,
            changed_paths=tuple(sorted(changed)),
            removed_paths=tuple(sorted(removed)),
            git_diff_duration_ms=max(0, round(git_diff_seconds * 1_000)),
        )

def committed_repository_paths(
    workspace: Path, base_revision: str, target_revision: str,
) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """Return affected paths on the target and base sides of two exact commits."""
    for revision in (base_revision, target_revision):
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision):
            raise ValueError("commit diff requires full Git object IDs")
        if _git_text(workspace, ("rev-parse", "--verify", f"{revision}^{{commit}}")) != revision:
            return None
    paths = _committed_name_status(workspace, base_revision, target_revision, with_before=True)
    if paths is None or any(not _safe_relative_path(path) for path in paths[0] | paths[1]):
        return None
    return tuple(sorted(paths[0])), tuple(sorted(paths[1]))


def _committed_name_status(
    workspace: Path, base_revision: str, target_revision: str, *, with_before: bool = False,
) -> tuple[set[str], set[str]] | None:
    return _git_name_status(
        workspace,
        ("diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "--find-renames",
         base_revision, target_revision, "--"),
        with_before=with_before,
    )


def _elapsed_ms(started: float, ended: float) -> int:
    return max(0, round((ended - started) * 1_000))


def _full_scan(
    previous_revision: str | None,
    current_revision: str | None,
    reason: str,
) -> GitDeltaPlan:
    return GitDeltaPlan(
        mode="full-scan",
        base_revision=previous_revision,
        current_revision=current_revision,
        reason=reason,
    )


def _git_commit_exists(workspace: Path, revision: str) -> bool:
    return _git_returncode(workspace, ("cat-file", "-e", f"{revision}^{{commit}}")) == 0


def _git_returncode(workspace: Path, args: Sequence[str]) -> int | None:
    try:
        completed = subprocess.run(
            ["git", "--no-optional-locks", *args],
            cwd=workspace,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.returncode


def _git_text(workspace: Path, args: Sequence[str]) -> str | None:
    payload = _git_bytes(workspace, args)
    if payload is None:
        return None
    return payload.decode("utf-8", errors="replace").strip() or None


def _git_bytes(workspace: Path, args: Sequence[str]) -> bytes | None:
    try:
        completed = subprocess.run(
            ["git", "--no-optional-locks", *args],
            cwd=workspace,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def _git_name_status(
    workspace: Path,
    args: Sequence[str],
    *,
    with_before: bool = False,
) -> tuple[set[str], set[str]] | None:
    payload = _git_bytes(workspace, args)
    if payload is None:
        return None
    tokens = [item for item in payload.split(b"\0") if item]
    changed: set[str] = set()
    removed: set[str] = set()
    index = 0
    while index < len(tokens):
        status = os.fsdecode(tokens[index])
        index += 1
        if not status:
            return None
        code = status[0]
        if code in {"R", "C"}:
            if index + 1 >= len(tokens):
                return None
            old_path = os.fsdecode(tokens[index])
            new_path = os.fsdecode(tokens[index + 1])
            index += 2
            if code == "R":
                removed.add(old_path)
            changed.add(new_path)
            continue
        if index >= len(tokens):
            return None
        path = os.fsdecode(tokens[index])
        index += 1
        if code == "D":
            removed.add(path)
        elif code in {"A", "M", "T"}:
            changed.add(path)
            if with_before and code != "A":
                removed.add(path)
        else:
            return None
    return changed, removed


def _nul_paths(payload: bytes) -> tuple[str, ...] | None:
    paths = tuple(os.fsdecode(item) for item in payload.split(b"\0") if item)
    if any(not _safe_relative_path(path) for path in paths):
        return None
    return paths


def _safe_relative_path(path: str) -> bool:
    candidate = Path(path)
    return bool(path) and not candidate.is_absolute() and ".." not in candidate.parts



def __getattr__(name: str) -> object:
    """Keep historical Solr integration imports without a core vendor dependency."""
    if name in {"RepositorySyncOutcome", "GitAwareSolrSynchronizer"}:
        from fetchcore.backends import solr_incremental

        return getattr(solr_incremental, name)
    raise AttributeError(name)
