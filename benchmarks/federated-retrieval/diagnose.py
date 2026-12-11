#!/usr/bin/env python3
"""Trace missing federated evidence through the frozen SQLite generations."""

import argparse
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from functools import partial
from hashlib import file_digest, sha256
import json
from pathlib import Path
import subprocess
import time

import fetchcore
from fetchcore.adapters.retrieval.sqlite.backend import (
    SQLiteBackend, _alternatives, _filters, _phrase, _query, _WORD,
)
from fetchcore.adapters.retrieval.sqlite.store import Compiler, SQLiteIndexStore, _keys
from fetchcore.adapters.retrieval.sqlite.vectors import (
    CANDIDATE_WINDOW, SQLiteVectorIndex, VectorEntry, _SERIALIZER, load_vector_extension, serialize_query,
)
from fetchcore.application import (
    EmbeddingProviderRegistry, FederatedBinding, FederatedHit, FederatedRetrievalService,
    FederatedSearchRequest, FederationBudget, FetchCoreRuntimeConfig, FindSymbolRequest,
    RetrievalApplicationService, SearchRequest, SourceReadRequest, load_runtime_config, service_from_runtime_config,
)
from fetchcore.application.repositories import RepositoryApplicationService
from fetchcore.application.runtime_config import embedding_provider_settings
from fetchcore.retrieval.contracts import (
    AllOf, Anchor, AnyOf, KnowledgeSearchError, KnowledgeSearchResponse, SearchIntent, SearchScope, Term,
)
from fetchcore.retrieval.signals import QuerySignal

from run import TRUTH, check, coordinates, label

