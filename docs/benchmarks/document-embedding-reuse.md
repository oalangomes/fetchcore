# Document embedding reuse lifecycle

Issue [#37](https://github.com/oalangomes/fetchcore/issues/37) tests whether
the indexer can avoid repeat provider calls using the exact serialized
document text and a pinned generation identity.

## Protocol

The fixture uses two Git-tracked Python files, one body edit, the Projection
v3 serializer, 768 dimensions and a deterministic SHA-256-based provider. It
runs full index, no-op sync, one-file sync, explicit rebuild, and explicit
rebuild with a fresh application/provider instance. A separate test reopens
the database from an independent Python process. Each run uses the same
corpus, Git revisions, retrieval settings, provider and batching. The
transport is an in-memory Solr fixture.

Run the candidate with:

```bash
GIT_AUTHOR_DATE=2026-01-01T00:00:00Z GIT_COMMITTER_DATE=2026-01-01T00:00:00Z \
  .venv/bin/python -m pytest -q -s \
  tests/contract/repository/test_solr_vector_readiness.py -k controlled_lifecycle
```

The fixture prints counts and timings for every stage. A baseline run used
the same disabled-cache harness against the Git archive of
`bf61eb35f4f82fff8bbd0e4231d97ef49363dc9f`. The candidate's disabled arm
also checks equivalence and provider call counts within a single run.

## Observations

| Measure across five operations | A · master | B · starts cold | C · prewarmed |
| --- | ---: | ---: | ---: |
| Vector inputs | 7 | 7 | 7 |
| Provider calls | 4 | 2 | 0 |
| Generated vectors | 7 | 3 | 0 |
| Cache hits / misses | — | 4 / 3 | 7 / 0 |
| Cache hit rate | — | 57.1% | 100% |
| Provider time | <1 ms | <1 ms | 0 ms |
| Cache lookup / write | — | 12 / 13 ms | 4 / 0 ms |
| Sum of operation wall times | 167.08 ms | 208.47 ms | 202.28 ms |
| Database bytes | 0 | 36,864 | 36,864 |

Each no-op generated zero vectors. Both rebuilds in the run that started
cold used two cached vectors each. The prewarmed run also reused the vector
for the edited input because the preceding run had generated it. Across all
arms, the SHA-256 of the canonical records, complete stored projection
including vectors, snapshot fields and observed hybrid results was
`c57c9db3a66f12fd8ae6fd4cbf52f92d8215aa6de92e2f1af12cef2f574cd785`,
with only indexing-clock fields omitted. The fixture proves provider call
and vector reduction. Its provider computation is below the reporting
resolution and its wall times include Git and fixture overhead.

A capacity run filled the database with 2,048 vectors at 4,096 dimensions,
then replaced the entire set. The cache returned all current vectors, missed
the evicted key, and the main SQLite file used 68,349,952 bytes.

## Real SolrCloud smoke

The live test uses a disposable SolrCloud cluster and a disposable Ollama
deployment. It creates an owned seed collection and a unique alias, tests
cold rebuild, no-op sync, edit sync, failed warm promotion with rollback,
successful warm rebuild, and hybrid retrieval. It verifies the prior alias
and complete canonical data after rollback and confirms that a hybrid query
still calls the provider.

Use the FetchCore Projection v3 configset on the disposable SolrCloud cluster.
Supply local test endpoints and the verified digest of the pinned Ollama
deployment:

```bash
FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL=http://127.0.0.1:8983/solr \
FETCHCORE_DOCUMENT_CACHE_SMOKE_OLLAMA_URL=http://127.0.0.1:11434 \
FETCHCORE_DOCUMENT_CACHE_SMOKE_DEPLOYMENT="sha256:<digest>" \
  .venv/bin/python -m pytest -q -s \
  tests/integration/test_solrcloud_operational_lifecycle.py -k hybrid_document_embedding_cache
```

Replace `sha256:<digest>` with the complete deployment digest before running
the command. The smoke defaults to `embeddinggemma` and can select a
compatible 768-dimensional model using
`FETCHCORE_DOCUMENT_CACHE_SMOKE_MODEL`. A live provider can yield natural
floating-point differences across runs. The exact vector equivalence gate is
the deterministic fixture.

## Deployment rotation and capacity review

On baseline `5b110d92f0307b1a9c79d4c9a721fe2346db4f63`, an instrumented
provider used the same model name and serializer for two deployments with
orthogonal vectors. Solr and live Qdrant both reported `incremental` for
plan, status and sync after the switch. The resulting generations contained
vectors from both deployments. The original Solr dense query also called the
new provider against the older snapshot.

The corrected contract stores the deployment digest on the snapshot. The
Solr and OpenSearch tests validate the plan, write and query gates with
different digests. In real Qdrant, the compatible incremental path retained
vectors from its active generation. After the deployment change, plan and
status required a rebuild, sync and projection reconciliation refused to
publish, and dense serving rejected the snapshot before calling the provider.
Explicit rebuild published only the new deployment's vectors. The test uses
an instrumented, in-process provider and Qdrant's real HTTP API.

The repeated SolrCloud smoke used Ollama and embeddinggemma. Its provider
received one method call on cold rebuild and one on edit sync, matching two
observed HTTP requests to `/api/embed`. Warm rebuild and the rollback exercise
made zero provider calls. The subsequent hybrid query produced the third HTTP
request. The smoke used disposable collections and verified the published
vectors after rebuilding.

The materialization fixture below feeds 6,144 distinct projected texts into
the same batching, key lookup, validation and SQLite write path used by
rebuild and sync. It runs an initial rebuild workload, the same inputs in
the same and reverse orders, and a one-input edit. It compares every output
vector with a deterministic reference. The run isolates vector
materialization from canonical extraction, backend writes, and alias
publication, which are exercised by the lifecycle tests.

```bash
.venv/bin/python scripts/bench/document_embedding_cache_capacity.py
.venv/bin/python scripts/bench/document_embedding_cache_capacity.py --max-entries 8192
```

| Entry limit | Workload | Hits | Misses | Evictions | Generated | Provider calls | Lookup / write ms | Wall ms | Main file bytes |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2,048 | Initial | 0 | 6,144 | 4,096 | 6,144 | 62 | 99 / 1,469 | 2,049.51 | 16,990,208 |
| 2,048 | Same order | 0 | 6,144 | 6,144 | 6,144 | 62 | 83 / 886 | 1,391.65 | 16,990,208 |
| 2,048 | Reverse order | 2,048 | 4,096 | 4,096 | 4,096 | 42 | 437 / 633 | 1,368.84 | 16,990,208 |
| 2,048 | Edit sync | 0 | 1 | 1 | 1 | 1 | 0 / 5 | 6.01 | 16,990,208 |
| 8,192 | Initial | 0 | 6,144 | 0 | 6,144 | 62 | 95 / 839 | 1,372.29 | 50,900,992 |
| 8,192 | Same order | 6,144 | 0 | 0 | 0 | 0 | 1,170 / 0 | 1,209.30 | 50,900,992 |
| 8,192 | Reverse order | 6,144 | 0 | 0 | 0 | 0 | 719 / 0 | 755.74 | 50,900,992 |
| 8,192 | Edit sync | 0 | 1 | 0 | 1 | 1 | 0 / 4 | 4.94 | 50,909,184 |

FIFO is order-sensitive above capacity. With 2,048 entries, same-order
replay regenerated the entire corpus. At 8,192 entries, both orders reused
all 6,144 vectors within the default 128 MiB main-file limit. These are
single-run observations with a deterministic local provider. Provider calls
are method invocations and the fixture makes zero provider HTTP requests.
The wall times measure the fixture workload and do not establish operational
rebuild latency.
