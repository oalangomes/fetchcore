"""Paired exact SQLite acquisition qualification using attested BENCH vectors."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from time import perf_counter

from fetchcore.adapters.embedding.ollama.provider import OllamaEmbeddingProvider
from fetchcore.adapters.retrieval.sqlite.backend import SQLiteBackend
from fetchcore.retrieval.contracts import KnowledgeSearchResponse, SearchScope
from fetchcore.retrieval.embedding import ProjectionV3EmbeddingSerializer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from projection import VECTOR, VectorStore, checksum, dense_candidates, load_extension, oracle, packed, scope_filter
from run import (
    PROTOCOL, canonical_result, hybrid, json_get, load_inputs, percentiles, quality, recall, require,
)
from vec0 import Vec0Store, candidates


FROZEN_PR = "d706ba2444b215458450935e36de8875ec6123b0"
CUTS = (20, PROTOCOL["candidate_budget"])
ARMS = (("scalar", dense_candidates), ("vec0", candidates))


def check(condition, message):
    require(bool(condition), message)


def digest_raw(values):
    return sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def historical_hash(capture, suite, case):
    cell = capture["queries"][suite][case.query_id]["arms"]["solr-dense"]
    hashes = {outcome["telemetry"]["metadata"]["query_vector_sha256"] for outcome in cell["outcomes"].values()}
    check(len(hashes) == 1, "historical query lacks a stable vector checksum")
    return hashes.pop()


def seal_queries(args, cases, archive, suite, serializer):
    url = f"http://127.0.0.1:{args.ollama_port}"
    inventory = json_get(url + "/api/tags")["models"]
    digest = PROTOCOL["ollama_model_digest"]
    version = json_get(url + "/api/version")["version"]
    check({item["digest"] for item in inventory if item["name"] == "embeddinggemma:latest"} == {digest}
          and archive["producer"]["ollama"] == {"version": version, "model_digest": digest},
          "Ollama identity mismatch")
    provider = OllamaEmbeddingProvider(url=url, model=PROTOCOL["embedding_model"], timeout_seconds=120)
    results = {}
    for index, case in enumerate(cases, 1):
        expected = historical_hash(archive, suite, case)
        vector, = provider.embed((serializer.serialize_query(case.intent),))
        check(digest_raw(vector) == expected, f"query {index} differs from its historical vector checksum")
        payload = packed(vector)
        results[case.query_id] = {"float32": payload.hex(), "sha256": checksum(payload), "historical": expected}
    args.queries.write_text(json.dumps(results, sort_keys=True) + "\n")
    print(f"{args.corpus}: {len(results)} checksums históricos de consulta conferem", flush=True)


def read_queries(path, archive, suite, cases):
    rows = json.loads(path.read_bytes())
    check(set(rows) == {case.query_id for case in cases}, "query receipt case inventory mismatch")
    vectors = {}
    for case in cases:
        row = rows[case.query_id]
        blob = bytes.fromhex(row["float32"])
        check(checksum(blob) == row["sha256"] and historical_hash(archive, suite, case) == row["historical"]
              and packed(VECTOR.unpack(blob)) == blob, "query receipt checksum or identity mismatch")
        vectors[case.query_id] = blob
    return vectors


def run_profile(db, scope, queries):
    where, args = scope_filter(scope)
    joined = " FROM documents d JOIN bench_vectors v ON v.id=d.id WHERE " + where
    statements = {
        "scope_count": ("SELECT count(*) FROM documents d WHERE " + where, False, False),
        "scope_join_count": ("SELECT count(*)" + joined, False, False),
        "joined_blob_touch": ("SELECT sum(length(substr(v.embedding,-4)))" + joined, False, False),
        "joined_cosine_no_sort": ("SELECT sum(vec_distance_cosine(v.embedding, ?))" + joined, True, False),
        "joined_cosine_top_k": ("SELECT d.id, vec_distance_cosine(v.embedding, ?) AS distance" + joined
                                + " ORDER BY distance, d.id LIMIT ?", True, True),
    }
    timings = {name: [] for name in statements}
    plans = {}
    sequence = tuple(statements.items())
    for index, vector in enumerate(queries):
        order = index % len(sequence)
        for name, (sql, query, limit) in sequence[order:] + sequence[:order]:
            params = (*((vector,) if query else ()), *args, *((CUTS[-1],) if limit else ()))
            if name not in plans:
                plans[name] = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql, params)]
                db.execute(sql, params).fetchall()
            start = perf_counter()
            db.execute(sql, params).fetchall()
            timings[name].append((perf_counter() - start) * 1000)
    return {name: {"ms": percentiles(samples), "plan": plans[name]} for name, samples in timings.items()}


def measure(acquire, db, scope, case, vector, documents):
    start = perf_counter()
    lexical = SQLiteBackend().search(case.intent, scope, ())
    begin_vector = perf_counter()
    ranked = acquire(db, scope, vector, CUTS[-1])
    begin_fusion = perf_counter()
    fused, hits, scores = hybrid(lexical, ranked, documents, scope.max_results)
    begin_response = perf_counter()
    output = []
    for item in fused:
        result = hits.get(item.candidate_id)
        if result is None:
            result = canonical_result(documents[item.candidate_id], scope.revision, scores[item.candidate_id])
        output.append(replace(result, score=item.fused_score))
    response = KnowledgeSearchResponse("sqlite", "success", tuple(output))
    response.to_mapping()
    end = perf_counter()
    return ranked, response, {
        "acquisition": (begin_fusion - begin_vector) * 1000,
        "hybrid": (end - start) * 1000, "fusion": (begin_response - begin_fusion) * 1000,
        "response": (end - begin_response) * 1000, "lexical": (begin_vector - start) * 1000,
    }


def assess_quality(case, ranked, response, documents, exact, scope, old):
    k = str(scope.max_results)
    dense = KnowledgeSearchResponse("sqlite", "success", tuple(
        canonical_result(documents[identifier], scope.revision, 1 - distance / 2)
        for identifier, distance in ranked[:scope.max_results]
    ))
    findings = {}
    for name, result, prior in (("dense", dense, "B"), ("hybrid", response, "C")):
        measurements = quality(result, case)
        before = set(old["arms"][prior]["quality"][k]["requirements_hit"])
        after = set(measurements[k]["requirements_hit"])
        findings[name] = {"metrics": measurements, "gained": sorted(after - before), "lost": sorted(before - after),
                          "historical_order_equal": list(old["arms"][prior]["ids"]) == [x.id for x in result.results]}
    found = [identifier for identifier, _ in ranked]
    findings["recall"] = {str(cut): recall(found, exact, cut) for cut in CUTS}
    return findings


def summarize(rows, k):
    output = {}
    for arm, _ in ARMS:
        hits = [r[arm] for r in rows]
        timing = {key: percentiles([sample[key] for cell in hits for sample in cell["samples"]])
                  for key in hits[0]["samples"][0]}
        data = {"timing_ms": timing, "oracle_recall": {
            str(cut): sum(cell["evidence"]["recall"][str(cut)] for cell in hits) / len(hits) for cut in CUTS
        }}
        for mode in ("dense", "hybrid"):
            cells = [h["evidence"][mode] for h in hits]
            data[mode] = {
                "historical_rankings_equal": sum(cell["historical_order_equal"] for cell in cells),
                "gained": sum(len(cell["gained"]) for cell in cells), "lost": sum(len(cell["lost"]) for cell in cells),
                "metrics": {
                    cut: {"hit": sum(c["metrics"][cut]["hit"] for c in cells),
                          "total": sum(c["metrics"][cut]["total"] for c in cells),
                          "mrr": sum(c["metrics"][cut]["mrr"] for c in cells) / len(cells),
                          "ndcg": sum(c["metrics"][cut]["ndcg"] for c in cells) / len(cells),
                          "yield": {key: sum(c["metrics"][cut]["yield"][key] for c in cells) / len(cells)
                                    for key in ("100", "250", "500", "1000")}}
                    for cut in ("5", "10", "20")
                },
            }
        data["evaluation_cutoff"] = k
        output[arm] = data
    return output


def filter_probe(db, scope, vectors, documents):
    document = next(doc for doc in documents.values() if "/" in doc.path)
    prefix = document.path.split("/", 1)[0]
    for path in (document.path, prefix):
        limited = replace(scope, repository_paths=(path,), knowledge_types=(document.knowledge_type,))
        eligible = {doc.id for doc in documents.values() if doc.knowledge_type == document.knowledge_type
                    and (doc.path == path or doc.path.startswith(path + "/"))}
        query = vectors[document.id]
        expected = oracle(vectors, query, eligible, 20)
        found = candidates(db, limited, query, 20)
        check(eligible and len(eligible) < len(documents) and len(found) == len(expected)
              and all(identifier in eligible for identifier, _ in found)
              and recall([identifier for identifier, _ in found], expected, 20) == 1,
              "scoped vec0 lost or leaked candidates before cutoff")
    missing = replace(scope, repository_paths=("missing-qualification-path",))
    check(not candidates(db, missing, query, 20), "missing path leaked candidates")
    try:
        db.execute("SELECT load_extension(?)", ("unknown-bench-extension",))
    except sqlite3.OperationalError as exc:
        check("not authorized" in str(exc), "arbitrary loading remained enabled")
    else:
        raise ValueError("untrusted extension loading unexpectedly succeeded")


def rss_peak_kib():
    # VmHWM belongs to the exec'd worker's address space on Linux/WSL.
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1])
    raise ValueError("worker VmHWM unavailable")


def rss_worker(path, corpus=None):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("SELECT count(*) FROM documents").fetchone()
        base = rss_peak_kib()
        load_extension(db)
        vector, = db.execute("SELECT embedding FROM qualification_vec0 LIMIT 1").fetchone()
        scope = SearchScope(workspace=path.parent, repository=None, revision=None, settings={},
                            max_results=20, knowledge_types=("code", "tests", "documentation", "configuration")
                            if corpus == "neurotrack" else ())
        check(candidates(db, scope, vector, CUTS[-1]), "RSS probe did not search vec0")
        peak = rss_peak_kib()
    return {"method": "linux_proc_vmhwm", "base_kib": base, "peak_kib": peak, "incremental_kib": max(0, peak - base)}


def copy_database(scalar, candidate):
    start = perf_counter()
    candidate.path.touch(mode=0o600, exist_ok=False)
    with scalar.transaction() as source, closing(sqlite3.connect(candidate.path)) as target:
        source.backup(target)
        with target:
            target.execute("DROP TABLE bench_vectors")
            target.execute("DROP TABLE bench_vector_head")
        target.execute("VACUUM")
        target.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    before = candidate.path.stat().st_size
    copy_ms = (perf_counter() - start) * 1000
    start = perf_counter()
    candidate.initialize()
    with closing(sqlite3.connect(candidate.path)) as target:
        target.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    write_ms = (perf_counter() - start) * 1000
    return {"lexical_copy_ms": copy_ms, "vec0_build_ms": write_ms,
            "additional_bytes": candidate.path.stat().st_size - before}


def experiment(args, lexical, group, receipt, query_vectors):
    snapshot = receipt["canonical_snapshot"]
    identity = receipt["vector_identity"]
    args.state.mkdir(mode=0o700)
    binding = {"repository": snapshot["repository"], "workspace": args.workspace,
               "indexing_fingerprint": snapshot["indexing_fingerprint"]}
    scalar_settings = {"data_dir": str(args.database.resolve(strict=True).parent)}
    scalar = VectorStore(scalar_settings, identity=identity, vectors={}, **binding)
    check(scalar.path == args.database.resolve(strict=True), "invalid scalar fixture path")
    bound, docs = scalar.load_corpus()
    check(bound.to_mapping() == snapshot, "scalar snapshot differs from #292")
    documents = {doc.id: doc for doc in docs}
    vectors = scalar.inventory()
    check(vectors.keys() == documents.keys() and checksum(b"".join(
        identifier.encode() + blob for identifier, blob in sorted(vectors.items())
    )) == receipt["vector_inventory_sha256"], "document vectors differ from the #292 inventory")
    overlay = args.state / "overlay"
    overlay.mkdir(mode=0o700)
    settings = {"data_dir": str(overlay)}
    scope = SearchScope(workspace=args.workspace, repository=binding["repository"], revision=bound.revision,
                        max_results=lexical["k"], settings=scalar_settings,
                        knowledge_types=("code", "tests", "documentation", "configuration")
                        if args.corpus == "neurotrack" else ())
    scalar_profile = {}
    if args.corpus == "neurotrack" and not args.skip_profile:
        with scalar.transaction() as db:
            load_extension(db)
            scalar_profile = run_profile(db, scope, tuple(query_vectors.values()))
        (args.state / "scalar-profile.json").write_text(json.dumps(scalar_profile, sort_keys=True, indent=2) + "\n")
        print("Perfil escalar concluído", flush=True)
    print(f"{args.corpus}: materializando vec0 sobre uma cópia BENCH", flush=True)
    candidate = Vec0Store(settings, identity=identity, vectors=vectors, chunk_size=args.chunk_size, **binding)
    storage = copy_database(scalar, candidate)
    storage["raw_vector_bytes"] = VECTOR.size * len(vectors)
    check(candidate.inventory() == vectors, "vec0 altered persisted float32 bytes")
    exact_ids = [doc.id for doc in docs if not scope.knowledge_types or doc.knowledge_type in scope.knowledge_types]
    expected = {row["query_id"]: row for row in receipt["results"]["historical"]}
    rows = []
    with scalar.transaction() as baseline_db, candidate.transaction() as candidate_db:
        load_extension(baseline_db)
        load_extension(candidate_db)
        candidate.require_head(candidate_db, asdict(candidate.snapshot(candidate_db)))
        filter_probe(candidate_db, scope, vectors, documents)
        for index, case in enumerate(group, 1):
            print(f"{args.corpus} {index}/{len(group)}", flush=True)
            query = query_vectors[case.query_id]
            exact = oracle(vectors, query, exact_ids, CUTS[-1])
            row = {name: {"samples": []} for name, _ in ARMS}
            for iteration in range(PROTOCOL["repetitions"] + 1):
                order = ARMS if (iteration + index) % 2 else ARMS[::-1]
                for name, acquire in order:
                    db = baseline_db if name == "scalar" else candidate_db
                    arm_scope = scope if name == "scalar" else replace(scope, settings=settings)
                    ranked, response, elapsed = measure(acquire, db, arm_scope, case, query, documents)
                    signature = ([r[0] for r in ranked], [r.id for r in response.results])
                    cell = row[name]
                    if not iteration:
                        cell["signature"] = signature
                        cell["evidence"] = assess_quality(case, ranked, response, documents, exact,
                                                          scope, expected[case.query_id])
                        if name == "scalar":
                            check(all(cell["evidence"][mode]["historical_order_equal"]
                                      for mode in ("dense", "hybrid")),
                                  "attested vector did not reproduce #292 scalar ranking")
                    else:
                        check(cell["signature"] == signature, "ranking changed during repetitions")
                        cell["samples"].append(elapsed)
            rows.append(row)
    memory = json.loads(subprocess.check_output(
        (sys.executable, __file__, "--rss", str(candidate.path), "--corpus", args.corpus), text=True,
    ))
    payload = {"corpus": args.corpus, "chunk_size": args.chunk_size, "queries": len(rows), "documents": len(documents),
               "profiling": scalar_profile, "arms": summarize(rows, scope.max_results), "storage": storage,
               "rss": memory, "filter_probes": True, "persisted_vectors_identical": True,
               "attested_against_historical_capture": len(rows),
               "sqlite_vec_wheel_count": 1, "install_steps": 1}
    (args.state / "private.json").write_text(json.dumps(rows, sort_keys=True) + "\n")
    (args.state / "aggregate.json").write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rss", type=Path)
    parser.add_argument("--corpus", choices=("neurotrack", "fetchcore", "retrievalgate"))
    for key in ("workspace", "lexical-capture", "vector-capture", "frozen-receipt", "database", "queries", "state"):
        parser.add_argument("--" + key, type=Path)
    parser.add_argument("--ollama-port", type=int)
    parser.add_argument("--chunk-size", type=int, choices=(64, 1024), default=1024)
    parser.add_argument("--skip-profile", action="store_true")
    args = parser.parse_args()
    if args.rss:
        print(json.dumps(rss_worker(args.rss.resolve(strict=True), args.corpus)))
        return
    check(all(getattr(args, name) is not None for name in ("corpus", "workspace", "lexical_capture",
          "vector_capture", "frozen_receipt", "database", "queries", "state")), "missing BENCH inputs")
    args.workspace = args.workspace.resolve(strict=True)
    args.state = args.state.resolve()
    check(not args.state.is_relative_to(Path(__file__).resolve().parents[3])
          and not args.state.is_relative_to(args.workspace), "BENCH output must be outside the repository")
    args.holdout = None
    lexical, capture, suite, groups = load_inputs(args)
    group = tuple(case for case in groups["historical"] if not (case.intent.anchors or case.intent.expression))
    receipt = json.loads(args.frozen_receipt.read_bytes())
    serializer = ProjectionV3EmbeddingSerializer()
    check(serializer.serializer_fingerprint == receipt["vector_identity"]["embedding_serializer_fingerprint"],
          "query serialization differs from #292")
    if args.ollama_port:
        check(40000 < args.ollama_port <= 65535 and not args.queries.exists(), "invalid isolated query seal arguments")
        seal_queries(args, group, capture, suite, serializer)
        return
    experiment(args, lexical, group, receipt, read_queries(args.queries, capture, suite, group))


if __name__ == "__main__":
    main()
