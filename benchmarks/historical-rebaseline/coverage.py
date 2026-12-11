"""Locate reviewed spans in the persisted corpus and the actual RRF input windows."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path

from fetchcore.adapters.retrieval.solr.backend import SolrSettings, UrllibSolrTransport
from fetchcore.adapters.retrieval.solr.index_contract import IndexContractSolrIndexStore
from fetchcore.baseline import BaselineSuite, RetrievalResultSpan
from fetchcore.knowledge.semantic_digest import semantic_corpus_digest_v1
from fetchcore.projection import corpus_checksum

from capture import BENCHMARKS, TRUTH, current_producer, digest, json_get, requirements_hit
from summarize import read


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("fetchcore", "neurotrack", "retrievalgate"))
    parser.add_argument("capture", type=Path)
    parser.add_argument("--solr-port", type=int, required=True)
    args = parser.parse_args()
    current_producer()
    capture = read(args.capture)
    suite = BaselineSuite.from_mapping(read(BENCHMARKS / TRUTH[args.profile]))
    repository, revision = (suite.corpus[key] for key in ("repository", "revision"))
    assert args.solr_port > 40000
    url = f"http://127.0.0.1:{args.solr_port}/solr"
    name = f"fc-rebaseline-{args.profile}-vectors"
    inventory = json_get(url + "/admin/cores?action=STATUS&wt=json")["status"]
    assert all(core.startswith("fc-rebaseline-") for core in inventory)
    assert Path(inventory[name]["instanceDir"]).is_relative_to("/tmp")
    settings = SolrSettings(url=url, collection=name)
    store = IndexContractSolrIndexStore(UrllibSolrTransport(settings), settings)
    snapshot = store.load_snapshot(repository)
    documents = store.load_documents(repository)
    assert snapshot.revision == revision
    assert corpus_checksum(documents) == snapshot.corpus_checksum == capture["canonical"]["corpus_checksum"]
    assert semantic_corpus_digest_v1(documents) == snapshot.semantic_corpus_digest == capture["canonical"]["semantic_corpus_digest"]
    by_source = defaultdict(list)
    for document in documents:
        by_source[document.source_ref].append(document)
    rows = {}
    for case in suite.cases:
        locations = {region.source_ref for requirement in case.truth.requirements for alt in requirement.alternatives
                     for region in alt.regions}
        admitted = {doc.id: doc for ref in locations for doc in by_source[ref]}
        spans = {key: RetrievalResultSpan(1, key, doc.source_ref, doc.line_start, doc.line_end)
                 for key, doc in admitted.items()}
        available = set(requirements_hit(case, tuple(spans.values())))
        missing = {req.id for req in case.truth.requirements} - available
        rows[case.query_id] = row = {"in_canonical_corpus": sorted(available), "absent_from_canonical_corpus": sorted(missing)}
        for protocol, queries in capture["queries"].items():
            arm = queries[case.query_id]["arms"].get("solr-hybrid")
            if not arm:
                continue
            for key, outcome in arm["outcomes"].items():
                fusion = outcome["fusion"]["fusion_input"]["candidates"]
                pool = {candidate["candidate_id"] for candidate in fusion}
                pooled = set(requirements_hit(case, tuple(spans[ident] for ident in sorted(pool & spans.keys()))))
                final = set(outcome["requirements_hit"])
                assert final <= pooled <= available
                row.setdefault("windows", {}).setdefault(protocol, {})[key] = {
                    "in_actual_rrf_input": sorted(pooled), "absent_from_actual_rrf_input": sorted(available - pooled),
                    "lost_at_rrf_cutoff": sorted(pooled - final), "in_final_top_k": sorted(final),
                }
    print(json.dumps({"schema_version": 1, "corpus": capture["corpus"], "revision": revision,
                      "vector_capture_sha256": digest(args.capture.read_bytes()),
                      "semantic_corpus_digest": snapshot.semantic_corpus_digest,
                      "queries": rows}, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
