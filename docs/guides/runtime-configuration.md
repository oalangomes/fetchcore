# Operator runtime configuration

FetchCore serving configuration belongs to the operator. Give the MCP process
an explicit `FETCHCORE_CONFIG=/absolute/path/config.yaml`, or call
`load_runtime_config(path=...)` from an SDK bootstrap. FetchCore does not search
the repository workspace for this file.

**Official product backend:** [ADR-0006](../adr/ADR-0006-solr-official-backend.md) establishes Solr as the single supported operational/indexing reference. The YAML below explicitly selects Solr; vector retrieval still needs compatible schema, persisted vectors and an available embedding provider. Existing `local-semantic`, OpenSearch and Qdrant selections remain accepted for compatibility. The current SDK/runtime default `local-semantic` is unchanged until a separately tested migration; do not assume this sample rewrites that default. Repository-owned `.fetchcore` indexing
and document policy files cannot set runtime endpoints.

```yaml
version: 1
runtime:
  backend: solr
  workspace: /workspace
  repository: owner/repo
retrieval:
  dense:
    enabled: true
    embedding:
      provider: ollama
      model: embeddinggemma
      dimensions: 768
      timeout_seconds: 60
      request_batch_size: 32
backends:
  solr:
    url: http://solr:8983/solr
    collection: fetchcore
    timeout_seconds: 30
embedding:
  ollama:
    url: http://ollama:11434
```

The format has its own version (`1`), independent of projection, indexing, and
embedding serializer versions. Unknown versions, unknown fields, malformed
mappings, invalid URLs, timeouts, and batches fail during bootstrap. A missing
field may use a safe default; an invalid field does not.

For Solr dense or hybrid search, `backends.solr.ann_search_breadth: 160` can
request a wider internal KNN search while keeping the configured candidate
window unchanged. The default leaves KNN breadth equal to the window. The
value must be a JSON integer between the window and its bounded 4x maximum,
with an absolute cap of 5000. Use `diagnostic_candidate_window: 80` alongside
`max_results: 20` to retain an 80-candidate response window; otherwise the
window is 20 and a breadth of 160 is rejected. Record both values with
evaluation artifacts when tuning. This setting is specific to Solr and is not
an embedding or index fingerprint input.

Precedence is:

```text
safe built-in defaults < explicit operator YAML < environment < explicit caller overrides
```

The application API accepts resolved values in memory:

```python
from pathlib import Path
from fetchcore.application import FetchCoreRuntimeConfig, service_from_runtime_config

runtime = FetchCoreRuntimeConfig(workspace=Path("/workspace"), repository="owner/repo")
service = service_from_runtime_config(runtime)
```

`load_runtime_config(path=..., environ=..., overrides=...)` offers the same
precedence to callers that want to load YAML. `overrides` uses the YAML shape.
No YAML or ENV is required for direct `FetchCoreRuntimeConfig` construction.

Simple runtime environment overrides include `FETCHCORE_BACKEND`,
`FETCHCORE_WORKSPACE`, `FETCHCORE_REPOSITORY`, `FETCHCORE_REVISION`,
`FETCHCORE_RETRIEVAL` (JSON compatibility input), `FETCHCORE_SOLR_URL`,
`FETCHCORE_SOLR_COLLECTION`, `FETCHCORE_OPENSEARCH_URL`,
`FETCHCORE_OPENSEARCH_INDEX`, `FETCHCORE_QDRANT_URL`,
`FETCHCORE_QDRANT_COLLECTION`, `FETCHCORE_QDRANT_API_KEY`,
`FETCHCORE_OLLAMA_URL`, `FETCHCORE_OLLAMA_TIMEOUT_SECONDS`, and
`FETCHCORE_OLLAMA_REQUEST_BATCH_SIZE`. Use YAML for structured retrieval and
backend settings. Keep secrets out of checked-in YAML; inject the Qdrant API key
through ENV or explicit caller values.

`EmbeddingConfig` (`retrieval.dense.embedding`) owns provider, model, expected
dimensions, timeout, and request batch. `embedding.ollama` owns only the Ollama URL. The two Ollama
ENV execution overrides are translated into `EmbeddingConfig` before
composition, following the same source precedence. Qdrant's backend timeout
controls only Qdrant transport; it does not override the embedding timeout.

## Document embedding reuse

Dense and hybrid indexing can reuse document vectors across sync, explicit
rebuilds, and process restarts. Enable the local cache in the configuration
passed to the **indexing** process:

```yaml
retrieval:
  dense:
    enabled: true
    embedding:
      provider: ollama
      model: embeddinggemma
      dimensions: 768
      deployment_identity: "sha256:<64 lowercase hexadecimal digits>"
      document_cache_directory: /var/lib/fetchcore/document-embeddings
      document_cache_max_entries: 8192
  hybrid:
    enabled: true
```

