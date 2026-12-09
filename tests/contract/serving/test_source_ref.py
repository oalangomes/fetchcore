from __future__ import annotations

import asyncio
import hashlib
import subprocess
from pathlib import Path

import pytest

from fetchcore.application import (
    RepositoryBinding, RetrievalApplicationService, SearchRequest, ServingLimits, SourceReadRequest,
)
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.mcp_server import create_mcp_server
from fetchcore.retrieval.contracts import KnowledgeSearchError
from fetchcore.retrieval.source_ref import _unsafe_windows_path

REPO = "owner/repo"
PREFIX = f"repository://{REPO}/"
FILES = {
    "a.md": ("a.md", "plainmarker"),
    "a#b.md": ("a%23b.md", "hashmarker"),
    "a%23b.md": ("a%2523b.md", "encodedtextmarker"),
    "a%b.md": ("a%25b.md", "percentmarker"),
    "título de teste.md": ("t%C3%ADtulo%20de%20teste.md", "unicodemarker"),
    "a": ("a", "wrongfilemarker"),
}


def _git(workspace: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=workspace)


def test_windows_path_validation_uses_supported_stdlib() -> None:
    assert _unsafe_windows_path("docs/file.md:stream")
    assert _unsafe_windows_path("docs/CON.md")
    assert _unsafe_windows_path("docs/file.md.")
    assert not _unsafe_windows_path("docs/a#b%23.md")


@pytest.fixture
def source_repo(tmp_path: Path) -> tuple[Path, str]:
    workspace = tmp_path / "repo"
    (workspace / "docs").mkdir(parents=True)
    for filename, (_, marker) in FILES.items():
        (workspace / "docs" / filename).write_text(
            f"# {marker}\n\n{marker} line three\n{marker} line four\n\nEnd.\n", encoding="utf-8",
        )
    (workspace / "docs" / "%2e%2e").write_text("literal dot token", encoding="utf-8")
    (workspace / "docs" / "empty.md").touch()
    _git(workspace, "init", "-q")
    _git(workspace, "add", ".")
    _git(workspace, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
         "commit", "-qm", "fixture")
    return workspace, _git(workspace, "rev-parse", "HEAD").decode().strip()


@pytest.mark.parametrize("filename", [name for name in FILES if name != "a"])
def test_committed_source_round_trip(source_repo: tuple[Path, str], filename: str) -> None:
    workspace, revision = source_repo
    encoded, marker = FILES[filename]
    path = f"docs/{filename}"
    reference = f"{PREFIX}docs/{encoded}"
    payload = _git(workspace, "cat-file", "blob", f"{revision}:{path}")
    checksum = "sha256:" + hashlib.sha256(payload).hexdigest()
    runtime = prepare_repository_index_runtime(workspace, repository=REPO, branch=None, revision=None)
    indexed = runtime.indexer.index(workspace)
    document = next(item for item in indexed.documents if item.path == path)
    assert (document.source_ref, document.repository, document.revision) == (reference, REPO, revision)
    assert (document.provenance.source_ref, document.provenance.source_checksum,
            document.provenance.revision) == (reference, checksum, revision)

    app = RetrievalApplicationService({REPO: RepositoryBinding(REPO, workspace, "local-semantic", revision)})
    response = app.search(SearchRequest(query=marker, repository=REPO))
    hit = next(result for result in response.results if result.source == path)
    assert (hit.source_ref, hit.revision, hit.metadata["document_checksum"]) == (reference, revision, checksum)
    full = app.get_source(SourceReadRequest(hit.source_ref, REPO, revision=revision, checksum=checksum))
    assert (full.repository, full.path, full.content) == (REPO, path, payload.decode().rstrip("\n"))
    assert full.revision == revision

    request = {"source_ref": f"{hit.source_ref}#L2-L4", "repository": REPO,
               "revision": hit.revision, "checksum": checksum}
    ranged = app.get_source(SourceReadRequest(**request))
    assert (ranged.path, ranged.source_ref, ranged.line_start, ranged.line_end, ranged.content) == (
        path, request["source_ref"], 2, 4, "\n".join(payload.decode().splitlines()[1:4]),
    )
    result = asyncio.run(create_mcp_server(app).call_tool("get_source", request))
    assert not result.is_error
    assert result.structured_content == ranged.to_mapping()


