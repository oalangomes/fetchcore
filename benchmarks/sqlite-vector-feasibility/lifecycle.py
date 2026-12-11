"""Exercise lexical/vector publication using the real indexer and embedding cache."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict
import json
from pathlib import Path
import resource
import sqlite3
import subprocess
import sys
from time import perf_counter

from fetchcore.adapters.embedding.ollama.provider import OllamaEmbeddingProvider
from fetchcore.adapters.retrieval.sqlite.backend import SQLiteBackend
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.projection import ProjectionV3Compiler
from fetchcore.retrieval.contracts import SearchIntent, SearchScope
from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache, embed_document_batch
from fetchcore.retrieval.embedding import ProjectionV3EmbeddingSerializer
from fetchcore.telemetry import IndexEmbeddingTelemetry

from projection import DIMENSIONS, VectorStore, load_extension, packed
from run import PROTOCOL, git, json_get, now_ms, require


REPOSITORY = "bench/sqlite-vector-lifecycle"


def write_revision(workspace: Path, files: dict, *, remove=()):
    for path in remove:
        (workspace / path).unlink()
    for filename, contents in files.items():
        (workspace / filename).write_text(contents)
    git(workspace, "add", "--all")
    git(workspace, "-c", "user.name=FetchCore Bench", "-c", "user.email=bench@example.invalid",
        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-m", "BENCH fixture")
    return git(workspace, "rev-parse", "HEAD").decode().strip()


def rank_vector(db_path: Path):
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        load_extension(db)
        query, = db.execute("SELECT embedding FROM bench_vectors ORDER BY id LIMIT 1").fetchone()
        return db.execute(
            "SELECT id, vec_distance_cosine(embedding, ?) AS d FROM bench_vectors ORDER BY d, id LIMIT 80",
            (query,),
        ).fetchall()


def memory_probe(database: Path):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("SELECT count(*) FROM documents").fetchone()
    base = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    found = rank_vector(database)
    require(bool(found), "memory probe requires a nonempty vector projection")
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {"base_rss_kib": base, "peak_rss_kib": peak, "incremental_rss_kib": max(0, peak - base)}


def embed_documents(documents, provider, serializer, cache):
    compiler = ProjectionV3Compiler()
    texts = tuple(serializer.serialize_record(compiler.compile(doc)) for doc in documents)
    before = perf_counter()
    metrics = IndexEmbeddingTelemetry()
    vectors = embed_document_batch(
        texts, provider=provider, dimensions=DIMENSIONS, serializer=serializer,
        repository=REPOSITORY, timer=perf_counter, metrics=metrics, cache=cache,
    )
    return {doc.id: packed(vector) for doc, vector in zip(documents, vectors, strict=True)}, {
        "cache_hits": metrics.cache_hits, "cache_misses": metrics.cache_misses,
        "provider_ms": round(metrics.provider_seconds * 1000, 6), "elapsed_ms": now_ms(before),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path)
    parser.add_argument("--ollama-port", type=int)
    parser.add_argument("--probe-database", type=Path)
    args = parser.parse_args()
    if args.probe_database:
        print(json.dumps(memory_probe(args.probe_database.resolve(strict=True))))
        return
    require(args.state is not None and args.ollama_port is not None and 40000 < args.ollama_port <= 65535,
            "lifecycle requires isolated BENCH state and high loopback port")
    state = args.state.resolve()
    require(not state.is_relative_to(Path(__file__).resolve().parents[2]), "keep lifecycle state outside the checkout")
    state.mkdir(mode=0o700)
    workspace = state / "fixture"
    workspace.mkdir()
    git(workspace, "init", "--quiet")
    first_revision = write_revision(workspace, {
        "README.md": "# Stable\n\nThe stable pump keeps its calibration during restart.\n",
        "valve.md": "# Valve\n\nSeal the bypass circuit after inspection.\n",
        "obsolete.md": "# Obsolete\n\nThe legacy fixture uses an analog gauge.\n",
    })
    first_runtime = prepare_repository_index_runtime(
        workspace, repository=REPOSITORY, branch=None, revision=first_revision,
    )
    first = first_runtime.indexer.index(workspace)
    require(len(first.documents) >= 3, "fixture did not produce its expected canonical documents")
    ollama = f"http://127.0.0.1:{args.ollama_port}"
    model = PROTOCOL["embedding_model"]
    digest = PROTOCOL["ollama_model_digest"]
    require({item["digest"] for item in json_get(ollama + "/api/tags")["models"]
             if item["name"] == model + ":latest"} == {digest}, "lifecycle embedding model differs")
    provider = OllamaEmbeddingProvider(url=ollama, model=model, timeout_seconds=120)
    serializer = ProjectionV3EmbeddingSerializer()
    cache = DocumentEmbeddingCache(state / "cache", source_scope=REPOSITORY, deployment_identity=digest)
    vectors_before, cost_before = embed_documents(first.documents, provider, serializer, cache)
    identity = {"model_digest": digest, "serializer": serializer.serializer_fingerprint,
                "projection": serializer.projection_fingerprint, "dimensions": DIMENSIONS,
                "metric": "cosine", "normalization": "unit-float32"}
    binding = {"workspace": workspace, "repository": REPOSITORY, "indexing_fingerprint": first_runtime.fingerprint}

    def build_store(directory: str, vectors, *, custom_identity=identity):
        (state / directory).mkdir(mode=0o700, exist_ok=True)
        return VectorStore({"data_dir": str(state / directory)}, identity=custom_identity,
                           vectors=vectors, **binding)

    first_store = build_store("delta", vectors_before)
    start = perf_counter()
    first_store.full_rebuild(first)
    first_ms = now_ms(start)
    require(first_store.inventory() == vectors_before, "first publication vector inventory mismatch")

    revision = write_revision(workspace, {
        "valve.md": "# Valve\n\nOpen the bypass circuit before sensor calibration.\n",
        "probe.md": "# Probe\n\nRecord the temperature digitally.\n",
    }, remove=("obsolete.md",))
    runtime = prepare_repository_index_runtime(workspace, repository=REPOSITORY, branch=None, revision=revision)
    require(runtime.fingerprint == first_runtime.fingerprint, "fixture revision changed indexing policy")
    second = runtime.indexer.index(workspace, previous_documents=first.documents)
    require(len(second.changes.added) > 0 and len(second.changes.updated) > 0 and len(second.changes.removed) > 0
            and len(second.changes.unchanged) > 0, "expected all four delta classes")

    vectors_after, cost_after = embed_documents(second.documents, provider, serializer, cache)
    require(cost_after["cache_hits"] > 0 and cost_after["cache_misses"] > 0,
            "incremental embedding did not exercise both cache paths")
    require(all(vectors_after[doc.id] == vectors_before[doc.id] for doc in second.changes.unchanged),
            "unchanged vectors were not reused byte for byte")

    try:
        build_store("delta", {}).incremental_sync(second)
    except ValueError as exc:
        require("lacks a compatible document embedding" in str(exc), "failed publication rejected for another reason")
    else:
        raise ValueError("missing vectors unexpectedly committed lexical delta")
    require(first_store.load_snapshot(REPOSITORY).revision == first_revision
            and first_store.inventory() == vectors_before, "failed delta did not roll back both projections")

    store = build_store("delta", vectors_after)
    with first_store.transaction() as reader:
        prior = first_store.snapshot(reader)
        first_store.require_head(reader, asdict(prior))
        start = perf_counter()
        applied = store.incremental_sync(second)
        sync_ms = now_ms(start)
        require(first_store.snapshot(reader).revision == first_revision
                and first_store.snapshot(reader).generation == prior.generation, "reader observed partial publication")
        first_store.require_head(reader, asdict(prior))

    rebuilt = build_store("rebuild", vectors_after)
    start = perf_counter()
    rebuilt.full_rebuild(second)
    rebuild_ms = now_ms(start)
    expected = rebuilt.load_snapshot(REPOSITORY)
    actual = store.load_snapshot(REPOSITORY)
    require(actual.corpus_checksum == expected.corpus_checksum and actual.revision == expected.revision == revision
            and actual.semantic_corpus_digest == expected.semantic_corpus_digest, "delta is canonically different")
    require(store.inventory() == rebuilt.inventory() == vectors_after, "delta is different from rebuilt vector data")

    def fts(directory):
        scope = SearchScope(
            workspace=workspace, repository=REPOSITORY, revision=revision,
            max_results=10, knowledge_types=(), settings={"data_dir": str(state / directory)},
        )
        response = SQLiteBackend().search(SearchIntent(canonical_query="sensor calibration"), scope, ())
        return [hit.to_mapping() for hit in response.results]

    require(fts("delta") == fts("rebuild"), "delta is different from rebuilt lexical ranking")
    restarted = subprocess.check_output((sys.executable, __file__, "--probe-database", str(store.path)))
    require(rank_vector(store.path) == rank_vector(rebuilt.path), "delta is different from rebuilt vector ranking")
    require(json.loads(restarted)["peak_rss_kib"] > 0, "restart probe did not complete")
    try:
        build_store("delta", {}, custom_identity={**identity, "serializer": "incompatible"}).inventory()
    except ValueError as exc:
        require("fingerprint mismatch" in str(exc), "incompatible identity rejected for another reason")
    else:
        raise ValueError("projection accepted an incompatible vector fingerprint")

    metrics = {
        "initial_publication_ms": first_ms, "delta_ms": sync_ms, "rebuild_ms": rebuild_ms,
        "initial_embeddings": cost_before, "delta_embeddings": cost_after,
        "changes": {"added": applied.added, "updated": applied.updated, "removed": applied.deleted,
                    "unchanged": len(second.changes.unchanged)},
        "probes": {"restart": True, "delta_equals_rebuild": True, "rollback": True,
                   "reader_atomicity": True, "wrong_fingerprint_rejected": True, "persisted_checksums": True},
    }
    (state / "aggregate.json").write_text(json.dumps(metrics, sort_keys=True, indent=2) + "\n")
    print(json.dumps(metrics, sort_keys=True))


if __name__ == "__main__":
    main()
