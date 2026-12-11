from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest

from fetchcore.application import (
    FederatedBinding, FederatedRetrievalService, FederatedSearchRequest, FederationBudget,
    SearchRequest, SourceReadRequest, SourceReadResult,
)
from fetchcore.retrieval.contracts import (
    AllOf, Anchor, KnowledgeSearchError, KnowledgeSearchResponse, SearchIntent, SearchResult, Term,
)
from fetchcore.retrieval.evidence import EvidenceObservation
from fetchcore.retrieval.source_ref import format_source_ref


class LocalSearch:
    def __init__(self, repo: str, *, barrier: Barrier | None = None) -> None:
        self.repo = repo
        self.barrier = barrier
        self.results = (
            SearchResult("same-id", "same.py", format_source_ref(repo, "same.py"),
                         "code", "identifier", -300 if repo == "o/a" else 999,
                         line_start=2, line_end=3, revision="sha", checksum="chunk",
                         metadata={"source_checksum": "file", "repository": repo}),
        )
        self.requests: list[SearchRequest] = []
        self.source_reads: list[SourceReadRequest] = []
        self.failure: str | None = None

    def search(self, request: SearchRequest) -> KnowledgeSearchResponse:
        self.requests.append(request)
        if self.barrier:
            self.barrier.wait(timeout=3)
        if self.failure:
            raise KnowledgeSearchError("unavailable", category=self.failure)
        return KnowledgeSearchResponse(
            "fixture", "success", self.results,
            {"snapshot_revision": "sha", "output_truncated": False},
        )

    def get_source(self, request: SourceReadRequest) -> SourceReadResult:
        self.source_reads.append(request)
        return SourceReadResult(self.repo, request.source_ref, "same.py", "sha", "identifier", 2, 3, 3, False)


def _authorized() -> None:
    pass


def _fixture(tmp_path: Path) -> tuple[FederatedRetrievalService, dict[str, LocalSearch]]:
    locals_ = {repo: LocalSearch(repo) for repo in ("o/a", "o/b", "o/c", "o/d")}
    return FederatedRetrievalService({
        repo: FederatedBinding(service, _authorized, tmp_path, knowledge_types=("code",))
        for repo, service in locals_.items()
    }), locals_


def test_parallel_rank_and_provenance_are_independent_of_request_order_and_raw_scores(tmp_path: Path) -> None:
    service, locals_ = _fixture(tmp_path)
    barrier = Barrier(2)
    for repo in ("o/a", "o/b"):
        locals_[repo].barrier = barrier
    expression = AllOf((Term("identifier"), Anchor("identifier", "identifier")))
    intent = SearchIntent(canonical_query="original intent", expression=expression)
    request = FederatedSearchRequest(("o/b", "o/a"), SearchRequest(intent=intent, knowledge_types=("code",)))
    result = service.search(request)
    reversed_result = service.search(replace(request, repositories=("o/a", "o/b")))
    assert result.results == reversed_result.results
    assert [(hit.repository, hit.result.id) for hit in result.results] == [("o/a", "same-id"), ("o/b", "same-id")]
    assert all(hit.reciprocal_rank == 1 / 61 for hit in result.results)
    assert [repo.status for repo in result.repositories] == ["searched", "searched", "ignored", "ignored"]
    for hit in result.results:
        candidate = hit.result
        assert candidate is locals_[hit.repository].results[0]
        assert candidate.metadata["source_checksum"] == "file"
        assert locals_[hit.repository].requests[0].intent is intent
        assert locals_[hit.repository].requests[0].limit == 6
        source = service.get_source(SourceReadRequest(
            candidate.source_ref, revision=candidate.revision, checksum="file", line_start=2, line_end=3,
        ))
        assert source.repository == hit.repository
        assert locals_[hit.repository].source_reads[0].repository == hit.repository
        assert locals_[hit.repository].source_reads[0].checksum == "file"

    with pytest.raises(KnowledgeSearchError, match="conflicts"):
        service.get_source(SourceReadRequest(locals_["o/a"].results[0].source_ref, repository="o/b"))
    assert len(locals_["o/b"].source_reads) == 1


@pytest.mark.parametrize(("repositories", "budget", "types", "category"), [
    (("o/a", "outside"), FederationBudget(), (), "unauthorized_repository"),
    (("o/a", "o/a"), FederationBudget(), (), "repository_scope_required"),
    (("o/a", "o/b", "o/c", "o/d"), FederationBudget(local_candidates=7), (), "candidate_budget_exceeded"),
    (("o/a", "o/b"), FederationBudget(), ("docs",), "unauthorized_source"),
])
def test_preflight_rejects_before_any_search(
    tmp_path: Path, repositories: tuple[str, ...], budget: FederationBudget,
    types: tuple[str, ...], category: str,
) -> None:
    service, locals_ = _fixture(tmp_path)
    with pytest.raises(KnowledgeSearchError) as error:
        service.search(FederatedSearchRequest(repositories, SearchRequest(query="x", knowledge_types=types), budget))
    assert error.value.category == category
    assert all(not local.requests for local in locals_.values())


