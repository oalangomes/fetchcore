"""Run a controlled SQLite/Solr comparison on authorized rebaseline archives."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict, replace
import gzip
from itertools import islice
import json
from pathlib import Path
import platform
import resource
import sqlite3
from statistics import mean, quantiles
import subprocess
from time import perf_counter
from urllib.request import urlopen

from fetchcore.adapters.embedding.ollama.provider import OllamaEmbeddingProvider, OllamaEmbeddingSettings
from fetchcore.adapters.retrieval.solr.backend import (
    SolrBackend, SolrIndexStore, SolrSettings, UrllibSolrTransport,
)
from fetchcore.adapters.retrieval.sqlite.backend import SQLiteBackend, _result
from fetchcore.adapters.retrieval.sqlite.store import SQLiteIndexStore
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.baseline import BaselineSuite, evaluate_line_budgeted_evidence, evaluate_retrieval
from fetchcore.retrieval.config import RetrievalConfig
from fetchcore.retrieval.contracts import Anchor, KnowledgeSearchError, KnowledgeSearchResponse, SearchIntent, SearchScope
from fetchcore.retrieval.embedding import ProjectionV3EmbeddingSerializer
from fetchcore.retrieval.fusion import (
    DEFAULT_RRF_K, FusionCandidate, FusionChannelSignal, FusionInput, FusionKernel, FusionRequest,
)
from fetchcore.retrieval.translation import validate_intent_translation

from projection import VECTOR, VectorStore, checksum, dense_candidates, load_extension, oracle, packed


ROOT = Path(__file__).resolve().parent
BENCH = ROOT.parent
PROTOCOL = json.loads((ROOT / "protocol.json").read_bytes())
ARCHIVE = BENCH / "historical-rebaseline/artifacts/master-00031d2-v1"
TRUTH = {
    "neurotrack": ("baseline-v1/ground-truth.json", "search-intent-v2/canonical"),
    "fetchcore": ("evidence-context-yield/ground-truth.json", "evidence-context-yield"),
    "retrievalgate": ("embedded-sqlite-v1/retrievalgate-ground-truth.json", "embedded-sqlite-v1"),
}
IDENTITY = (
    "repository", "revision", "indexing_fingerprint", "projection_fingerprint", "projection_version",
    "corpus_checksum", "document_count", "semantic_corpus_digest",
)
VECTOR_IDENTITY = (
    "embedding_provider", "embedding_model", "embedding_serializer_fingerprint",
    "embedding_serializer_mode", "embedding_serializer_version", "vector_dimensions",
)
ALL_ARMS = ("A", "B", "C", "D", "E")


def require(condition: bool, explanation: str) -> None:
    if not condition:
        raise ValueError(explanation)


def now_ms(start: float) -> float:
    return round((perf_counter() - start) * 1000, 6)


def json_get(url: str):
    with urlopen(url, timeout=30) as response:
        return json.load(response)


def git(workspace: Path, *args: str) -> bytes:
    return subprocess.check_output(("git", "-C", str(workspace), *args))


def match_identity(left, right, keys):
    return all(left.get(key) == right.get(key) and left.get(key) is not None for key in keys)


def read_capture(path: Path, manifest: dict):
    data = path.read_bytes()
    require(manifest["capture_file_sha256"] == "sha256:" + checksum(data), "capture differs from the baseline manifest")
    return json.loads(gzip.decompress(data))


def load_inputs(args):
    for row in (ARCHIVE / "SHA256SUMS").read_text().splitlines():
        digest, filename = row.split("  ", 1)
        if filename == "manifest.json":
            require(checksum((ARCHIVE / filename).read_bytes()) == digest, "baseline manifest checksum mismatch")
            break
    else:
        raise ValueError("missing manifest in baseline checksums")
    manifest = json.loads((ARCHIVE / "manifest.json").read_bytes())
    captures = manifest["current_captures"]
    lexical, vectors = (
        read_capture(path, captures[f"current-{args.corpus}-{kind}"])
        for kind, path in (("lexical", args.lexical_capture), ("vectors", args.vector_capture))
    )
    require(lexical["producer_commit"] == vectors["producer_commit"] == PROTOCOL["baseline"], "different producer")
    require(platform.python_version() == lexical["producer"]["python"]
            and sqlite3.sqlite_version == lexical["producer"]["sqlite"], "different Python/SQLite runtime")
    require(lexical["corpus"] == vectors["corpus"], "different corpus")
    require(not git(BENCH.parent, "diff", "--name-only", PROTOCOL["baseline"], "--", "src", "pyproject.toml"),
            "producer source differs from the baseline")
    require(git(args.workspace, "rev-parse", "HEAD").decode().strip() == lexical["corpus"]["revision"]
            and git(args.workspace, "rev-parse", "HEAD^{tree}").decode().strip() == lexical["corpus"]["tree"]
            and not git(args.workspace, "status", "--porcelain"), "incompatible source workspace")
    require(match_identity(lexical["snapshots"]["sqlite"], vectors["snapshots"]["solr"], IDENTITY),
            "historical lexical and Solr snapshots disagree")
    truth_path, suite_id = TRUTH[args.corpus]
    raw = (BENCH / truth_path).read_bytes()
    require("sha256:" + checksum(raw) == lexical["ground_truth_sha256"] == vectors["ground_truth_sha256"],
            "historical Ground Truth checksum mismatch")
    suite = BaselineSuite.from_mapping(json.loads(raw))
    suite.validate_workspace_regions(args.workspace)
    cases = suite.cases
    if args.corpus == "neurotrack":
        path = "benchmarks/search-intent-v2/evidence-queries.json"
        query_data = (BENCH.parent / path).read_bytes()
        require("sha256:" + checksum(query_data) == manifest["protocol_source_sha256"][path],
                "canonical queries checksum mismatch")
        queries = {row["query_id"]: row["canonical_query"] for row in json.loads(query_data)["queries"]}
        require(len(queries) == len(cases), "canonical query coverage mismatch")
        cases = tuple(replace(case, intent=SearchIntent(canonical_query=queries[case.query_id])) for case in cases)
    groups = {"historical": cases}
    if args.holdout:
        require(args.corpus == "neurotrack", "holdout applies to the primary corpus")
        prereg = json.loads((BENCH / "semantic-enrichment/pre-registration.json").read_bytes())
        data = args.holdout.read_bytes()
        require("sha256:" + checksum(data) == prereg["holdout_sha256"], "holdout checksum mismatch")
        holdout = BaselineSuite.from_mapping(json.loads(data))
        require(holdout.corpus == suite.corpus and len(holdout.cases) == prereg["holdout_queries"],
                "holdout corpus or count mismatch")
        holdout.validate_workspace_regions(args.workspace)
        groups["holdout"] = holdout.cases
    return lexical, vectors, suite_id, groups


def pull_vectors(snapshot, expected, transport, documents):
    vectors = {}
    for start in range(0, snapshot.document_count, 128):
        response = transport.get("select", {
            "q": "record_kind:knowledge", "rows": 128, "start": start, "sort": "id asc", "wt": "json",
            "fl": "id,repository,checksum,embedding_vector",
        })["response"]
        require(response["numFound"] == snapshot.document_count, "unexpected Solr document count")
        for row in response["docs"]:
            identifier = row["id"]
            require(identifier not in vectors and identifier in documents and row["repository"] == snapshot.repository
                    and row["checksum"] == documents[identifier].checksum, "Solr vector provenance mismatch")
            vectors[identifier] = packed(row["embedding_vector"])
    require(vectors.keys() == documents.keys() and match_identity(asdict(snapshot), expected, VECTOR_IDENTITY),
            "vector inventory or embedding fingerprint mismatch")
    return vectors


class FixedQueryProvider:
    # D and E receive exactly the float32 bytes given to B and C.
    provider_id = "ollama"
    model_id = PROTOCOL["embedding_model"]

    def embed(self, texts):
        require(texts == (self.text,), "Solr serialized a different query")
        return (VECTOR.unpack(self.vector),)


def retrieval(mode):
    return RetrievalConfig.from_mapping({
        "dense": {"enabled": True, "embedding": {
            "provider": "ollama", "model": PROTOCOL["embedding_model"], "dimensions": VECTOR.size // 4,
        }},
        "hybrid": {"enabled": mode == "hybrid", "strategy": "rrf"},
    })


def canonical_result(doc, revision, score):
    return replace(_result(doc, revision, -score, exact=False), reasons=("bench_dense",))


def hybrid(lexical, dense, documents, k):
    by_id = {result.id: result for result in lexical.results}
    lsignals = {result.id: FusionChannelSignal(rank, 0.0, result.score)
                for rank, result in enumerate(lexical.results, 1)}
    dscores = {identifier: max(0.0, min(1.0, 1.0 - distance / 2))
               for identifier, distance in islice(dense, k)}
    dsignals = {identifier: FusionChannelSignal(rank, score)
                for rank, (identifier, score) in enumerate(dscores.items(), 1)}
    channels = tuple(
        FusionCandidate(identifier, documents[identifier].path, lsignals.get(identifier), dsignals.get(identifier))
        for identifier in sorted(lsignals.keys() | dsignals.keys())
    )
    result = FusionKernel().fuse(
        FusionRequest(FusionInput(channels, k), strategy="rrf", parameters={"k": DEFAULT_RRF_K})
    )
    return result.candidates[:k], by_id, dscores


def quality(response, case):
    metrics = {}
    for k in (5, 10, 20):
        item = evaluate_retrieval(response, case.truth, iteration=1, k=k)
        yields = evaluate_line_budgeted_evidence(case.truth, item.result_spans)
        lines = max(1, sum(span.line_count for span in item.result_spans))
        hits = [
            requirement.id for requirement in case.truth.requirements
            if evaluate_line_budgeted_evidence(
                replace(case.truth, requirements=(requirement,)), item.result_spans, budgets=(lines,),
            )[0].evidence_recall == 1.0
        ]
        metrics[str(k)] = {
            "hit": item.evidence_ground_truth_recovered, "total": item.evidence_ground_truth_total,
            "mrr": item.evidence_reciprocal_rank, "ndcg": item.evidence_ndcg_at_k,
            "yield": {str(row.line_budget): row.context_yield for row in yields},
            "requirements_hit": hits,
        }
        require(len(hits) == item.evidence_ground_truth_recovered, "evaluator requirement counts disagree")
    return metrics


def percentiles(values):
    if not values:
        return {}
    points = quantiles(values, n=100, method="inclusive") if len(values) > 1 else [values[0]] * 99
    return {f"p{p}": round(points[p-1], 4) for p in (50, 95, 99)}


def recall(ranked, exact, k):
    required = {identifier for identifier, _ in exact[:k]}
    return len(required & set(ranked[:k])) / len(required) if required else 1.0


def summarize(rows, k):
    summary = {}
    for arm in ALL_ARMS:
        cells = [row["arms"][arm] for row in rows if arm in row["arms"]]
        if not cells:
            continue
        cuts = {}
        for cutoff in ("5", "10", "20"):
            scores = [cell["quality"][cutoff] for cell in cells]
            cuts[cutoff] = {
                "hit": sum(score["hit"] for score in scores), "total": sum(score["total"] for score in scores),
                "mrr": mean(score["mrr"] for score in scores), "ndcg": mean(score["ndcg"] for score in scores),
                "yield": {b: mean(score["yield"][b] for score in scores) for b in scores[0]["yield"]},
            }
        stages = sorted({name for cell in cells for name in cell["samples"][0]})
        summary[arm] = {
            "cases": len(cells), "metrics": cuts, "frozen_cutoff": k,
            "timing_ms": {
                name: percentiles([sample[name] for cell in cells for sample in cell["samples"] if name in sample])
                for name in stages
            },
        }
        if arm in ("B", "D"):
            summary[arm]["acquisition_recall"] = {
                str(cut): mean(cell["oracle_recall"][str(cut)] for cell in cells) for cut in (20, PROTOCOL["candidate_budget"])
            }
    paired = [row for row in rows if "C" in row["arms"]]
    if paired:
        summary["paired_requirements"] = {}
        for left, right in (("B", "A"), ("C", "A"), ("C", "B"), ("B", "D"), ("C", "E")):
            key = f"{left}-{right}"
            summary["paired_requirements"][key] = {"gained": 0, "lost": 0}
            for row in paired:
                arms = row["arms"]
                lset, rset = (set(arms[arm]["quality"][str(k)]["requirements_hit"]) for arm in (left, right))
                summary["paired_requirements"][key]["gained"] += len(lset - rset)
                summary["paired_requirements"][key]["lost"] += len(rset - lset)
    return summary


def sampled_provider(provider, serializer, intent):
    start = perf_counter()
    vector, = provider.embed((serializer.serialize_query(intent),))
    return packed(vector), now_ms(start)


def sql_response(db, scope, query, docs, lexical, *, hybrid_arm):
    started = perf_counter()
    ranked = dense_candidates(db, scope, query, PROTOCOL["candidate_budget"])
    acquisition = now_ms(started)
    fusion_time = 0.0
    if hybrid_arm:
        start = perf_counter()
        fused, hits, dense_scores = hybrid(lexical, ranked, docs, scope.max_results)
        fusion_time = now_ms(start)
        start = perf_counter()
        results = []
        for item in fused:
            result = hits.get(item.candidate_id)
            if result is None:
                result = canonical_result(docs[item.candidate_id], scope.revision, dense_scores[item.candidate_id])
            results.append(replace(result, score=item.fused_score))
    else:
        start = perf_counter()
        results = [canonical_result(docs[identifier], scope.revision, 1 - distance / 2)
                   for identifier, distance in ranked[:scope.max_results]]
    response = KnowledgeSearchResponse("sqlite", "success", tuple(results))
    response.to_mapping()
    return response, ranked, {
        "vector": acquisition, "fusion": fusion_time, "response": now_ms(start), "acquisition_path": now_ms(started),
    }


def old_signature(capture, suite_id, case, arm):
    cell = capture["queries"][suite_id][case.query_id]["arms"][arm]
    signatures = {tuple(hit["id"] for hit in item["hits"]) for item in cell["outcomes"].values()}
    require(len(signatures) == 1, "historical output varied by repetition")
    return next(iter(signatures))


def run_cases(args, label, cases, snapshot, docs, vectors, lexical_archive, solr_archive, suite_id,
              serial, provider, fixed, solr, lex_scope, solr_scope, db, control_scope):
    budget = PROTOCOL["candidate_budget"]
    scopes = {arm: replace(solr_scope, retrieval=retrieval(mode))
              for arm, mode in (("D", "dense"), ("E", "hybrid"))}
    eligible = [identifier for identifier, doc in docs.items()
                if not lex_scope.knowledge_types or doc.knowledge_type in lex_scope.knowledge_types]
    rows = []
    for index, case in enumerate(cases, 1):
        print(f"{args.corpus} {label} {index}/{len(cases)}", flush=True)
        item = {"query_id": case.query_id, "arms": {}}
        rows.append(item)
        lexical_only = bool(case.intent.anchors or case.intent.expression is not None)
        arms = ("A",) if lexical_only else ALL_ARMS
        if not lexical_only:
            validate_intent_translation(case.intent, channel="dense", capabilities=SolrBackend.retrieval_capabilities)
        item["query_vector_changes"] = 0
        control = SQLiteBackend()
        query = None
        for repetition in range(PROTOCOL["repetitions"] + 1):
            if not lexical_only:
                sample, embed_ms = sampled_provider(provider, serial, case.intent)
                if query is None:
                    query = sample
                    exact = oracle(vectors, query, eligible, budget)
                    fixed.text = serial.serialize_query(case.intent)
                    fixed.vector = query
                else:
                    item["query_vector_changes"] += int(query != sample)
            offset = repetition % len(arms)
            for arm in arms[offset:] + arms[:offset]:
                started = perf_counter()
                ranked = []
                if arm == "A":
                    response = control.search(case.intent, lex_scope, ())
                    returned = perf_counter()
                    response.to_mapping()
                    timings = {"lexical_response": round((returned - started) * 1000, 6),
                               "serialize": now_ms(returned), "local": now_ms(started)}
                elif arm in ("B", "C"):
                    lex = control.search(case.intent, lex_scope, ()) if arm == "C" else None
                    lexical_time = now_ms(started) if lex is not None else 0.0
                    response, matches, timings = sql_response(
                        db, lex_scope, query, docs, lex, hybrid_arm=arm == "C",
                    )
                    ranked = [identifier for identifier, _ in matches]
                    timings.update(lexical_response=lexical_time, local=now_ms(started))
                else:
                    response = solr.search(case.intent, scopes[arm], ())
                    returned = perf_counter()
                    response.to_mapping()
                    stages = {s.name: s.duration_ms for s in response.telemetry.stages}
                    timings = {"vector": stages.get("dense", 0), "fusion": stages.get("fusion", 0),
                               "lexical_response": stages.get("lexical", 0),
                               "response_and_validation": max(0, round((returned - started) * 1000, 6) - sum(stages.values())),
                               "serialize": now_ms(returned), "local": now_ms(started)}
                    if arm == "D":
                        ranked = [value["id"] for value in response.metadata["candidate_order_before_cutoff"]]
                if arm != "A":
                    timings.update(provider=embed_ms, with_provider=timings["local"] + embed_ms)
                signature = tuple(result.id for result in response.results)
                if repetition == 0:
                    for result in response.results:
                        doc = docs[result.id]
                        require(result.source_ref == doc.source_ref and result.revision == snapshot.revision,
                                "response provenance differs from its canonical document")
                    cell = {"ids": signature, "quality": quality(response, case), "samples": []}
                    if arm in ("B", "D"):
                        cell["oracle_recall"] = {str(cut): recall(ranked, exact, cut) for cut in (20, budget)}
                    if label == "historical":
                        if arm == "A":
                            raw = control.search(case.intent, control_scope, ())
                            require(tuple(hit.to_mapping() for hit in response.results)
                                    == tuple(hit.to_mapping() for hit in raw.results), "vector overlay changed lexical results")
                            require(signature == old_signature(lexical_archive, suite_id, case, "sqlite"),
                                    "lexical ordering differs from the frozen capture")
                        elif arm in ("D", "E"):
                            cell["reference_order_equal"] = signature == old_signature(
                                solr_archive, suite_id, case, "solr-dense" if arm == "D" else "solr-hybrid",
                            )
                    item["arms"][arm] = cell
                else:
                    cell = item["arms"][arm]
                    require(cell["ids"] == signature, "ranked prefix changed within repetitions")
                    cell["samples"].append(timings)
    return rows


def probe_filters(store, db, scope, vectors, documents):
    document = next(doc for doc in documents.values() if "/" in doc.path)
    filtered = replace(scope, knowledge_types=(document.knowledge_type,), repository_paths=(document.path,))
    eligible = {doc.id for doc in documents.values()
                if doc.knowledge_type == document.knowledge_type
                and (doc.path == document.path or doc.path.startswith(document.path + "/"))}
    query = vectors[document.id]
    found = dense_candidates(db, filtered, query, 20)
    expected = oracle(vectors, query, eligible, 20)
    require(0 < len(eligible) < len(documents) and recall([key for key, _ in found], expected, 20) == 1,
            "mandatory filters diverged from the independent oracle")
    require(not dense_candidates(db, replace(filtered, repository_paths=("absent-sqlite-vector-probe",)), query, 20),
            "missing required path must return an empty result")
    try:
        db.execute("SELECT load_extension(?)", ("untrusted-sqlite-vector-probe",)).fetchone()
    except sqlite3.OperationalError as exc:
        require("not authorized" in str(exc), "extension loading was enabled after initialization")
    else:
        raise ValueError("arbitrary SQL extension load unexpectedly succeeded")
    try:
        validate_intent_translation(
            SearchIntent(anchors=(Anchor("path", document.path),)), channel="dense",
            capabilities=SolrBackend.retrieval_capabilities,
        )
    except KnowledgeSearchError as exc:
        require(exc.category == "unsupported_semantics", "unexpected required-anchor rejection")
    else:
        raise ValueError("dense silently accepted an unsupported mandatory anchor")
    exact = SQLiteBackend().lookup_exact(Anchor("path", document.path), scope)
    require(exact.results and all(result.source == document.path for result in exact.results),
            "exact lookup differs with vector overlay")
    return {"required_type_and_path": True, "empty_path": True, "unsupported_anchor_rejected": True,
            "arbitrary_loading_disabled": True, "lexical_and_exact_without_embedder": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", choices=TRUTH, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--sqlite", type=Path, required=True)
    parser.add_argument("--lexical-capture", type=Path, required=True)
    parser.add_argument("--vector-capture", type=Path, required=True)
    parser.add_argument("--holdout", type=Path)
    parser.add_argument("--solr-port", type=int, required=True)
    parser.add_argument("--ollama-port", type=int, required=True)
    parser.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    require(40000 < args.solr_port <= 65535 and 40000 < args.ollama_port <= 65535,
            "BENCH requires independently provisioned high loopback ports")
    args.workspace = args.workspace.resolve(strict=True)
    args.state = args.state.resolve()
    require(not args.state.is_relative_to(BENCH.parent) and not args.state.is_relative_to(args.workspace),
            "keep run state outside the tracked checkout and source corpus")
    args.state.mkdir(mode=0o700)
    lexical, archived, suite_id, groups = load_inputs(args)
    settings = {"url": f"http://127.0.0.1:{args.solr_port}/solr",
                "collection": f"fc-rebaseline-{args.corpus}-vectors",
                "diagnostic_candidate_window": PROTOCOL["candidate_budget"]}
    inventory = json_get(settings["url"] + "/admin/cores?action=STATUS&indexInfo=false&wt=json")["status"]
    require(settings["collection"] in inventory and all(name.startswith("fc-rebaseline-") for name in inventory),
            "selected Solr instance is not an isolated rebaseline fixture")
    solr_settings = SolrSettings.from_mapping(settings)
    transport = UrllibSolrTransport(solr_settings)
    solr_store = SolrIndexStore(transport, solr_settings)
    ollama = f"http://127.0.0.1:{args.ollama_port}"
    provider = OllamaEmbeddingProvider(OllamaEmbeddingSettings(
        url=ollama, model=PROTOCOL["embedding_model"], timeout_seconds=120,
    ))
    model_id = PROTOCOL["embedding_model"] + ":latest"
    models = {row["digest"] for row in json_get(ollama + "/api/tags")["models"] if row["name"] == model_id}
    require(models == {PROTOCOL["ollama_model_digest"]}, "different Ollama model digest")
    runtime = json_get(ollama + "/api/version")["version"]
    require(archived["producer"]["ollama"] == {"version": runtime, "model_digest": next(iter(models))},
            "live Ollama identity differs from the document vector producer")
    repository, revision = (lexical["corpus"][key] for key in ("repository", "revision"))
    frozen = lexical["snapshots"]["sqlite"]
    expected = archived["snapshots"]["solr"]
    solr_snapshot = solr_store.load_snapshot(repository)
    simulated_binding = asdict(solr_snapshot)
    simulated_binding["indexing_fingerprint"] = expected["indexing_fingerprint"]
    require(match_identity(simulated_binding, expected, IDENTITY), "Solr copy differs from the frozen canonical identity")
    serializer = ProjectionV3EmbeddingSerializer(solr_snapshot.projection_version)
    require(serializer.serializer_fingerprint == solr_snapshot.embedding_serializer_fingerprint,
            "Solr serializer differs from Projection v3")
    binding = {
        "repository": repository, "workspace": args.workspace,
        "indexing_fingerprint": prepare_repository_index_runtime(
            args.workspace, repository=repository, branch=None, revision=revision,
        ).fingerprint,
    }
    control_settings = {"data_dir": str(args.sqlite.resolve(strict=True).parent)}
    control = SQLiteIndexStore(control_settings, **binding)
    require(control.path == args.sqlite.resolve(strict=True), "invalid SQLite fixture file identity")
    snapshot, canonical = control.load_corpus()
    require(match_identity(snapshot.to_mapping(), frozen, IDENTITY), "SQLite fixture differs from the frozen snapshot")
    documents = {document.id: document for document in canonical}

    export_start = perf_counter()
    vectors = pull_vectors(solr_snapshot, expected, transport, documents)
    export_ms = now_ms(export_start)
    vector_identity = {
        **{key: expected[key] for key in VECTOR_IDENTITY},
        "normalization": "unit-float32", "metric": PROTOCOL["metric"], "model_digest": next(iter(models)),
        "projection_fingerprint": snapshot.projection_fingerprint,
    }
    overlay = args.state / "overlay"
    overlay.mkdir(mode=0o700)
    sql_settings = {"data_dir": str(overlay)}
    store = VectorStore(sql_settings, identity=vector_identity, vectors=vectors, **binding)
    fd = store.path.open("xb")
    fd.close()
    store.path.chmod(0o600)
    start = perf_counter()
    with control.transaction() as original, closing(sqlite3.connect(store.path)) as clone:
        original.backup(clone)
    clone_ms = now_ms(start)
    original_bytes = store.path.stat().st_size
    start = perf_counter()
    store.initialize()
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    write_ms = now_ms(start)
    additional_bytes = store.path.stat().st_size - original_bytes
    require(store.inventory() == vectors, "reopened vectors differ from the imported checksum inventory")
    vector_digest = checksum(b"".join(
        identifier.encode() + blob for identifier, blob in sorted(vectors.items())
    ))
    fixed = FixedQueryProvider()
    solr = SolrBackend(embedding_factory=lambda _: fixed)
    kind = ("code", "tests", "documentation", "configuration") if args.corpus == "neurotrack" else ()
    scope = SearchScope(workspace=args.workspace, repository=repository, revision=revision,
                        max_results=lexical["k"], settings=sql_settings, knowledge_types=kind)

    with store.transaction() as db:
        extension_start = perf_counter()
        load_extension(db)
        extension_ms = now_ms(extension_start)
        probes = probe_filters(store, db, scope, vectors, documents)
        results = {}
        for label, cases in groups.items():
            results[label] = run_cases(
                args, label, cases, snapshot, documents, vectors, lexical, archived, suite_id,
                serializer, provider, fixed, solr, scope, replace(scope, settings=settings), db,
                replace(scope, settings=control_settings),
            )
    summary = {
        "protocol": PROTOCOL["protocol"],
        "protocol_sha256": checksum((ROOT / "protocol.json").read_bytes()),
        "bench": args.corpus,
        "runtime": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                    "ollama": runtime, "solr": archived["producer"]["solr"]},
        "documents": len(vectors),
        "probes": probes,
        "installation": {"native_extension": PROTOCOL["candidate"], "load_ms": extension_ms},
        "indexing": {"reused_document_vectors": len(vectors), "new_document_embeddings": 0,
                     "vector_export_ms": export_ms, "lexical_snapshot_copy_ms": clone_ms,
                     "vector_install_and_checkpoint_ms": write_ms,
                     "additional_bytes": additional_bytes, "raw_vector_bytes": VECTOR.size * len(vectors)},
        "process_peak_rss_kib_all_phases": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "comparisons": {label: summarize(rows, lexical["k"]) for label, rows in results.items()},
        "paired_query_vector_changes": {label: sum(item["query_vector_changes"] for item in rows)
                                        for label, rows in results.items()},
        "same_order_as_historical_solr": {
            arm: sum(row["arms"][arm]["reference_order_equal"] for row in results["historical"] if arm in row["arms"])
            for arm in ("D", "E")
        },
    }
    private = {"results": results, "vector_inventory_sha256": vector_digest,
               "canonical_snapshot": snapshot.to_mapping(), "vector_identity": vector_identity}
    (args.state / "private.json").write_text(json.dumps(private, sort_keys=True, indent=2) + "\n")
    (args.state / "aggregate.json").write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n")
    print(json.dumps({"corpus": args.corpus, "summary_written": True, "documents": len(vectors)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
