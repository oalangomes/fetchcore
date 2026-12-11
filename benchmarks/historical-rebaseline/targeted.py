"""Measure frozen exact cases separately on the already prepared BENCH snapshots."""

from __future__ import annotations

import argparse
from dataclasses import replace
from functools import cache
import json
from pathlib import Path
from time import perf_counter_ns
from urllib.parse import unquote

from fetchcore.application.service import RepositoryBinding, RetrievalApplicationService, SearchRequest
from fetchcore.baseline import BaselineSuite
from fetchcore.retrieval.config import RetrievalConfig
from fetchcore.retrieval.contracts import Anchor, KnowledgeSearchError, SearchIntent

from capture import BENCHMARKS, current_producer, digest, elapsed, git, json_get, observe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("sqlite_data", type=Path)
    parser.add_argument("--solr-port", type=int, required=True)
    args = parser.parse_args()
    producer = current_producer()
    workspace, sqlite_data = (path.resolve(strict=True) for path in (args.workspace, args.sqlite_data))
    assert all(path.is_relative_to("/tmp") for path in (workspace, sqlite_data))
    ground_truth = BENCHMARKS / "baseline-v1/ground-truth.json"
    suite = BaselineSuite.from_mapping(json.loads(ground_truth.read_bytes()))
    repository, revision = (suite.corpus[key] for key in ("repository", "revision"))
    assert git(workspace, "rev-parse", "HEAD").decode().strip() == revision and not git(workspace, "status", "--porcelain")
    suite.validate_workspace_regions(workspace)
    assert args.solr_port > 40000
    solr_url = f"http://127.0.0.1:{args.solr_port}/solr"
    core = "fc-rebaseline-neurotrack"
    inventory = json_get(solr_url + "/admin/cores?action=STATUS&wt=json")["status"]
    assert all(name.startswith("fc-rebaseline-") for name in inventory)
    assert Path(inventory[core]["instanceDir"]).is_relative_to("/tmp")
    settings = {"sqlite": {"data_dir": str(sqlite_data)}, "solr": {"url": solr_url, "collection": core}}

    @cache
    def checksum(path):
        source = git(workspace, "show", f"{revision}:{path}")
        assert source == (workspace / path).read_bytes()
        return digest(source)

    query_path = BENCHMARKS / "search-intent-v2/evidence-queries.json"
    canonical = {row["query_id"]: row["canonical_query"] for row in json.loads(query_path.read_bytes())["queries"]}
    rows = {}
    for case in suite.cases:
        if case.query_id not in {"medication-update-owner-service", "architecture-overview"}:
            continue
        ref, = {region.source_ref for requirement in case.requirements for alt in requirement.alternatives
                for region in alt.regions}
        path = unquote(ref.removeprefix(f"repository://{repository}/"))
        for kind, value in (("path", path), ("source_ref", ref)):
            for representation in ("legacy", "canonical"):
                template = case.intent if representation == "legacy" else SearchIntent(canonical_query=canonical[case.query_id])
                request = SearchRequest(repository=repository, intent=replace(template, anchors=(Anchor(kind, value),)), limit=20)
                for backend, config in settings.items():
                    readers = {}
                    for policy in ("disabled", "exact_unique"):
                        binding = RepositoryBinding(
                            repository, workspace, backend, revision=revision, settings=config,
                            retrieval=RetrievalConfig(targeted=policy),
                        )
                        readers[policy] = RetrievalApplicationService({repository: binding})
                    cells = {policy: [] for policy in readers}
                    order = tuple(readers)
                    for iteration in range(21):
                        for policy in order if iteration % 2 else order[::-1]:
                            start = perf_counter_ns()
                            try:
                                response = readers[policy].search(request)
                            except KnowledgeSearchError as error:
                                if error.category not in {"unsupported_semantics", "unsupported_capability"}:
                                    raise
                                if iteration:
                                    cells[policy].append({"error": error.category, "ms": elapsed(start)})
                                continue
                            ms = elapsed(start)
                            if iteration:
                                observation = observe(response, revision=revision, checksums=checksum, k=20, case=case)
                                cells[policy].append({"ms": ms, "targeted": observation["targeted"],
                                                      "metrics": observation["metrics"],
                                                      "requirements_hit": observation["requirements_hit"]})
                    rows[f"{case.query_id}/{kind}/{representation}/{backend}"] = cells
    print(json.dumps({
        "schema_version": 1, "producer": producer, "corpus": suite.corpus,
        "ground_truth_sha256": digest(ground_truth.read_bytes()), "query_set_sha256": digest(query_path.read_bytes()),
        "k": 20, "warmups": 1, "repetitions": 20, "observations": rows,
    }, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
