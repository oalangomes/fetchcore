"""Replay the typed protocol's exact route queries against the attested BENCH."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from time import perf_counter_ns

from fetchcore.application.composition import BackendRegistry
from fetchcore.retrieval.contracts import Anchor, SearchScope

from capture import BENCHMARKS, ROOT, current_producer, digest, elapsed, git, json_get, module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("lexical_capture", type=Path)
    parser.add_argument("--solr-port", type=int, required=True)
    args = parser.parse_args()
    producer = current_producer()
    from summarize import read

    captured = read(args.lexical_capture)
    workspace = args.workspace.resolve(strict=True)
    assert workspace.is_relative_to("/tmp") and args.solr_port > 40000
    truth_path = BENCHMARKS / "typed-knowledge-retrieval/ground-truth.json"
    truth = json.loads(truth_path.read_bytes())
    repository, revision = (truth["corpus"][key] for key in ("repository", "revision"))
    assert git(workspace, "rev-parse", "HEAD").decode().strip() == revision and not git(workspace, "status", "--porcelain")
    assert captured["ground_truth_sha256"] == digest(truth_path.read_bytes())
    sys.path.insert(0, str(truth_path.parent))
    frozen = module("rebaseline_typed", truth_path.parent / "run.py")
    sys.path.insert(0, str(ROOT / "tests/acceptance/acquisition"))
    _, documents, expected_ids = frozen.preflight(workspace, truth_path)
    routes = frozen._targeted_route_analysis(documents, truth, expected_ids)
    url = f"http://127.0.0.1:{args.solr_port}/solr"
    core = "fc-rebaseline-typed"
    inventory = json_get(url + "/admin/cores?action=STATUS&wt=json")["status"]
    assert all(name.startswith("fc-rebaseline-") for name in inventory)
    assert Path(inventory[core]["instanceDir"]).is_relative_to("/tmp")
    settings = {"url": url, "collection": core, "diagnostic_candidate_window": 80}
    solr_settings = frozen.SolrSettings.from_mapping(settings)
    store = frozen.SolrIndexStore(frozen.UrllibSolrTransport(solr_settings), solr_settings)
    snapshot = store.load_snapshot(repository)
    assert snapshot.corpus_checksum == captured["canonical"]["corpus_checksum"]
    assert snapshot.semantic_corpus_digest == captured["canonical"]["semantic_corpus_digest"]
    assert snapshot.projection_fingerprint == captured["snapshots"]["solr"]["projection_fingerprint"]
    scope = SearchScope(workspace=workspace, repository=repository, revision=revision,
                        knowledge_types=("code", "documentation", "configuration"), max_results=20, settings=settings)
    backend = BackendRegistry().create("solr")
    rows = {}
    for case in truth["acquisition_cases"]:
        key = case["id"]
        if key not in routes:
            continue
        row = rows[key] = {"route_analysis": routes[key], "samples": []}
        label = {**case, "repository": repository}
        for _ in range(5):
            start = perf_counter_ns()
            response = backend.lookup_exact(Anchor("route", case["route"]), scope)
            ms = elapsed(start)
            assert response.status in {"found", "not_found"}
            assert all(hit.revision == revision and hit.source_ref.startswith(f"repository://{repository}/")
                       for hit in response.results)
            row["samples"].append({"ms": ms, "metrics": frozen.evaluate(response, label, expected_ids[key], k=20),
                                   "ranked_ids": [hit.id for hit in response.results]})
    print(json.dumps({
        "schema_version": 1, "producer": producer, "corpus": truth["corpus"],
        "source_capture_sha256": digest(args.lexical_capture.read_bytes()),
        "effective_k": 2, "repetitions": 5, "observations": rows,
    }, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
