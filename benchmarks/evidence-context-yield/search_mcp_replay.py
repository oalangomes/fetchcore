"""Replay fixed search results. Output only aggregate counts, sizes and timings."""

import argparse
import asyncio
from collections import Counter, defaultdict
from hashlib import sha256
import json
import lzma
from math import ceil
from pathlib import Path
from statistics import median
from time import process_time_ns
from types import SimpleNamespace

from mcp.server import MCPServer
from mcp.types import JSONRPCResponse
from pydantic import TypeAdapter
from pydantic_core import to_json

from fetchcore.retrieval.source_ref import parse_source_ref
from fetchcore.serving.mcp import create_mcp_server
from fetchcore.serving.search_response import decode_search_response_f1, serialize_search_response

ARTIFACTS = Path(__file__).resolve().parent / "artifacts"
FOCUS = {"F1", "F5", "R3"}
PROVENANCE = {
    "source_ref", "slice_ref", "revision", "checksum", "line_start", "line_end", "provenance",
}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def size(value):
    return len(compact(value).encode("utf-8"))


def distribution(values):
    ordered = sorted(values)
    return {
        "min": ordered[0], "p50": median(ordered), "p95": ordered[ceil(0.95 * len(ordered)) - 1],
        "max": ordered[-1], "total": sum(ordered),
    }


def check_file(path, expected):
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("capture checksum mismatch")


def read_pilot(root):
    manifest = {}
    for line in (root / "SHA256SUMS-restrito").read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        manifest[name] = digest
    summary_path = root / "execucao-etapa-1/summary.json"
    check_file(summary_path, manifest[summary_path.relative_to(root).as_posix()])
    summary = json.loads(summary_path.read_bytes())
    for run in summary["runs"]:
        task = run["task"]
        trace = summary_path.parent / run["slot"] / "events.jsonl"
        check_file(trace, manifest[trace.relative_to(root).as_posix()])
        receipts = {call["id"]: call for call in run["mcp_results"] if call["tool"] == "search"}
        for line in trace.read_bytes().splitlines():
            message = json.loads(line)["message"]
            if message.get("method") != "item/completed":
                continue
            item = message["params"]["item"]
            if item.get("tool") != "search" or item.get("type") != "mcpToolCall":
                continue
            receipt = receipts.pop(item["id"])
            assert receipt["status"] == item["status"]
            if receipt["payload_bytes"]:
                assert receipt["payload_bytes"] == size(item["result"]["content"])
            yield task, item, receipt["payload_bytes"]
        if receipts:
            raise ValueError("incomplete search receipt inventory")


def complete(item):
    result = item["result"]
    (block,) = result["content"]
    assert block["type"] == "text"
    try:
        parsed = json.loads(block["text"])
    except json.JSONDecodeError:
        if result["structuredContent"] is None:
            return "incomplete", None
        raise
    structured = result["structuredContent"]
    if structured is None:
        if parsed["isError"] or not isinstance(parsed["structuredContent"], dict):
            raise ValueError("nested result does not carry structured search evidence")
        return "wrapped", parsed["structuredContent"]
    assert parsed == structured
    return "direct", structured


def full(mapping):
    return decode_search_response_f1(mapping) if mapping.get("format") == "F1" else mapping


def component_counts(mapping, counts, snippets):
    def members(prefix, fields):
        for key, value in fields.items():
            counts[f"{prefix}.{key}"] += size({key: value}) - 2

    hits = mapping["results"]
    counts["candidates"] += len(hits)
    counts["responses_with_output_truncated"] += bool(mapping.get("metadata", {}).get("output_truncated"))
    members("response", {key: value for key, value in mapping.items() if key != "results"})
    members("response_metadata", mapping.get("metadata", {}))
    members("telemetry", mapping.get("telemetry") or {})
    for hit in hits:
        members("candidate", hit)
        members("candidate_metadata", hit.get("metadata", {}))
        observations = hit.get("observations", [])
        counts["observations"] += len(observations)
        counts["candidates_with_snippet"] += bool(hit.get("content"))
        counts["relationships"] += len(hit.get("relationships", []))
        if hit.get("content"):
            snippets[hit["content"]] += 1
        provenance = Counter()
        for observation in observations:
            members("observation", observation)
            provenance[compact({key: observation[key] for key in sorted(PROVENANCE & observation.keys())})] += 1
        counts["repeat_provenance_bytes"] += sum(
            (len(key.encode()) - 2) * (count - 1) for key, count in provenance.items()
        )


