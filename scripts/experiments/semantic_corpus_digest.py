"""Measure v1 on a generated corpus and a disposable standalone Solr core."""

from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path
import resource
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import tracemalloc
from urllib.parse import urlparse
from uuid import uuid4

from fetchcore.adapters.retrieval.solr.backend import SolrSettings, UrllibSolrTransport
from fetchcore.adapters.retrieval.solr.index_contract import IndexContractSolrIndexStore
from fetchcore.application.graph_publication import GraphPublicationManifest, GraphPublicationService
from fetchcore.application.index_operations import prepare_repository_index_runtime
from fetchcore.operational.solr_runtime import UrllibJsonClient
from fetchcore.projection import corpus_checksum
from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache

try:
    from fetchcore.knowledge.semantic_digest import semantic_corpus_digest_v1
except ModuleNotFoundError:  # Run this harness with the baseline's src on PYTHONPATH.
    semantic_corpus_digest_v1 = None


class CountingSolrTransport(UrllibSolrTransport):
    def __init__(self, settings):
        super().__init__(settings)
        self.bytes_read = 0
        self.requests_read = 0

    def get(self, path, params=None):
        result = super().get(path, params)
        self.bytes_read += len(json.dumps(result, separators=(",", ":")).encode("utf-8"))
        self.requests_read += 1
        return result


class DeterministicEmbedder:
    provider_id = "benchmark"
    model_id = "sha256-768"
    document_cache_fingerprint = "fc268-benchmark-sha256-768-v1"

    def __init__(self):
        self.vectors = 0

    def embed(self, texts):
        self.vectors += len(texts)
        return tuple(tuple((byte + 1) / 256 for byte in hashlib.sha256(text.encode()).digest()) * 24
                     for text in texts)


def timed(operation):
    started = perf_counter()
    result = operation()
    return result, (perf_counter() - started) * 1_000


def measure_hash(operation):
    elapsed = median(timed(operation)[1] for _ in range(15))
    tracemalloc.start()
    operation()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {"median_ms": elapsed, "peak_python_allocation_bytes": peak}


def run(endpoint, count):
    core = "fc268-digest-" + uuid4().hex[:12]
    repository = "benchmark/semantic-digest"
    api = UrllibJsonClient()
    core_admin = endpoint.rstrip("/") + "/admin/cores"
    api.request("GET", core_admin, params={"action": "CREATE", "name": core,
                "configSet": "fetchcore-projection-v3", "wt": "json"}, timeout=60)
    try:
        with TemporaryDirectory(prefix="fc268-benchmark-") as directory:
            root = Path(directory)
            workspace = root / "repository"
            workspace.mkdir()
            for i in range(count):
                (workspace / f"fixture_{i}.py").write_text(
                    f"def caller_{i}(a, b):\n    return a + b + {i}\n", encoding="utf-8",
                )
            runtime = prepare_repository_index_runtime(
                workspace, repository=repository, branch="main", revision="fixture",
            )
            result, index_ms = timed(lambda: runtime.indexer.index(workspace))
            embedder = DeterministicEmbedder()
            settings = SolrSettings(url=endpoint, collection=core, deployment_mode="standalone")
            transport = CountingSolrTransport(settings)
            deployment = "sha256:" + hashlib.sha256(b"benchmark").hexdigest()
            cache = DocumentEmbeddingCache(
                root / "embedding-cache", source_scope=repository, deployment_identity=deployment,
            )
            store = IndexContractSolrIndexStore(
                transport, settings, embedding_provider=embedder, document_embedding_cache=cache,
                embedding_deployment=deployment,
            )
            store.indexing_fingerprint = runtime.fingerprint

            def publication(action):
                before = (transport.requests_read, transport.bytes_read, embedder.vectors)
                published, duration = timed(action)
                return published, {
                    "elapsed_ms": duration,
                    "get_requests": transport.requests_read - before[0],
                    "serialized_get_response_bytes": transport.bytes_read - before[1],
                    "embedding_vectors": embedder.vectors - before[2],
                    "embedding_cache_hits": published.telemetry.to_mapping()["embedding_cache_hits"],
                }

            initial, stage = publication(lambda: store.full_rebuild(result))
            persisted, hydrate_ms = timed(lambda: store.load_documents(repository))
            _, warm = publication(lambda: store.full_rebuild(result))
            with (workspace / "fixture_0.py").open("a", encoding="utf-8") as source:
                source.write("\n")
            changed, canonical_delta_ms = timed(lambda: runtime.indexer.index(workspace, previous_documents=persisted))
            delta, incremental = publication(lambda: store.incremental_sync(changed))
            assert initial.snapshot.corpus_checksum == delta.snapshot.corpus_checksum

            snapshot = store.load_snapshot(repository)
            values = {
                "repository": repository, "revision": snapshot.revision, "generation": "graph",
                "graph_collection": "graph-physical", "graph_alias": "graph",
                "knowledge_collection": core, "knowledge_alias": core,
                "corpus_checksum": snapshot.corpus_checksum, "indexing_fingerprint": runtime.fingerprint,
                "knowledge_projection_version": snapshot.projection_version,
                "knowledge_projection_fingerprint": snapshot.projection_fingerprint,
                "projection_version": "1", "projection_fingerprint": "fixture",
                "edge_count": 0, "edges_checksum": "fixture",
            }
            digest = {}
            if semantic_corpus_digest_v1 is not None:
                values["semantic_corpus_digest"] = snapshot.semantic_corpus_digest
                assert initial.snapshot.semantic_corpus_digest != delta.snapshot.semantic_corpus_digest
                digest = {
                    "calculation": measure_hash(lambda: semantic_corpus_digest_v1(result.documents)),
                    "hydrated_validation": measure_hash(
                        lambda: semantic_corpus_digest_v1(persisted) == initial.snapshot.semantic_corpus_digest,
                    ),
                }
            manifest = GraphPublicationManifest(**values)
            matches = GraphPublicationService._snapshot_matches
            assert matches(manifest, snapshot)
            _, graph_ms = timed(lambda: all(matches(manifest, snapshot) for _ in range(100_000)))
            return {
                "documents": len(result.documents), "canonical_index_ms": index_ms,
                "canonical_delta_ms": canonical_delta_ms, "hydrate_ms": hydrate_ms,
                "content_checksum": measure_hash(lambda: corpus_checksum(result.documents)),
                "semantic_corpus_digest": digest, "rebuild": stage, "warm_rebuild": warm,
                "incremental": incremental, "graph_100k_bindings_ms": graph_ms,
                "max_process_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            }
    finally:
        api.request("GET", core_admin, params={"action": "UNLOAD", "core": core,
                    "deleteInstanceDir": "true", "wt": "json"}, timeout=60)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--disposable-solr-url", required=True)
    parser.add_argument("--documents", type=int, default=40)
    args = parser.parse_args()
    if urlparse(args.disposable_solr_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
        parser.error("use a disposable loopback Solr instance")
    if args.documents < 1:
        parser.error("--documents must be positive")
    print(json.dumps(run(args.disposable_solr_url, args.documents), indent=2, sort_keys=True))
