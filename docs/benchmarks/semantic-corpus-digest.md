# Semantic Corpus Digest v1 benchmark

The control is FetchCore `de6a653` after #270 and #272. The candidate is the
implementation in [#268](https://github.com/oalangomes/fetchcore/issues/268).
No operational backend was rebuilt for this comparison.

## Reproduction and protocol

The existing graph regression
`test_same_checksum_cannot_publish_graph_for_different_source_observations`
passes on the control. It proves both equal content checksums and different
edge provenance after adding a trailing blank line at the same revision.
The graph edge comparison catches the difference. The standalone Solr
benchmark makes the same source change while preserving chunk content, then
validates the resulting digest change.

Use the same Python environment and an isolated Solr 9.10.1 standalone instance
with the server-side `fetchcore-projection-v3` configset. Point `PYTHONPATH` at
the control checkout's `src` for the first run, then at the candidate's `src`
for the second. The harness creates an owned temporary core, 40 Python
sources and an empty SQLite document embedding cache for each run.

```bash
.venv/bin/python scripts/experiments/semantic_corpus_digest.py \
  --disposable-solr-url http://127.0.0.1:29883/solr --documents 40
```

The hash timings are medians of 15 iterations. Hydrated validation measures
hashing and equality on already decoded records. The hydrate wall time
includes transport and decoding. Rebuild measures staging, commit and
post-commit validation. Incremental timing measures a single update with
the same chunk text and a different raw source checksum. The hash allocation
peak is measured using `tracemalloc`. RSS is the peak for the Python process.
Read volume counts GET calls and compact re-serialization of their response
bodies. This estimates application payload bytes and excludes HTTP framing,
compression and POST bodies. The graph comparison measures the local manifest
binding predicate 100,000 times.

For Open WebUI, the existing [mapping runner](automatic-knowledge-mapping.md)
uses the pinned revision and its existing Ground Truth with the disposable
SolrCloud graph and knowledge configsets. It verifies M1 and M2, the reserved
routes and parity across SDK, CLI, MCP and HTTP. Negative registration and
Python and JS/TS resolution cases run in their existing test suites.

## Observed results

| Metric, 40 documents | Control | Semantic digest v1 |
| --- | ---: | ---: |
| Canonical full indexing | 49.34 ms | 65.49 ms |
| Canonical reindex for the edit | 57.51 ms | 81.54 ms |
| Corpus hydration with transport | 1,025 ms | 1,029 ms |
| Content checksum, median | 0.013 ms | 0.017 ms |
| Semantic digest calculation, median | — | 2.85 ms |
| Semantic digest verification on hydrated records, median | — | 2.87 ms |
| Peak allocation during semantic hashing | — | 28,329 B |
| Peak process RSS | 48,820 KiB | 49,120 KiB |
| Cold staging and publication | 11,672 ms | 11,831 ms |
| Warm staging and publication | 12,601 ms | 11,945 ms |
| Incremental persistence | 9,800 ms | 10,436 ms |
| Serialized GET response bytes, cold staging and publication | 664,612 B | 664,822 B |
| Serialized GET response bytes, incremental persistence | 813,609 B | 814,033 B |
| Graph binding predicate, 100,000 evaluations | 44.42 ms | 33.45 ms |
| Warm rebuild, cache hits / generated vectors | 40 / 0 | 40 / 0 |
| Provenance-only incremental, cache hits / generated vectors | 1 / 0 | 1 / 0 |

Both trials performed seven GETs per measured publication. The extra body
bytes came from snapshot metadata on the existing requests. The 0.64 s
incremental wall-time difference is a single observation on loopback with
roughly one-second request latency. The canonical indexing and graph timings
are also single observations. The trial isolates the new hash on in-memory
records and shows unchanged embedding reuse. It establishes no incremental
latency or graph performance improvement.

## Coverage

OpenSearch and Qdrant use a live staging fault test that rewrites persisted
canonical metadata while the document ID and content checksum remain stable.
The staged publication is rejected and the previous snapshot remains active.
The SolrCloud generation test injects modified proof before and after alias
activation, verifying refusal and rollback. The standalone Solr test verifies
stage recovery after an interrupted publication. Live delta tests compare the
restored semantic digest with the digest from a clean rebuild.

The isolated SolrCloud lifecycle also rehearsed a v30 snapshot with the legacy
metadata shape. Lexical search stayed available, reconciliation reported
`rebuild_required`, an injected cutover failure restored the legacy alias,
and an explicit rebuild upgraded it with the same content checksum.

The Open WebUI run on `a7271532f8a38da46785afcaa7e65f9a45e7d753` persisted 5,539
knowledge records and 1,040 graph edges in disposable SolrCloud. It recovered
M1 and M2, all three reserved routes and the independent update flow. The
negative route and authorization cases returned `source_missing`. The M1
response matched across SDK, CLI, MCP and HTTP.

The timed corpus and embeddings are synthetic. Wall times are development
observations on a single Docker host with loopback transport and deliberate
faults in dedicated test collections. They do not establish production p95 or
cluster capacity.
