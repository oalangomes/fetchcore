"""Verify vec0 WAL publication using the #292 lifecycle fixture and cached vectors."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter

from fetchcore.adapters.embedding.ollama.provider import OllamaEmbeddingProvider
from fetchcore.adapters.retrieval.sqlite.backend import SQLiteBackend
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.projection import ProjectionV3Compiler
from fetchcore.retrieval.contracts import SearchIntent, SearchScope
from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache
from fetchcore.retrieval.embedding import ProjectionV3EmbeddingSerializer
from fetchcore.telemetry import IndexEmbeddingTelemetry

from qualify import PROTOCOL, check, rss_worker
from vec0 import Vec0Store, candidates

from lifecycle import REPOSITORY
from projection import DIMENSIONS, VectorStore, load_extension, packed
from run import git


def fixture_revision(workspace, revision, prior=()):
    git(workspace, "-c", "core.hooksPath=/dev/null", "checkout", "--detach", "--quiet", revision)
    runtime = prepare_repository_index_runtime(workspace, repository=REPOSITORY, branch=None, revision=revision)
    return runtime.indexer.index(workspace, previous_documents=prior), runtime.fingerprint


def cached_vectors(documents, cache, serializer):
    # The URL identifies the wire contract of the archived cache. No provider calls occur.
    provider = OllamaEmbeddingProvider(url="http://127.0.0.1:49381", model=PROTOCOL["embedding_model"])
    compiler = ProjectionV3Compiler()
    keys = {doc.id: cache.key(
        serializer.serialize_record(compiler.compile(doc)), repository=REPOSITORY, provider=provider,
        serializer=serializer, dimensions=DIMENSIONS, provider_fingerprint=provider.document_cache_fingerprint,
    ) for doc in documents}
    stats = IndexEmbeddingTelemetry()
    distinct = tuple(dict.fromkeys(keys.values()))
    by_key = cache.read(distinct, DIMENSIONS, stats)
    check(by_key.keys() == set(distinct) and not stats.cache_corrupt_entries, "missing original lifecycle embeddings")
    return {identifier: packed(by_key[key]) for identifier, key in keys.items()}


def fts(workspace, revision, store):
    search = SearchScope(workspace=workspace, repository=REPOSITORY, revision=revision,
                         knowledge_types=(), max_results=10, settings={"data_dir": str(store.directory)})
    answer = SQLiteBackend().search(SearchIntent(canonical_query="sensor calibration"), search, ())
    return [result.to_mapping() for result in answer.results]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--chunk-size", type=int, choices=(64, 1024), default=1024)
    args = parser.parse_args()
    state, previous = args.state.resolve(), args.previous.resolve(strict=True)
    check(not state.is_relative_to(Path(__file__).resolve().parents[3]) and not state.is_relative_to(previous),
          "use a new private lifecycle directory")
    state.mkdir(mode=0o700)
    workspace, original = state / "fixture", previous / "fixture"
    subprocess.run(("git", "-c", "core.hooksPath=/dev/null", "clone", "--quiet", "--local",
                    str(original), str(workspace)), check=True)
    revisions = git(original, "rev-list", "--reverse", "HEAD").decode().splitlines()
    check(len(revisions) == 2, "unexpected archived fixture revision count")
    first, policy = fixture_revision(workspace, revisions[0])
    second, next_policy = fixture_revision(workspace, revisions[1], first.documents)
    check(policy == next_policy and second.changes.added and second.changes.updated
          and second.changes.removed and second.changes.unchanged, "wrong lifecycle delta")
    shutil.copytree(previous / "cache", state / "cache")
    digest = PROTOCOL["ollama_model_digest"]
    cache = DocumentEmbeddingCache(state / "cache", source_scope=REPOSITORY, deployment_identity=digest)
    serializer = ProjectionV3EmbeddingSerializer()
    old_vectors, next_vectors = (cached_vectors(result.documents, cache, serializer) for result in (first, second))
    identity = {"model_digest": digest, "serializer": serializer.serializer_fingerprint,
                "projection": serializer.projection_fingerprint, "dimensions": DIMENSIONS,
                "metric": "cosine", "normalization": "unit-float32"}
    baseline = VectorStore({"data_dir": str(previous / "delta")}, identity=identity, vectors={},
                           repository=REPOSITORY, workspace=original, indexing_fingerprint=policy)
    check(baseline.inventory() == next_vectors, "lifecycle cache differs from #292 vector bytes")
    check(all(old_vectors[doc.id] == next_vectors[doc.id] for doc in second.changes.unchanged),
          "unchanged lifecycle vectors were not reused")

    def store(name, vectors, vector_identity=identity):
        directory = state / name
        directory.mkdir(mode=0o700, exist_ok=True)
        return Vec0Store({"data_dir": str(directory)}, identity=vector_identity, vectors=vectors,
                         repository=REPOSITORY, workspace=workspace, indexing_fingerprint=policy, chunk_size=args.chunk_size)

    prior = store("incremental", old_vectors)
    prior.full_rebuild(first)
    prior_fts = fts(workspace, first.revision, prior)
    try:
        store("incremental", {}).incremental_sync(second)
    except ValueError as exc:
        check("missing or incompatible vec0 vector" in str(exc), "unexpected failure in rollback probe")
    else:
        raise ValueError("publication without vectors unexpectedly committed")
    check(prior.load_snapshot(REPOSITORY).revision == first.revision and prior.inventory() == old_vectors
          and fts(workspace, first.revision, prior) == prior_fts, "rollback published half a generation")

    new = store("incremental", next_vectors)
    with prior.transaction() as db:
        load_extension(db)
        publication = prior.snapshot(db)
        prior.require_head(db, asdict(publication))
        old_count, = db.execute("SELECT count(*) FROM qualification_vec0").fetchone()
        start = perf_counter()
        applied = new.incremental_sync(second)
        sync_ms = (perf_counter() - start) * 1000
        check(prior.snapshot(db).generation == publication.generation, "concurrent reader saw a different generation")
        prior.require_head(db, asdict(publication))
        check(db.execute("SELECT count(*) FROM qualification_vec0").fetchone()[0] == old_count,
              "concurrent reader saw a different vector set")
    rebuilt = store("rebuilt", next_vectors)
    start = perf_counter()
    rebuilt.full_rebuild(second)
    rebuild_ms = (perf_counter() - start) * 1000
    a, b = new.load_snapshot(REPOSITORY), rebuilt.load_snapshot(REPOSITORY)
    check(a.corpus_checksum == b.corpus_checksum and a.semantic_corpus_digest == b.semantic_corpus_digest
          and new.inventory() == rebuilt.inventory() == next_vectors
          and fts(workspace, second.revision, new) == fts(workspace, second.revision, rebuilt),
          "incremental and rebuilt snapshots differ")
    scope = SearchScope(workspace=workspace, repository=REPOSITORY, revision=second.revision,
                        knowledge_types=(), max_results=20, settings={})
    with new.transaction() as delta_db, rebuilt.transaction() as rebuilt_db:
        load_extension(delta_db)
        load_extension(rebuilt_db)
        check(all(candidates(delta_db, scope, query, 20) == candidates(rebuilt_db, scope, query, 20)
                  for query in next_vectors.values()), "incremental vec0 ranking differs")
    try:
        store("incremental", {}, {**identity, "serializer": "incompatible"}).inventory()
    except ValueError as exc:
        check("fingerprint" in str(exc), "incompatible fingerprint rejected for another reason")
    else:
        raise ValueError("incompatible fingerprint was accepted")
    reopened = json.loads(subprocess.check_output((sys.executable, str(Path(__file__).with_name("qualify.py")),
                                                   "--rss", str(new.path)), text=True))
    check(reopened["peak_kib"] > 0 and rss_worker(new.path)["peak_kib"] > 0, "restart probe did not complete")
    report = {
        "passes": {"rollback": True, "reader_atomicity": True, "persisted_checksums": True, "restart": True,
                   "delta_equals_rebuild": True, "incompatible_fingerprint_rejected": True, "unchanged_reused": True},
        "changes": {"added": applied.added, "updated": applied.updated, "removed": applied.deleted,
                    "unchanged": len(second.changes.unchanged)},
        "delta_ms": sync_ms, "rebuild_ms": rebuild_ms, "new_embeddings": 0, "chunk_size": args.chunk_size,
    }
    (state / "aggregate.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
