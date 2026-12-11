"""Audit the holdout's coverage ceiling and paired changes from existing results."""

from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path

from fetchcore.baseline import BaselineSuite, RetrievalResultSpan, evaluate_line_budgeted_evidence

from generate import read_only, write_json


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()

    truth = BaselineSuite.from_mapping(json.loads((args.run / "holdout.json").read_bytes()))
    with closing(read_only(args.snapshot)) as db:
        source_spans = {}
        for (payload,) in db.execute("SELECT payload FROM documents ORDER BY id"):
            doc = json.loads(payload)
            spans = source_spans.setdefault(doc["source_ref"], [])
            spans.append((doc["id"], doc["source_ref"], doc["line_start"], doc["line_end"]))

    coverage = {}
    for case in truth.cases:
        refs = {
            region.source_ref for requirement in case.truth.requirements
            for alternative in requirement.alternatives for region in alternative.regions
        }
        spans = [
            RetrievalResultSpan(rank, *fields)
            for rank, fields in enumerate((span for ref in sorted(refs) for span in source_spans.get(ref, ())), 1)
        ]
        lines = max(1, sum(span.line_count for span in spans))
        recall, = evaluate_line_budgeted_evidence(case.truth, spans, budgets=(lines,))
        coverage[case.query_id] = {
            "full_corpus_evidence_recall": recall.evidence_recall,
            "canonical_spans_in_relevant_sources": len(spans),
        }
    write_json(args.run / "holdout-coverage.json", coverage)

    results = json.loads((args.run / "results-by-query.json").read_bytes())
    deltas = {}
    for suite in ("historical", "holdout"):
        deltas[suite] = {}
        for query, row in results[suite].items():
            paired = {}
            for k, control in row["control"]["observed"].items():
                before = set(control["requirements_hit"])
                after = set(row["experiment"]["observed"][k]["requirements_hit"])
                paired[k] = {"lost": sorted(before - after), "new": sorted(after - before)}
            deltas[suite][query] = paired
    write_json(args.run / "evidence-deltas-by-query.json", deltas)


if __name__ == "__main__":
    main()
