"""Qualify the installed SQLite vector adapter using frozen, authorized BENCH inputs."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from time import perf_counter

from fetchcore.adapters.embedding.ollama.provider import OllamaEmbeddingProvider
from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.application.repository_serving import RepositoryRetrievalApplicationService
from fetchcore.application.service import SearchRequest
from fetchcore.baseline import BaselineSuite
from fetchcore.projection import ProjectionV3Compiler
from fetchcore.retrieval.config import EmbeddingConfig
from fetchcore.retrieval.document_embeddings import DocumentEmbeddingCache
from fetchcore.retrieval.embedding import ProjectionV3EmbeddingSerializer
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from projection import VECTOR, VectorStore, checksum, oracle, packed
from run import ARCHIVE, PROTOCOL, TRUTH, json_get, percentiles, quality, read_capture, recall, require

MODES = {"lexical": "A", "dense": "B", "hybrid": "C"}


def command(args, module, *options):
    value = subprocess.run(
        (sys.executable, "-m", module, *options), cwd=args.state, text=True, capture_output=True, check=False,
    )
    if value.returncode:
        # Keep the detailed CLI response local to the authorized run.
        (args.state / "client-error.txt").write_text(value.stdout + value.stderr)
        raise ValueError(f"installed {module} failed with exit code {value.returncode}")
    return json.loads(value.stdout)


def search_cli(args, config, case, k, kinds):
    return command(args, "fetchcore.cli", "search", case.intent.canonical_query, "--repo", args.repository,
                   "--config", str(config), "--cache-root", str(args.state / "registry"),
                   "--allowed-root", str(args.workspace), "--limit", str(k),
                   *(word for kind in kinds for word in ("--knowledge-type", kind)), "--json")["result"]


def result_identity(result):
    return [(hit["id"], hit["source_ref"], hit["revision"], hit["metadata"]["source_checksum"])
            for hit in result["results"]]


def match_sdk(sdk, case, k, kinds):
    start = perf_counter()
    response = sdk.search(SearchRequest(intent=case.intent, knowledge_types=kinds, limit=k))
    body = response.to_mapping()
    wall = (perf_counter() - start) * 1000
    return response, body, wall


def timings(body, wall):
    stages = {row["name"]: row["duration_ms"] for row in body["telemetry"].get("stages", [])}
    return {"wall": wall, "without_provider": max(0, wall - stages.get("embedding", 0)),
            "backend_without_provider": max(0, body["telemetry"]["duration_ms"] - stages.get("embedding", 0)),
            **stages}


def summarize(samples):
    return {k: percentiles([row[k] for row in samples if k in row])
            for k in sorted({key for row in samples for key in row})}


async def verify_mcp(args, config, cases, k, kinds, expected):
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fetchcore.mcp_server", "--config", str(config), "--repo", args.repository,
              "--cache-root", str(args.state / "registry"), "--allowed-root", str(args.workspace)],
        cwd=str(args.state), env=dict(os.environ),
    )
    samples = []
    async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        for case in cases:
            start = perf_counter()
            response = await session.call_tool("search", arguments={
                "intent": case.intent.to_mapping(), "limit": k, "knowledge_types": list(kinds),
            })
            wall = (perf_counter() - start) * 1000
            require(not getattr(response, "is_error", getattr(response, "isError", False)), "installed MCP search failed")
            body = getattr(response, "structuredContent", None) or getattr(response, "structured_content", None)
            if body is None:
                body = json.loads(response.content[0].text)
            require(result_identity(body) == expected[case.query_id], "installed MCP/SDK rankings or provenance differ")
            samples.append(timings(body, wall))
    return summarize(samples)


def inputs(args):
    receipt = json.loads(args.receipt.read_bytes())
    snapshot = receipt["canonical_snapshot"]
    archive = json.loads((ARCHIVE / "manifest.json").read_bytes())
    old = read_capture(args.capture, archive["current_captures"][f"current-{args.corpus}-lexical"])
    require(old["producer_commit"] == PROTOCOL["baseline"] and old["corpus"]["revision"] == snapshot["revision"],
            "incompatible original capture and benchmark receipt")
    truth_path, _ = TRUTH[args.corpus]
    data = (ARCHIVE.parents[2] / truth_path).read_bytes()
    require("sha256:" + checksum(data) == old["ground_truth_sha256"], "Ground Truth checksum mismatch")
    suite = BaselineSuite.from_mapping(json.loads(data))
    suite.validate_workspace_regions(args.workspace)
    cases = tuple(case for case in suite.cases if not case.intent.anchors and case.intent.expression is None)
    if args.corpus == "neurotrack":
        relative = "benchmarks/search-intent-v2/evidence-queries.json"
        query_data = (ARCHIVE.parents[3] / relative).read_bytes()
        require("sha256:" + checksum(query_data) == archive["protocol_source_sha256"][relative], "canonical text mismatch")
        from fetchcore.retrieval.contracts import SearchIntent

        by_id = {row["query_id"]: row["canonical_query"] for row in json.loads(query_data)["queries"]}
        cases = tuple(replace(case, intent=SearchIntent(canonical_query=by_id[case.query_id])) for case in cases)
    args.repository = snapshot["repository"]
    store = VectorStore(
        {"data_dir": str(args.baseline_database.parent)}, identity=receipt["vector_identity"], vectors={},
        repository=args.repository, workspace=args.workspace, indexing_fingerprint=snapshot["indexing_fingerprint"],
    )
    observed, docs = store.load_corpus()
    require(observed.to_mapping() == snapshot, "physical baseline differs from its receipt")
    vectors = store.inventory()
    require(checksum(b"".join(i.encode() + blob for i, blob in sorted(vectors.items())))
            == receipt["vector_inventory_sha256"], "document vector bytes differ from the frozen baseline")
    return cases, docs, vectors, receipt, old["k"]


def prepare(args, cases, docs, vectors):
    registry_path = args.state / "registry"
    repositories = RepositoryApplicationService(cache_root=registry_path, allowed_roots=(args.workspace,))
    registration = repositories.add(str(args.workspace))
    if registration.repository != args.repository:
        # Materialized archive clones can have local origins. Pin the attested
        # corpus identity in this disposable registry while preserving its authorized source.
        registration = replace(registration, repository=args.repository)
        with repositories.registry.writer():
            repositories.registry.write((registration,))
    provider = OllamaEmbeddingProvider(url=f"http://127.0.0.1:{args.ollama_port}", model=PROTOCOL["embedding_model"])
    models = {item["digest"] for item in json_get(provider.url + "/api/tags")["models"]
              if item["name"] == PROTOCOL["embedding_model"] + ":latest"}
    require(models == {PROTOCOL["ollama_model_digest"]}, "unexpected provider deployment")
    frozen_queries = json.loads(args.query_receipt.read_bytes())
    require(set(frozen_queries) == {case.query_id for case in cases}, "frozen query identities differ")
    serializer = ProjectionV3EmbeddingSerializer()
    for case in cases:
        frozen = frozen_queries[case.query_id]
        query, = provider.embed((serializer.serialize_query(case.intent),))
        require(checksum(packed(query)) == frozen["sha256"] and packed(query).hex() == frozen["float32"],
                "current Ollama differs from the frozen query vector")
    deployment = "sha256:" + PROTOCOL["ollama_model_digest"]
    cache_dir = args.state / "document-cache"
    max_mib = 256
    cache = DocumentEmbeddingCache(
        cache_dir, source_scope=registration.source, deployment_identity=deployment,
        max_entries=65536, max_mib=max_mib,
    )
    embedding = EmbeddingConfig(
        model=provider.model_id, dimensions=768, deployment_identity=deployment,
        document_cache_directory=str(cache_dir), document_cache_max_entries=65536, document_cache_max_mib=max_mib,
    )
    compiler = ProjectionV3Compiler()
    entries = {}
    for doc in docs:
        text = serializer.serialize_record(compiler.compile(doc))
        key = cache.key(text, repository=args.repository, provider=provider, serializer=serializer,
                        dimensions=768, provider_fingerprint=provider.document_cache_fingerprint)
        vector = VECTOR.unpack(vectors[doc.id])
        if key in entries:
            require(entries[key] == vector, "identical serializer input cannot seed two different vectors")
        entries[key] = vector
    values = tuple(entries.items())
    for offset in range(0, len(values), 256):
        cache.write(dict(values[offset:offset + 256]))
    data_dir = args.state / "data"
    data_dir.mkdir(mode=0o700)
    paths = {}
    for mode in MODES:
        profile = {
            "version": 1, "runtime": {"backend": "sqlite"},
            "backends": {"sqlite": {"data_dir": str(data_dir)}},
        }
        if mode != "lexical":
            profile["embedding"] = {"ollama": {"url": provider.url}}
            profile["retrieval"] = {"dense": {"enabled": True, "embedding": embedding.to_mapping()}}
            if mode == "hybrid":
                profile["retrieval"]["hybrid"] = {"enabled": True, "strategy": "rrf"}
        path = args.state / f"{mode}.yaml"
        path.write_text(json.dumps(profile))
        paths[mode] = path
    return paths, frozen_queries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", choices=TRUTH, required=True)
    for name in ("workspace", "baseline-database", "receipt", "capture", "query-receipt", "state"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--ollama-port", type=int, required=True)
    args = parser.parse_args()
    args.workspace = args.workspace.resolve(strict=True)
    args.state = args.state.resolve()
    require(not args.state.is_relative_to(ARCHIVE.parents[3]) and not args.state.is_relative_to(args.workspace)
            and 40000 < args.ollama_port <= 65535, "BENCH requires isolated local output and endpoint")
    args.state.mkdir(mode=0o700)
    cases, docs, vectors, receipt, k = inputs(args)
    paths, frozen_queries = prepare(args, cases, docs, vectors)
    kinds = ("code", "tests", "documentation", "configuration") if args.corpus == "neurotrack" else ()
    snapshots = {}

    def index(mode, operation):
        return command(
            args, "fetchcore.cli", "index", "--config", str(paths[mode]), "--cache-root", str(args.state / "registry"),
            "--allowed-root", str(args.workspace), operation, args.repository, "--json",
        )["result"]

    original = index("lexical", "rebuild")["execution"]["snapshot"]
    seeded = index("dense", "rebuild")["execution"]
    stable_fields = ("revision", "document_count", "corpus_checksum", "indexing_fingerprint",
                     "projection_fingerprint", "semantic_corpus_digest")
    require(all(original[key] == seeded["snapshot"][key] == receipt["canonical_snapshot"][key]
                for key in stable_fields), "product canonical publication differs from the baseline")
    require(seeded["embedding"]["embedding_vectors_generated"] == 0
            and seeded["embedding"]["embedding_cache_hits"] > 0, "publication did not preserve document vectors")
    require(index("hybrid", "sync")["mode"] == "noop", "same revision does not produce a vector noop")
    db_path, = (args.state / "data").glob("*.sqlite3")
    with sqlite3.connect(db_path) as db:
        from fetchcore.adapters.retrieval.sqlite.vectors import load_vector_extension

        load_vector_extension(db)
        product = dict(db.execute(
            "SELECT d.id, v.embedding FROM vector_entries v JOIN documents d ON d.rowid = v.rowid",
        ))
        require(product == vectors, "installed wheel persisted different bytes")
        added, = db.execute("SELECT sum(pgsize) FROM dbstat WHERE name LIKE 'vector_%' OR "
                           "name LIKE 'sqlite_autoindex_vector_bindings_%'").fetchone()
    old = {item["query_id"]: item for item in receipt["results"]["historical"]}
    eligible = [doc.id for doc in docs if not kinds or doc.knowledge_type in kinds]
    for mode, arm in MODES.items():
        print(f"{args.corpus} {mode}", flush=True)
        sdk = RepositoryRetrievalApplicationService.from_sources(
            config_path=paths[mode], cache_root=args.state / "registry",
            allowed_roots=(args.workspace,), bind_repository=args.repository,
        )
        expected, sdk_samples, cli_samples, recalls = {}, [], [], []
        total_hit = total_requirements = 0
        for case in cases:
            response, body, _ = match_sdk(sdk, case, k, kinds)
            identity = result_identity(body)
            expected[case.query_id] = identity
            frozen = old[case.query_id]["arms"][arm]
            require([item[0] for item in identity] == frozen["ids"], "installed SDK ranking differs from #292")
            metrics = quality(response, case)[str(k)]
            total_hit += metrics["hit"]
            total_requirements += metrics["total"]
            if mode == "dense":
                ranked = sdk.search(SearchRequest(intent=case.intent, knowledge_types=kinds, limit=80))
                query = bytes.fromhex(frozen_queries[case.query_id]["float32"])
                exact = oracle(vectors, query, eligible, 80)
                recalls.append({str(cut): recall([item.id for item in ranked.results], exact, cut)
                                for cut in (20, 80)})
            for _ in range(PROTOCOL["repetitions"]):
                _, sampled, wall = match_sdk(sdk, case, k, kinds)
                require(result_identity(sampled) == identity, "installed SDK ranking drifted")
                sdk_samples.append(timings(sampled, wall))
            start = perf_counter()
            cli = search_cli(args, paths[mode], case, k, kinds)
            require(result_identity(cli) == identity, "installed CLI/SDK rankings or provenance differ")
            cli_samples.append(timings(cli, (perf_counter() - start) * 1000))
        snapshots[mode] = {
            "requirements_hit": total_hit, "requirements_total": total_requirements, "cutoff": k,
            "queries": len(cases), "sdk": summarize(sdk_samples), "cli": summarize(cli_samples),
            "mcp": asyncio.run(verify_mcp(args, paths[mode], cases, k, kinds, expected)),
            **({"oracle_recall": {str(cut): sum(r[str(cut)] for r in recalls) / len(recalls) for cut in (20, 80)}}
               if recalls else {}),
        }

    aggregate = {"corpus": args.corpus, "documents": len(vectors), "modes": snapshots,
                 "same_document_vector_bytes": True, "new_document_embeddings": 0,
                 "index_embedding": seeded["embedding"], "vector_storage_bytes": added,
                 "raw_vector_bytes": VECTOR.size * len(vectors), "attested_query_count": len(cases)}
    (args.state / "aggregate.json").write_text(json.dumps(aggregate, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
