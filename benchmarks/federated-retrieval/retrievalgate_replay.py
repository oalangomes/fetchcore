#!/usr/bin/env python3
"""Export or serve frozen labeled rankings for the external retrievalgate CLI."""

import argparse
import json
from pathlib import Path
import sys


def prepare(data, truth, output):
    output.mkdir()
    for scenario in truth["scenarios"]:
        labels = sorted({label for group in scenario["groups"] for label in group})
        if not labels:
            continue
        for arm in data["scenarios"][scenario["id"]]["arms"]:
            name = f"{scenario['id']}--{arm}"
            spec = {
                "schema_version": 1,
                "id": name,
                "query": scenario["question"],
                "top_k": data["global_k"],
                "ground_truth": {"relevant": labels, "exhaustive": False},
                "gates": {"recall": {"min": 1.0}},
            }
            # JSON is also valid YAML for the scenario reader.
            (output / f"{name}.yaml").write_text(json.dumps(spec, ensure_ascii=False) + "\n", encoding="utf-8")


def replay(data, request):
    case, arm = request["scenario_id"].split("--", 1)
    ranked = data["scenarios"][case]["arms"][arm]["ranked"][:request["top_k"]]
    seen = set()
    result = []
    for rank, item in enumerate(ranked, 1):
        fresh = [label for label in item["labels"] if label not in seen]
        if len(fresh) > 1:
            raise ValueError("retrievalgate cannot represent multiple new evidence labels at one rank")
        key = fresh[0] if fresh else f"unlabeled-rank-{rank}"
        seen.add(key)
        result.append({"id": key})
    return {"protocol_version": 1, "results": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--prepare", type=Path, metavar="SCENARIO_DIRECTORY")
    args = parser.parse_args()
    data = json.loads(args.receipt.read_bytes())
    if args.prepare is not None:
        truth = json.loads(Path(__file__).with_name("ground-truth.json").read_bytes())
        prepare(data, truth, args.prepare)
    else:
        print(json.dumps(replay(data, json.load(sys.stdin))))


if __name__ == "__main__":
    main()
