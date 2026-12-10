"""Compare duplicate MCP representations on the archived K3 responses."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
from statistics import median


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    evidence = args.evidence
    manifest = evidence / "SHA256SUMS"
    checked = {}
    for line in manifest.read_text().splitlines():
        digest, path = line.split(maxsplit=1)
        file = (evidence / path).resolve()
        if (
            not file.is_relative_to(evidence.resolve())
            or hashlib.sha256(file.read_bytes()).hexdigest() != digest
        ):
            raise ValueError(f"K3 manifest mismatch for {path}")
        checked[file] = digest

    rows = defaultdict(list)
    unavailable = 0
    files = [*evidence.glob("matrix/*/mcp.jsonl"), *evidence.glob("matrix-compact/*/mcp.jsonl")]
    for path in sorted(files):
        if path.resolve() not in checked:
            raise ValueError(f"unchecked K3 trace: {path}")
        corpus = "open-webui" if path.parent.name.startswith("open-webui-") else "green-gis"
        for line in path.read_text().splitlines():
            call = json.loads(line)
            if call["tool"] not in {"search", "navigate_graph", "find_symbol", "get_source"}:
                continue
            result = call.get("raw") or {}
            structured = result.get("structuredContent")
            if result.get("isError") or structured is None:
                unavailable += 1
                continue
            (text,) = result["content"]
            if text["type"] != "text" or json.loads(text["text"]) != structured:
                raise ValueError(f"divergent K3 representations in {path}")
            single = compact(structured)
            rows[f"{corpus}/{call['tool']}"].append(
                {
                    "both_context_chars": len(text["text"]) + len(single),
                    "one_context_chars": len(single),
                    "both_context_bytes": len(text["text"].encode()) + len(single.encode()),
                    "one_context_bytes": len(single.encode()),
                }
            )
    matrix = evidence / "analysis/matrix.json"
    if matrix.resolve() not in checked or not rows:
        raise ValueError("missing K3 matrix or replay results")
    sessions = json.loads(matrix.read_text())
    print(
        json.dumps(
            {
                "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
                "manifest_files": len(checked),
                "sessions": len(sessions),
                "sessions_with_both_rendered": sum(
                    bool(s["rendered_envelopes_with_both_forms"]) for s in sessions
                ),
                "unavailable_or_error": unavailable,
                "cells": {
                    cell: {
                        "calls": len(entries),
                        "all_equal_after_decoding": True,
                        **{key: median(entry[key] for entry in entries) for key in entries[0]},
                    }
                    for cell, entries in sorted(rows.items())
                },
            },
            sort_keys=True,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