@pytest.mark.parametrize(("reference", "category"), [
    ("docs/a%.md", "unauthorized_source"),
    ("docs/a%2.md", "unauthorized_source"),
    ("docs/a%GG.md", "unauthorized_source"),
    ("docs/a%FF.md", "unauthorized_source"),
    ("docs/a%00.md", "unauthorized_source"),
    ("docs%2Fa.md", "unauthorized_source"),
    ("docs%2fa.md", "unauthorized_source"),
    ("docs%5Ca.md", "unauthorized_source"),
    (r"docs\a.md", "unauthorized_source"),
    ("/docs/a.md", "unauthorized_source"),
    ("C:/docs/a.md", "unauthorized_source"),
    ("docs/../docs/a.md", "unauthorized_source"),
    ("docs/%2e%2e/docs/a.md", "unauthorized_source"),
    ("docs/%252e%252e", "unauthorized_source"),
    ("docs/%252e%252e%252fa.md", "unauthorized_source"),
    ("docs//a.md", "unauthorized_source"),
    ("docs/a#b.md", "schema_mismatch"),
    ("docs/a.md#", "schema_mismatch"),
    ("docs/a.md#L2-L4#L1", "schema_mismatch"),
    ("docs/a.md#%4C2", "schema_mismatch"),
    ("docs/a.md#L0", "schema_mismatch"),
    ("docs/a.md#L4-L2", "schema_mismatch"),
    ("docs/a.md#L2-L7", "schema_mismatch"),
    ("docs/empty.md#L1", "schema_mismatch"),
])
def test_source_ref_rejects_invalid_paths_and_spans(
    source_repo: tuple[Path, str], reference: str, category: str,
) -> None:
    workspace, revision = source_repo
    app = RetrievalApplicationService({REPO: RepositoryBinding(REPO, workspace, "local-semantic", revision)})
    with pytest.raises(KnowledgeSearchError) as caught:
        app.get_source(SourceReadRequest(PREFIX + reference))
    assert caught.value.category == category


def test_source_ref_fragment_preconditions_and_limits(
    source_repo: tuple[Path, str], tmp_path: Path,
) -> None:
    workspace, revision = source_repo
    outside = tmp_path / "outside.md"
    outside.write_text("outside", encoding="utf-8")
    (workspace / "docs" / "outside#alias.md").symlink_to(outside)
    app = RetrievalApplicationService(
        {REPO: RepositoryBinding(REPO, workspace, "local-semantic", revision,
                                 repository_paths=("docs",))},
        limits=ServingLimits(source_lines=3, context_lines=1),
    )
    reference = PREFIX + "docs/a%23b.md#L2-L4"
    assert app.get_source(SourceReadRequest(reference, line_start=3)).line_start == 3
    context = app.get_source(SourceReadRequest(reference, context_lines=1))
    assert (context.line_start, context.line_end, context.truncated) == (1, 3, True)
    assert app.get_source(SourceReadRequest("docs/a%23b.md#L2", REPO)).line_end == 2
    for request, category in [
        (SourceReadRequest(reference, "other/repo"), "unauthorized_repository"),
        (SourceReadRequest(reference, line_start=1), "schema_mismatch"),
        (SourceReadRequest(reference, line_start=2, line_end=5), "schema_mismatch"),
        (SourceReadRequest(reference, line_end=4), "schema_mismatch"),
        (SourceReadRequest(reference, context_lines=2), "schema_mismatch"),
        (SourceReadRequest(reference, revision="stale"), "source_revision_mismatch"),
        (SourceReadRequest(reference, checksum="sha256:other"), "source_revision_mismatch"),
        (SourceReadRequest(PREFIX + "docs/outside%23alias.md"), "unauthorized_source"),
    ]:
        with pytest.raises(KnowledgeSearchError) as caught:
            app.get_source(request)
        assert caught.value.category == category

    restricted = RetrievalApplicationService({
        REPO: RepositoryBinding(REPO, workspace, "local-semantic", revision,
                                repository_paths=("docs/a%23b.md",)),
    })
    assert restricted.get_source(SourceReadRequest(PREFIX + "docs/a%2523b.md")).path == "docs/a%23b.md"
    with pytest.raises(KnowledgeSearchError) as denied:
        restricted.get_source(SourceReadRequest(reference))
    assert denied.value.category == "unauthorized_source"
