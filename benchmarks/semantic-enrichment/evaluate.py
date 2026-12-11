"""Compare the pinned SQLite backend against an annotated disposable copy."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import replace
import gzip
from hashlib import sha256
import json
from pathlib import Path
import platform
import resource
from shutil import copyfile
import sqlite3
from statistics import mean, median, quantiles
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from fetchcore.adapters.retrieval.sqlite.backend import SQLiteBackend
from fetchcore.adapters.retrieval.sqlite.store import SQLiteIndexStore
from fetchcore.baseline import BaselineSuite, evaluate_line_budgeted_evidence, evaluate_retrieval
from fetchcore.knowledge.semantic_digest import semantic_corpus_digest_v1
from fetchcore.projection import corpus_checksum
from fetchcore.retrieval.config import RetrievalConfig
from fetchcore.retrieval.contracts import KnowledgeSearchResponse, SearchIntent, SearchResult, SearchScope

from generate import annotation, digest, encode, read_only, select_excerpt, write_json

ROOT = Path(__file__).resolve().parent
BENCH = ROOT.parent
HISTORICAL = BENCH / "historical-rebaseline/artifacts/master-00031d2-v1"
CASESET = "search-intent-v2/canonical"
SCOPE_TYPES = ("code", "tests", "documentation", "configuration")
PROTOCOL = json.loads((ROOT / "pre-registration.json").read_bytes())
SNAPSHOT_KEYS = (
    "revision", "document_count", "projection_version", "projection_fingerprint",
    "indexing_fingerprint", "corpus_checksum", "semantic_corpus_digest",
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(("git", "-C", str(root), *args))


def historical_file(name: str) -> Path:
    path = HISTORICAL / name
    manifest = {
        filename.lstrip("*"): checksum
        for checksum, filename in (line.split(maxsplit=1) for line in
                                   (HISTORICAL / "SHA256SUMS").read_text().splitlines())
    }
    require(sha256(path.read_bytes()).hexdigest() == manifest[name], f"changed historical artifact: {name}")
    return path


def load_inputs(workspace: Path, run: Path):
    frozen = historical_file("current-neurotrack-lexical.json.gz")
    vector = historical_file("current-neurotrack-vectors.json.gz")
    manifest = json.loads(historical_file("manifest.json").read_bytes())
    lexical, references = (json.loads(gzip.decompress(path.read_bytes())) for path in (frozen, vector))
    require(lexical["producer_commit"] == references["producer_commit"] == PROTOCOL["producer_commit"],
            "historical producer mismatch")
    require(platform.python_version() == lexical["producer"]["python"]
            and sqlite3.sqlite_version == lexical["producer"]["sqlite"], "different Python or SQLite runtime")
    require(git(ROOT, "diff", "--quiet", PROTOCOL["producer_commit"], "--", "src", "pyproject.toml") == b"",
            "producer source differs from the pinned commit")
    require(lexical["corpus"] == references["corpus"], "historical corpus mismatch")
    require(all(lexical["snapshots"]["sqlite"][key] == references["snapshots"]["solr"][key]
                for key in SNAPSHOT_KEYS), "historical snapshot identity mismatch")
    require(lexical["k"] == references["k"] == PROTOCOL["k"], "different historical K")
    revision = lexical["corpus"]["revision"]
    require(git(workspace, "rev-parse", "HEAD").decode().strip() == revision
            and git(workspace, "rev-parse", "HEAD^{tree}").decode().strip() == lexical["corpus"]["tree"]
            and not git(workspace, "status", "--porcelain"), "incompatible corpus checkout")

    truth_path = BENCH / "baseline-v1/ground-truth.json"
    require(digest(truth_path.read_bytes()) == lexical["ground_truth_sha256"]
            == references["ground_truth_sha256"], "different historical Ground Truth")
    canonical = BENCH / "search-intent-v2/evidence-queries.json"
    key = canonical.relative_to(BENCH.parent).as_posix()
    require(digest(canonical.read_bytes()) == manifest["protocol_source_sha256"][key], "changed historical queries")
    historical_suite = BaselineSuite.from_mapping(json.loads(truth_path.read_bytes()))
    queries = {row["query_id"]: row["canonical_query"] for row in json.loads(canonical.read_bytes())["queries"]}
    require(len(queries) == len(historical_suite.cases), "different historical case inventory")
    historical = [replace(case, intent=SearchIntent(canonical_query=queries[case.query_id]))
                  for case in historical_suite.cases]

    holdout_data = (run / "holdout.json").read_bytes()
    require(digest(holdout_data) == PROTOCOL["holdout_sha256"], "holdout changed after freeze")
    holdout_raw = json.loads(holdout_data)
    held_out = BaselineSuite.from_mapping(holdout_raw)
    require(held_out.corpus == historical_suite.corpus
            and len(held_out.cases) == PROTOCOL["holdout_queries"], "incompatible holdout")
    held_out.validate_workspace_regions(workspace)
    for row in holdout_raw["queries"]:
        path = row["required_evidence"][0]["alternatives"][0]["regions"][0]["path"]
        require(digest(git(workspace, "show", f"{revision}:{path}")) == row["source_sha256"],
                f"holdout evidence changed: {row['id']}")
    return lexical, references, historical, held_out.cases


def read_annotations(run: Path, snapshot: Path, documents: dict, generation: dict):
    require(generation["snapshot_sha256"] == digest(snapshot.read_bytes()), "generation used a different fixture")
    require(generation["prompt_fingerprint"] == digest((ROOT / "prompt.txt").read_bytes()),
            "generation used a different prompt")
    require(generation["generator_sha256"] == digest((ROOT / "generate.py").read_bytes()),
            "generation used a different generator")
    identity = {key: value for key, value in generation.items() if key != "generation_fingerprint"}
    require(generation["generation_fingerprint"] == digest(encode(identity)), "invalid generation manifest")
    records = {}
    cost: Counter[str] = Counter()
    wall_seconds, eligible_times, model_batch_times = 0.0, [], []
    for path in sorted((run / "batches").glob("*.json")):
        batch = json.loads(path.read_bytes())
        wall_seconds += batch["seconds"]
        cost.update({key: value for key, value in batch["tokens_and_durations"].items() if type(value) is int})
        if batch["model_documents"]:
            eligible_times.append(batch["seconds"] / batch["model_documents"])
            model_batch_times.append(batch["seconds"])
        for row in batch["records"]:
            identifier = row["document_id"]
            require(identifier not in records and identifier in documents, "unexpected annotation ID")
            doc = documents[identifier]
            require((row["document_checksum"], row["revision"], row["repository"], row["knowledge_type"])
                    == (doc.checksum, doc.revision, doc.repository, doc.knowledge_type), "misbound annotation")
            if row["status"] == "annotated":
                # Reconstruct the precise generation input and validated annotation.
                evidence = row["evidence"]
                require(len(evidence) == 1, "annotation must cite its input excerpt")
                item = evidence[0]
                raw_doc = {
                    "id": doc.id, "checksum": doc.checksum, "repository": doc.repository, "revision": doc.revision,
                    "knowledge_type": doc.knowledge_type, "content": doc.content, "line_start": doc.line_start,
                    "line_end": doc.line_end, "source_ref": doc.source_ref,
                    "metadata": {"source_checksum": doc.provenance.source_checksum},
                }
                excerpt = select_excerpt(raw_doc)
                require(excerpt is not None and item["excerpt_checksum"] == digest(excerpt[0].encode())
                        and row == annotation({"kind": row["epistemic_class"], "phrase": row["content"]},
                                              raw_doc, excerpt, generation), "annotation evidence mismatch")
            records[identifier] = row
    require(records.keys() == documents.keys(), "generation must account for every canonical document")
    summary = json.loads((run / "generation-summary.json").read_bytes())
    counts = Counter(row["status"] for row in records.values())
    require(summary["status_counts"] == counts and eligible_times, "incomplete generation accounting")
    return records, {
        "statuses": dict(counts),
        "classes": dict(Counter(row["epistemic_class"] for row in records.values() if row["status"] == "annotated")),
        "telemetry": dict(cost),
        "batch_wall_seconds": wall_seconds,
        "output_tokens_per_second": cost["eval_count"] / (cost["eval_duration"] / 1e9) if cost["eval_duration"] else 0,
        "input_tokens_per_second": (
            cost["prompt_eval_count"] / (cost["prompt_eval_duration"] / 1e9) if cost["prompt_eval_duration"] else 0
        ),
        "canonical_documents_per_second": len(records) / wall_seconds,
        "incremental_estimated_seconds_per_eligible_document_in_full_batch": median(eligible_times),
        "incremental_estimated_seconds_to_regenerate_one_affected_batch": median(model_batch_times),
        "resident_model_bytes": max((item["size"] for item in summary["resident_model_samples"]), default=None),
        "resident_vram_bytes": max((item["size_vram"] for item in summary["resident_model_samples"]), default=None),
    }


def verify_canonical_sources(workspace: Path, documents: dict, records: dict) -> dict:
    files = {}
    spans = 0
    for doc in documents.values():
        if doc.path not in files:
            source = (workspace / doc.path).resolve(strict=True)
            require(source.is_relative_to(workspace), "source escapes the frozen workspace")
            data = source.read_bytes()
            files[doc.path] = (digest(data), data.decode("utf-8", errors="replace").splitlines())
        checksum, lines = files[doc.path]
        require(doc.provenance.source_checksum == checksum, "canonical source checksum mismatch")
        row = records[doc.id]
        if row["status"] == "annotated":
            ref = row["evidence"][0]
            excerpt = select_excerpt({"content": doc.content, "line_start": doc.line_start, "line_end": doc.line_end})
            require(excerpt[0].splitlines() == lines[ref["line_start"] - 1:ref["line_end"]],
                    "citation does not align to the frozen source lines")
            spans += 1
    return {"canonical_documents_with_verified_blob": len(documents), "source_blobs": len(files),
            "annotation_windows_verified_against_blob": spans}


def sqlite_copy(snapshot: Path, directory: Path) -> tuple[Path, float]:
    directory.mkdir(mode=0o700)
    start = perf_counter()
    target = directory / snapshot.name
    copyfile(snapshot, target)
    target.chmod(0o600)
    return target, 1000 * (perf_counter() - start)


def comparable_tables(database: Path) -> str:
    integrity = sha256()
    with closing(read_only(database)) as db:
        for table_query in (
            "SELECT * FROM snapshot",
            "SELECT * FROM documents ORDER BY rowid",
            "SELECT * FROM keys ORDER BY kind, value, docid",
        ):
            for row in db.execute(table_query):
                integrity.update(encode(row) + b"\n")
    return integrity.hexdigest()


def extend_lexical(database: Path, records: dict) -> tuple[float, int]:
    additions = [
        (row["content"], key) for key, row in records.items()
        if row["status"] == "annotated" and row["epistemic_class"] in PROTOCOL["searchable_classes"]
    ]
    start = perf_counter()
    with closing(sqlite3.connect(database)) as db, db:
        changes = db.executemany(
            "UPDATE lexical SET content = content || char(10) || ? "
            "WHERE rowid = (SELECT rowid FROM documents WHERE id = ?)",
            additions,
        ).rowcount
        require(changes == len(additions), "enriched row count mismatch")
    return 1000 * (perf_counter() - start), len(additions)


def token_stats(database: Path) -> dict:
    with closing(read_only(database)) as db:
        db.execute("CREATE VIRTUAL TABLE temp.poc_vocab USING fts5vocab(main, lexical, 'col')")
        data = dict(db.execute("SELECT col, sum(cnt) FROM poc_vocab GROUP BY col"))
        count, = db.execute("SELECT count(*) FROM documents").fetchone()
    return {"tokens_by_column": data, "mean_tokens_per_document": sum(data.values()) / count}


def measured(case, response: KnowledgeSearchResponse) -> dict:
    record = {}
    for k in (*PROTOCOL["sub_cutoffs"], PROTOCOL["k"]):
        quality = evaluate_retrieval(response, case.truth, iteration=1, k=k)
        metrics = quality.to_mapping()
        spans = quality.result_spans
        metrics["line_budgets"] = [item.to_mapping() for item in evaluate_line_budgeted_evidence(case.truth, spans)]
        lines = max(1, sum(span.line_count for span in spans))
        metrics["requirements_hit"] = [
            requirement.id for requirement in case.truth.requirements
            if evaluate_line_budgeted_evidence(
                replace(case.truth, requirements=(requirement,)), spans, budgets=(lines,),
            )[0].evidence_recall == 1.0
        ]
        record[str(k)] = metrics
    return record


def archived_outcome(capture: dict, case, arm: str) -> dict:
    cell = capture["queries"][CASESET][case.query_id]["arms"][arm]
    require(cell["error"] is None and len(cell["samples"]) == capture["measured_repetitions"],
            f"missing historical measurements for {case.query_id}/{arm}")
    require(len(cell["outcomes"]) == 1, f"nonuniform historical ranking for {case.query_id}/{arm}")
    return next(iter(cell["outcomes"].values()))


def archive_response(outcome: dict, documents: dict, arm: str) -> KnowledgeSearchResponse:
    hits = []
    for row in outcome["hits"]:
        doc = documents[row["id"]]
        require((doc.source_ref, doc.provenance.source_checksum, doc.line_start, doc.line_end)
                == (row["source_ref"], row["source_checksum"], row["line_start"], row["line_end"]),
                "archived result differs from canonical identity")
        hits.append(SearchResult(
            id=doc.id, source=doc.path, source_ref=doc.source_ref, knowledge_type=doc.knowledge_type,
            content=doc.content, score=0.0, line_start=doc.line_start, line_end=doc.line_end,
            revision=doc.revision, checksum=doc.checksum,
        ))
    return KnowledgeSearchResponse(backend=arm, results=tuple(hits), status="success")


def latency(values: list[float]) -> dict:
    return {"p50": median(values), "p95": quantiles(values, n=100, method="inclusive")[94]}


def evaluate_queries(cases, scopes: dict) -> tuple[dict, dict]:
    backend = SQLiteBackend()
    order = list(scopes)
    top = PROTOCOL["k"]
    runs, all_ms = {}, {arm: [] for arm in order}
    for case in cases:
        responses, times = {}, {arm: [] for arm in order}
        for number in range(PROTOCOL["repetitions"] + 1):
            offset = number % len(order)
            for arm in order[offset:] + order[:offset]:
                start = perf_counter()
                response = backend.search(case.intent, scopes[arm], ())
                elapsed_ms = (perf_counter() - start) * 1000
                if number:
                    times[arm].append(elapsed_ms)
                    all_ms[arm].append(elapsed_ms)
                else:
                    responses[arm] = response
                require(response.results == responses[arm].results, f"unstable results: {case.query_id}/{arm}")
        row = {arm: {"observed": measured(case, response), "retrieval_ms": times[arm]}
               for arm, response in responses.items()}
        a, b = (set(row[arm]["observed"][str(top)]["requirements_hit"]) for arm in order)
        row["delta"] = {"new": sorted(b - a), "lost": sorted(a - b)}
        runs[case.query_id] = row
    return runs, {arm: latency(values) for arm, values in all_ms.items()}


METRICS = (
    "evidence_recall_at_k", "evidence_reciprocal_rank", "evidence_ndcg_at_k",
    "span_coverage_at_k", "useful_context_line_ratio",
)


def aggregate(runs: dict) -> dict:
    result = {}
    arm_names = sorted({arm for row in runs.values() for arm in row if arm != "delta"})
    for arm in arm_names:
        result[arm] = {}
        for k in (*PROTOCOL["sub_cutoffs"], PROTOCOL["k"]):
            rows = [case[arm]["observed"][str(k)] for case in runs.values()]
            result[arm][str(k)] = {
                **{key: mean(row[key] for row in rows) for key in METRICS},
                "ground_truth_recovered": sum(row["evidence_ground_truth_recovered"] for row in rows),
                "ground_truth_total": sum(row["evidence_ground_truth_total"] for row in rows),
                "context_yield_by_line_budget": {
                    str(item["line_budget"]): mean(row["line_budgets"][i]["context_yield"] for row in rows)
                    for i, item in enumerate(rows[0]["line_budgets"])
                },
            }
    result["paired_delta_at_20"] = {key: sum(len(row["delta"][key]) for row in runs.values())
                                    for key in ("new", "lost")}
    return result


def review_sample(records: dict, documents: dict) -> list[dict]:
    seed = PROTOCOL["quality_sample_seed"]
    sample = []
    for kind in SCOPE_TYPES:
        population = [row for row in records.values() if row["status"] == "annotated" and row["knowledge_type"] == kind]
        order = sorted(population, key=lambda row: digest((seed + row["document_id"]).encode()))
        for row in order[:PROTOCOL["quality_sample_per_knowledge_type"]]:
            excerpt = select_excerpt({
                "content": documents[row["document_id"]].content,
                "line_start": documents[row["document_id"]].line_start,
                "line_end": documents[row["document_id"]].line_end,
            })
            sample.append(row | {"input_excerpt": excerpt[0]})
    return sample


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    workspace, run, fixture = (item.resolve(strict=True) for item in (args.workspace, args.run, args.snapshot))
    lexical, references, historical, held_out = load_inputs(workspace, run)
    capture = lexical["snapshots"]["sqlite"]
    repository, revision = (lexical["corpus"][key] for key in ("repository", "revision"))
    generation = json.loads((run / "generation.json").read_bytes())
    with closing(read_only(fixture)) as db:
        db.row_factory = sqlite3.Row
        metadata = db.execute("SELECT * FROM snapshot").fetchone()
        require(all(metadata[key] == capture[key] for key in SNAPSHOT_KEYS), "fixture differs from capture")

    with TemporaryDirectory(prefix="fetchcore-semantic-enrichment-") as work:
        control, control_copy_ms = sqlite_copy(fixture, Path(work) / "control")
        experiment, experiment_copy_ms = sqlite_copy(fixture, Path(work) / "experiment")
        store = SQLiteIndexStore({"data_dir": str(control.parent)}, repository=repository, workspace=workspace,
                                 indexing_fingerprint=capture["indexing_fingerprint"])
        require(store.path == control, "fixture name violates the production SQLite naming contract")
        with store.transaction() as db:
            store.snapshot(db, revision=revision)
            canonical = [store.document(row) for row in db.execute("SELECT * FROM documents")]
        require(corpus_checksum(canonical) == capture["corpus_checksum"]
                and semantic_corpus_digest_v1(canonical) == capture["semantic_corpus_digest"],
                "actual canonical payload differs from the archived snapshot")
        documents = {doc.id: doc for doc in canonical}
        records, cost = read_annotations(run, fixture, documents, generation)
        source_proof = verify_canonical_sources(workspace, documents, records)
        projection_ms, indexed_count = extend_lexical(experiment, records)
        require(comparable_tables(control) == comparable_tables(experiment), "changed canonical tables")
        buckets = {"control": control, "experiment": experiment}
        footprints = {arm: {"sqlite_bytes": path.stat().st_size, **token_stats(path)} for arm, path in buckets.items()}
        scopes = {arm: SearchScope(
            workspace=workspace, repository=repository, revision=revision, max_results=PROTOCOL["k"],
            settings={"data_dir": str(path.parent)}, knowledge_types=SCOPE_TYPES, retrieval=RetrievalConfig(),
        ) for arm, path in buckets.items()}
        measurements, historical_latency = evaluate_queries(historical, scopes)
        for case in historical:
            row = measurements[case.query_id]
            archived_control = archived_outcome(lexical, case, "sqlite")
            k = str(PROTOCOL["k"])
            require([item["id"] for item in row["control"]["observed"][k]["result_spans"]]
                    == [item["id"] for item in archived_control["hits"]], "control does not replay archived ranking")
            require(row["control"]["observed"][k]["requirements_hit"] == archived_control["requirements_hit"],
                    "control disagrees with archived EvidenceRecall")
            for arm in ("solr-dense", "solr-hybrid"):
                archived = archived_outcome(references, case, arm)
                observed = measured(case, archive_response(archived, documents, arm))
                require(observed[k]["requirements_hit"] == archived["requirements_hit"], "archived rubric replay drift")
                row[arm] = {"observed": observed}
        holdout_results, holdout_latency = evaluate_queries(held_out, scopes)
        require(digest(fixture.read_bytes()) == generation["snapshot_sha256"], "source fixture changed during evaluation")

    private_results = {
        "historical": measurements, "holdout": holdout_results,
        "provenance": {
            "producer_commit": PROTOCOL["producer_commit"], "generation_fingerprint": generation["generation_fingerprint"],
            "archive_manifest_sha256": digest((HISTORICAL / "manifest.json").read_bytes()),
            "protocol_sha256": digest((ROOT / "pre-registration.json").read_bytes()),
            "evaluator_sha256": digest(Path(__file__).read_bytes()),
            "snapshot": generation["snapshot"], "control_replay_exact_order": True,
        },
    }
    write_json(run / "results-by-query.json", private_results)
    write_json(run / "quality-sample.json", review_sample(records, documents))
    summary = {
        "historical": aggregate(measurements), "holdout": aggregate(holdout_results),
        "generation": cost, "searchable_annotations": indexed_count, "footprints": footprints,
        "source_proof": source_proof,
        "index_ms": {"control_copy": control_copy_ms, "experiment_copy": experiment_copy_ms,
                     "experiment_overlay": projection_ms, "historical_control_build": lexical["publication"]["sqlite"]["ms"]},
        "latency_ms": {"historical": historical_latency, "holdout": holdout_latency},
        "evaluation_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
    write_json(run / "summary.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
