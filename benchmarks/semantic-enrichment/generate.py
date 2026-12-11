"""Generate experimental annotations from an immutable BENCH SQLite snapshot."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from time import perf_counter
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parent
MODEL = "qwen3:0.6b"
OPTIONS = {"temperature": 0, "seed": 289, "num_ctx": 4096, "num_predict": 192, "num_thread": 6}
BATCH_SIZE = 16
MAX_EXCERPT_CHARS = 420
MIN_WORDS = 8
CLASSES = ("observed", "interpretation", "hypothesis")
MAX_CLAIMS = 3
OPENER = build_opener(ProxyHandler({}))


def digest(value: bytes) -> str:
    return "sha256:" + sha256(value).hexdigest()


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def write_json(path: Path, value: object) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("wb") as file:
        file.write(encode(value) + b"\n")
    temp.replace(path)


def read_only(path: Path):
    path = path.resolve(strict=True)
    wal = path.with_name(path.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("The input fixture must be checkpointed and immutable")
    return sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)


def model_request(port: int, route: str, payload: dict | None = None) -> dict:
    body = None if payload is None else encode(payload)
    request = Request(
        f"http://127.0.0.1:{port}/api/{route}", data=body, headers={"Content-Type": "application/json"},
    )
    with OPENER.open(request, timeout=180) as response:
        return json.load(response)


def select_excerpt(document: dict) -> tuple[str, int, int] | None:
    # Use a contiguous prefix of full lines, with the same policy for every document.
    lines = []
    length = 0
    for line in document["content"].splitlines(keepends=True):
        if length + len(line) > MAX_EXCERPT_CHARS:
            break
        lines.append(line)
        length += len(line)
    excerpt = "".join(lines)
    if len(re.findall(r"[^\W_]+", excerpt)) < MIN_WORDS:
        return None
    start = document["line_start"]
    end = start + len(lines) - 1
    if not 1 <= start <= end <= document["line_end"]:
        return None
    return excerpt, start, end


def provenance(document: dict) -> dict:
    return {
        "document_id": document["id"],
        "document_checksum": document["checksum"],
        "repository": document["repository"],
        "revision": document["revision"],
        "knowledge_type": document["knowledge_type"],
    }


def annotation(value: dict, document: dict, excerpt: tuple[str, int, int], identity: dict) -> dict:
    record = provenance(document)
    if not isinstance(value, dict) or set(value) != {"kind", "phrase"} or not isinstance(value["phrase"], str):
        return record | {"status": "invalid_output"}
    category = value["kind"]
    claim = " ".join(value["phrase"].split())
    if category not in CLASSES or not 1 <= len(claim) <= 160 or "\0" in claim:
        return record | {"status": "invalid_output"}
    return record | {
        "status": "annotated",
        "model": identity["model"],
        "ollama_version": identity["ollama_version"],
        "prompt_fingerprint": identity["prompt_fingerprint"],
        "generation_fingerprint": identity["generation_fingerprint"],
        "epistemic_class": category,
        "content": claim,
        "evidence": [{
            "source_ref": document["source_ref"],
            "source_checksum": document["metadata"]["source_checksum"],
            "line_start": excerpt[1],
            "line_end": excerpt[2],
            "excerpt_checksum": digest(excerpt[0].encode()),
        }],
    }


def run_batch(port: int, documents: list[dict], prompt: str, identity: dict) -> dict:
    started = perf_counter()
    eligible = [(doc, excerpt) for doc in documents if (excerpt := select_excerpt(doc)) is not None]
    records = {
        doc["id"]: provenance(doc) | {"status": "insufficient_excerpt"} for doc in documents
    }
    telemetry = {}
    error = None
    if eligible:
        inputs = {str(i): (doc, excerpt) for i, (doc, excerpt) in enumerate(eligible, 1)}
        claim_schema = {
            "type": "object",
            "properties": {"key": {"enum": list(inputs)}, "kind": {"enum": list(CLASSES)},
                           "phrase": {"type": "string"}},
            "required": ["key", "kind", "phrase"], "additionalProperties": False,
        }
        response_schema = {
            "type": "object", "required": ["claims"], "additionalProperties": False,
            "properties": {"claims": {"type": "array", "maxItems": MAX_CLAIMS, "items": claim_schema}},
        }
        try:
            response = model_request(port, "chat", {
                "model": MODEL, "stream": False, "think": False, "format": response_schema,
                "options": OPTIONS, "keep_alive": "30m",
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": encode({
                        key: excerpt[0] for key, (_, excerpt) in inputs.items()
                    }).decode()},
                ],
            })
            telemetry = {key: response[key] for key in (
                "prompt_eval_count", "eval_count", "prompt_eval_duration", "eval_duration",
                "load_duration", "total_duration", "done_reason",
            ) if key in response}
            if response.get("done_reason") != "stop" or response.get("model") != MODEL:
                raise ValueError("incomplete_or_unexpected_model")
            output = json.loads(response["message"]["content"])
            claims = output["claims"]
            indexed = {claim["key"]: {"kind": claim["kind"], "phrase": claim["phrase"]} for claim in claims}
            if len(claims) != len(indexed) or not indexed.keys() <= inputs.keys() or len(claims) > MAX_CLAIMS:
                raise ValueError("invalid_batch_output")
            for key, (document, excerpt) in inputs.items():
                records[document["id"]] = (
                    annotation(indexed[key], document, excerpt, identity) if key in indexed
                    else provenance(document) | {"status": "abstained"}
                )
        except (URLError, TimeoutError, json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
            error = type(exc).__name__
            for doc, _ in eligible:
                records[doc["id"]] = provenance(doc) | {"status": "generation_failed"}
    return {"records": list(records.values()), "seconds": perf_counter() - started,
            "model_documents": len(eligible), "tokens_and_durations": telemetry, "error": error}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model-digest", required=True)
    args = parser.parse_args()

    output = args.output.resolve(strict=True)
    batches = output / "batches"
    batches.mkdir(mode=0o700, exist_ok=True)
    prompt = (ROOT / "prompt.txt").read_text(encoding="utf-8")
    model, = [item for item in model_request(args.port, "tags")["models"] if item["name"] == MODEL]
    if model["digest"] != args.model_digest:
        raise ValueError("unexpected model digest")
    with closing(read_only(args.snapshot)) as db:
        db.row_factory = sqlite3.Row
        snapshot = dict(db.execute("SELECT * FROM snapshot WHERE singleton = 1").fetchone())
        documents = [json.loads(row[0]) for row in db.execute("SELECT payload FROM documents ORDER BY id")]
    if len(documents) != snapshot["document_count"]:
        raise ValueError("incomplete canonical input")
    for doc in documents:
        if doc["checksum"] != digest(doc["content"].encode()) or doc["revision"] != snapshot["revision"]:
            raise ValueError("invalid canonical document checksum or revision")
    identity = {
        "schema_version": 1,
        "model": {key: model[key] for key in ("name", "digest", "size", "details")},
        "ollama_version": model_request(args.port, "version")["version"],
        "prompt_fingerprint": digest(prompt.encode()),
        "options": OPTIONS,
        "think": False,
        "batch_size": BATCH_SIZE,
        "max_excerpt_chars": MAX_EXCERPT_CHARS,
        "min_words": MIN_WORDS,
        "max_claims_per_batch": MAX_CLAIMS,
        "generator_sha256": digest(Path(__file__).read_bytes()),
        "snapshot_sha256": digest(args.snapshot.read_bytes()),
        "snapshot": {key: snapshot[key] for key in (
            "repository", "revision", "document_count", "corpus_checksum",
            "semantic_corpus_digest", "indexing_fingerprint", "projection_fingerprint",
        )},
    }
    identity["generation_fingerprint"] = digest(encode(identity))
    manifest = output / "generation.json"
    if manifest.exists() and json.loads(manifest.read_bytes()) != identity:
        raise ValueError("cannot resume with a different experiment identity")
    write_json(manifest, identity)

    counts: Counter[str] = Counter()
    for start in range(0, len(documents), BATCH_SIZE):
        packet = documents[start:start + BATCH_SIZE]
        path = batches / f"{start:06d}.json"
        if path.exists():
            batch = json.loads(path.read_bytes())
            if [row["document_id"] for row in batch["records"]] != [doc["id"] for doc in packet]:
                raise ValueError(f"unexpected checkpoint inventory in {path.name}")
        else:
            batch = run_batch(args.port, packet, prompt, identity)
            write_json(path, batch)
        counts.update(row["status"] for row in batch["records"])
        if start % (BATCH_SIZE * 10) == 0:
            print(start + len(packet), dict(counts), round(batch["seconds"], 2), flush=True)

    write_json(output / "generation-summary.json", {
        "status_counts": dict(counts),
        "resident_model_samples": model_request(args.port, "ps")["models"],
    })
    print(dict(counts), flush=True)


if __name__ == "__main__":
    main()
