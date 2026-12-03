# Incremental canonical knowledge M1

[Issue #41](https://github.com/oalangomes/fetchcore/issues/41) · baseline `7bb40c8ffcddfbf47a78f3b492f20f775a905cff`

## Baseline audit

| Boundary | Behavior on master |
| --- | --- |
| [Git and canonical delta](../../src/fetchcore/repository/incremental.py) | Compatible Git history supports exact changed and removed paths. The indexer merges retained documents and computes a canonical diff. A clean, same-revision snapshot can take the no-op path. |
| [Semantic extensions](../../src/fetchcore/repository/semantic_indexing.py) | Interpreters and enrichers require a full scan, as do corpus resolvers other than the built-in import-bound resolver. API local references and SAP Commerce can depend on unchanged files whose evidence refers to a changed or newly ambiguous target. They retain that explicit fallback. |
| [Import-bound relations](../../src/fetchcore/repository/cross_file_relations.py) | The existing Python and JS/TS path delta already reruns resolution over the assembled corpus. This removes stale incoming keys when a target changes or disappears and handles references that become resolvable. The resolver examines the whole current corpus. A reverse index of previously resolved edges alone would miss new and ambiguous bindings. |
| [Document and text indexing](../../src/fetchcore/repository/document_indexing.py) | A change to a path eligible for the enabled PDF/XLSX policy requires the document scan. The generic text delta cannot replay that extractor or establish its admission limits. Full text scans read and parse every admitted file, materialize chunks and compare canonical payloads. |
| [Solr discovery](../../src/fetchcore/adapters/retrieval/solr/incremental.py) and [persistence](../../src/fetchcore/adapters/retrieval/solr/incremental_persistence.py) | Both sync paths upsert and delete the computed canonical delta. Lexical Git deltas validate mutated IDs, total count and snapshot. Vector mode uses the existing transactional path. Managed SolrCloud also copies and validates a generation for publication. |
| [OpenSearch](../../src/fetchcore/adapters/retrieval/opensearch/backend.py) and [Qdrant](../../src/fetchcore/adapters/retrieval/qdrant/backend.py) | Both support delta upserts and deletions with staged publication. The generation copy and validation can still dominate backend work. Qdrant already reuses compatible unchanged vectors. |

The generic text delta instantiates the base indexer. An audit with one HTML script reference and one Shell command found different typed evidence between delta and rebuild because the base indexer bypasses the HTML/Shell indexer overrides. The corpus checksum matched in both paths because it hashes document IDs and content checksums. M1 leaves this pre-existing path outside its scope and compares the full record in its equivalence tests.

## Change under test

The opt-in `OpenApiRepositoryIndexer` declares a narrower case by implementing the delta itself. Every Git path in the change must be a previously indexed API source, with no path deletions. The standalone interpreter and enricher use only the file's sanitized units. This case has no corpus resolver or binary document policy.

The safe scanner still applies admission rules, total file and byte budgets, and sanitization across the current corpus. From a fingerprint-compatible snapshot, the indexer reuses an admitted API file's chunks only when the raw checksum and complete sanitized unit identifiers and contents match. Reused chunks carry the current observation revision in the canonical result. Persisted unchanged records retain their original observation revision under the existing projection contract. Other sources go through regular extraction.

The coordinator retains its full-scan policy for other extension stacks, new or deleted API paths, mixed path changes and unprovable Git history. An incomplete scan cannot publish a delta. Incompatible fingerprints take the existing explicit rebuild path. There is no fingerprint version change because the canonical payload and projection schema have the same meaning.

## Reproduction

```sh
.venv/bin/python -m pytest -q -s \
  tests/contract/repository/test_repository_incremental_persistence.py \
  -k 'source_local_delta or openapi_source_delta or structural_delta'
```

The OpenAPI/Swagger test edits one of seven API specs alongside an unchanged Python file. It runs the full-scan sync control and M1 from copies of the same active snapshot, against the same Git revision. It separately rebuilds a clean projection and compares all knowledge records, including the canonical payloads, source checksums, symbol and relation evidence, and projected fields. Only document observation revision and indexing timestamps are normalized. The test checks the actual active revision and both fingerprints independently.

The structural fixture covers an unchanged symbol, a body edit, import addition and removal, a rename and a deletion of a referenced symbol, restoration of a resolved edge, and checkout of an older revision. It compares persisted records and outgoing and incoming retrieval at the active revision. The fallback fixtures check incompatible fingerprints and failure before publication when acquisition exceeds its total byte budget.

## Observed work

One local Python 3.11 run using the actual indexers and Solr mapper/store over an in-memory test transport.

| Measure | Legacy sync control | M1 sync |
| --- | ---: | ---: |
| Source files read and safely admitted | 8 | 8 |
| Files passed to canonical extraction | 8 | 2 |
| Chunks newly materialized | 75 | 3 |
| Canonical documents in the resulting corpus | 75 | 75 |
| Canonical documents added / updated / removed | 1 / 1 / 1 | 1 / 1 / 1 |
| Knowledge upserts / deletes | 2 / 1 | 2 / 1 |
| Embedding requests (lexical fixture) | 0 | 0 |
| Git discovery (ms) | 13 | 12 |
| Safe text scan and sanitization (ms) | 4.90 | 5.10 |
| Canonical source extraction (ms) | 8.88 | 1.06 |
| Canonical indexing stage (ms) | 24 | 17 |
| Snapshot load / previous corpus load (ms) | 4 / 10 | 2 / 11 |
| Persistence call on test transport (ms) | 32 | 34 |

The clean rebuild wrote 75 knowledge records. The sync counts exclude snapshot records and commits. Scan and extraction timings are substeps of canonical indexing. Counts are asserted in the test. Timings describe one small fixture on a test transport. The scan, sanitization, previous corpus read, canonical diff and publication remain costs. The experiment used an in-memory transport and measured lexical indexing only.