def test_exact_binding_narrows_without_changing_intent(tmp_path: Path) -> None:
    service, locals_ = _fixture(tmp_path)
    anchor = Anchor("source_ref", locals_["o/b"].results[0].source_ref)
    intent = SearchIntent(anchors=(anchor,), expression=Term("identifier"))
    request = FederatedSearchRequest(("o/a", "o/b"), SearchRequest(intent=intent))
    result = service.search(request)
    assert [item.repository for item in result.results] == ["o/b"]
    assert result.repositories[0].category == "source_ref_scope"
    assert not locals_["o/a"].requests
    assert locals_["o/b"].requests[0].intent is intent
    with pytest.raises(KnowledgeSearchError) as error:
        service.search(replace(request, repositories=("o/a", "o/c")))
    assert error.value.category == "unauthorized_repository"
    assert not locals_["o/c"].requests


def test_empty_partial_and_all_failed_are_distinct(tmp_path: Path) -> None:
    service, locals_ = _fixture(tmp_path)
    request = FederatedSearchRequest(("o/a", "o/b"), SearchRequest(query="x"))
    locals_["o/a"].results = locals_["o/b"].results = ()
    assert service.search(request).status == "empty"
    locals_["o/a"].failure = "snapshot_missing"
    partial = service.search(request)
    assert partial.status == "partial"
    assert [item.status for item in partial.repositories[:2]] == ["failed", "empty"]
    assert partial.repositories[0].category == "snapshot_missing"
    locals_["o/b"].failure = "snapshot_revision_mismatch"
    with pytest.raises(KnowledgeSearchError) as error:
        service.search(request)
    assert error.value.category == "federation_all_failed"
    assert [item["category"] for item in error.value.metadata["repositories"]][:2] == [
        "snapshot_missing", "snapshot_revision_mismatch",
    ]


def test_duplicate_local_evidence_keeps_observations_and_global_limit(tmp_path: Path) -> None:
    service, locals_ = _fixture(tmp_path)
    first = locals_["o/a"].results[0]
    observation = EvidenceObservation("identifier", "symbol", "one", first.source_ref)
    locals_["o/a"].results = first, replace(first, observations=(observation,))
    request = FederatedSearchRequest(
        ("o/a", "o/b"), SearchRequest(query="x"), FederationBudget(result_limit=1),
    )
    result = service.search(request)
    assert result.fusion_candidates == 2
    assert result.to_mapping()["fusion"]["output_truncated"] is True
    assert result.repositories[0].candidates_received == 2
    assert result.results[0].result.observations == (observation,)


@pytest.mark.parametrize("mismatch", ["repository", "revision", "identity", "budget"])
def test_invalid_local_protocol_produces_partial_coverage(tmp_path: Path, mismatch: str) -> None:
    service, locals_ = _fixture(tmp_path)
    first = locals_["o/a"].results[0]
    cases = {
        "repository": locals_["o/b"].results,
        "revision": (replace(first, revision="stale"),),
        "identity": (first, replace(first, line_start=1)),
        "budget": (first,) * 7,
    }
    locals_["o/a"].results = cases[mismatch]
    result = service.search(FederatedSearchRequest(("o/a", "o/b"), SearchRequest(query="x")))
    assert result.status == "partial"
    assert result.repositories[0].status == "failed"
    assert result.results[0].repository == "o/b"


def test_cli_and_mcp_use_the_same_federation_response(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import json

    from click.testing import CliRunner
    from fetchcore.cli import main
    from fetchcore.serving.mcp import create_mcp_server
    from mcp.types import CallToolResult

    service, locals_ = _fixture(tmp_path)
    monkeypatch.setattr("fetchcore.cli.federation_from_profiles", lambda *args, **kwargs: service)
    args = [
        "search-federated", "identifier", "--profile", "o/a", "a.yml", "--profile", "o/b", "b.yml",
        "--repo", "o/b", "--repo", "o/a", "--json",
    ]
    cli = CliRunner().invoke(main, args)
    assert cli.exit_code == 0, cli.output
    cli_payload = json.loads(cli.output)["result"]

    async def verify() -> None:
        server = create_mcp_server(service)
        assert {tool.name for tool in await server.list_tools()} == {"search_federated", "get_source"}
        arguments = {"repositories": ["o/a", "o/b"], "query": "identifier"}
        response = await server.call_tool("search_federated", arguments)
        assert isinstance(response, CallToolResult) and not response.is_error
        payload = response.structured_content
        assert payload is not None
        assert payload["results"] == cli_payload["results"]
        assert payload["repositories"][0]["snapshot_revision"] == "sha"
        source = await server.call_tool("get_source", {
            "source_ref": payload["results"][0]["result"]["source_ref"], "checksum": "file",
        })
        assert isinstance(source, CallToolResult) and source.structured_content is not None
        assert source.structured_content["repository"] == "o/a"

        locals_["o/a"].failure = locals_["o/b"].failure = "snapshot_missing"
        response = await server.call_tool("search_federated", arguments)
        assert isinstance(response, CallToolResult) and response.is_error
        assert response.structured_content["error"]["category"] == "federation_all_failed"
        assert response.structured_content["error"]["repositories"][0]["category"] == "snapshot_missing"
        failed = CliRunner().invoke(main, args)
        assert failed.exit_code == 1
        assert json.loads(failed.output)["error"]["category"] == "federation_all_failed"

    asyncio.run(verify())