Replace the placeholder with the digest of the deployment that owns the route.
The deployment must pin the model artifact, runtime and vector-affecting
options. For example, a versioned deployment manifest can record the resolved
Ollama model digest, runtime image digest, and generation settings. FetchCore
accepts that digest as an operator attestation. The operator must keep the alias
bound to that deployment during indexing and serving. Set the same
`deployment_identity` on each vector-serving process. Serving can omit all
cache storage settings. The earlier `document_cache_deployment` setting is
accepted as an alias, and supplying both requires identical values.

Solr and OpenSearch store the optional digest in the existing snapshot payload.
Qdrant stores it in the snapshot point payload. The field requires no schema
change and leaves the canonical indexing, projection and serializer fingerprints
intact. Existing snapshots without a digest remain compatible with unpinned
configuration. Switch to a different digest, begin pinning, or remove a pin by
running an explicit rebuild. Plan, status, sync, and dense or hybrid serving
reject an incompatible active snapshot. Automatic reconciliation also requires
explicit rebuild authorization for a deployment mismatch. Upgrade writers and
vector-serving readers before publishing pinned snapshots so each process
enforces this gate. Altering only cache storage settings requires no rebuild.

Leave persistence disabled for mutable routes whose identity cannot be
attested. Built-in LiteLLM and Bifrost routes do not
declare a stable generation fingerprint, so they continue to generate vectors
with persistent reuse unavailable. A custom provider can expose
`document_cache_fingerprint` when it can identify its endpoint, serialization
to the provider, and all vector-affecting parameters.

The key hashes the exact serialized document text, cache contract version,
serializer and projection fingerprints, repository/source scope, provider,
model, deployment, provider fingerprint, and expected vector dimensions.
Changes to revision, timestamps or file checksums only affect reuse when the
serializer changes its output. Query embeddings always use the serving
provider directly. A rebuild still regenerates canonical knowledge and
publishes through the backend's existing snapshot and validation flow. This
also applies to snapshots incompatible with the v30 indexing contract.
Qdrant continues using validated vectors from its active generation during
incremental staging. Its cache lookup runs only for inputs left to generate.

Use an absolute directory outside the indexed workspace, on a local POSIX
filesystem. FetchCore can create the final directory when its parent exists.
The directory must be owned by the indexing user with no group or other
permissions. The SQLite file and its sidecars stay in that directory. The
database holds hashed keys, vectors and integrity checksums. It stores neither
serialized source text nor credentials. Repository ID and source identity
partition lookup keys inside a user's database. Use independent directories
and OS accounts for mutually untrusted indexers.

The defaults are 2,048 entries and a 128 MiB main file. Set
`document_cache_max_entries` to an integer from 1 to 65,536, or
`document_cache_max_mib` to an integer from 1 to 1,024. Both limits apply.
The cache evicts the oldest insertions first under entry or page pressure.
A same-order rebuild with more distinct inputs than the cache can retain may
evict the previous rebuild's cached tail before reading it. Size the database
for the working set when repeated rebuilds matter. Lowering the byte limit
below the size of an existing file bypasses that cache until it is resized or
cleared. SQLite may also use a transient rollback journal. Vectors above 4,096
dimensions bypass persistence. Writers use short
transactions, and a process can regenerate an input while another process is
generating it. Whole-file corruption, lock contention, missing storage or an
unsupported provider bypass persistence and increment
`embedding_cache_unavailable`. Invalid records are regenerated and
replaced when storage is writable. Stop cooperating indexers before removing
the database and its sidecar files to clear the cache. Future indexing then
starts cold, and existing indexes and canonical knowledge remain usable.

The execution report counts each document input exactly once as a generated
vector, a duplicate, a cache hit, or a vector reused from the active Qdrant
generation. Solr and OpenSearch count the inputs their materializers process,
excluding unchanged backend records. `embedding_cache_misses` counts unique
successful lookups without a usable record, including invalid entries.
`embedding_cache_corrupt_entries` and `embedding_cache_incompatible_entries`
explain invalid records. `embedding_cache_unavailable` counts skipped or
failed cache operations. `embedding_cache_evictions` counts committed FIFO
removals. `embedding_cache_lookups_over_capacity` is the number of lookups
above the configured entry limit in one operation. The same input can count
again across batches. `embedding_requests` counts calls to the provider port.
An adapter may split those into HTTP requests and retry them.
`embedding_vectors` is the legacy generated-vector counter.
`embedding_duration_ms`, `embedding_cache_lookup_ms`, and
`embedding_cache_write_ms` report elapsed time at their respective boundaries.
Provider failures surface as indexing failures and contribute no valid records
from the failed batch. See the [controlled comparison](../benchmarks/document-embedding-reuse.md).

