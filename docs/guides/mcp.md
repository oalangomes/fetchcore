# MCP serving

FetchCore exposes repository retrieval to MCP clients through a transport-neutral
application boundary.

```text
MCP client
   ↓
MCPServer adapter
   ↓
application runtime bootstrap (operator config)
   ↓
RetrievalApplicationService
   ↓
RepositoryBinding / authorization scope
   ↓
KnowledgeSearchBackend
   ↓
Solr | OpenSearch | Qdrant | local-semantic
```

The MCP adapter does not call backend APIs directly and does not own AgentsOrch
lifecycle concepts.

## Install

Install the optional `mcp` extra using the [wheel installation guide](developer-local.md#install-a-wheel).

FetchCore targets the current MCP Python SDK v2 line.

## Tools

### `search`

Inputs:

- `query`
- optional `repository`
- `limit` (1..100)
- optional `knowledge_types`
- optional typed `intent` (`SearchIntent` mapping validated by the application boundary)
- optional `response_format` (`full` by default or `f1` v1)

The tool returns the native FetchCore `KnowledgeSearchResponse` mapping,
including source identity, provenance and backend metadata.

### `get_source`

Inputs:

- `source_ref`
- optional `repository`
- optional `revision` (expected materialized revision; mismatch fails without checkout or refresh)
- optional `line_start` / `line_end`
- optional `context_lines`
- optional `checksum` (exact source-byte precondition when known)

The application service resolves the source only inside an authorized
`RepositoryBinding`. Path traversal and resolved-path escape are rejected and
source output is bounded. When supplied, `revision` is a precondition on the
authorized materialization, not an instruction to fetch or check out another
revision; the returned `SourceReadResult.revision` remains the observed revision.

### `find_symbol` and `get_related`

`find_symbol` accepts `name`, optional `repository`, `revision`, `language`,
`kind`, exact `path`, and `limit` (1..100). Names, qualified names and returned
canonical identity keys are exact lookups, not BM25/dense queries.

For a lookup in the repository bound to a single-repository MCP server, omit
`repository` or use its exact canonical ID. An explicit ID outside the binding
returns `unauthorized_repository` before symbol lookup. To inspect another
repository, use an MCP server authorized for that repository.
[Scope replay and capability matrix](../benchmarks/code-intelligence-scope.md)

`get_related` accepts `source` (a returned symbol `identity` or a file
`source_ref`), optional `repository`, `revision`, `relation_types`, `direction`
(`outgoing` or `incoming`), `depth` (only `1`), `limit` (1..100), and
`require_resolution`. Symbol identities select symbol-owned observations;
file source references select imports, dependencies and semantic file relations.
Incoming navigation requires a returned symbol identity and follows only
resolved target identities from the active canonical snapshot.
Use `get_source` with the returned source reference, revision and span to hydrate
the definition safely. An unpinned binding observes the current Git revision
for this source precondition; for non-Git trees it verifies the canonical tree
revision when requested.

Both tools use the active canonical snapshot on a backend with structural lookup.
They report coverage and lookup bounds. Local lexical search and source reads
are available on `local-semantic`. Its dedicated symbol and relation tools
return an explicit unsupported error. See the
[structural navigation reference](../reference/cli-mcp.md#exact-structural-navigation).

## Local stdio server

Register from the workspace and configure the client with this command and arguments:

```bash
fetchcore-mcp --repo owner/project --allowed-root /absolute/path/to/project
```

The workspace must be a registered `local-workspace` without an authorized sync
branch. The server accepts the bound canonical repository or omitted tool
scope. A unique leaf can select the registration at startup. Allowed roots default
to the process working directory, so configure the root explicitly when a client
launches from elsewhere. Use `--cache-root` or `FETCHCORE_REPOSITORY_CACHE` if
registration used a custom cache. The registry is validated on each request.
Optional `--config` selects an operator YAML for Local settings or for a Server
backend. If it supplies a repository or workspace as well, they must agree
with the registration. An explicit runtime revision continues to be a
precondition.

An environment-only command with no `--repo` uses the explicit operator
binding. It accepts the canonical `FETCHCORE_WORKSPACE`,
`FETCHCORE_REPOSITORY` and `FETCHCORE_BACKEND` settings and their older
`FETCHCORE_MCP_*` aliases. Use this path for other authorized materializations,
including [branch-scoped snapshots](repository-indexing.md#synchronize-one-authorized-branch).

## Solr hybrid example

Assuming an already indexed FetchCore-compatible Solr collection:

Create an operator-owned YAML file using the
[runtime configuration guide](runtime-configuration.md), set
`FETCHCORE_CONFIG` to its path, and run `fetchcore-mcp`. The MCP adapter
delegates loading and composition to the application runtime boundary.

## OPERATIONAL loopback Streamable HTTP

The repository includes a single-binding OPERATIONAL MCP and Search Lab
overlay with its own SolrCloud volume and stable index alias. The Lab API and MCP
service load the same runtime file, so they share the repository, pinned
revision, collection and retrieval configuration. The versioned OPERATIONAL
profile is hybrid: lexical BM25 and dense acquisition fuse through RRF using
the configured Ollama embedding model. The Lab web UI
reaches its API through the existing application boundary; MCP clients use the
separate MCP endpoint. The overlay starts its own SolrCloud instance for the
OPERATIONAL projection on loopback port 38983 by default. It does not create
an index collection at startup: the SolrCloud indexer requires an alias, which
is created only by an explicit manual `rebuild` of the operational workflow.
Automatic `sync` requires an already compatible snapshot and fails closed until
that initialization has completed. Once the manual rebuild and serving
reconciliation pass, set the repository Actions variable
`FETCHCORE_OPERATIONAL_MCP_SOLRCLOUD_READY=true` to enable automatic sync after
successful `master` CI. Automatic runs use hybrid mode and do not silently
degrade to lexical if Ollama is unavailable. Until readiness is enabled, the
automatic job is skipped. The operational Compose project contains no Qdrant
or OpenSearch service.
Workspace and runtime configuration mounts are read-only.

To also advance MCP and Search Lab after each successful automatic sync, set
`FETCHCORE_OPERATIONAL_SERVING_AUTO_RECONCILE=true` and provide the repository
Actions variables `FETCHCORE_OPERATIONAL_SOURCE_PATH` and
`FETCHCORE_OPERATIONAL_RUNTIME_CONFIG` as absolute paths on the same persistent
runner host. Keep `FETCHCORE_OPERATIONAL_OLLAMA_URL` configured with a
host-reachable endpoint. The source path must be a clean, durable Git root;
the runtime path must be an operator-owned file outside it. This separate gate
does not apply to manual `plan`, `sync`, or `rebuild` dispatches.
The automatic job checks out the exact current `master` revision, validates the
published hybrid snapshot, builds the API and MCP images from that revision,
then writes the binding and recreates only those two services. It requires API
hybrid readiness at the same revision and the expected MCP tools. If any check
fails, the job fails visibly; index publication is not rolled back.

The default Ollama endpoint is `http://host.docker.internal:11434`; override it
with `FETCHCORE_OPERATIONAL_OLLAMA_URL` when the embedding service uses another
host-reachable URL. For dense or hybrid mode, Ollama must already be running
with `embeddinggemma` and 768-dimensional vectors available. The overlay does
not start Ollama or pull a model.

Initialize the volume and alias deliberately. The workflow starts only the
overlay's SolrCloud service
and uses the same port, `fetchcore-projection-v3` configset, and
`fc-operational-fetchcore-635ab7352c2850f2-cloud` alias as the serving
config. Dispatch `FetchCore operational Solr index` on `master` with
`index_lifecycle=rebuild` and `retrieval_mode=hybrid` for the first snapshot or
to replace an existing lexical snapshot. A lexical-to-hybrid change requires
an explicit rebuild; `sync` cannot silently add embeddings.
The `plan` action is read-only and requires an existing alias; it cannot
initialize a fresh volume. Verify Ollama model and dimensions before rebuilding.
After manual index publication, reconcile the pinned source workspace and
runtime file before starting the MCP service and Lab:

```bash
docker compose -f infra/compose/operational-mcp.yml up -d --build mcp api lab
```

The Lab is available at `http://127.0.0.1:38767`; its API and MCP process use
the same configured application runtime. The MCP endpoint is
`http://127.0.0.1:38766/mcp`. The native `fetchcore.serving.mcp` adapter
registers `search`, `get_source`, `find_symbol`, `get_related` and
`navigate_graph`. Graph navigation requires a compatible active graph generation;
tool registration alone does not make that capability available.
For this overlay's OPERATIONAL Cloud service on port 38983, pin
`FETCHCORE_OPERATIONAL_SOURCE_PATH` to a durable, clean repository clone at
the published snapshot revision. The API and MCP mount it read-only at
`/workspace`; the active development checkout can advance independently.
Set `FETCHCORE_OPERATIONAL_RUNTIME_CONFIG` to the operator-owned serving YAML.
If the embedding provider is unavailable, an explicitly configured lexical
mode can serve the existing Solr snapshot after the reconciliation readiness
checks pass. Dense and hybrid capability are then unavailable; the index and
original hybrid configuration remain intact. See the [local transition report](../operations/local-solrcloud-only-2026-11-21.md)
for the verified binding, smoke results and rollback.
Use `docker compose -f infra/compose/operational-mcp.yml logs mcp` to inspect
MCP startup failures and `docker compose -f infra/compose/operational-mcp.yml logs api lab`
for Lab startup failures. Stop the stack with
`docker compose -f infra/compose/operational-mcp.yml stop mcp api lab`. Before
starting, verify that the workspace HEAD matches `runtime.revision` and that
the configured collection snapshot is ready at the same revision.

### Reconcile after an OPERATIONAL index update

After a manual index update, or when automatic serving reconciliation is not
enabled, run explicit operator reconciliation on the host that owns the
materialized workspace and Compose deployment. It reads the
active Solr snapshot and verifies the workspace HEAD, schema, projection,
indexing and embedding identities, and worktree currentness. A failed check
leaves the serving binding unchanged. Host URLs below are used for validation;
the generated serving config retains the container URLs.

Run the host command in an isolated environment created with the exact release
in [`infra/operational-python-version`](../../infra/operational-python-version).
From the indexed checkout, install the same extraction dependencies as the
writer and the serving images.

```bash
python -m pip install -c infra/operational-extraction-constraints.txt -e ".[mcp,structure]"
python -m pip check
```

After an explicit runtime migration, build the digest-pinned API and MCP images
from that same indexed revision before activating the serving binding.

```bash
docker compose -f infra/compose/operational-mcp.yml build api mcp
```

```bash
export FETCHCORE_OPERATIONAL_RUNTIME_CONFIG="$HOME/.config/fetchcore/operational-mcp.runtime.yml"
mkdir -p "$(dirname "$FETCHCORE_OPERATIONAL_RUNTIME_CONFIG")"
PYTHONPATH=src python -m fetchcore.operational.reconcile \
  --config infra/compose/operational-mcp.runtime.yml \
  --workspace "$FETCHCORE_OPERATIONAL_SOURCE_PATH" \
  --solr-url http://127.0.0.1:38983/solr \
  --ollama-url http://127.0.0.1:11434 \
  --output "$FETCHCORE_OPERATIONAL_RUNTIME_CONFIG" \
  --activate
```

Omit `--activate` for a read-only compatibility check. Keep
`FETCHCORE_OPERATIONAL_RUNTIME_CONFIG` in the operator's Compose environment
for later `docker compose up` commands. With `--activate`, the command first
reads `docker compose config --format json` with the activation environment.
Both `mcp` and `api` must bind the validated host workspace at the runtime's
container workspace path and the generated runtime file at
`/etc/fetchcore/operational-mcp.yml`, read-only. A different checkout, missing
or overlapping mount, or runtime environment override is rejected as
`serving_binding_mismatch` before any runtime file is written or container
is recreated. Use `--compose-file` to select the deployment that mounts the
authorized workspace when working with multiple checkouts.
Overlap checks include `configs` and `secrets`, their default destinations,
and normalized container paths. Mounts outside the workspace and runtime
file remain permitted; malformed mount declarations are rejected.

The command replaces only the
operator-owned runtime file and force-recreates `mcp` and `api` with
`--no-deps`, refreshing Docker Desktop/WSL file bind mounts. It does not
recreate Solr, snapshots or the Lab web container. The Lab proxy uses Docker
DNS with a one-second cache so it can follow the replacement API's address
without a restart. Existing Lab images must be rebuilt once to adopt this
proxy configuration. Schema, snapshot and connectivity failures retain their
observed error categories; an unknown indexed revision is not evidence of a
revision mismatch. A dirty worktree or unknown
change coverage blocks activation. This manual command does not fetch, checkout
or reindex.

For an automatic post-CI sync, the separate `reconcile-serving` job first
requires the index job to succeed. It fetches the current `master` into the
clean, persistent operator source clone and checks out exactly the indexed
commit. It then runs the same reconciliation checks, builds the API/MCP images
from that commit, validates the Compose mounts, recreates only API and MCP, and
probes live API readiness and the MCP tools. Both jobs are serialized for this
workflow.
If the checkout, snapshot, Ollama, mounts, or live serving check fails, the
workflow fails explicitly. Index publication is not rolled back; an operator
must investigate and reconcile the serving binding before relying on MCP/Lab.

## Historical environment contract

- `FETCHCORE_MCP_WORKSPACE`
- `FETCHCORE_MCP_REPOSITORY`
- `FETCHCORE_MCP_BACKEND`
- `FETCHCORE_MCP_REVISION` (optional)
- `FETCHCORE_MCP_BACKEND_SETTINGS` (JSON object)
- `FETCHCORE_MCP_RETRIEVAL` (JSON object, optional)
- `FETCHCORE_MCP_KNOWLEDGE_TYPES` (comma-separated, optional)
- `FETCHCORE_MCP_REPOSITORY_PATHS` (comma-separated, optional)

These names remain compatibility inputs. New deployments should use the
runtime-level names and versioned YAML described in the guide. The historical
JSON-in-ENV fields are retained for existing integrations, including dogfood.

P0 exposes one authorized repository binding per server process. Federated
multi-repository MCP search remains a separate benchmarked capability rather
than being improvised in this serving slice.

## Deferred

- graph-backed `get_related`
- multi-repository result fusion
- standalone authenticated Streamable HTTP deployment (distinct from the local Explorer's loopback HTTP transport)
- organization-level ACL providers
