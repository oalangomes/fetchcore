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
