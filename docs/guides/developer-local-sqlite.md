# Developer Local with SQLite

Select the `sqlite` backend to persist a local repository snapshot and query
it with FTS5/BM25. The index uses the SQLite library bundled with your Python
runtime. The CLI and SDK need the base wheel. Stdio MCP also needs the
`mcp` extra. This profile runs on the local machine with Python and Git for
Git workspaces.

## Install and configure

Install FetchCore using the [wheel](developer-local.md#install-a-wheel) or
[source distribution](developer-local.md#install-from-the-source-distribution).
Run the following from the workspace you want to authorize. Use the canonical
absolute path reported by `pwd -P` when supplying the workspace from another
directory.

```bash
repo_root="$(pwd -P)"
local_state="$(cd "$(mktemp -d)" && pwd -P)"
mkdir -m 700 "$local_state/data"
export FETCHCORE_REPOSITORY_CACHE="$local_state/cache"
export FETCHCORE_CONFIG="$local_state/runtime.yaml"
cat > "$FETCHCORE_CONFIG" <<EOF
version: 1
runtime:
  backend: sqlite
backends:
  sqlite:
    data_dir: "$local_state/data"
EOF

fetchcore doctor --json
fetchcore repo --allowed-root "$repo_root" add "$repo_root" --json
```

SQLite requires the library linked to Python's `sqlite3` module to be at
least **3.35.0**, which introduced `RETURNING` and `AS MATERIALIZED`.
The doctor JSON reports the effective library version in the SQLite
`backend_connectivity` check. You can also check it with
`python -c "import sqlite3; print(sqlite3.sqlite_version)"` using the same
Python that runs FetchCore.

The adapter probes FTS5 creation, insertion, matching and BM25, transactional
WAL, read-only access, materialized ranking, and delta deletion with foreign-key
cascades in a disposable database. An unavailable FTS5 module reports
`fts5_unavailable`. An older or incompatible library reports
`sqlite_runtime_incompatible`. The probe requires a writable system temporary
directory. The configured data directory must also support WAL.

For a long-lived setup, choose a permanent data directory and use the same
registry and config in every client. Use local storage owned by the FetchCore process
account. On POSIX provision the directory with mode `0700`. On Windows use
a private directory with an ACL for that account. Use a real directory
outside the corpus with no symlink or junction components.

## Publish and retrieve evidence

Set `repo_id` to the registration's reported identity. Run the explicit
indexing operations before asking the client to search.

```bash
repo_id="owner/project"
fetchcore index --allowed-root "$repo_root" plan "$repo_id" --json
fetchcore index --allowed-root "$repo_root" rebuild "$repo_id" --json
fetchcore index --allowed-root "$repo_root" status "$repo_id" --json
fetchcore readiness --repo "$repo_id" --allowed-root "$repo_root" --json
fetchcore search "term from your repository" --repo "$repo_id" --allowed-root "$repo_root"
fetchcore search "term from your repository" --repo "$repo_id" --allowed-root "$repo_root" --json --response-format f1
```

For a structural lookup, choose an exact declaration name and use the returned
`identity` to look up its outgoing relations. Use the file-level `source_ref`,
`revision` and file `checksum` from that declaration to reopen its source span.
For a lexical hit, the equivalent file checksum is `metadata.source_checksum`.

```bash
fetchcore find-symbol "$symbol_name" --repo "$repo_id" --allowed-root "$repo_root" --json
fetchcore get-related "$symbol_identity" --repo "$repo_id" --allowed-root "$repo_root" --json
fetchcore source "$source_ref" --repo "$repo_id" --allowed-root "$repo_root" \
  --revision "$revision" --checksum "$checksum" --line-start "$line_start" --line-end "$line_end" --json
```

After changes, run `fetchcore index --allowed-root "$repo_root" sync "$repo_id"`.
A compatible snapshot can publish the delta. Repeating sync on the same corpus
and revision returns `noop`. Readiness checks whether the published corpus
matches the observed source. Search reads the published snapshot, including
after a process restart. A Git HEAD newer than the snapshot requires explicit
sync before registered search. Changes to a dirty file at the same HEAD are
visible in search after sync. Source reads compare the workspace bytes against
the published file checksum even when the caller omits it. Pass the returned
`source_ref`, `revision` and `metadata.source_checksum` to `get_source` for an
evidence-bound read.

### Publication and content identity

| Identity | Meaning |
| --- | --- |
| Repository identity | The registered logical repository, used to scope retrieval and source references. |
| Observed Git HEAD | The commit recorded as the revision observed for the workspace. A clean checkout and an edited workspace can share this revision. |
| Materialized workspace | The authorized files on disk from which FetchCore extracts evidence. Local edits can change those bytes at the same HEAD. |
| `snapshot_generation` | The opaque ID of one successful SQLite publication. Search uses the generation from the same SQLite read transaction as the returned hits. A sync of identical canonical content at the same revision is a no-op and retains the generation. |
| Corpus checksum | The content digest of the indexed document set, used to compare corpus content across observations. |
| Semantic corpus digest | The versioned digest of canonical evidence, including provenance and relationships covered by the semantic digest contract. |
| Source checksum | The SHA-256 of the complete source file bytes observed during indexing. Use this as the checksum precondition for source reads. |
| Document or chunk checksum | The SHA-256 of one canonical document's content, such as an extracted region. It describes the indexed unit. |

The Git revision alone does not authenticate workspace bytes. Compare source
checksums for files, document checksums for indexed content, and
`snapshot_generation` for publications.

| Surface | Before | With publication identity |
| --- | --- | --- |
| SDK search, CLI JSON, MCP full | Snapshot revision, corpus checksum and semantic digest in metadata. Source and document checksums per hit. | Adds `metadata.snapshot_generation` once per response. |
| CLI and MCP F1 search | Compact F1 payload with encoded result rows and normalized observations. | Adds `payload.metadata.snapshot_generation`. The F1 decoder restores the full mapping. |
| CLI text search | Repository in the header and revision per hit. | Prints the generation once above the hits. |
| Index status (also plan and publication receipts) | Revision, content digests and fingerprints in the snapshot mapping. | Adds `snapshot.snapshot_generation` and, for sync or rebuild, `execution.snapshot.snapshot_generation`. |
| Runtime inspection and CLI readiness | Indexed revision, fingerprints and semantic digest. | Adds `observations.snapshot_generation` when a snapshot is reported. The readiness flag still describes the checks. |
| SDK, CLI and MCP `get_source` | Authorized source window and revision, with revision and checksum preconditions. | Adds `snapshot_generation` when the SQLite publication supplies the authorized file checksums and the workspace bytes match. |

The CLI puts these JSON mappings under its usual `result` envelope.
The field is optional. Other adapters may omit it. SQLite already persists the
ID, so existing compatible snapshots expose it without a schema migration,
fingerprint change, or reindex. A targeted probe and the subsequent scoped
acquisition can observe different publications. When both IDs are available
and differ, `metadata.targeted.lookup_snapshot_generation` identifies the
publication behind the probe diagnostics. `metadata.snapshot_generation`
always identifies the results. Source reads open the current workspace and verify its bytes
against the checksum from the authorizing publication and the requested
checksum, if supplied. The ID records that authorization. The API has no
generation precondition or historical-read endpoint.

## Connect MCP and SDK

Use the absolute path returned by `command -v fetchcore-mcp` and configure the
client to use the same registry directory as the CLI. Set
`FETCHCORE_REPOSITORY_CACHE` explicitly in clients launched outside this shell.
Adapt the keys to your client:

```json
{
  "command": "/absolute/path/to/fetchcore-mcp",
  "args": ["--config", "/absolute/state/runtime.yaml", "--repo", "owner/project", "--allowed-root", "/absolute/project"],
  "env": {"FETCHCORE_REPOSITORY_CACHE": "/absolute/state/cache"}
}
```

The bound repository can be omitted from requests. Use `search` with
`response_format: "f1"` for the normalized envelope. `find_symbol` and
`get_related` provide bounded lookup by exact declaration or relation keys.
In Python, use `RepositoryRetrievalApplicationService.from_sources` with the
same config, cache and allowed roots. The existing Explorer HTTP composition
can select an operator-bound SQLite workspace through the runtime config.
It exposes search and source via its existing routes. Use registered index
commands for publication.

## Adopt across existing repositories

1. Inventory the existing checkouts, their authorized roots and the coding agents that will use them. Reuse the installed FetchCore distribution and record its version and build identity. Discover the absolute `fetchcore` and `fetchcore-mcp` executables in that environment. If the MCP dependency is missing, add the `mcp` extra using the same wheel.
2. Set up a persistent local data directory, registry and runtime config shared by the CLI and the MCP clients. Select SQLite with its default lexical mode. Register each checkout separately and use its reported ID for `index plan`, the initial `index rebuild`, `index status` and `readiness`. Keep a healthy compatible SQLite snapshot when one already exists.
3. Bind stdio MCP to each workspace using its repository ID, allowed root and the shared runtime config and registry. In each coding agent, confirm tool discovery, run a scoped `search` and open one result with `get_source` using its revision and checksum. Try `find_symbol` and `get_related` for an exact symbol in a supported language.
4. Run `index sync` after source changes and check readiness before relying on a new snapshot. Verify that a repeated sync with the same revision and content reports `noop`. After manual validation, schedule the same incremental command where regular refresh is needed.
5. During real tasks, record the installed build, repository revision, operation, evidence found and any missing relation, scope or source. Keep examples local. Use recurring cases to prioritize flow mapping, impact analysis and federated retrieval.

## Enable dense or hybrid retrieval

Install the same FetchCore wheel with its `sqlite-vector` extra. For an
installation from PyPI, use `python -m pip install 'fetchcore[sqlite-vector]'`.
For a local wheel, use `python -m pip install 'fetchcore[sqlite-vector] @ file:///absolute/path/fetchcore.whl'`.
The extra pins sqlite-vec 0.1.9. It requires a compatible native wheel and a
Python SQLite build that permits extension loading and supports vector
prefilters. Doctor probes the native library and provider in vector modes.
FTS5/BM25, targeted lookup and structural reads use the base SQLite library.

Add these keys to the existing config to use Ollama embeddinggemma. The
deployment identity is the SHA-256 of the immutable deployment selected by the
operator. Update it whenever the model weights, tag binding or other
vector-affecting deployment settings change. Obtain the actual model digest
from the configured Ollama server's `/api/tags` response. The digest below
identifies the model measured in the qualification.

```yaml
retrieval:
  dense:
    enabled: true
    embedding:
      provider: ollama
      model: embeddinggemma
      dimensions: 768
      deployment_identity: "sha256:85462619ee721b466c5927d109d4cb765861907d5417b9109caebc4e614679f1"
  hybrid:
    enabled: true
    strategy: rrf
embedding:
  ollama:
    url: http://127.0.0.1:11434
```

Enable only `dense` for vector search. Enable `dense` and `hybrid` for
SQLite FTS5 plus exact vector retrieval joined by the existing RRF kernel.
Omitting both selects lexical. An explicit `index rebuild` publishes the
vector projection for a new or existing lexical index. Search, doctor,
readiness and sync leave a missing or incompatible projection pending that
rebuild. An implementation, serializer, model or deployment change that
invalidates the fingerprint follows the same process. A compatible sync
reuses unchanged document embeddings automatically. The existing
`document_cache_directory` setting also permits private content-addressed
reuse from a compatible cache.

The vector path supports up to 80 returned results. It filters by the
authorized repository paths and knowledge types before the exact KNN cutoff.
At equal distance it orders by canonical document ID. The adapter expands just
far enough to include the boundary tie and rejects a tie that exceeds 4,096
candidates. Required structured intent unsupported by the vector channel is
rejected explicitly. Exact targeted hits continue through the existing lookup
path.

The loader resolves only the pinned wheel's native library and disables
extension loading on the connection immediately afterward. Vector, lexical and
canonical changes commit in one WAL transaction when publishing with vector
retrieval enabled. A publication performed in lexical mode advances the
lexical generation independently. Any prior vector projection then requires an
explicit vector rebuild before serving. Keep earlier backups for recovery.

## Query and storage contract

- FTS5 ranks lexical results by BM25 with document identity as the tie-break.
  Canonical query text is tokenized into literal alternatives. Flat terms are
  literal phrases. Declared `Term` nodes match content phrases. Declared
  `AllOf`, `AnyOf` and anchors keep their per-record constraints. Expansions
  can affect lexical ranking. Unconsumed hints and typed signals are reported
  in intent diagnostics.
- SQLite handles targeted path and source references through the existing
  exact-unique policy. Direct identifier, qualified symbol and route anchors
  use indexed exact keys. See [dense and hybrid](#enable-dense-or-hybrid-retrieval)
  for the optional modes. LTR, reranking and graph navigation remain unavailable
  for SQLite.
- The adapter uses one `.sqlite3` file per repository with SQLite-managed
  WAL and shared memory sidecars. On an incompatible schema, keep the
  previous data and use a compatible runtime or explicitly rebuild into
  a fresh data directory. An incompatible producer or projection fingerprint
  can be replaced with an explicit rebuild on a compatible database.

See [ADR-0009](../adr/ADR-0009-embedded-sqlite-knowledge-storage.md) for the
publication model and [runtime configuration](runtime-configuration.md)
for operator precedence.

See the [frozen SQLite Vector v2 baseline](../../benchmarks/sqlite-vector-feasibility/product-baseline.md)
for executed platforms and retrieval measurements.
