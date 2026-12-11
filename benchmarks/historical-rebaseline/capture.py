"""Adapt the frozen suites to the v31 producer and an isolated, standalone BENCH."""

from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from functools import cache
import gzip
import hashlib
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import platform
import resource
import sqlite3
import subprocess
import sys
from time import perf_counter_ns
from urllib.parse import urlencode
from urllib.request import urlopen

from fetchcore.adapters.embedding.ollama.provider import OllamaEmbeddingProvider, OllamaEmbeddingSettings
from fetchcore.adapters.retrieval.solr.backend import SolrIndexStore, SolrSettings, UrllibSolrTransport
from fetchcore.adapters.retrieval.solr.index_contract import bind_indexing_contract_store
from fetchcore.adapters.retrieval.sqlite.store import SQLiteIndexStore
from fetchcore.application.composition import BackendRegistry, EmbeddingProviderRegistry
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.application.service import RepositoryBinding, RetrievalApplicationService, SearchRequest
from fetchcore.baseline import BaselineSuite, evaluate_line_budgeted_evidence, evaluate_retrieval
from fetchcore.knowledge.semantic_digest import semantic_corpus_digest_v1
from fetchcore.projection import corpus_checksum
from fetchcore.repository.index_fingerprint import INDEXING_CONTRACT_VERSION, extraction_runtime_manifest, indexing_contract_fingerprint
from fetchcore.repository.indexing import RepositoryIndexConfig
from fetchcore.repository.postman_indexing import ApiContractRepositoryIndexer
from fetchcore.retrieval.config import RetrievalConfig
from fetchcore.retrieval.contracts import KnowledgeSearchError, SearchIntent, SearchScope

BENCHMARKS = Path(__file__).resolve().parents[1]
ROOT = BENCHMARKS.parent
MASTER = "00031d2c65a45e2326d49c71df5fd09f2cd4228e"
MODEL_DIGEST = "85462619ee721b466c5927d109d4cb765861907d5417b9109caebc4e614679f1"
TRUTH = {
    "neurotrack": "baseline-v1/ground-truth.json",
    "fetchcore": "evidence-context-yield/ground-truth.json",
    "retrievalgate": "embedded-sqlite-v1/retrievalgate-ground-truth.json",
    "typed": "typed-knowledge-retrieval/ground-truth.json",
}


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[name] = loaded
    spec.loader.exec_module(loaded)
    return loaded


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def git(workspace, *args):
    return subprocess.check_output(["git", "-C", str(workspace), *args])


def elapsed(start):
    return round((perf_counter_ns() - start) / 1e6, 3)


def byte_size(path):
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


def json_get(url):
    with urlopen(url, timeout=30) as response:
        return json.load(response)


def retrieval(mode):
    if mode == "lexical":
        return RetrievalConfig()
    return RetrievalConfig.from_mapping({
        "dense": {"enabled": True, "embedding": {
            "provider": "ollama", "model": "embeddinggemma", "dimensions": 768, "timeout_seconds": 60,
        }},
        "hybrid": {"enabled": mode == "hybrid", "strategy": "rrf"},
    })


def snapshot_attestation(store, repository, revision, fingerprint, expected, *, solr):
    snapshot = store.load_snapshot(repository)
    mapping = asdict(snapshot) if solr else snapshot.to_mapping()
    documents = store.load_documents(repository)
    actual = {document.id: document.checksum for document in documents}
    assert len(documents) == len(actual) and actual == {document.id: document.checksum for document in expected}
    assert mapping["revision"] == revision and mapping["indexing_fingerprint"] == fingerprint
    assert mapping["document_count"] == len(expected)
    assert mapping["semantic_corpus_digest"] == semantic_corpus_digest_v1(expected)
    assert mapping["semantic_corpus_digest"] == semantic_corpus_digest_v1(documents)
    assert mapping["corpus_checksum"] == corpus_checksum(expected) == corpus_checksum(documents)
    return mapping


