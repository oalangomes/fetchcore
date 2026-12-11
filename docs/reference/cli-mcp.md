# CLI and MCP reference

| Entry point | Current operation |
| --- | --- |
| `fetchcore doctor` | Read-only operational checks for the resolved runtime. |
| `fetchcore readiness --repo <repo>` | Inspect retrieval readiness for one registered local workspace. |
| `fetchcore capabilities` | Show typed retrieval, intent-translation, and indexing capabilities. |
| `fetchcore config show` | Show resolved operator runtime configuration and known source layers. |
| `fetchcore repo add <source>` | Materialize and persist a canonical repository registration; repeated add does not refresh. |
| `fetchcore repo list` | Read known registrations in canonical identity order. |
| `fetchcore repo inspect <repo>` | Resolve a canonical identity or unique leaf name and inspect registration facts. |
| `fetchcore index --workspace <path> corpus` | Inspect local canonical safe-scan coverage without registration or a backend. |
| `fetchcore index plan <repo>` | Read-only registered-source planning. |
| `fetchcore index status <repo>` | Observe registered, materialized and indexed revision/currentness. |
| `fetchcore index sync <repo>` | Incremental synchronization or no-op; never implicit rebuild. |
| `fetchcore index rebuild <repo>` | Explicit canonical full indexing and projection replacement. |
| `fetchcore search "<query>" --repo <repo>` | Bounded repository-scoped retrieval through the application service. |
| `fetchcore source <source-ref>` | Bounded, authorized source read from a search result reference. |
| `fetchcore find-symbol <name> --repo <repo>` | Exact declaration lookup by name, qualified name or canonical identity. |
| `fetchcore get-related <identity-or-source-ref> --repo <repo>` | Bounded outgoing structural observations with explicit coverage. |
| `fetchcore analyze-impact --repo <repo> --path <path>` | Possible impact and related test evidence from changed paths, spans, or a commit pair. |
| `fetchcore index graph-rebuild <repo>` | Explicitly build and activate a full graph generation for the current knowledge snapshot. |
| `fetchcore index graph-status <repo>` | Inspect graph readiness and retained generations without mutation. |
| `fetchcore navigate-graph <canonical-symbol-id> --repo <repo>` | Compose a bounded map of resolved relations and evidence, up to three hops. |
| `fetchcore navigate-graph --repo <repo> --method POST --route-path <path>` | Start a bounded map from an exact registered HTTP route. |
| `fetchcore index bootstrap` | Validate the Solr schema contract. |
| `fetchcore index status` | Report snapshot compatibility and repository freshness. |
| `fetchcore index dry-run` | Preview indexing changes without persistent writes. |
| `fetchcore index sync` | Synchronize repository knowledge to Solr. |
| `fetchcore-mcp [--repo <repo>]` | Start the MCP stdio server with an explicit runtime or registered workspace binding. |
| MCP `search` | Bounded repository-scoped `KnowledgeSearchResponse`. |
| MCP `get_source` | Bounded authorized source read. |
| MCP `find_symbol` | Exact canonical symbol lookup with extraction coverage. |
| MCP `get_related` | Directed observed/resolved relationships, without graph inference. |
| MCP `navigate_graph` | Optional bounded structural map from an exact canonical symbol seed. |

All `repo` commands support `--json`; human and JSON output contain the same
registration and materialization facts. Group options `--cache-root` and
repeatable `--allowed-root` precede the subcommand; `add` accepts an optional
`--provider local-workspace|git`. See the [repository registry guide](../guides/repository-registry.md)
for identity, persistence, source safety, output fields, and failure categories.

