"""Reproduce #322 SQLite snapshot invalidation with two pinned producer trees.

Run against synthetic Git workspaces. The parent launcher only needs stdlib.
The worker uses the selected source export and grammar via PYTHONPATH.
"""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict
import hashlib
from importlib.metadata import version
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from unittest.mock import patch


BEFORE = "e3aea343ffc2e7885725cc4709363027e388bd33"
AFTER = "4d531369c6515d867d93f06908b9ecad2d2057d5"
REPOSITORY = "fixture/component-invalidation"
CSHARP = "namespace Demo;\nclass Foo { void Bar() {} }\n"


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def digest(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def source_repository(path: Path, *, mixed: bool) -> None:
    path.mkdir()
    (path / "helper.py").write_text("def example_helper():\n    return 'sentinel'\n")
    (path / "service.py").write_text("from helper import example_helper\n\ndef alpha():\n    return example_helper()\n")
    if mixed:
        (path / "Mixed.cs").write_text(CSHARP)
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_AUTHOR_DATE": "2026-12-16T00:00:00+00:00", "GIT_COMMITTER_DATE": "2026-12-16T00:00:00+00:00"}
    for args in (("init", "-q", "-b", "main"), ("add", "--all"),
                 ("-c", "user.name=FetchCore fixture", "-c", "user.email=fixture@example.test",
                  "commit", "-qm", "Pinned component invalidation fixture")):
        subprocess.run(["git", "-C", str(path), *args], check=True, env=env)


def fingerprint_inputs(runtime) -> dict:
    # Mirror the pinned implementation and attest that this is its actual hashed input.
    from fetchcore.repository import index_fingerprint as contract

    config = asdict(runtime.indexer.config)
    for key in ("repository", "branch", "revision"):
        config.pop(key, None)
    document_sources = runtime.indexer.document_indexing_contract
    payload = {
        "contract_version": contract.INDEXING_CONTRACT_VERSION,
        "config": config,
        "extractors": contract._extractor_contracts(runtime.indexer),
        "python_extraction": contract._python_extraction_identity(),
        "document_sources": dict(document_sources) if isinstance(document_sources, Mapping) else None,
        "structural_lookup": contract.structural_lookup_fingerprint(),
    }
    if runtime.fingerprint != "sha256:" + digest(payload):
        raise ValueError("inventory differs from the runtime fingerprint input")
    return payload


def sqlite_state(path: Path) -> dict:
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        counts = {table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                  for table in ("documents", "lexical", "keys")}
        stored = connection.execute("SELECT generation, indexing_fingerprint FROM snapshot").fetchone()
    finally:
        connection.close()
    return {"generation": stored[0], "fingerprint": stored[1], "rows": counts,
            "db_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def worker(base: Path, source: Path, data: Path, operation: str) -> dict:
    from fetchcore import __file__ as module_path
    from fetchcore.application.index_operations import prepare_repository_index_runtime
    from fetchcore.application.indexing import build_index_context
    from fetchcore.application.navigation import FindSymbolRequest, GetRelatedRequest
    from fetchcore.application.runtime_config import FetchCoreRuntimeConfig, service_from_runtime_config
    from fetchcore.application.service import SearchRequest, SourceReadRequest
    from fetchcore.repository.extractors.languages.tree_sitter import TreeSitterStructuralExtractor
    from fetchcore.retrieval.contracts import KnowledgeSearchError

    if not Path(module_path).is_relative_to(base):
        raise RuntimeError("unexpected FetchCore module source")
    revision = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    runtime = prepare_repository_index_runtime(source, repository=REPOSITORY, branch="main", revision=revision)
    settings = {"data_dir": str(data)}
    context = build_index_context(workspace=source, repository=REPOSITORY, branch="main", revision=revision,
                                  backend="sqlite", backend_settings=settings)
    config = FetchCoreRuntimeConfig(backend="sqlite", workspace=source, repository=REPOSITORY,
                                    branch="main", revision=revision, backend_settings=settings)
    reader = service_from_runtime_config(config)
    driver, store = context.driver, context.store
    if driver is None or store is None:
        raise ValueError("missing SQLite lifecycle")
    report = {"revision": revision, "inputs": fingerprint_inputs(runtime), "indexing_fingerprint": runtime.fingerprint,
              "parser_manifest": runtime.extraction_manifest()["parsers"], "sqlite_version": sqlite3.sqlite_version}
    if operation == "inspect":
        before = sqlite_state(store.path)
        plan = driver.run("plan")
        status = driver.run("status")
        categories = {}
        for key, action in {
            "sync": lambda: driver.run("sync"),
            "search": lambda: reader.search(SearchRequest(query="example_helper")),
            "find_symbol": lambda: reader.find_symbol(FindSymbolRequest("alpha")),
            "get_source": lambda: reader.get_source(SourceReadRequest(f"repository://{REPOSITORY}/service.py")),
        }.items():
            try:
                action()
            except KnowledgeSearchError as error:
                categories[key] = error.category
        after = sqlite_state(store.path)
        return report | {"plan": plan["mode"], "status": status["mode"], "refusals": categories,
                         "existing_database_unchanged": before == after, "original_storage": before}

    dispatches = Counter()
    existing_extract = TreeSitterStructuralExtractor.extract_structure

    def observe(extractor, content, *, path=None):
        dispatches[(extractor.language, path)] += 1
        return existing_extract(extractor, content, path=path)

    with patch.object(TreeSitterStructuralExtractor, "extract_structure", observe):
        rebuilt = driver.run("rebuild")["execution"]
    snapshot, documents = store.load_corpus()
    observations = [doc.to_mapping() for doc in sorted(documents, key=lambda doc: doc.id)]
    for document in observations:
        # These records include source refs, checksums, revisions, producer capability
        # evidence, typed relations, identities and full metadata.
        document.pop("indexed_at")
    search = reader.search(SearchRequest(query="example_helper")).to_mapping()
    search.pop("duration_ms")
    search.pop("telemetry")
    search["metadata"].pop("snapshot_generation")
    found = reader.find_symbol(FindSymbolRequest("alpha")).to_mapping()
    if len(found["results"]) != 1:
        raise ValueError("expected one exact find_symbol result")
    related = reader.get_related(GetRelatedRequest(found["results"][0]["identity"], relation_types=("calls",))).to_mapping()
    if not related["results"]:
        raise ValueError("expected a call relation in the fixture")
    selected = next(hit for hit in search["results"] if hit["source"] == "service.py")
    reread = reader.get_source(SourceReadRequest(selected["source_ref"], revision=revision,
                                                  checksum=selected["metadata"]["source_checksum"])).to_mapping()
    reread.pop("snapshot_generation")
    names = []
    chunks = []
    if (source / "Mixed.cs").exists():
        structure = TreeSitterStructuralExtractor("csharp").extract_structure(CSHARP)
        names = [item.qualified_name for item in structure.symbols]
        chunks = [[item.qualified_name, item.line_start, item.line_end] for item in structure.chunk_symbols]
    return report | {
        "snapshot": sqlite_state(store.path), "document_count": len(documents), "corpus_checksum": snapshot.corpus_checksum,
        "semantic_corpus_digest": snapshot.semantic_corpus_digest, "projection_fingerprint": snapshot.projection_fingerprint,
        "lookup_fingerprint": snapshot.lookup_fingerprint, "canonical_sha256_without_indexed_at": digest(observations),
        "retrieval_sha256_without_generation_or_timing": digest([search, found, related, reread]),
        "typed_calls_returned": len(related["results"]), "writes": {k: rebuilt[k] for k in ("added", "updated", "deleted")},
        "stage_timings_ms": rebuilt["stage_timings_ms"], "same_revision_plan": driver.run("plan")["mode"],
        "same_revision_sync_noop": driver.run("sync")["execution"]["noop"],
        "dispatches": [[lang, path, count] for (lang, path), count in sorted(dispatches.items())],
        "csharp_symbols": names, "csharp_chunks": chunks,
    }


def export_sources(repository: Path, revision: str, output: Path) -> Path:
    raw = subprocess.check_output(["git", "-C", str(repository), "archive", revision, "src"], timeout=20)
    with tarfile.open(fileobj=BytesIO(raw)) as archive:
        archive.extractall(output, filter="data")
    return output / "src"


def launch(repository: Path, grammar: Path, alternate: Path | None) -> dict:
    script = Path(__file__).resolve()
    with TemporaryDirectory(prefix="fc335-reproduction-") as temporary:
        root = Path(temporary)
        before = export_sources(repository, BEFORE, root / "before")
        after = export_sources(repository, AFTER, root / "after")
        result = {}
        for name in ("python", "mixed"):
            source = root / name
            source_repository(source, mixed=name == "mixed")
            case = {}
            environments = [("baseline", before, grammar, "rebuild"), ("post_on_baseline", after, grammar, "inspect"),
                            ("clean_post_rebuild", after, grammar, "rebuild")]
            if name == "mixed" and alternate is not None:
                environments.append(("baseline_alternate_grammar", before, alternate, "rebuild"))
                environments.append(("post_alternate_grammar", after, alternate, "rebuild"))
            for label, code, parser, mode in environments:
                data = root / f"{name}-{('baseline' if mode == 'inspect' else label)}"
                if mode == "rebuild":
                    data.mkdir(mode=0o700)
                env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.pathsep.join(map(str, (parser, code)))}
                raw = subprocess.check_output([sys.executable, str(script), "worker", str(code), str(source),
                                               str(data), mode], env=env, text=True, timeout=60)
                case[label] = json.loads(raw)
            result[name] = case
        return result


def validate(result: dict) -> dict:
    for name, case in result.items():
        old, blocked, new = (case[key] for key in ("baseline", "post_on_baseline", "clean_post_rebuild"))
        delta = [key for key in old["inputs"] if old["inputs"][key] != new["inputs"][key]]
        extractors = [key for key in old["inputs"]["extractors"]
                      if old["inputs"]["extractors"][key] != new["inputs"]["extractors"].get(key)]
        assert delta == ["extractors"] and extractors == ["csharp"]
        assert old["parser_manifest"] == new["parser_manifest"] and old["csharp_grammar"] == "0.25.0"
        assert old["indexing_fingerprint"] != new["indexing_fingerprint"] == blocked["indexing_fingerprint"]
        assert blocked["plan"] == blocked["status"] == "rebuild_required" and blocked["existing_database_unchanged"]
        assert blocked["original_storage"] == old["snapshot"]
        assert blocked["refusals"] == dict.fromkeys(("sync", "search", "find_symbol", "get_source"), "rebuild_required")
        dimensions = ("canonical_sha256_without_indexed_at", "corpus_checksum", "semantic_corpus_digest",
                      "retrieval_sha256_without_generation_or_timing")
        equal = {key: old[key] == new[key] for key in dimensions}
        assert set(equal.values()) == {name == "python"}
        assert old["same_revision_sync_noop"] and new["same_revision_sync_noop"]
        case["comparison"] = {"changed_fingerprint_inputs": delta, "changed_extractors": extractors, "equal": equal}
    python, mixed = result["python"], result["mixed"]
    assert not python["baseline"]["dispatches"] and not python["clean_post_rebuild"]["dispatches"]
    assert mixed["baseline"]["dispatches"] == mixed["clean_post_rebuild"]["dispatches"] == [["csharp", "Mixed.cs", 1]]
    assert "Demo.Demo.Foo.Bar" in mixed["baseline"]["csharp_symbols"]
    assert "Demo.Foo.Bar" in mixed["clean_post_rebuild"]["csharp_symbols"]
    if alt_old := mixed.get("baseline_alternate_grammar"):
        alt_new = mixed["post_alternate_grammar"]
        assert alt_old["csharp_grammar"] == alt_new["csharp_grammar"] == "0.24.0"
        assert alt_old["indexing_fingerprint"] == mixed["baseline"]["indexing_fingerprint"]
        assert alt_old["semantic_corpus_digest"] != mixed["baseline"]["semantic_corpus_digest"]
        assert alt_new["semantic_corpus_digest"] == mixed["clean_post_rebuild"]["semantic_corpus_digest"]
        mixed["comparison"]["grammar_negative_control"] = {
            "same_v4_global_fingerprint": True, "different_v4_canonical_digest": True, "v5_fixture_digest_matches": True,
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--grammar-025", type=Path)
    parser.add_argument("--grammar-024", type=Path)
    modes = parser.add_subparsers(dest="mode")
    probe = modes.add_parser("worker")
    for label in ("base", "source", "data"):
        probe.add_argument(label, type=Path)
    probe.add_argument("operation", choices=("rebuild", "inspect"))
    args = parser.parse_args()
    if args.mode == "worker":
        value = worker(args.base, args.source, args.data, args.operation)
        value["csharp_grammar"] = version("tree-sitter-c-sharp")
    else:
        if args.grammar_025 is None:
            parser.error("grammar target is required")
        grammar = args.grammar_025.resolve(strict=True)
        alternate = args.grammar_024.resolve(strict=True) if args.grammar_024 else None
        cases = validate(launch(args.repo.resolve(strict=True), grammar, alternate))
        value = {"before_322": BEFORE, "after_322": AFTER, "cases": cases}
    print(json.dumps(value, sort_keys=True, indent=2, default=str))


if __name__ == "__main__":
    main()