INPUTS = Path(__file__).with_name("diagnostic-inputs.json")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def encoded(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


@dataclass
class PinnedRepository:
    runtime: FetchCoreRuntimeConfig
    scope: SearchScope
    store: SQLiteIndexStore
    service: RetrievalApplicationService
    provider_settings: Mapping[str, Mapping[str, object]]
    snapshot: dict

    def search(self, request):
        return self.service.search(request)


def bind(registry, profiles, truth):
    pinned = {}
    for repo, path in profiles.items():
        record = registry.inspect(repo)
        frozen = truth["snapshots"][repo]
        check(record.repository == repo and record.provider == "local-workspace"
              and record.sync_branch is None, f"registration {repo}")
        check(digest(path) == frozen["profile_sha256"], f"profile drift {repo}")
        runtime = load_runtime_config(path=path)
        workspace = Path(record.workspace)
        check(runtime.backend == "sqlite" and runtime.repository in (None, repo)
              and runtime.revision in (None, frozen["revision"])
              and runtime.branch in (None, frozen["branch"])
              and ("runtime.workspace" not in runtime.sources or runtime.workspace.resolve() == workspace),
              f"incompatible profile scope {repo}")
        runtime = replace(
            runtime, repository=repo, workspace=workspace, source_scope=record.source,
            revision=frozen["revision"], branch=frozen["branch"],
        )
        scope = SearchScope(
            workspace=workspace, revision=runtime.revision, branch=runtime.branch, repository=repo,
            knowledge_types=runtime.knowledge_types, repository_paths=runtime.repository_paths,
            max_results=6, result_namespace="fetchcore-serving", retrieval=runtime.retrieval,
            settings={**runtime.backend_settings, "_source_scope": record.source},
        )
        store = SQLiteBackend._store(scope, repo)
        pinned[repo] = PinnedRepository(
            runtime, scope, store, service_from_runtime_config(runtime),
            embedding_provider_settings(runtime), frozen,
        )
    return pinned


def snapshot_view(pinned):
    snapshots = {}
    for repo, item in pinned.items():
        with item.store.transaction() as db:
            snapshot = asdict(item.store.snapshot(db, revision=item.scope.revision, branch=item.scope.branch))
            vector = (dict(db.execute("SELECT * FROM vector_snapshot").fetchone())
                      if item.snapshot["mode"] == "hybrid" else None)
        snapshot.update(
            profile_sha256=item.snapshot["profile_sha256"],
            mode=item.runtime.retrieval.mode if item.runtime.retrieval else "lexical",
        )
        identity = {key: snapshot[key] for key in item.snapshot}
        check(identity == item.snapshot, f"snapshot drift {repo}")
        wal = Path(str(item.store.path) + "-wal")
        snapshots[repo] = {
            **identity, "vector": vector, "database_sha256": digest(item.store.path),
            "wal_sha256": digest(wal) if wal.exists() and wal.stat().st_size else None,
        }
    return snapshots


def overlap(first, last, target):
    if first is None or last is None:
        return 0
    return max(0, min(last, target["line_end"]) - max(first, target["line_start"]) + 1)


def source_inventory(item, target):
    started = time.perf_counter()
    scope = item.scope
    blob = subprocess.check_output(
        ["git", "show", f"{target['revision']}:{target['path']}"], cwd=scope.workspace,
    )
    blob_checksum = "sha256:" + sha256(blob).hexdigest()
    lines = blob.decode("utf-8", errors="replace").splitlines()
    check(blob_checksum == target["source_checksum"] and len(lines) >= target["line_end"],
          f"Git evidence drift {target['id']}")
    working_path = scope.workspace / target["path"]
    docs = []
    covered = set()
    with item.store.transaction() as db:
        snapshot = item.store.snapshot(db, revision=scope.revision, branch=scope.branch)
        if item.snapshot["mode"] == "hybrid":
            load_vector_extension(db)
            vector = vector_index(item)
            vector.require_snapshot(db, snapshot, vector.fingerprint(vector.provider()))
        rows = db.execute("SELECT * FROM documents WHERE path=? ORDER BY id", (target["path"],)).fetchall()
        for row in rows:
            doc = item.store.document(row)
            fields = Compiler.compile(doc)
            project = fields.to_mapping()
            lexical = db.execute("SELECT * FROM lexical WHERE rowid=?", (row["rowid"],)).fetchone()
            keys = set(map(tuple, db.execute("SELECT kind, value FROM keys WHERE docid=?", (row["rowid"],))))
            lexical_expected = (
                doc.content, " ".join(project["symbol_tokens"] + project["identifiers_exact"]),
                " ".join(project["structural_tokens"] + project["route_paths"] +
                         project["relation_tokens"] + project["documentation_text"]),
                doc.path,
            )
            exact_binding = (doc.repository == target["repository"] and doc.source_ref == target["source_ref"]
                             and doc.provenance.source_checksum == target["source_checksum"])
            vector_ok = None
            if item.snapshot["mode"] == "hybrid":
                binding = db.execute(
                    "SELECT id, input_sha256, vector_sha256 FROM vector_bindings WHERE slot=?", (row["rowid"],),
                ).fetchone()
                payload = db.execute("SELECT embedding FROM vector_entries WHERE rowid=?", (row["rowid"],)).fetchone()
                expected_input = sha256(_SERIALIZER.serialize_record(fields).encode()).digest()
                vector_ok = (binding is not None and payload is not None and binding[0] == doc.id
                             and binding[1] == expected_input
                             and binding[2] == VectorEntry(expected_input, payload[0]).checksum(doc.id))
            first, last = doc.line_start, doc.line_end
            count = overlap(first, last, target)
            blob_slice = "\n".join(lines[first - 1:last]) if first is not None and last is not None else ""
            if exact_binding and count:
                covered.update(range(max(first, target["line_start"]), min(last, target["line_end"]) + 1))
            docs.append({
                "id": doc.id, "span": [first, last], "source_ref": doc.source_ref,
                "chunk_ref": doc.chunk_ref, "canonical_revision": doc.revision, "effective_revision": snapshot.revision,
                "knowledge_type": doc.knowledge_type, "symbols": list(doc.symbols), "source_kind": doc.source_type,
                "source_checksum": doc.provenance.source_checksum, "chunk_checksum": doc.checksum,
                "content_chars": len(doc.content), "content_matches_blob_span": doc.content.strip() == blob_slice.strip(),
                "overlap_lines": count, "binding_matches": exact_binding,
                "payload_round_trip": project["canonical_payload"] == row["payload"],
                "fts_fields_match": lexical is not None and tuple(lexical) == lexical_expected,
                "projection_keys_match": keys == _keys(doc, project), "vector_binding_verified": vector_ok,
            })
    size = target["line_end"] - target["line_start"] + 1
    working_checksum = "sha256:" + digest(working_path) if working_path.is_file() else None
    return {
        "source": target, "git_blob_verified": True,
        "working_bytes_match": working_checksum == blob_checksum, "working_source_checksum": working_checksum,
        "duration_ms": round((time.perf_counter() - started) * 1000, 3),
        "path_chunks": len(docs), "covered_ground_lines": len(covered), "ground_lines": size,
        "qualifying_ids": [doc["id"] for doc in docs if doc["binding_matches"] and 2 * doc["overlap_lines"] >= size],
        "chunks": docs,
    }


def vector_index(item):
    providers = EmbeddingProviderRegistry(settings=item.provider_settings)
    embedding = item.runtime.retrieval.dense.embedding
    return SQLiteVectorIndex(
        embedding, lambda: providers.create(embedding, backend_id="sqlite", backend_name="SQLite"),
    )


def channel_probe(item, intent, expected, inventories):
    started = time.perf_counter()
    qualified = {source["id"]: set(inventories[source["id"]]["qualifying_ids"]) for source in expected}
    terms = tuple(dict.fromkeys(_WORD.findall(intent.canonical_query)))
    with item.store.transaction() as db:
        snapshot = item.store.snapshot(db, revision=item.scope.revision, branch=item.scope.branch)
        # The product returns bounded prefixes. This diagnostic counts every FTS MATCH row
        # and measures ranks for relevant IDs, using the identical translator and ORDER BY.
        sql, args = _query(intent, item.scope, snapshot.document_count)
        lexical = db.execute(sql, args).fetchall()
        positions = {row["id"]: (rank, -row["rank"]) for rank, row in enumerate(lexical, 1)}
        fts_hits = {}
        for ids in qualified.values():
            for identifier in sorted(ids):
                fts_hits[identifier] = [
                    term for term in terms if db.execute(
                        "SELECT 1 FROM lexical JOIN documents d ON lexical.rowid=d.rowid "
                        "WHERE d.id=? AND lexical MATCH ?", (identifier, _phrase(term)),
                    ).fetchone()
                ]
        dense = None
        serialized = None
        if item.snapshot["mode"] == "hybrid":
            vector = vector_index(item)
            provider = vector.provider()
            load_vector_extension(db)
            vector.require_snapshot(db, snapshot, vector.fingerprint(provider))
            serialized = serialize_query(intent)
            query = vector.encode_query(provider, serialized)
            clauses, parameters, _ = _filters(intent, item.scope)
            ranking = vector.acquire(db, query, " AND ".join(clauses) or "1", tuple(parameters), CANDIDATE_WINDOW)
            dense = {row["id"]: (rank, distance) for rank, (row, distance) in enumerate(ranking, 1)}
    return {
        "duration_ms": round((time.perf_counter() - started) * 1000, 3),
        "lexical_query": _alternatives([_phrase(term) for term in terms]),
        "lexical_total_matches": len(lexical), "dense_query": serialized,
        "dense_window": CANDIDATE_WINDOW if dense is not None else None,
        "dense_observed": len(dense) if dense is not None else None,
        "by_label": {
            key: [{
                "id": doc, "fts_matching_terms": fts_hits[doc], "fts_rank_score": positions.get(doc),
                "dense_rank_distance": dense.get(doc) if dense is not None else None,
            } for doc in sorted(ids)] for key, ids in qualified.items()
        },
    }


def capture(repo, item, request, expected, *, compile_trace=False):
    started = time.perf_counter()
    try:
        response = item.search(request)
    except KnowledgeSearchError as exc:
        return {
            "status": "failed", "category": exc.category, "metadata": exc.metadata,
            "wall_ms": round((time.perf_counter() - started) * 1000, 3),
            "snapshot": item.snapshot["generation"],
        }, None
    wall = (time.perf_counter() - started) * 1000
    check(response.metadata["snapshot_revision"] == item.snapshot["revision"] and
          response.metadata["snapshot_corpus_checksum"] == item.snapshot["corpus_checksum"], f"query drift {repo}")
    ranked = tuple(FederatedHit(repo, rank, hit) for rank, hit in enumerate(response.results, 1))
    first = {source["id"]: None for source in expected}
    rows = []
    for hit in ranked:
        coords = coordinates(hit, expected)
        for identifier in coords["labels"]:
            if first[identifier] is None:
                first[identifier] = hit.local_rank
        rows.append({
            **coords, "score": hit.result.score,
            "channel_ranks": {key: hit.result.metadata[key] for key in ("lexical_rank", "dense_rank")
                              if key in hit.result.metadata},
            "result_sha256": sha256(encoded(hit.result.to_mapping())).hexdigest(),
            **({"reasons": hit.result.reasons,
                "observations": [obs.provenance for obs in hit.result.observations],
                "match_types": [match.match_type for match in hit.result.query_matches]}
               if compile_trace else {}),
        })
    data = {
        "status": "searched" if rows else "empty",
        "wall_ms": round(wall, 3), "backend_duration_ms": response.duration_ms,
        "snapshot": item.snapshot["generation"], "payload_bytes": len(encoded(response.to_mapping())),
        "metadata": response.metadata, "telemetry": response.telemetry.to_mapping(),
        "first_ranks": first, "ranked": rows,
        "candidate_group_recall": sum(rank is not None for rank in first.values()) / len(first) if first else None,
        "recall_at_k": sum(rank is not None for rank in first.values()) / len(first) if first else None,
        "judged_precision_at_k": sum(bool(row["labels"]) for row in rows) / request.limit,
    }
    return data, response


def v2_variants(query, spec):
    canonical = SearchIntent.from_mapping(SearchIntent(canonical_query=query).to_mapping())
    anchor = Anchor("identifier", spec["identifier"])
    clauses = (anchor, *(Term(value) for value in spec["alternatives"]))
    # An alternative can be satisfied by one document. Compound evidence stays in the rubric.
    structured = replace(canonical, expression=AnyOf(clauses))
    # This intentionally incompatible shape tests the document-level conjunction, never as a candidate fix.
    conjunction = replace(canonical, expression=AllOf(tuple(Term(value) for value in spec["alternatives"])))
    signal = QuerySignal(
        value=spec["identifier"], type="reference", classification="exact_identifier", priority=0,
        weight=1, origin="caller", source="original_question", section="query",
    )
    return {"v2_canonical": canonical, "v2_alternatives": structured,
            "v2_optional": replace(canonical, signals=(signal,), hints=tuple(spec["alternatives"])),
            "v2_conjunction_negative": conjunction}


@dataclass
class RecordedSearch:
    pinned: PinnedRepository
    records: dict[str, KnowledgeSearchResponse]

    def search(self, request: SearchRequest) -> KnowledgeSearchResponse:
        response = self.pinned.search(request)
        assert request.repository is not None
        self.records[request.repository] = response
        return response

    def get_source(self, request: SourceReadRequest):
        return self.pinned.service.get_source(request)


def assert_registered(registry, repo, scope):
    registered = registry.inspect(repo)
    check(registered.repository == repo and Path(registered.workspace) == scope.workspace
          and registered.source == scope.settings["_source_scope"], f"registration drift {repo}")


def compare_fanout(pinned, registry, scenario, fixed, local_responses, targets, budget):
    records = {}
    federation = FederatedRetrievalService({
        repo: FederatedBinding(
            RecordedSearch(item, records), partial(assert_registered, registry, repo, item.scope),
            item.scope.workspace, item.scope.knowledge_types, item.scope.repository_paths,
        )
        for repo, item in pinned.items()
    })
    result = federation.search(FederatedSearchRequest(tuple(pinned), SearchRequest(query=scenario["question"]), budget))
    check(result.status == "success", f"federation status {scenario['id']}")
    expected = fixed["scenarios"][scenario["id"]]
    ranking = [coordinates(hit, targets) for hit in result.results]
    check(ranking == expected["arms"]["reciprocal_rank"]["ranked"], f"global baseline drift {scenario['id']}")
    for repo, response in records.items():
        candidates = [coordinates(FederatedHit(repo, i, hit), targets)
                      for i, hit in enumerate(response.results, 1)]
        check(candidates == expected["by_repository"][repo]["candidates"], f"local baseline drift {repo}")
        if repo in local_responses:
            single = local_responses[repo]
            check(single.results == response.results and single.metadata == response.metadata,
                  f"fanout altered local evidence/translation {repo}")
    candidate_count = sum(len(response.results) for response in records.values())
    all_labels = {key for repo, response in records.items() for rank, hit in enumerate(response.results, 1)
                  for key in label(FederatedHit(repo, rank, hit), targets)}
    groups = len(targets)
    returned = {key for row in ranking for key in row["labels"]}
    return {
        "local_candidate_identity_and_global_rank_match_receipt": True,
        "single_repository_candidates_and_diagnostics_equal": sorted(local_responses),
        "candidates_by_repo": {repo: len(response.results) for repo, response in sorted(records.items())},
        "candidates_examined_by_repo": {repo: response.telemetry.candidates_examined
                                        for repo, response in sorted(records.items())},
        "candidate_count": candidate_count, "candidate_group_recall": len(all_labels) / groups,
        "group_recall": len(returned) / groups, "recall_at_10": len(returned) / groups,
        "judged_precision_at_10": sum(bool(row["labels"]) for row in ranking) / budget.result_limit,
        "federation_ms": result.duration_ms, "fusion_ms": result.fusion_ms,
        "payload_bytes": len(encoded(result.to_mapping())),
        "ranked": ranking,
    }


def benchmark_matching(data, targets):
    measurements = {}
    for target in targets:
        matches = [
            row for row in data.get("ranked", ())
            if row["source_ref"] == target["source_ref"] and row["source_checksum"] == target["source_checksum"]
            and row["revision"] == target["revision"]
        ]
        line_set = set()
        for row in matches:
            first, last = row["span"]
            if overlap(first, last, target):
                line_set.update(range(max(first, target["line_start"]), min(last, target["line_end"]) + 1))
        measurements[target["id"]] = {
            "same_verified_source_ranks": [row["local_rank"] for row in matches],
            "below_half_overlapping_ranks": [row["local_rank"] for row in matches
                                             if overlap(*row["span"], target) and target["id"] not in row["labels"]],
            "any_overlap_first_rank": next((row["local_rank"] for row in matches
                                            if overlap(*row["span"], target)), None),
            "union_covered_lines": len(line_set), "labeled_lines": target["line_end"] - target["line_start"] + 1,
        }
    return measurements


def run_queries(pinned, registry, truth, inputs, fixed, inventories):
    sources = {source["id"]: source for source in truth["sources"]}
    all_results = {}
    for scenario in truth["scenarios"][:3]:
        print(f"E1–E4 / E6 {scenario['id']}", flush=True)
        targets = [sources[key] for group in scenario["groups"] for key in group]
        query = scenario["question"]
        spec = inputs["queries"][scenario["id"]]
        output, locals_ = {}, {}
        for repo in sorted({target["repository"] for target in targets}):
            item = pinned[repo]
            relevant = [target for target in targets if target["repository"] == repo]
            depths, matching = {}, {}
            for k in inputs["depths"]:
                data, response = capture(repo, item, SearchRequest(query=query, limit=k), relevant, compile_trace=k == 6)
                check(response is not None, f"baseline local failed {scenario['id']} {repo} {k}")
                depths[str(k)] = data
                matching[str(k)] = benchmark_matching(data, relevant)
                if k == 6:
                    locals_[repo] = response
            english, _ = capture(repo, item, SearchRequest(query=spec["english"], limit=6), relevant)
            v2 = {name: capture(repo, item, SearchRequest(intent=intent, limit=6), relevant)[0]
                  for name, intent in v2_variants(query, spec).items()}
            manual = [
                {"query": clause, "measurements": capture(
                    repo, item, SearchRequest(intent=SearchIntent(canonical_query=clause), limit=6), relevant,
                )[0]} for clause in spec["manual_clauses"]
            ]
            vocabulary = None
            if "vocabulary_pair" in spec and item.snapshot["mode"] == "lexical":
                original, replacement = spec["vocabulary_pair"]
                check(query.count(original) == 1, "vocabulary phrase drift")
                substituted = query.replace(original, replacement)
                vocabulary = {
                    "query": substituted,
                    "measurements": capture(repo, item, SearchRequest(query=substituted, limit=6), relevant)[0],
                    "channel_probe": channel_probe(
                        item, SearchIntent(canonical_query=substituted), relevant, inventories,
                    ),
                }
            output[repo] = {
                "depths": depths, "english_at_6": english, "intent_v2_at_6": v2,
                "manual_clauses_at_6": manual, "vocabulary_pair_at_6": vocabulary,
                "matching": matching,
                "channel_probe": {
                    "pt": channel_probe(item, SearchIntent(canonical_query=query), relevant, inventories),
                    "en": channel_probe(item, SearchIntent(canonical_query=spec["english"]), relevant, inventories),
                },
            }
        all_results[scenario["id"]] = {
            "local": output,
            "federation": compare_fanout(pinned, registry, scenario, fixed, locals_, targets,
                                        FederationBudget(**inputs["budget"])),
            "intent_variants": {key: value.to_mapping() for key, value in v2_variants(query, spec).items()},
        }
    return all_results


def positive_controls(pinned, truth, inputs):
    sources = {source["id"]: source for source in truth["sources"]}
    output = {}
    for label_id, control in inputs["controls"].items():
        source = sources[label_id]
        repo = source["repository"]
        item = pinned[repo]
        intents = {
            "path": SearchIntent(anchors=(Anchor("path", source["path"]),)),
            "source_ref": SearchIntent(anchors=(Anchor("source_ref", source["source_ref"]),)),
            "identifier": SearchIntent(anchors=(Anchor("identifier", control["identifier"]),)),
            "lexical_identifier_text": SearchIntent(canonical_query=control["identifier"]),
        }
        results = {key: capture(repo, item, SearchRequest(intent=intent, limit=6), [source])[0]
                   for key, intent in intents.items()}
        nav_started = time.perf_counter()
        navigation = item.service.find_symbol(FindSymbolRequest(
            name=control.get("symbol"), path=source["path"], revision=source["revision"], limit=12,
        )).to_mapping()
        results["structured"] = {
            "wall_ms": round((time.perf_counter() - nav_started) * 1000, 3),
            "payload_bytes": len(encoded(navigation)),
            **{key: navigation[key] for key in ("status", "scan_complete", "scan_diagnostics", "coverage", "revision")},
            "results": [{key: row.get(key) for key in (
                "name", "identity", "source_ref", "line_start", "line_end", "checksum",
            )} for row in navigation["results"]],
        }
        if "container_symbol" in control:
            container = item.service.find_symbol(FindSymbolRequest(
                name=control["container_symbol"], path=source["path"], revision=source["revision"], limit=12,
            )).to_mapping()
            results["container_symbol"] = {"status": container["status"], "results": container["results"]}
        output[label_id] = results

    homonyms = {}
    scenario = next(scenario for scenario in truth["scenarios"] if scenario["id"] == "homonyms")
    for repo, item in pinned.items():
        source = next(source for source in sources.values() if source["path"] == "README.md"
                      and source["repository"] == repo)
        homonyms[repo] = {
            "original": capture(repo, item, SearchRequest(intent=SearchIntent.from_mapping(scenario["intent"]),
                                                          limit=6), [source])[0],
            "path_only": capture(repo, item, SearchRequest(intent=SearchIntent(
                anchors=(Anchor("path", "README.md"),)), limit=6), [source])[0],
        }
    safe = [sources[key] for key in ("alan-safe", "alan-call")]
    repo = safe[0]["repository"]
    return {
        "targeted": output,
        "safe_source_query": capture(repo, pinned[repo], SearchRequest(query="safe_source", limit=6), safe)[0],
        "homonyms": homonyms,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", action="append", nargs=2, required=True, metavar=("REPOSITORY", "YAML"))
    parser.add_argument("--allowed-root", action="append", required=True, type=Path)
    parser.add_argument("--cache-root", required=True, type=Path)
    parser.add_argument("--baseline-receipt", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    started = time.perf_counter()
    inputs = json.loads(INPUTS.read_bytes())
    check(digest(TRUTH) == inputs["ground_truth_sha256"], "Ground Truth drift")
    check(digest(args.baseline_receipt) == inputs["baseline_receipt_sha256"], "baseline receipt drift")
    root = TRUTH.resolve().parents[2]
    # Receipt identifies the producer. Diagnostic commits may only add benchmark material.
    check(Path(fetchcore.__file__).resolve().is_relative_to(root / "src/fetchcore"),
          "load FetchCore from the checkout used by the investigation")
    subprocess.run(["git", "diff", "--quiet", inputs["producer_commit"], "--", "src/fetchcore"],
                   check=True, cwd=root)
    truth = json.loads(TRUTH.read_bytes())
    fixed = json.loads(args.baseline_receipt.read_bytes())
    check(fixed["snapshots"] == truth["snapshots"] and fixed["local_k"] == inputs["budget"]["local_candidates"]
          and fixed["global_k"] == inputs["budget"]["result_limit"], "baseline bindings or budgets drift")
    profiles = dict(sorted((repo, Path(path)) for repo, path in args.profile))
    check(profiles.keys() == truth["snapshots"].keys(), "the four original profiles are required")
    registry = RepositoryApplicationService(cache_root=args.cache_root, allowed_roots=tuple(args.allowed_root))
    pinned = bind(registry, profiles, truth)
    snapshots = snapshot_view(pinned)
    print("E0 / Git and projection integrity", flush=True)
    inventories = {source["id"]: source_inventory(pinned[source["repository"]], source)
                   for source in truth["sources"]}
    queries = run_queries(pinned, registry, truth, inputs, fixed, inventories)
    print("E5 / targeted controls", flush=True)
    controls = positive_controls(pinned, truth, inputs)
    check(snapshot_view(pinned) == snapshots, "physical database or snapshot changed during the investigation")
    check(all(digest(path) == snapshots[repo]["profile_sha256"] for repo, path in profiles.items()),
          "profile bytes changed during the investigation")
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump({
            "schema_version": 1, "producer_commit": inputs["producer_commit"],
            "input_sha256": digest(INPUTS), "baseline_receipt_sha256": digest(args.baseline_receipt),
            "ground_truth_sha256": digest(TRUTH), "snapshot_integrity_before_after": snapshots,
            "total_wall_ms": round((time.perf_counter() - started) * 1000, 3),
            "inventory": inventories, "queries": queries, "controls": controls,
        }, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