`search` requires `--repo` and accepts `--limit` (1..100), repeatable
`--knowledge-type`, and `--json`. `source` accepts `--repo` for a relative `source_ref`, optional
`--revision`, `--checksum`, `--line-start`, `--line-end`, `--context-lines`, and `--json`.
Pass the checksum returned by `find_symbol` to `source --checksum` or MCP
`get_source(checksum=...)` to reject source bytes changed since extraction.
Repository path and knowledge-type bindings also constrain source reads; a
symlink cannot escape an authorized path prefix. Materialized navigation rejects
snapshots whose document count or canonical corpus checksum does not match.
`--revision` is a precondition against the revision actually materialized; a
mismatch fails with `source_revision_mismatch` and does not fetch or switch to
the requested revision. A local workspace is never mutated. Git registrations
remain pinned and use a temporary cached worktree without refresh; mutable
local workspaces are only observed at their current revision. Both commands use
the operator runtime configuration from #65 for backend/retrieval composition
and the canonical repository registry from #68 for identity and source
materialization. A conflicting configured repository or revision fails
explicitly. Neither command indexes or synchronizes a repository. Source reads
remain path-safe and bounded by the serving limits. A mutable local workspace
reports its observed current revision; registered Git repositories are read at
their pinned revision through a temporary cached worktree without fetching.

