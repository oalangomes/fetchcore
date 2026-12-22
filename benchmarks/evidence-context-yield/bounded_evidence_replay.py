"""Compare an offline entry table with Full and F1 on frozen search results."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from functools import cache
import gzip
from hashlib import sha256
from importlib.metadata import version
import json
import lzma
from pathlib import Path
from statistics import median
import subprocess
from time import process_time_ns

from mcp.types import CallToolResult, TextContent

from fetchcore.baseline import BaselineSuite
from fetchcore.retrieval.source_ref import parse_source_ref
from fetchcore.serving.mcp import create_mcp_server
from fetchcore.serving.search_response import decode_search_response_f1, serialize_search_response

from payload_efficiency import evidence, git_lines, scope_of_rank
from search_mcp_replay import (
    FrozenSearch, check_file, check_source, compact, complete, distribution, full, jsonrpc, read_pilot,
)


def json_identity(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def pack_entries(f1):
    hits = f1["payload"]["results"]
    keys = [[json_identity(entry) for entry in hit[2]] if isinstance(hit, list) else [] for hit in hits]
    counts = Counter(key for group in keys for key in group)
    table, indices, packed = [], {}, []
    for hit, group in zip(hits, keys, strict=True):
        if not group:
            packed.append(hit)
            continue
        entries = []
        for key, entry in zip(group, hit[2], strict=True):
            if counts[key] == 1:
                entries.append(entry)
                continue
            if key not in indices:
                indices[key] = len(table)
                table.append(entry)
            entries.append(indices[key])
        packed.append([hit[0], hit[1], entries])
    if not table:
        return f1
    return {**f1, "entry_table": table, "payload": {**f1["payload"], "results": packed}}


def restore_entries(encoded):
    table = encoded.get("entry_table")
    if table is None:
        return encoded
    restored = []
    for hit in encoded["payload"]["results"]:
        if not isinstance(hit, list):
            restored.append(hit)
            continue
        entries = []
        for entry in hit[2]:
            if type(entry) is int:
                if not 0 <= entry < len(table):
                    raise ValueError("invalid experiment table reference")
                entry = table[entry]
            entries.append(entry)
        restored.append([hit[0], hit[1], entries])
    return {
        **{key: value for key, value in encoded.items() if key != "entry_table"},
        "payload": {**encoded["payload"], "results": restored},
    }


def common_fields_f1(f1):
    """Try storing only invariant shared keys using the existing F1 exception format."""
    hits = []
    for hit in f1["payload"]["results"]:
        if not isinstance(hit, list):
            hits.append(hit)
            continue
        fields, shared, entries = hit
        exceptions = [entry for entry in entries if isinstance(entry, list)]
        unstable = shared.keys() & {
            key for _, overrides, drops in exceptions for key in (*overrides, *drops)
        }
        if not unstable:
            hits.append(hit)
            continue
        common = {key: shared[key] for key in shared if key not in unstable}
        moved = {key: shared[key] for key in shared if key in unstable}
        rewritten = []
        for entry in entries:
            if isinstance(entry, dict):
                rewritten.append([entry, moved, []])
                continue
            body, overrides, drops = entry
            remaining = {key: value for key, value in moved.items() if key not in drops}
            rewritten.append([body, {**remaining, **overrides}, [key for key in drops if key not in unstable]])
        candidate = [fields, common, rewritten]
        hits.append(candidate if len(compact(candidate).encode()) < len(compact(hit).encode()) else hit)
    return {**f1, "payload": {**f1["payload"], "results": hits}}


def encode_measurement(payload, encoding):
    encoders = {
        "full": compact,
        "f1": lambda value: compact(serialize_search_response(value, response_format="f1")),
        "common_fields": lambda value: compact(common_fields_f1(serialize_search_response(
            value, response_format="f1",
        ))),
        "table": lambda value: compact(pack_entries(serialize_search_response(value, response_format="f1"))),
    }
    encoded, times = {}, {name: [] for name in encoders}
    for repetition in range(5):
        order = list(encoders) if repetition % 2 == 0 else list(reversed(encoders))
        for name in order:
            start = process_time_ns()
            encoded[name] = encoders[name](payload)
            times[name].append(process_time_ns() - start)

    parsed = {name: json.loads(body) for name, body in encoded.items()}
    assert json_identity(parsed["full"]) == json_identity(payload)
    restored = restore_entries(parsed["table"])
    assert json_identity(restored) == json_identity(parsed["f1"])
    decoded = decode_search_response_f1(restored)
    assert json_identity(decoded) == json_identity(payload)
    assert json_identity(decode_search_response_f1(parsed["common_fields"])) == json_identity(payload)
    measurements = {}
    for name, body in encoded.items():
        data = body.encode("utf-8")
        result = CallToolResult(
            content=[TextContent(type="text", text=body)], structured_content=parsed[name],
        )
        measurements[name] = {
            "bytes": len(data), "chars": len(body), "gzip_bytes": len(gzip.compress(data, mtime=0)),
            "mcp_bytes": jsonrpc(result), "evidence_tokens": len(encoding.encode_ordinary(body)),
            "encode_cpu_us": median(times[name]) / 1000,
        }
    entries = [hit[2] for hit in parsed["f1"]["payload"]["results"] if isinstance(hit, list)]
    table = parsed["table"].get("entry_table", [])
    references = sum(
        type(entry) is int for hit in parsed["table"]["payload"]["results"] if isinstance(hit, list)
        for entry in hit[2]
    )
    return decoded, measurements, Counter(
        responses=1, hits=len(payload["results"]),
        observations=sum(len(hit.get("observations", [])) for hit in payload["results"]),
        truncated_responses=bool(payload.get("metadata", {}).get("output_truncated")),
        f1_observation_entry_bytes=sum(len(compact(group).encode()) for group in entries),
        table_entries=len(table), entry_references=references,
        responses_with_repetition=bool(table),
        responses_changed_by_common_fields=encoded["f1"] != encoded["common_fields"],
        f1_exception_entries=sum(isinstance(entry, list) for group in entries for entry in group),
    )


@cache
def git_blob(revision, path):
    return subprocess.check_output(["git", "show", f"{revision}:{path}"])


def check_archived_source(payload, reads, scope):
    for hit, read in zip(payload["results"], reads, strict=True):
        request = read["request"]
        result = read["payload"]
        ref = parse_source_ref(hit["source_ref"], (scope["repository"],))
        returned_ref = parse_source_ref(result["source_ref"], (scope["repository"],))
        assert request["repository"] == result["repository"] == ref.repository == scope["repository"]
        assert (returned_ref.repository, returned_ref.path) == (ref.repository, ref.path)
        assert request["revision"] == result["revision"] == hit["revision"] == scope["revision"]
        assert request["source_ref"] == hit["source_ref"] and result["path"] == ref.path
        bounds = (hit["line_start"], hit["line_end"])
        assert (request["line_start"], request["line_end"]) == bounds == (result["line_start"], result["line_end"])
        blob = git_blob(hit["revision"], ref.path)
        assert request["checksum"] == hit["metadata"]["source_checksum"] == "sha256:" + sha256(blob).hexdigest()
        lines = blob.decode("utf-8", errors="replace").splitlines()
        start, end = bounds
        assert 1 <= start <= end <= len(lines)
        assert result["content"] == "\n".join(lines[start - 1:end])


def archive_rows(archive):
    artifacts = archive / "artifacts"
    for line in (artifacts / "PAYLOAD-SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        check_file(archive / name, digest)
    with lzma.open(artifacts / "solrcloud-v31-full-response.json.xz", "rt", encoding="utf-8") as f:
        captured = json.load(f)
    with gzip.open(artifacts / "solrcloud-v31.json.gz", "rt", encoding="utf-8") as f:
        baseline = json.load(f)
    truth_path = archive / "ground-truth.json"
    check_file(truth_path, captured["ground_truth_file_sha256"].removeprefix("sha256:"))
    truth = json.loads(truth_path.read_bytes())
    rubric = json.loads((archive / "payload-ground-truth.json").read_bytes())
    for field in ("scope", "config", "producer", "publication_before_and_after", "ground_truth_fingerprint"):
        assert captured[field] == baseline[field]
    assert captured["scope"] == truth["corpus"] and captured["scope"]["revision"] == rubric["revision"]
    suite = BaselineSuite.from_mapping(truth)
    assert suite.fingerprint == captured["ground_truth_fingerprint"]
    cases = {case.query_id: case for case in suite.cases}
    for rules in rubric["cases"].values():
        for fact in rules.get("observations", []) + rules.get("relationships", []):
            assert fact["anchor"] in git_lines(rubric["revision"], fact["path"])[fact["line"] - 1]
    for name, cell in captured["observations"].items():
        if "/" not in name:
            continue
        case = name.split("/")[0]
        scopes = [scope_of_rank(row) for row in baseline["observations"][name]["results"].values()]
        for sample in cell["samples"]:
            row = cell["results"][sample["result"]]
            assert scope_of_rank(row) in scopes
            payload = row["payload"]
            check_archived_source(payload, sample["source_reads"], captured["scope"])
            yield payload, cases[case], rubric["cases"][case]


def pilot_rows(pilot, corpora_paths, receipt_shapes):
    corpora = {}
    for path in corpora_paths:
        snapshot = json.loads((path / "publication.json").read_bytes())["snapshot"]
        corpora[snapshot["repository"]] = (snapshot, path.resolve())
    for _, item, received in read_pilot(pilot):
        if not received:
            receipt_shapes["no_payload"] += 1
            continue
        mode, response = complete(item)
        receipt_shapes[mode] += 1
        if response is not None:
            payload = full(response)
            counts = Counter()
            check_source(payload, corpora, counts)
            assert counts["whole_file_checksum_and_span"] == len(payload["results"])
            yield payload, None, None


async def summarize(rows, encoding):
    counters, proof_counts, measurements = Counter(), Counter(), []
    stream_digest = {name: sha256() for name in ("full", "f1")}
    service = FrozenSearch()
    server = create_mcp_server(service)
    for payload, case, rubric in rows:
        decoded, measurements_row, counts = encode_measurement(payload, encoding)
        service.payload = payload
        for name, arguments in (("full", {}), ("f1", {"response_format": "f1"})):
            response = await server.call_tool("search", arguments)
            assert not response.is_error
            body = response.content[0].text
            assert json_identity(json.loads(body)) == json_identity(response.structured_content)
            assert json_identity(full(response.structured_content)) == json_identity(payload)
            assert jsonrpc(response) == measurements_row[name]["mcp_bytes"]
            stream_digest[name].update(body.encode("utf-8") + b"\n")
        counters.update(counts)
        measurements.append(measurements_row)
        if case is not None:
            before = evidence(payload, case, rubric)
            after = evidence(decoded, case, rubric)
            assert before == after
            proof_counts.update(spans=before["evidence"], observations=len(before["observations"]),
                                relationships=len(before["relationships"]))
    return {
        "preserved": counters,
        "mcp_text_stream_sha256": {name: digest.hexdigest() for name, digest in stream_digest.items()},
        "reviewed_evidence_occurrences": proof_counts,
        "sizes_and_cpu": {
            arm: {
                metric: distribution([row[arm][metric] for row in measurements])
                for metric in measurements[0][arm]
            }
            for arm in measurements[0]
        },
    }


def main():
    from tiktoken import get_encoding

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="authorized #280 replay directory")
    parser.add_argument("pilot", type=Path, help="restricted Stage 1 archive directory")
    parser.add_argument("corpora", nargs=2, type=Path, help="the two frozen #305 corpus roots")
    args = parser.parse_args()
    encoding = get_encoding("o200k_base")
    shapes = Counter()
    archive = asyncio.run(summarize(archive_rows(args.archive), encoding))
    pilot = asyncio.run(summarize(pilot_rows(args.pilot, args.corpora, shapes), encoding))
    assert archive["preserved"]["responses"] == 130
    assert pilot["preserved"]["responses"] == 44
    assert shapes == {"no_payload": 1, "incomplete": 1, "direct": 43, "wrapped": 1}
    print(json.dumps({
        "tokenizer": {"name": encoding.name, "version": version("tiktoken")},
        "archived": archive, "pilot": pilot, "pilot_receipts": shapes,
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
