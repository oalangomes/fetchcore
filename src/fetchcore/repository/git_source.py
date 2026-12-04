"""Git-backed repository materialization for canonical indexing snapshots.

The provider keeps a persistent bare mirror so historical revisions remain
available for the existing Git delta detector, then exposes one exact revision
through a temporary detached worktree. Repository indexing itself remains
transport-agnostic.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from fetchcore.repository.sources import (
    MaterializedRepository,
    RepositorySourceRequest,
    repository_identity_from_remote,
)


DEFAULT_REPOSITORY_CACHE = Path("~/.cache/fetchcore/repositories").expanduser()
FETCHCORE_REPOSITORY_CACHE_ENV = "FETCHCORE_REPOSITORY_CACHE"
LEGACY_REPOSITORY_CACHE_ENV = "AGENTSORCH_REPOSITORY_CACHE"
DEFAULT_GIT_TIMEOUT_SECONDS = 120.0


class GitRepositorySourceError(ValueError):
    """Raised when a Git repository cannot be safely materialized."""


class GitBranchUnavailable(GitRepositorySourceError):
    """The exact selected branch could not be acquired."""


class GitBranchRevisionChanged(GitRepositorySourceError):
    """The selected branch no longer matches the revision requested by the operator."""


class GitRepositorySourceProvider:
    """Materialize exact Git revisions from a persistent history-preserving mirror."""

    provider_id = "git"

    def __init__(
        self,
        *,
        cache_root: Path | None = None,
        environment: Mapping[str, str] | None = None,
        timeout_seconds: float = DEFAULT_GIT_TIMEOUT_SECONDS,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("Git timeout_seconds must be positive")
        configured_root = (
            os.environ.get(FETCHCORE_REPOSITORY_CACHE_ENV)
            or os.environ.get(LEGACY_REPOSITORY_CACHE_ENV)
        )
        root = (
            cache_root
            if cache_root is not None
            else Path(configured_root).expanduser()
            if configured_root
            else DEFAULT_REPOSITORY_CACHE
        )
        self._configured_cache_root = root.expanduser().absolute()
        self.cache_root = root.expanduser().resolve() / "git"
        self.environment = dict(environment or {})
        self.timeout_seconds = timeout_seconds

    def cache_path_for(self, source: str) -> Path:
        """Return the existing mirror identity without acquiring or refreshing it."""
        return self.cache_root / f"{_cache_key(_safe_remote(source))}.git"

    def validate_cache_paths(self, source: str) -> None:
        """Reject redirected provider-owned cache paths before any Git mutation."""
        paths = (
            self._configured_cache_root, *self._configured_cache_root.parents,
            self.cache_root, self.cache_path_for(source), self.cache_root / "worktrees",
        )
        if any(path.is_symlink() for path in paths):
            raise GitRepositorySourceError("Git cache paths must not contain symlinks")

    @contextmanager
    def materialize(
        self,
        request: RepositorySourceRequest,
        *,
        refresh: bool = True,
        follow_branch: bool = False,
    ) -> Iterator[MaterializedRepository]:
        remote = str(request.source).strip()
        if not remote:
            raise GitRepositorySourceError("Git repository source must not be empty")

        safe_remote = _safe_remote(remote)
        self.validate_cache_paths(remote)
        repository = request.repository or repository_identity_from_remote(
            safe_remote,
            fallback="repository",
        )
        mirror = self.cache_path_for(remote)
        if not refresh and (not request.revision or not mirror.is_dir()):
            raise GitRepositorySourceError("Cached materialization requires a mirror and pinned revision")
        if refresh:
            self.cache_root.mkdir(parents=True, exist_ok=True)
        if follow_branch:
            if not refresh or request.branch is None:
                raise GitRepositorySourceError("Branch materialization requires an explicit branch")
            self._initialize_branch_cache(remote, mirror)
        self._ensure_mirror(
            remote, safe_remote=safe_remote, mirror=mirror, allow_clone=refresh and not follow_branch,
        )
        if refresh and not follow_branch:
            self._fetch_mirror(mirror, safe_remote=safe_remote)

        branch = request.branch or self._default_branch(mirror)
        private_ref = None
        if follow_branch:
            assert branch is not None
            if self._run(("check-ref-format", f"refs/heads/{branch}")).returncode != 0:
                raise GitBranchUnavailable("Invalid selected branch")
            private_ref = f"refs/fetchcore/branch-sync/{uuid4().hex}"

        workspace = None
        try:
            if private_ref is not None:
                try:
                    self._git(
                        ("--git-dir", str(mirror), "fetch", "--no-tags", "--no-prune",
                         "--no-write-fetch-head", "--no-recurse-submodules", "--refmap=",
                         "origin", f"refs/heads/{branch}:{private_ref}"),
                        operation="fetch the selected branch",
                        sensitive_values=(remote,),
                    )
                except GitRepositorySourceError as exc:
                    raise GitBranchUnavailable("The selected branch could not be acquired") from exc
                revision = self._resolve_revision(mirror, private_ref)
                if request.revision is not None and request.revision != revision:
                    raise GitBranchRevisionChanged("The selected branch advanced or changed since planning")
            else:
                revision = self._resolve_revision(mirror, request.revision or branch or "HEAD")
            worktree_parent = self.cache_root / "worktrees"
            worktree_parent.mkdir(parents=True, exist_ok=True)
            workspace = Path(tempfile.mkdtemp(prefix=f"{_safe_name(repository)}-", dir=worktree_parent))
            # Git worktree requires the destination itself not to exist.
            workspace.rmdir()
            self._git(
                (
                    "--git-dir",
                    str(mirror),
                    "worktree",
                    "add",
                    "--detach",
                    str(workspace),
                    revision,
                ),
                operation="materialize worktree",
                sensitive_values=(remote,),
            )
            yield MaterializedRepository(
                workspace=workspace.resolve(),
                repository=repository,
                branch=branch,
                revision=revision,
                provider=self.provider_id,
                source_ref=f"git:{repository}@{revision}",
            )
        finally:
            if workspace is not None and workspace.exists():
                try:
                    self._git(
                        (
                            "--git-dir",
                            str(mirror),
                            "worktree",
                            "remove",
                            "--force",
                            str(workspace),
                        ),
                        operation="remove worktree",
                        sensitive_values=(remote,),
                    )
                except GitRepositorySourceError:
                    shutil.rmtree(workspace, ignore_errors=True)
            if private_ref is not None:
                self._git_best_effort(("--git-dir", str(mirror), "update-ref", "-d", private_ref))
            if refresh and not follow_branch:
                self._git_best_effort(("--git-dir", str(mirror), "worktree", "prune"))

    def _initialize_branch_cache(self, remote: str, mirror: Path) -> None:
        if mirror.exists():
            return
        # Publish only a complete cache when multiple scoped operations first see a local source.
        with tempfile.TemporaryDirectory(prefix="branch-cache-", dir=self.cache_root) as directory:
            candidate = Path(directory) / "repository.git"
            self._git(("init", "--bare", str(candidate)), operation="initialize Git cache")
            self._git(("--git-dir", str(candidate), "remote", "add", "origin", remote),
                      operation="configure Git source", sensitive_values=(remote,))
            try:
                candidate.rename(mirror)
            except OSError:
                if not mirror.is_dir():
                    raise

    def _ensure_mirror(
        self, remote: str, *, safe_remote: str, mirror: Path, allow_clone: bool = True,
    ) -> None:
        if mirror.exists():
            if not mirror.is_dir():
                raise GitRepositorySourceError(
                    f"Git mirror cache path is not a directory: {mirror}"
                )
            bare = self._git(
                ("--git-dir", str(mirror), "rev-parse", "--is-bare-repository"),
                operation="validate mirror cache",
                sensitive_values=(remote,),
            )
            if bare.strip() != "true":
                raise GitRepositorySourceError(
                    f"Git mirror cache is not a bare repository: {mirror}"
                )
            origin = self._git(
                ("--git-dir", str(mirror), "remote", "get-url", "origin"),
                operation="validate mirror origin",
            )
            # Git stores local clone origins as absolute paths, even when the caller
            # supplied a relative path. Compare those without changing persisted cache keys.
            same_local_source = (
                ":" not in remote and ":" not in origin
                and Path(remote).resolve() == Path(origin).resolve()
            )
            if not same_local_source and _cache_key(_safe_remote(origin)) != _cache_key(safe_remote):
                raise GitRepositorySourceError("Git mirror origin does not match requested source")
            return

        if not allow_clone:
            raise GitRepositorySourceError("Registered Git mirror is absent")
        try:
            self._git(
                ("clone", "--mirror", remote, str(mirror)),
                operation=f"clone mirror {safe_remote}",
                sensitive_values=(remote,),
            )
        except GitRepositorySourceError:
            shutil.rmtree(mirror, ignore_errors=True)
            raise

    def _fetch_mirror(self, mirror: Path, *, safe_remote: str) -> None:
        self._git(
            ("--git-dir", str(mirror), "fetch", "--prune", "origin"),
            operation=f"fetch mirror {safe_remote}",
        )

    def _default_branch(self, mirror: Path) -> str | None:
        value = self._git_optional(
            ("--git-dir", str(mirror), "symbolic-ref", "--short", "HEAD")
        )
        if value is None:
            return None
        return value.removeprefix("refs/heads/") or None

    def _resolve_revision(self, mirror: Path, revision: str) -> str:
        candidates = [revision]
        if not revision.startswith("refs/"):
            candidates.insert(0, f"refs/heads/{revision}")
        for candidate in candidates:
            value = self._git_optional(
                (
                    "--git-dir",
                    str(mirror),
                    "rev-parse",
                    "--verify",
                    f"{candidate}^{{commit}}",
                )
            )
            if value:
                return value
        raise GitRepositorySourceError(
            f"Git revision could not be resolved from mirror: {revision!r}"
        )

    def _git(
        self,
        args: Sequence[str],
        *,
        operation: str,
        sensitive_values: Sequence[str] = (),
    ) -> str:
        completed = self._run(args)
        if completed.returncode == 0:
            return completed.stdout.strip()
        message = completed.stderr.strip() or completed.stdout.strip() or "Git command failed"
        for value in sensitive_values:
            if value:
                message = message.replace(value, _safe_remote(value))
        raise GitRepositorySourceError(f"{operation} failed: {message}")

    def _git_optional(self, args: Sequence[str]) -> str | None:
        completed = self._run(args)
        if completed.returncode != 0:
            return None
        return completed.stdout.strip() or None

    def _git_best_effort(self, args: Sequence[str]) -> None:
        try:
            self._run(args)
        except GitRepositorySourceError:
            return

    def _run(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        environment = dict(os.environ)
        environment.update(self.environment)
        # A caller (including a Git hook) may carry repository-local settings.
        # Every Git invocation here is bound to an explicit source or owned cache.
        for name in (
            "GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_NAMESPACE",
            "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        ):
            environment.pop(name, None)
        environment["GIT_TERMINAL_PROMPT"] = "0"
        try:
            return subprocess.run(
                ["git", *args],
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
                env=environment,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise GitRepositorySourceError("unable to execute Git") from exc


def _safe_remote(remote: str) -> str:
    """Remove URL userinfo so cache identity and diagnostics never require secrets."""

    value = remote.strip()
    if "://" not in value:
        return value
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    try:
        port = parsed.port
    except ValueError:
        port = None
    if port is not None:
        host = f"{host}:{port}"
    return urlunsplit((parsed.scheme, host, parsed.path, parsed.query, parsed.fragment))


def _cache_key(remote: str) -> str:
    normalized = remote.strip().removesuffix("/").removesuffix(".git")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def _safe_name(repository: str) -> str:
    value = "".join(
        character if character.isalnum() or character in "-_" else "-"
        for character in repository
    )
    value = value.strip("-")
    return (value or "repository")[:80]