def check_source(mapping, corpora, counts):
    for candidate in mapping["results"]:
        ref = parse_source_ref(candidate["source_ref"], tuple(corpora))
        snapshot, directory = corpora[ref.repository]
        metadata = mapping["metadata"]
        assert candidate["revision"] == metadata["snapshot_revision"] == snapshot["revision"]
        assert metadata["snapshot_generation"] == snapshot["generation"]
        source = (directory / "workspace" / ref.path).resolve()
        assert source.is_relative_to(directory / "workspace")
        contents = source.read_bytes()
        lines = contents.decode("utf-8", errors="replace").splitlines()
        start, end = ref.line_range(candidate["line_start"], candidate["line_end"])
        assert 1 <= start <= end <= len(lines)
        checksum = "sha256:" + sha256(contents).hexdigest()
        assert candidate["metadata"].get("source_checksum", candidate["checksum"]) == checksum
        counts["whole_file_checksum_and_span"] += 1


def archived_searches():
    expected = json.loads((ARTIFACTS / "payload-efficiency.json").read_bytes())["full_capture_sha256"]
    capture = ARTIFACTS / "solrcloud-v31-full-response.json.xz"
    check_file(capture, expected)
    with lzma.open(capture, "rt", encoding="utf-8") as source:
        bundle = json.load(source)
    for name, cell in bundle["observations"].items():
        if "/" in name:
            for sample in cell["samples"]:
                yield cell["results"][sample["result"]]["payload"]


class FrozenSearch:
    def search(self, _request):
        return SimpleNamespace(to_mapping=lambda: self.payload)


def jsonrpc(result):
    envelope = JSONRPCResponse(
        jsonrpc="2.0", id=1, result=result.model_dump(by_alias=True, exclude_unset=True),
    )
    return len(envelope.model_dump_json(by_alias=True, exclude_unset=True).encode("utf-8"))


def measure_text(new_encoder, previous_encoder, payload):
    times = {"old_text_cpu_ns": [], "new_text_cpu_ns": []}
    for repetition in range(12):
        encoders = [("old_text_cpu_ns", previous_encoder), ("new_text_cpu_ns", new_encoder)]
        for key, encoder in encoders[::1 if repetition % 2 == 0 else -1]:
            start = process_time_ns()
            encoder(payload)
            times[key].append(process_time_ns() - start)
    return {key: int(median(values)) for key, values in times.items()}