## Runtime compatibility

The Ollama embedding request timeout defaults to 30 seconds per attempt and can
be set with `retrieval.dense.embedding.timeout_seconds`. The provider retries
temporary transport failures and recognized transient Ollama HTTP 400 responses
at most twice, after 0.25 and 1 second. Other HTTP errors, invalid responses,
and permanent connection failures are not retried. Transport exhaustion raises
a `KnowledgeSearchError` with the attempt count and a safe cause type and errno.

Historical `FETCHCORE_MCP_*` names remain accepted when the canonical runtime
name is absent. `OLLAMA_URL` is the fallback for `FETCHCORE_OLLAMA_URL`.
`FETCHCORE_MCP_BACKEND_SETTINGS` and `FETCHCORE_MCP_RETRIEVAL` remain JSON
compatibility inputs for existing MCP and dogfood invocations. A present
canonical name takes precedence over its legacy counterpart. The indexing CLI
continues to use `FETCHCORE_INDEX_*` and its controlled JSON settings for the
self-dogfood indexing workflow; this serving runtime file is not required for
benchmark or indexing reproduction.

The built-in backend catalog (`local-semantic`, `solr`, `opensearch`,
`qdrant-vector`) and embedding provider catalog (`ollama`, `litellm`, `bifrost`) stay in code.
LiteLLM and Bifrost share a single OpenAI-compatible embedding adapter, but
are configured independently. See [embedding gateways](embedding-gateways.md).
The operator must explicitly authorize source upload to an external gateway.
Provider and backend factories can be injected for tests or SDK composition;
factory identity mismatches fail explicitly.

`fetchcore config show` displays the resolved operator runtime values rather
than the input YAML or environment. Its source map records `default`,
`config_file`, `environment`, or `explicit` only where the loader can establish
that origin. Secret values such as Qdrant API keys are masked. An optional
`--config <path>` selects the operator file explicitly; no `.fetchcore/*`
repository policy file is searched or treated as runtime configuration.

The repository-scoped CLI `search`, `source`, and `index` commands use this same
resolved runtime boundary for backend, retrieval, and embedding settings. Pass
`fetchcore index --config /absolute/path/config.yaml ...` or use the canonical
runtime environment variables. Repository identity and
source workspace instead come from the canonical repository registry; a
conflicting configured repository or revision fails rather than silently
selecting another binding. These commands never trigger indexing or refresh.


## Operational readiness (issue #134)

`fetchcore doctor --json` reports runtime/configuration and backend probe
health; `fetchcore capabilities --json` advertises capabilities only.
Neither proves that a repository index is current and usable.

`fetchcore readiness --json` composes these observations with a read-only
repository snapshot/index-status check. Results are versioned and separately
report `service`, `schema`, `snapshot`, `currentness`,
`indexing_fingerprint`, `embedding` and `retrieval`. A repository can have
a healthy process with an absent, stale or incompatible snapshot. `unknown`
is never treated as `ready`, including an unbound revision/source identity.
For Solr, `requested_revision` and `indexed_revision` identify a serving
binding mismatch even when fingerprints match. `observations.currentness`
contains the status reason and, when Git can enumerate changes, bounded path
samples and total counts. Sensitive path names are redacted. A same-revision
dirty worktree remains stale because path-pattern exclusion alone cannot prove
that policy and other indexing inputs were unaffected.

For one registered local workspace, use the same operator config and allowed
roots as registered CLI search. This observes the current workspace revision
from the registry-backed binding:

```bash
fetchcore readiness --repo oalangomes/fetchcore --config /absolute/private/runtime.yaml --json
```

The explicit-runtime form `fetchcore readiness --json` uses the repository,
workspace and revision supplied by the operator configuration.

The exit code is 0 **only when all required conditions are proven ready**.
Otherwise the JSON result remains inspectable and exit code is 1; configuration
or connection errors are not silently corrected. For lexical mode no embedding
provider is needed. In explicit dense/hybrid mode, an aligned vector snapshot
and a bounded live embedding probe are required (the probe can take time and
invoke your provider). Run this check on demand rather than on the retrieval hot
path. Alternate backends with unproven indexing fingerprints/currentness
remain `unknown` until #123 provides end-to-end operational contracts.

The optional local Explorer offers `GET /api/readiness?target_id=default`
and an **Inspect index** button. It is intentionally on-demand and observes only
the operator-allowlisted retrieval target. No index mutation or backend
reconfiguration happens on readiness checks. Readiness **does not measure**
Recall@K, retrieval quality or consumer satisfaction.
