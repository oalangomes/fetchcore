"""Read canonical repository references without decoding their delimiters."""

from __future__ import annotations

import ntpath
import os
import re
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from urllib.parse import quote, unquote

from .contracts import KnowledgeSearchError

_SCHEME = "repository://"
_LINE_FRAGMENT = re.compile(r"L([1-9][0-9]*)(?:-L([1-9][0-9]*))?")
_BAD_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})|%2f|%5c", re.IGNORECASE)
_PARENT_SEGMENT = re.compile(r"(?:^|/|%2f|%5c)(?:\.|%2e){2}(?:$|/|%2f|%5c)", re.IGNORECASE)
_DRIVE_PREFIX = re.compile(r"[a-zA-Z]:")
_URI_SCHEME = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*:")


def _repository_prefix(repository: str) -> str:
    return f"{_SCHEME}{quote(repository, safe='/.:@')}/"


def format_source_ref(repository: str, path: str) -> str:
    """Build a file-level lookup key using the existing persisted encoding."""
    return _repository_prefix(repository) + quote(path, safe="/")


def is_repository_source_ref(source_ref: str) -> bool:
    return source_ref.strip().startswith(_SCHEME)


def _matching_prefix(raw: str, repository: str) -> str | None:
    canonical = _repository_prefix(repository)
    if raw.startswith(canonical):
        return canonical
    # Preserve directly spelled Unicode repository names from older callers.
    legacy = f"{_SCHEME}{repository}/"
    return legacy if raw.startswith(legacy) else None


def resolve_source_ref_repository_matches(
    source_ref: str, repositories: tuple[str, ...],
) -> tuple[str, ...]:
    raw = source_ref.strip().partition("#")[0]
    return tuple(_repository_matches(raw, repositories))


def _repository_matches(raw: str, repositories: tuple[str, ...]) -> dict[str, str]:
    return {repo: prefix for repo in repositories if (prefix := _matching_prefix(raw, repo)) is not None}


@dataclass(frozen=True)
class ParsedSourceRef:
    path: str
    repository: str | None
    lines: tuple[int, int] | None

    def line_range(self, start: int | None, end: int | None) -> tuple[int | None, int | None]:
        if self.lines is None:
            return start, end
        first, last = self.lines
        if start is None and end is None:
            return first, last
        if start is None or not first <= start <= (end if end is not None else start) <= last:
            raise KnowledgeSearchError("explicit line range falls outside source_ref fragment",
                                       category="schema_mismatch")
        return start, end


def validate_repository_path(path: str, *, canonical: bool = True) -> str:
    """Validate a decoded path without interpreting any remaining percent escapes."""
    normalized = PurePosixPath(path)
    if (
        not path.strip() or not normalized.parts or normalized.is_absolute()
        or _DRIVE_PREFIX.match(path) or "\\" in path
        or any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF for char in path)
        or _PARENT_SEGMENT.search(path)
        or (canonical and normalized.as_posix() != path)
        or (os.name == "nt" and _unsafe_windows_path(path))
    ):
        raise KnowledgeSearchError("source_ref contains an invalid repository path",
                                   category="unauthorized_source")
    return normalized.as_posix()


def _unsafe_windows_path(path: str) -> bool:
    is_reserved = getattr(ntpath, "isreserved", None)
    if is_reserved is not None:
        return bool(is_reserved(path))
    return any(":" in part or part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
               for part in path.split("/"))


def parse_source_ref(source_ref: str, repositories: tuple[str, ...]) -> ParsedSourceRef:
    raw_path, delimiter, fragment = source_ref.strip().partition("#")
    lines = None
    if delimiter:
        match = _LINE_FRAGMENT.fullmatch(fragment)
        if match is None:
            raise KnowledgeSearchError("invalid source_ref line fragment", category="schema_mismatch")
        try:
            start = int(match[1])
            end = int(match[2]) if match[2] is not None else start
        except ValueError as exc:
            raise KnowledgeSearchError("invalid source_ref line fragment", category="schema_mismatch") from exc
        if end < start:
            raise KnowledgeSearchError("invalid source_ref line range", category="schema_mismatch")
        lines = (start, end)

    repository = None
    canonical = raw_path.startswith(_SCHEME)
    if canonical:
        matches = _repository_matches(raw_path, repositories)
        if len(matches) != 1:
            raise KnowledgeSearchError("repository source_ref is outside the authorized serving scope",
                                       category="unauthorized_repository")
        repository, prefix = next(iter(matches.items()))
        raw_path = raw_path.removeprefix(prefix)
    elif _URI_SCHEME.match(raw_path):
        raise KnowledgeSearchError("unsupported source_ref scheme", category="unauthorized_source")
    if _BAD_ESCAPE.search(raw_path):
        raise KnowledgeSearchError("invalid source_ref path encoding", category="unauthorized_source")
    try:
        path = unquote(raw_path, errors="strict")
    except UnicodeDecodeError as exc:
        raise KnowledgeSearchError("invalid source_ref path encoding", category="unauthorized_source") from exc
    return ParsedSourceRef(validate_repository_path(path, canonical=canonical), repository, lines)