async def measure(pilot, corpora):
    baseline = MCPServer("FetchCore")
    service = FrozenSearch()
    proposed = create_mcp_server(service)
    search_payload_adapter = TypeAdapter(dict[str, object])
    serialized = {}

    @baseline.tool(name="search")
    def old_search() -> dict[str, object]:
        return serialized

    async def compare(payload, response_format, *, timing=True):
        nonlocal serialized
        service.payload = payload
        serialized = serialize_search_response(payload, response_format=response_format)
        old = await baseline.call_tool("search", {})
        new = await proposed.call_tool("search", {"query": "offline replay", "response_format": response_format})
        assert not old.is_error and not new.is_error
        assert size(old.structured_content) == size(new.structured_content)
        assert compact(old.structured_content) == compact(new.structured_content) == compact(serialized)
        assert compact(full(json.loads(old.content[0].text))) == compact(full(json.loads(new.content[0].text)))
        assert json.loads(new.content[0].text) == serialized
        assert new.content[0].text.encode("utf-8") == to_json(serialized)
        stats = {
            "structured_json": size(serialized),
            "old_client_content": size([block.model_dump(by_alias=True, exclude_unset=True) for block in old.content]),
            "new_client_content": size([block.model_dump(by_alias=True, exclude_unset=True) for block in new.content]),
            "old_mcp_envelope": jsonrpc(old),
            "new_mcp_envelope": jsonrpc(new),
        }
        if timing:
            stats.update(measure_text(
                lambda value: search_payload_adapter.dump_json(value, by_alias=True).decode("utf-8"),
                lambda value: to_json(value, fallback=str, indent=2).decode("utf-8"),
                serialized,
            ))
        return stats

    modes, counts, arguments, rows = Counter(), Counter(), Counter(), defaultdict(list)
    client_sizes = []
    original_result_sizes = []
    observed_durations = []
    snippets = Counter()
    for task, item, received in read_pilot(pilot):
        args = item["arguments"]
        response_format = args["response_format"]
        repository = args.get("repository")
        selector = "omitted" if repository is None else "explicit" if repository in corpora else "other"
        arguments[str(sorted(args))] += 1
        arguments[f"limit:{args['limit']}"] += 1
        arguments[f"repository:{selector}"] += 1
        arguments[f"format:{response_format}"] += 1
        if not received:
            modes["no_payload"] += 1
            continue
        client_sizes.append(received)
        original_result_sizes.append(size(item["result"]))
        observed_durations.append(item["durationMs"])
        mode, selected = complete(item)
        modes[mode] += 1
        if selected is None:
            continue
        payload = full(selected)
        component_counts(payload, counts, snippets)
        check_source(payload, corpora, counts)
        same = await compare(payload, response_format)
        all_f1 = same if response_format == "f1" else await compare(payload, "f1", timing=False)
        all_full = same if response_format == "full" else await compare(payload, "full", timing=False)
        row = same | {
            "observed_client_content": received,
            "f1_client_content": all_f1["new_client_content"],
            "f1_mcp_envelope": all_f1["new_mcp_envelope"],
            "full_mcp_envelope": all_full["new_mcp_envelope"],
            "full_client_content": all_full["new_client_content"],
            "f1_structured_json": all_f1["structured_json"],
            "full_structured_json": all_full["structured_json"],
        }
        if mode == "direct":
            assert received == same["old_client_content"]
            rows["direct"].append(row)
        rows["pilot"].append(row)
        rows[response_format].append(row)
        if task in FOCUS:
            rows[f"task:{task}"].append(row)
    ranked = sorted(rows["pilot"], key=lambda row: row["old_client_content"], reverse=True)
    rows["largest_quartile"] = ranked[:ceil(len(ranked) / 4)]
    assert modes == {"no_payload": 1, "incomplete": 1, "direct": 43, "wrapped": 1}
    assert len(rows["pilot"]) == 44
    for archived in archived_searches():
        rows["archived_full"].append(await compare(archived, "full", timing=False))
        rows["archived_f1"].append(await compare(archived, "f1", timing=False))
    assert len(rows["archived_full"]) == len(rows["archived_f1"]) == 130
    counts["distinct_snippets"] = len(snippets)
    counts["repeat_snippet_value_bytes"] = sum(
        size(snippet) * (count - 1) for snippet, count in snippets.items()
    )
    return {
        "arguments": arguments, "capture_shapes": modes, "inventory": counts,
        "pilot_observed_bytes": distribution(client_sizes),
        "pilot_app_server_result_bytes": distribution(original_result_sizes),
        "pilot_app_server_duration_ms": distribution(observed_durations),
        "cells": {
            cell: {
                "responses": len(entries),
                **{key: distribution([row[key] for row in entries]) for key in entries[0]},
            }
            for cell, entries in rows.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pilot", type=Path, help="restricted Stage 1 archive directory")
    parser.add_argument("corpora", type=Path, nargs="+", help="frozen corpus roots with publication.json")
    args = parser.parse_args()
    corpora = {}
    for path in args.corpora:
        snapshot = json.loads((path / "publication.json").read_bytes())["snapshot"]
        corpora[snapshot["repository"]] = (snapshot, path.resolve())
    print(json.dumps(asyncio.run(measure(args.pilot, corpora)), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