def requirements_hit(case, spans):
    # Use the unchanged coverage rubric with one frozen requirement at a time.
    lines = max(1, sum(span.line_end - span.line_start + 1 for span in spans))
    return [
        requirement.id for requirement in case.truth.requirements
        if evaluate_line_budgeted_evidence(
            replace(case.truth, requirements=(requirement,)), spans, budgets=(lines,),
        )[0].evidence_recall == 1.0
    ]


def observe(response, *, revision, checksums, k, case=None, typed=None):
    assert response.status in {"success", "found", "not_found", "empty"}, response.status
    out = []
    for hit in response.results:
        checksum = checksums(hit.source)
        assert hit.revision == revision and hit.metadata.get("source_checksum") == checksum
        out.append({
            "id": hit.id, "source_ref": hit.source_ref, "source_checksum": checksum,
            "line_start": hit.line_start, "line_end": hit.line_end, "chars": len(hit.content),
            "observations": len(hit.observations), "relationships": len(hit.relationships),
            "lexical_rank": hit.metadata.get("lexical_rank"), "dense_rank": hit.metadata.get("dense_rank"),
        })
    encoded = json.dumps(response.to_mapping(), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    row = {
        "hits": out, "sdk_json_bytes": len(encoded),
        "telemetry": response.telemetry.to_mapping() if response.telemetry else None,
        "translation": response.metadata.get("intent_translation"),
        "targeted": response.metadata.get("targeted", {}).get("outcome"),
        "fusion": {key: response.metadata[key] for key in (
            "fusion_input", "fusion_parameters", "fusion_input_fingerprint", "fusion_output_fingerprint",
            "candidate_order_before_cutoff",
        ) if key in response.metadata},
    }
    if typed is not None:
        evaluate, label, ident = typed
        row["metrics"] = evaluate(response, label, ident, k=k)
        row["requirements_hit"] = [label["id"]] if row["metrics"]["evidence_recall_at_k"] else []
    else:
        measured = evaluate_retrieval(response, case.truth, iteration=1, k=k)
        row["metrics"] = {key: value for key, value in measured.to_mapping().items()
                          if key not in {"telemetry", "iteration", "duration_ms", "result_spans"}}
        row["metrics"]["line_budgets"] = [
            item.to_mapping() for item in evaluate_line_budgeted_evidence(case.truth, measured.result_spans)
        ]
        row["requirements_hit"] = requirements_hit(case, measured.result_spans)
    return row


def add_sample(cell, row, ms):
    cell["sdk_ms"].append(ms)
    encoded = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
    # Native timing is sampled separately and does not identify a ranking outcome.
    stable = {**row, "telemetry": None, "sdk_json_bytes": None}
    key = digest(json.dumps(stable, sort_keys=True, separators=(",", ":")).encode())
    if key not in cell["outcomes"]:
        cell["outcomes"][key] = row
    cell["samples"].append({"outcome": key, "sdk_json_bytes": row["sdk_json_bytes"],
                            "native_observation_sha256": digest(encoded)})


def current_producer():
    assert platform.python_implementation() == "CPython" and platform.python_version() == "3.15.3"
    assert INDEXING_CONTRACT_VERSION == "31"
    assert git(ROOT, "rev-parse", "HEAD").decode().strip() == MASTER
    assert not git(ROOT, "status", "--porcelain", "--", "src", "infra", "pyproject.toml")
    path = ROOT / "infra/operational-extraction-constraints.txt"
    pins = dict(line.split("==") for line in path.read_text().splitlines() if line and not line.startswith("#"))
    observed = {name: importlib.metadata.version(name) for name in pins}
    assert observed == pins
    return {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "platform": platform.system(), "machine": platform.machine(),
            "constraints_sha256": digest(path.read_bytes()), "dependencies": observed,
            "indexing_contract_version": INDEXING_CONTRACT_VERSION}


def options_for(profile, truth, revision, workspace):
    if profile == "typed":
        typed_dir = BENCHMARKS / "typed-knowledge-retrieval"
        driver = module("rebaseline_typed_metrics", typed_dir / "metrics.py")
        sys.path.insert(0, str(ROOT / "tests/acceptance/acquisition"))
        from typed_knowledge import preflight

        preflight_summary, documents, ids = preflight(workspace, typed_dir / "ground-truth.json")
        config = RepositoryIndexConfig(repository=truth["corpus"]["repository"], revision=revision,
                                       include_patterns=tuple(truth["corpus"]["source_sha256"]))
        indexer = ApiContractRepositoryIndexer(config, resolve_local_references=True)
        labels = {case["id"]: {**case, "repository": config.repository} for case in truth["acquisition_cases"]}
        cases = []
        for query in truth["ranking_ground_truth"]:
            key = query["id"]
            intent = SearchIntent(exact_terms=tuple(query["exact_terms"]), semantic_terms=tuple(query["semantic_terms"]))
            cases.append(("typed-knowledge-retrieval", key, labels[key]["kind"], intent,
                          {"typed": (driver.evaluate, labels[key], ids[key])}))
        return indexer, [], cases, preflight_summary, documents

    aliases = {item["id"]: item.get("intent_class") for item in truth["queries"]}
    suite = BaselineSuite.from_mapping(truth)
    suite.validate_workspace_regions(workspace)
    suites = {"neurotrack": "baseline-v1", "fetchcore": "evidence-context-yield", "retrievalgate": "embedded-sqlite-v1"}
    cases = [(suites[profile], case.query_id, aliases[case.query_id] or classify(case.intent),
              case.intent, {"case": case}) for case in suite.cases]
    if profile == "neurotrack":
        intent_driver = module("rebaseline_search_intent", BENCHMARKS / "search-intent-v2/evidence.py")
        frozen_suite, canonical, _ = intent_driver.load_inputs()
        assert frozen_suite.fingerprint == suite.fingerprint
        cases.extend(
            (f"search-intent-v2/{representation}", case.query_id, "natural-language",
             intent_driver.controlled_intent(canonical[case.query_id], representation), {"case": case})
            for representation in ("legacy", "canonical") for case in suite.cases
        )
    runtime = prepare_repository_index_runtime(
        workspace, repository=truth["corpus"]["repository"], branch=None, revision=revision,
    )
    return runtime.indexer, runtime.extraction_manifest()["knowledge_packs"], cases, None, None


def classify(intent):
    if intent.anchors:
        return "explicit-anchor"
    if intent.canonical_query:
        return "natural-language"
    if intent.exact_terms and intent.semantic_terms:
        return "exact-and-semantic-terms"
    return "exact-terms" if intent.exact_terms else "semantic-terms"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=tuple(TRUTH))
    parser.add_argument("workspace", type=Path)
    parser.add_argument("state", type=Path)
    parser.add_argument("--solr-port", type=int)
    parser.add_argument("--solr-core")
    parser.add_argument("--solr-data", type=Path)
    parser.add_argument("--ollama-port", type=int)
    args = parser.parse_args()
    producer = current_producer()
    state = args.state.resolve()
    assert state.is_relative_to("/tmp") and not state.exists()
    state.mkdir(mode=0o700)
    truth_path = BENCHMARKS / TRUTH[args.profile]
    truth = json.loads(truth_path.read_bytes())
    repository, revision = (truth["corpus"][key] for key in ("repository", "revision"))
    workspace = args.workspace.resolve(strict=True)
    assert git(workspace, "rev-parse", "HEAD").decode().strip() == revision
    assert not git(workspace, "status", "--porcelain")
    indexer, packs, cases, preflight, expected = options_for(args.profile, truth, revision, workspace)
    fingerprint = indexing_contract_fingerprint(indexer)
    start = perf_counter_ns()
    canonical = indexer.index(workspace)
    canonical_ms = elapsed(start)
    if expected is not None:
        assert semantic_corpus_digest_v1(expected) == semantic_corpus_digest_v1(canonical.documents)
    print(args.profile, len(canonical.documents), canonical_ms, flush=True)

    arms, publication, snapshots = {}, {}, {}
    registry = BackendRegistry()
    vectors = args.ollama_port is not None
    if args.profile != "typed" and not vectors:
        data = state / "sqlite"
        data.mkdir(mode=0o700)
        settings = {"data_dir": str(data)}
        store = SQLiteIndexStore(settings, repository=repository, workspace=workspace,
                                 indexing_fingerprint=fingerprint)
        start = perf_counter_ns()
        published = store.full_rebuild(canonical)
        publication["sqlite"] = {"ms": elapsed(start), "result": published.to_mapping(),
                                 "index_bytes": byte_size(data)}
        snapshots["sqlite"] = snapshot_attestation(store, repository, revision, fingerprint,
                                                    canonical.documents, solr=False)
        arms["sqlite"] = ("sqlite", settings, "lexical")
        print("sqlite published", flush=True)
    if args.solr_port is not None:
        assert args.solr_port > 40000 and args.solr_core.startswith("fc-rebaseline-")
        url = f"http://127.0.0.1:{args.solr_port}/solr"
        inventory = json_get(url + "/admin/cores?" + urlencode({"action": "STATUS", "wt": "json"}))
        assert args.solr_core in inventory["status"]
        assert all(name.startswith("fc-rebaseline-") for name in inventory["status"])
        status = inventory["status"][args.solr_core]
        assert Path(status["instanceDir"]).is_relative_to("/tmp")
        assert Path(status["dataDir"]).resolve() == args.solr_data.resolve()
        assert json_get(f"{url}/{args.solr_core}/select?q=*:*&rows=0&wt=json")["response"]["numFound"] == 0
        settings = {"url": url, "collection": args.solr_core}
        if args.profile in {"neurotrack", "typed"}:
            settings["diagnostic_candidate_window"] = 80
        solr_settings = SolrSettings.from_mapping(settings)
        provider = None
        if vectors:
            assert args.ollama_port > 40000
            ollama = f"http://127.0.0.1:{args.ollama_port}"
            tags = json_get(ollama + "/api/tags")["models"]
            assert {model["digest"] for model in tags if model["name"] == "embeddinggemma:latest"} == {MODEL_DIGEST}
            registry = BackendRegistry(providers=EmbeddingProviderRegistry(settings={"ollama": {"url": ollama}}))
            provider = OllamaEmbeddingProvider(
                OllamaEmbeddingSettings(url=ollama, model="embeddinggemma", timeout_seconds=120),
            )
            producer["ollama"] = json_get(ollama + "/api/version") | {"model_digest": MODEL_DIGEST}
        store = bind_indexing_contract_store(SolrIndexStore(
            UrllibSolrTransport(solr_settings), solr_settings, embedding_provider=provider,
        ), indexer)
        store.validate_schema(require_vectors=vectors)
        start = perf_counter_ns()
        published = store.full_rebuild(canonical)
        publication["solr"] = {"ms": elapsed(start), "result": published.to_mapping(),
                               "index_bytes": byte_size(args.solr_data)}
        snapshots["solr"] = snapshot_attestation(store, repository, revision, fingerprint, canonical.documents, solr=True)
        producer["solr"] = json_get(url + "/admin/info/system?wt=json")["lucene"]["solr-spec-version"]
        for mode in ("lexical", "dense", "hybrid") if vectors else ("lexical",):
            arms[f"solr-{mode}"] = ("solr", settings, mode)
        print("solr published", flush=True)
    assert arms, "no compatible benchmark arm was requested"
    for left, right in zip(snapshots.values(), list(snapshots.values())[1:]):
        keys = ("revision", "indexing_fingerprint", "projection_fingerprint", "corpus_checksum", "semantic_corpus_digest")
        assert all(left[key] == right[key] for key in keys), "backend snapshots differ"

    @cache
    def checksums(path):
        committed = git(workspace, "show", f"{revision}:{path}")
        assert committed == (workspace / path).read_bytes()
        return digest(committed)

    k, repetitions = {"typed": (20, 5), "neurotrack": (20, 20)}.get(args.profile, (5, 10))
    kd = {"neurotrack": ("code", "tests", "documentation", "configuration"),
          "typed": ("code", "documentation", "configuration")}.get(args.profile, ())
    rows = {}
    for suite, key, class_name, intent, rubric in cases:
        print(suite, key, flush=True)
        readers = {}
        cells = {}
        for arm, (backend, settings, mode) in arms.items():
            if intent.anchors and mode != "lexical":
                continue
            binding = RepositoryBinding(repository, workspace, backend, revision=revision, settings=settings,
                                        retrieval=retrieval(mode), knowledge_types=kd)
            if args.profile in {"typed", "neurotrack"}:
                scope = SearchScope(workspace=workspace, repository=repository, revision=revision,
                                    max_results=k, settings=settings, retrieval=binding.retrieval, knowledge_types=kd)
                direct = registry.create(backend)
                readers[arm] = lambda direct=direct, scope=scope, intent=intent: direct.search(intent, scope, ())
            else:
                service = RetrievalApplicationService({repository: binding}, backends=registry)
                request = SearchRequest(repository=repository, intent=intent, limit=k)
                readers[arm] = lambda service=service, request=request: service.search(request)
            cells[arm] = {"sdk_ms": [], "samples": [], "outcomes": {}, "error": None}
        order = list(readers)
        for iteration in range(repetitions + 1):
            offset = iteration % len(order)
            for arm in order[offset:] + order[:offset]:
                cell = cells[arm]
                if cell["error"] is not None:
                    continue
                start = perf_counter_ns()
                try:
                    response = readers[arm]()
                except KnowledgeSearchError as exc:
                    if exc.category not in {"unsupported_semantics", "unsupported_capability"}:
                        raise
                    assert not cell["samples"]
                    cell["error"] = exc.category
                    continue
                ms = elapsed(start)
                row = observe(response, revision=revision, checksums=checksums, k=k, **rubric)
                if iteration:
                    add_sample(cell, row, ms)
                else:
                    cell["warmup_ms"] = ms
        rows.setdefault(suite, {})[key] = {"intent_class": class_name, "arms": cells}

    output = {
        "schema_version": 1, "producer_commit": MASTER, "producer": producer,
        "corpus": {**truth["corpus"], "tree": git(workspace, "rev-parse", "HEAD^{tree}").decode().strip()},
        "ground_truth_sha256": digest(truth_path.read_bytes()), "capture_sha256": digest(Path(__file__).read_bytes()),
        "extraction": extraction_runtime_manifest(indexer) | {"knowledge_packs": packs, "indexing_fingerprint": fingerprint},
        "canonical": {"ms": canonical_ms, "telemetry": canonical.telemetry.to_mapping(),
                      "corpus_checksum": corpus_checksum(canonical.documents),
                      "semantic_corpus_digest": semantic_corpus_digest_v1(canonical.documents)},
        "typed_preflight": preflight, "snapshots": snapshots, "publication": publication,
        "process_peak_rss_kib_all_phases": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "k": k, "measured_repetitions": repetitions, "queries": rows,
    }
    output["canonical"]["telemetry"].pop("documents_per_source", None)
    encoded = json.dumps(output, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    (state / "capture.json.gz").write_bytes(gzip.compress(encoded.encode(), mtime=0))


if __name__ == "__main__":
    main()