Stdio and readiness accept `--repo` for one registered local workspace without
a sync branch. They accept the same `--config`, `--cache-root` and repeatable
`--allowed-root` options as registered CLI retrieval. In registry-backed stdio,
the selected canonical identity is the entire tool scope. The registry and
allowed roots are revalidated on each call. See the
[installed workspace guide](../guides/developer-local.md#connect-a-stdio-client).

### Source reference identity and line ranges

A readable canonical reference has the form
`repository://<repository>/<encoded-path>[#L<start>[-L<end>]]`. The repository
part matches an authorized binding. A separately supplied repository must
match that binding. Source reads also accept relative references under an
explicit repository or a single application binding. The registry CLI
requires `--repo` for relative references.

The path is relative to the bound workspace. Its components use UTF-8 percent
encoding with literal `/` between components. The reader separates the
fragment before decoding the path once. For example, `docs/a%23b.md` reads
`docs/a#b.md` and `docs/a%2523b.md` reads `docs/a%23b.md`. Use `%25` for a
literal percent, `%20` for a space, and UTF-8 escapes for non-ASCII characters
in canonical references. Readers also accept legacy unescaped spaces and
Unicode. Encoded separators, backslashes, absolute paths, parent segments,
double-encoded traversal, malformed escapes and invalid UTF-8 fail closed.
Resolved paths still have to stay within the bound workspace and path scope.

Fragments accept `#L2` for line 2 and `#L2-L4` for lines 2 through 4,
inclusive. Lines are one-based. A malformed, reversed or out-of-file fragment
fails with `schema_mismatch`. Explicit line arguments can select a window
within the fragment. Without a fragment, the existing bounded default and
explicit line arguments apply. Context can extend the selected window within
the existing context, line and byte limits. Search Lab HTTP defaults to four
context lines. Pass `context_lines: 0` to read the exact span.

Canonical evidence stores the file-level `source_ref` with separate revision,
line bounds, and provenance. Chunk and slice identifiers serve their
respective evidence contracts. Use the file-level reference for source reads.
A revision precondition checks the bound materialization. A checksum
precondition, where exposed, verifies the full file bytes. Evidence
checksums may refer to individual slices. This read-path correction preserves
the stored references and their identities. Existing compatible snapshots can
serve them without reindexing.

### Consume MCP results

When a successful tool result provides both `structuredContent` and a text
block containing the same JSON, render one representation. Prefer the
structured object when the client exposes it and use the text result for
text-only clients. Preserve status, truncation, coverage, provenance, and
the scope of observations when rendering. An error or a result with no
structured object uses the information the tool actually returned.

For deeper access to a selected hit, use `get_source` with its repository,
revision, source reference and bounded coordinates. When supplied, the
source request checksum is the whole-file checksum. A search hit can
carry a distinct slice checksum. The
[evidence payload study](../benchmarks/results/evidence-payload-efficiency.md)
measures the cost of both forms and of bounded follow-up reads.

### Select the F1 search representation

Search returns the complete mapping by default. Select F1 v1 explicitly
when a consumer can read candidate-local observation provenance.

- **CLI.** Run `fetchcore search "runtime configuration" --repo owner/repo
  --response-format f1`. This emits JSON with the F1 envelope at `result`.
  Use `--json` for the complete JSON mapping or omit both options for the
  human-readable output.
- **HTTP.** Send `"response_format": "f1"` alongside the normal intent in
  the Search Lab `POST /api/search` request body.
- **MCP.** Select F1 when the `search` tool advertises `response_format`.
  A structured client can read the F1 object from `structuredContent`.
  The text block carries equivalent JSON for clients that use text.

```json
{"name":"search","arguments":{"query":"runtime configuration","repository":"owner/repo","limit":3,"response_format":"f1"}}
```

F1 v1 is identified by `"format": "F1"`, `"version": 1` and
`"search": true`. The complete response fields are in `payload`.
In `payload.results`, an ordinary object is already in complete form.
A normalized candidate is `[fields, shared_provenance, observations]`.
Read the candidate identity, relations and query matches directly from
`fields`. The observation list keeps its original order and multiplicity.

This excerpt shows one normalized candidate:

```json
[
  {"id":"hit-1","source_ref":"repository://owner/repo/src/config.py"},
  {"source_ref":"repository://owner/repo/src/settings.py","revision":"r1","checksum":"sha256:abc","line_start":12},
  [
    {"category":"identifier","subtype":"symbol","value":"Config"},
    [{"category":"identifier","subtype":"symbol","value":"load_config"},{"line_start":19},["checksum"]]
  ]
]
```

A plain observation object inherits the shared provenance beside it.
For an exception `[body, overrides, drops]`, remove the keys in `drops`
from the shared provenance, then apply `overrides`. In the excerpt,
`Config` is on line 12 and inherits the checksum. `load_config` is on
line 19 with an absent checksum. An override of `null` represents an
explicit null. The shared fields come from the candidate's observations,
so their source, revision or coordinates may differ from the candidate's.
The provenance fields eligible for sharing are `source_ref`, `slice_ref`,
`revision`, `checksum`, `line_start`, `line_end` and `provenance`.
Read any observation directly with the adjacent shared object and its own
exception, if present.

In Python, choose the representation at serialization time:

```python
from fetchcore.serving.search_response import (
    decode_search_response_f1,
    serialize_search_response,
)

complete = service.search(request).to_mapping()
f1 = serialize_search_response(complete, response_format="f1")
assert decode_search_response_f1(f1) == complete
```

The decoder raises `ValueError` for unsupported versions, malformed rows
and invalid or conflicting exceptions. Existing search errors keep their
transport-specific error shape. Coverage, truncation and ambiguity in a
response stay visible in its payload.

Across the ranked captures, the study's aggregate compact UTF-8 JSON
fell from 2,933,265 to 767,179 bytes (73.8%) and from 2,933,263 to
767,177 characters (73.8% rounded). After gzip level 6 the corresponding
body sizes fell from 136,878 to 98,739 bytes (27.9%). These are separate
measures of JSON bytes, decoded character counts and gzip body bytes.
Actual model token use remains unmeasured and depends on what the client
renders. [Offline study](https://github.com/oalangomes/fetchcore/blob/b5d2a0efccbdf004c0c863aca3d2389e41eb7ee9/docs/benchmarks/results/lossless-evidence-normalization.md)

### Open a search result in Bash or a POSIX shell

Run `fetchcore search`, choose a result, and paste its `Open source` command
into Bash or a POSIX shell. Use the same FetchCore environment so that any
environment-based runtime and cache settings still apply. The command carries
the canonical repository, exact `source_ref`, full revision when available,
and usable line bounds. It makes explicit `--config`, `--cache-root`, and
`--allowed-root` paths absolute and pins the search directory as the allowed root
when no root was supplied.

For example, a search for `Repository source retrieval provenance` in
`oalangomes/fetchcore` returned `AGENTS.md:365-397` at
`6b1af8eff057710b755e7793557192dcedf291dd`. Both workflows take two commands.

| Workflow | Manual steps after `search` |
| --- | --- |
| Before | Choose the hit, assemble `source` from its reference, repository, revision, line bounds and runtime flags, then run it. |
| With `Open source` | Choose the hit, then copy and run its command to read lines 365–397. |

A valid start with no usable end requests one line. Without a usable start,
`source` uses the reference fragment or its default bounded window.
A result without a revision supplies
no revision precondition of its own. The follow-up leaves out `--checksum`
because search checksums may describe an evidence slice and `source --checksum`
verifies the whole file. Results without a usable reference display a message
in place of a command. A stale revision or a missing file is reported by
`source` as `source_revision_mismatch` or `source_missing`, respectively.
`search --json` continues to emit the retrieval response.

## Exact structural navigation

`find-symbol` and `get-related` share `--repo`, `--revision`, `--limit` (1..100),
`--config`, `--cache-root`, repeatable `--allowed-root`, and `--json`.
`find-symbol` also accepts `--language`, `--kind`, and exact `--path`.
`get-related` accepts repeatable `--relation-type`, `--direction outgoing|incoming`,
`--depth 1`, and `--require-resolution`. Unsupported directions, depths and
relation types fail explicitly. Supported filters are `calls`, `references`,
`tests`, `imports`, `dependencies`, `extends`, and `implements`.

These commands read the active compatible operational snapshot and bounded
canonical candidates from persisted exact lookup fields. Index explicitly with `fetchcore index rebuild <repo>` or
`fetchcore index sync <repo>` before navigation; an absent or incompatible snapshot
fails without rebuilding during retrieval. The indexer derives the lookup fields
from canonical declarations when publishing a snapshot; navigation checks its
fingerprint and revision, then hydrates only bounded candidates. It does not
parse source files, embed, invoke textual search or require a graph database.
The exact lookup fields are indexed in Solr, OpenSearch and Qdrant. A candidate
budget exhaustion is reported explicitly. Repository path and
knowledge-type binding restrictions apply before navigation; target location
fields outside that scope are withheld. `get_source` checks knowledge-type scope
through an exact `source_ref` lookup. `--revision` is an exact precondition,
never a request to change HEAD.

The SDK exposes `FindSymbolRequest`, `GetRelatedRequest`, and `NavigationResult`
from `fetchcore.application`. Pass these to `find_symbol` / `get_related` on
`RetrievalApplicationService` or `RepositoryRetrievalApplicationService`.
The existing `RepositoryKnowledgeNavigationService` still supports callers
that already hold canonical documents.

Results preserve identity, repository, revision, path/span, checksum and producer
provenance. Overloads and homonyms remain distinct, deterministically ordered
candidates. Select a returned canonical `identity` for symbol-owned relations;
use its `source_ref` for file-owned imports/dependencies. No string-name matching
is used to invent call destinations. Source hydration remains the existing
bounded `source` / `get_source` operation.

Both operations return:

- `results`: at most `limit` typed symbol definitions or directed relations;
- `coverage`: per-capability source counts, producer declarations and
  `supported`, `partial`, `unsupported`, or `unknown` coverage;
- `status`: `success` or `not_found` only under supported coverage; otherwise
  `partial`, `unsupported`, or `unknown`, including for empty results;
- `limit_reached`: the returned count reached the requested bound, so more
  candidates may exist; this is not a claim that an additional candidate exists;
- `scan_complete` and `scan_diagnostics`: canonical scan blockers, including
  budget truncation. An incomplete scan always makes the result partial.

Coverage describes the admitted canonical corpus, not every file in the
repository. Empty scopes are unknown. Missing extraction does not become a
structural `not_found` or trigger textual/dense search. `require_resolution`
reports unavailable cross-file resolution explicitly and does not return
unresolved observations as if resolved. Incoming traversal requires a canonical
symbol identity and includes only edges with a uniquely resolved target. Other
languages and relation families retain their observed or unsupported status.
For Python, direct calls can resolve to a unique earlier same-module function
declaration when the caller's lexical scope and module bindings support it.
Shadowed, rebound, decorated, and forward bindings retain uncertainty. A
snapshot built before this extraction change requires an explicit compatible
rebuild; the Projection v3 and reverse-key formats retain their versions.

## Bounded impact analysis

Use `analyze-impact` (MCP `analyze_impact`) with a repository and either:

- Full Git commit IDs via `--base-revision` and `--revision`. Git selects
  whole affected paths on each side, with distinct old and new paths on rename.
- Repeatable `--path PATH` or `--span PATH FIRST LAST` for current evidence.
  Supply `--before-path` or `--before-span` with a base revision for previous
  evidence. In MCP, `changes` carries `path`, optional inclusive
  `line_start`/`line_end` and optional `side` (`after` by default).

~~~bash
fetchcore analyze-impact --repo owner/repo --span src/service.py 20 25 \
  --relation-type calls --relation-type tests --depth 2 \
  --limit 12 --expansion-budget 16 --json
~~~

The target is the compatible active canonical snapshot. A supplied target
revision is an exact precondition. Git comparison uses local commit objects
and selects paths. Canonical evidence carries the selected snapshot's revision
and checksums. Use explicit spans for line-level selection. Path-only requests
return declaration candidates in the selected path, including enclosing
declarations that overlap a selected span.

`changed_symbols` and `previous_only_symbols` carry declaration provenance.
`direct_relations` includes incoming and outgoing observations.
`possible_impacts` follows resolved incoming edges and records each ordered
path. `related_tests` requires an existing resolved `tests` relation. To include
file-owned observations, request `imports` or `dependencies` explicitly.
Results report per-lookup coverage, unresolved or ambiguous observations,
and truncation. Keep these diagnostics with the evidence. Test paths are
candidates for investigation. The result is bounded possible impact.

The depth range is 1–3. The result cap is 1–100 per relation/path group
and across both symbol groups together. Allocate 1–200 lookups for outgoing
and incoming relations combined. Base and target paths stay within separate
snapshots. A before-only symbol is a declaration seen in the base and absent
from the searchable target snapshot.

SDK callers use `AnalyzeImpactRequest` and `ChangedPath` from
`fetchcore.application`. Supply an authorized retrieval service configured
for the retained base via `analyze_impact(request, base_service=...)`.
Embedded MCP servers can provide that service through `create_mcp_server`
using `impact_base`. With a single active snapshot, the prior evidence gap is
reported as `previous_snapshot_unavailable`. History reads use provided
canonical snapshots. Compatible exact structural adapters serve the analysis
without a GraphProjection generation. [Four-repository qualification](../benchmarks/bounded-impact-analysis.md)

## Optional graph knowledge map

After a compatible SolrCloud knowledge snapshot exists, explicitly run
`fetchcore index graph-rebuild <repo>`. It derives the graph from canonical
knowledge and publishes a separate generation. `graph-status` reports whether
the active graph is still bound to the exact knowledge generation. A later
knowledge-only sync makes graph navigation unavailable until another graph
rebuild; lexical and one-hop retrieval remain available. Neither navigation
nor status rebuilds an index. The graph configset is `fetchcore-graph-v1`.

`navigate-graph` and MCP `navigate_graph` accept an exact
`symbol:v1:sha256:<64 hex>` seed, `repository`, optional exact `target` and
`revision`, direction,
relation-type filters, `depth` (1–3), `max_nodes`, `max_edges`, `max_paths`,
`expansion_budget`, `timeout_seconds` and `max_output_bytes`. The SDK request
is `NavigateGraphRequest`; `RetrievalApplicationService.navigate_graph` returns
`GraphNavigationResult`. Text names must first be resolved by `find_symbol`;
ambiguous names are never selected silently. Each returned path names all of
its individual edge IDs; every edge carries source and target provenance.
The response also contains hydrated entities, inconclusive observations from
the canonical corpus, extraction coverage, examined counts, consumed backend
queries, diagnostics, `target_reached`, and a `success`, `partial`, or
`not_found` status. MCP returns the same object in `structuredContent` and
as compact JSON in the text content for clients that read text. The
`max_output_bytes` limit applies to the map before MCP serialization.
When a target is supplied, paths ending at that canonical
identity show the bounded route; `not_found` is returned only after a complete
bounded scan with no such path.
`fetchcore capabilities` advertises the declared `graph.bounded_navigation`
flag for SolrCloud; `index graph-status` checks live readiness for a repository.

```bash
fetchcore index graph-status owner/repo --json
fetchcore index graph-rebuild owner/repo --json
fetchcore navigate-graph 'symbol:v1:sha256:<64-hex-digits>' --repo owner/repo \
  --revision <indexed-revision> --relation-type calls --depth 3 \
  --max-nodes 30 --max-edges 60 --max-paths 60 --expansion-budget 30 --json
```

For a registered HTTP route, supply `--method` and `--route-path` without a
symbol seed. Optional `--application` (for example `backend/main.py:app`)
and `--route-source-ref` qualify the selection. The SDK accepts
`NavigateGraphRequest(route=RouteSelector(method, path, application, source_ref), ...)`.
MCP and the local Search Lab endpoint `POST /api/graph` accept a nested
`route` object with those same four fields and the existing graph budgets.
An exact path matches its declaration, including parameters and trailing
slash. A collision is reported as `ambiguous_source`. An exhausted lookup
budget returns a partial response without a selected seed.

The map is source-derived static evidence. A call edge does not prove runtime
execution or a complete business flow. The extractor currently supplies
declarations, imports and observed/resolved code relationships; endpoint,
persistence and event-flow links are available only where canonical extraction
provides exact evidence. An unsupported backend, absent graph, stale
generation, changed schema or inconsistent source returns a typed error; it
does not fall back to lexical search. Budget truncation and partial extraction
are explicit. See [GraphProjection v1](../architecture/graph-projection-v1.md)
for publication and recovery details.

Example (after `fetchcore repo add .` and explicit `fetchcore index rebuild <repo>`):

```bash
fetchcore find-symbol 'catalog.Client.Fetch' --repo owner/repo --language go --json
fetchcore get-related 'repository://owner/repo/client.go' --repo owner/repo \
  --relation-type imports --json
fetchcore source 'repository://owner/repo/client.go' --repo owner/repo \
  --revision <returned-revision> --line-start <returned-start> --line-end <returned-end>
```

`doctor`, `capabilities`, and `config show` accept `--json` and an optional
`--config <path>`. Doctor checks resolve the selected backend/provider and use
only available non-mutating probes. Solr schema validation, OpenSearch cluster
health, and Qdrant collection listing are read-only; no command bootstraps,
indexes, refreshes repositories, or persists embeddings. Qdrant's canonical
health probe also executes a transient embedding and validates its vector
shape. Embedding provider resolution is required when dense retrieval is
configured and for Qdrant's implicit dense runtime when retrieval configuration
is absent. A healthy result does not claim schema compatibility where the
selected adapter has no safe schema probe. Doctor exits 1 for failed
operational checks; Click usage errors retain exit code 2.

Capabilities are read from the selected adapter's declarations and the
operational `IndexingCapabilities` boundary. Retrieval support does not imply
operational indexing support: Solr, OpenSearch and Qdrant currently advertise
incremental and rebuild capabilities for registered repositories. `config show`
uses the #65 runtime loader's final resolved values and source tracking; it
masks credentials and does not inspect repository-owned `.fetchcore/*` policy.

The legacy index command takes `--workspace`, required `--repository`, optional `--branch`/`--revision`, `--backend` (currently `solr`), and JSON `--backend-settings`; matching `FETCHCORE_INDEX_*` variables are accepted. MCP runtime settings use [operator configuration](configuration.md). MCP has one authorized repository binding per process today. See the [indexing guide](../guides/self-hosted-indexing.md) and [MCP guide](../guides/mcp.md).

Registered targets use the same `--cache-root` / `--allowed-root` options as
`repo`, plus operational backend settings. Each targeted command accepts `--json`;
without a target, legacy CI commands still always emit their original JSON envelope.
See [repository indexing](../guides/repository-indexing.md) for initial indexing,
compatibility, output, and the distinction between the two sync contracts.

`index corpus --json` reports the effective repository policy, KnowledgePacks,
extractor capabilities, fingerprint, bounded scan audit and source-kind coverage.
`--path <relative-path>` tests one path's admission with the same scanner.
`--proposal <external-yaml>` validates a policy through the canonical loader and
compares observed paths read before and after; it does not edit repository policy.
Path impact is incomplete if either scan truncates and says nothing about future
paths. Exclusions take precedence over includes; basename includes also match
nested files. Retain broad protections when proposing exceptions the current
contract cannot express safely. Non-mapping policy values such as `false`, `0`
and `[]` fail closed rather than becoming defaults; empty/null YAML retains its
existing empty-policy meaning. `--deep` runs canonical
extraction in memory to report document/source coverage and exact-source
duplication diagnostics; it can cost substantially more than a scan and cannot
be combined with `--path` or `--proposal`. None of these modes registers a
repository, writes an index, embeds, or contacts a backend. A safe scan's
eligible/read counts do not prove document extraction or retrieval quality.

## Developer Local federation pilot

The pilot uses registered local SQLite workspaces and their existing runtime profiles. Provide the eligible profiles as operator inputs. Select canonical IDs per request. The caller may use a subset of the eligible IDs.

```bash
fetchcore search-federated "capacity snapshot" --json \
  --cache-root ./registry-cache --allowed-root ./workspaces \
  --profile owner/app ./app-hybrid.yml --profile owner/platform ./platform-lexical.yml \
  --repo owner/app --repo owner/platform
```

Start a separate MCP stdio endpoint for the same pilot with `fetchcore-mcp`, repeated `--federated-profile ID PATH`, and the same `--cache-root` and `--allowed-root` options. The endpoint exposes `search_federated` and `get_source`. Pass `repositories` and `query` to search. The optional `intent` accepts a SearchIntent v2 mapping and takes the place of `query`. The CLI equivalent is `--intent` with the JSON mapping.

The SDK offers `federation_from_profiles(profiles, cache_root=..., allowed_roots=...)`,
`FederatedSearchRequest(repositories, search=SearchRequest(...), budget=FederationBudget(...))`,
and `FederatedRetrievalService.get_source(SourceReadRequest(...))`.

| Budget | Default | Supported |
| --- | ---: | --- |
| Explicit repository selection | Required | 2–4 distinct canonical IDs |
| Candidates per repository | 6 | 1–8 |
| Fusion window | 24 | 1–24, must cover the sum of planned local budgets |
| Returned hits | 10 | 1–12, bounded by the actual window |
| Concurrent repository searches per request | 2 | At most two |

Set the three candidate/result limits through CLI `--local-candidates`, `--fusion-window`, and `--limit`. In MCP they are `local_candidates`, `fusion_window` and `limit`. Each configured profile keeps its own retrieval mode. Internal lexical and dense work is subject to the backend's budgets. Backend candidate counts are reported when available.

The new response schema is version 1. Each hit has identity `[repository, local_candidate_id]`, local rank, global rank, reciprocal rank and a nested SearchResult. Fusion orders by `1 / (60 + local_rank)` descending and breaks ties by canonical repository ID, then candidate ID. Each isolated rank list contributes independent candidates. Duplicate local IDs with matching source identity use the earliest rank and combine observations and query-match evidence. Conflicting identities fail that acquisition. The reciprocal rank is an ordering signal. Local scores retain their original meaning.

Repository diagnostics include `ignored`, `searched`, `empty` or `failed`, observed truncation, candidate counts, snapshot metadata and query-translation observations. A healthy plan with no candidates returns `empty`. A plan with both completed and failed searches returns `partial` with any available hits, including when the completed searches are empty. If all planned searches fail, the SDK raises `KnowledgeSearchError` with category `federation_all_failed` and per-binding diagnostics. CLI reports this as an error with exit code 1. MCP returns a structured tool error. Unauthorized selections fail before searching any repository. There is no federated retry or alternative retrieval mode after a failed binding.

For source reads, pass the hit's repository, `source_ref`, revision, and desired span. Use the full-file checksum in `result.metadata.source_checksum` as the source-read checksum when available. The CLI can reopen the hit using `fetchcore source` and the hit's original repository profile. A reference to one repository cannot be opened through a different binding. [Pilot evidence and reproducibility](../benchmarks/federated-retrieval.md).
