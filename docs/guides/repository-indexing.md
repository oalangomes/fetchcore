# Index registered repositories

Register once, then address the same canonical identity or unambiguous leaf name:

```bash
fetchcore repo add .
fetchcore index plan fetchcore --json
fetchcore index status fetchcore --json
fetchcore index rebuild fetchcore --json
fetchcore index sync fetchcore --json
```

`plan` reports `initial` when no snapshot exists. Choose `rebuild` to create the
first index. `sync` requires an existing compatible index; absence returns
`snapshot_missing`. An incompatible index returns `rebuild_required`. Neither
case silently invokes rebuild. `rebuild` uses canonical full indexing and the
adapter's validated projection replacement path. Solr does not create a collection
or repair an incompatible live schema. OpenSearch creates a new index generation
only for an explicit rebuild, then promotes its repository alias after validation.
Qdrant creates a versioned collection for an explicit rebuild and promotes its
repository alias only after the staged point corpus and snapshot have been
validated. Prior generations remain available for operator rollback.
Provision the backend service with the [runtime setup](self-hosted-indexing.md).

## Missing or incompatible snapshot runbook

Recovery uses the existing registered lifecycle. Keep the same authorized
repository, materialization, backend settings and retrieval profile throughout
inspection and execution. A reachable endpoint, an existing core/alias name, or
`mode: rebuild_required` does not authorize replacement or provisioning.

### Inspect without writing

After registration, inspect the exact canonical repository identity:

```bash
fetchcore index --config /etc/fetchcore/runtime.yaml status owner/project --json
fetchcore index --config /etc/fetchcore/runtime.yaml plan owner/project --json
```

Both commands are read-only: no backend mutations, snapshot updates, embeddings
or provisioning. `plan` can extract canonical knowledge in memory to calculate
`planned_mutations`. An incompatible snapshot or schema stops that preview;
an omitted preview means unmeasured, not zero. With an absent snapshot, prior
document and deletion counts remain unknown because orphan records may exist.

Read `mode`, `currentness`, `reason`, `schema_compatible`,
`projection_compatible`, `target_revision` and `indexed_revision` together:

| Observation | Meaning and operator decision |
| --- | --- |
| `initial`, `absent`, `snapshot_missing` | No active snapshot. Inspect resource binding and the initial mutation preview before authorizing the first rebuild. OpenSearch/Qdrant can report `index_missing` when the repository alias/resource is absent. |
| `rebuild_required`, `indexing_contract_changed` | The persisted indexing fingerprint differs from the current canonical indexing contract. Inspect the policy/extractor change, then decide whether to authorize replacement. |
| `rebuild_required`, `schema_mismatch`, `schema_compatible: false` | Live schema validation failed. Stop all writes, including rebuild. Correct the schema through a separately authorized maintenance procedure, then repeat inspection and require successful validation. |
| `rebuild_required`, `schema_mismatch`, `projection_compatible: false`, `schema_compatible: true` | The live schema validates but the persisted projection contract differs. Inspect fingerprints before deciding on an explicit rebuild. |
| `response_parsing_failure` or `index_stale` | The snapshot is invalid or not in the recognized ready state. Investigate before authorizing recovery; rebuild can still fail closed if ownership or recovery state cannot be validated. |
| `incremental` with `stale` or `unknown` currentness | Revision/worktree changes or insufficient freshness evidence. Inspect discovery and the delta preview; a compatible snapshot can use explicit `sync`. This alone does not require rebuild. |
| Collision, unknown binding, or transport error | Stop. Resolve identity, ownership or access independently; do not reinterpret the failure as an absent snapshot. |

`indexing_fingerprint` and `projection_fingerprint` are the **expected** current
contracts. `snapshot_indexing_fingerprint` and `snapshot_projection_fingerprint`
are the **observed** persisted values when available; `null` means unavailable
or unreadable, never a match. Projection errors can expose the observed projection
fingerprint even when the snapshot cannot be accepted. Diagnostics expose these
selected facts rather than raw backend responses or canonical document content.
Keep configuration credentials out of captured operator evidence.

These two observed-fingerprint fields are additive diagnostics; persisted
snapshot/projection versions and fingerprints are unchanged. For Solr/OpenSearch,
duplicate-snapshot errors now use `repository_resource_collision` rather than
`snapshot_missing`, so callers must stop instead of treating ambiguity as absence.

### Decide and execute explicitly

Before replacement, verify the configured resource's repository binding and
operator authorization. Dedicated Solr runtime preflight uses
`reuse_only` and `create_if_missing: false`; foreign or unbound records fail with
`repository_resource_collision`, and uncertain counts fail with
`repository_binding_unknown`. Solr/OpenSearch duplicate repository snapshots
also fail with `repository_resource_collision`, including on explicit rebuild.
OpenSearch/Qdrant retain their adapter ownership checks. Stop on ambiguity;
neither a resource name nor connectivity proves ownership or permission.

`sync` requires a compatible existing snapshot. It returns the typed error
`snapshot_missing` for absence or `rebuild_required` for incompatibility and
performs no writes in either case. Never catch these errors to launch rebuild
automatically. `schema_compatible: false` also blocks explicit rebuild with
`schema_mismatch`; rebuild is not a schema repair command.

Only after inspection, schema validation and explicit operator authorization,
execute replacement as a separate action:

```bash
fetchcore index --config /etc/fetchcore/runtime.yaml rebuild owner/project --json
```

The three OPERATIONAL GitHub Actions workflows expose the same explicit action
through `index_lifecycle: rebuild` after a separate `plan` run. Follow
[manual operational recovery](self-hosted-indexing.md#manual-operational-recovery)
to inspect the evidence and authorize the selected backend's workflow.

This action uses the existing adapter replacement path; it does not bypass
ownership, corrupt-state, completeness or compatibility guards. Provisioning or
schema maintenance requires separate authorization. A failed rebuild is a stop
condition to investigate, not permission to clear or repurpose a resource.

### Verify the persisted result

Run `status` again with the same configuration and repository. Require
`currentness: current`, matching `target_revision` / `indexed_revision`, and
matching expected/observed indexing and projection fingerprints. Compare these
with `execution.snapshot` from rebuild. A matching revision alone does not prove
currentness for a dirty workspace; investigate `unknown` or pending changes.
Use `plan` to confirm the next action is `noop` when applicable. Retrieval-mode
readiness and serving revision reconciliation remain separate checks in the
[operational guide](self-hosted-indexing.md).

### Migrate to a Python extraction policy

Indexing contract v31 adds the native Python producer identity. A v30 snapshot
or a v31 snapshot from a different Python release needs explicit rebuild.
Compare `extraction_runtime` from index status/plan and the last successful
build or sync. A status report identifies the process performing the inspection.
Keep the successful write report to diagnose the producer of a persisted generation.
Match the writer, graph publisher and readiness runtime releases before cutover.
[Python extraction identity](../adr/ADR-0008-python-extraction-identity.md)

For OPERATIONAL, use the CPython release in
[`infra/operational-python-version`](../../infra/operational-python-version)
with `fetchcore[mcp,structure]` and the
[shared extraction constraints](../../infra/operational-extraction-constraints.txt).
The writer, graph step and reconciler use that exact release on the runner.
The [operational Compose file](../../infra/compose/operational-mcp.yml) pins
the matching Docker image by digest for API and MCP. See the
[runtime qualification](../benchmarks/python-extraction-identity.md#operational-runtime-qualification)
for the measured producer comparison.

1. Capture the active repository and revision, Knowledge generation, Graph
   generation and manifest when enabled, fingerprints, corpus checksum and
   Semantic Corpus Digest. Retain the old writer and serving artifacts and
   their bound revision for rollback.
2. Use the candidate in the existing read-only plan and verify
   `rebuild_required` / `indexing_contract_changed`. Validate the selected
   backend schema and qualify the candidate producer and dependencies against
   an isolated rebuild.
3. After authorization, use explicit `index rebuild` on the selected repository.
   Check the new Knowledge generation, digest, current revision and readiness
   before serving activation. If graph serving is configured, run the explicit
   `index graph-rebuild` for the same active Knowledge generation and verify
   its manifest and navigation. The OPERATIONAL workflow's explicit
   `rebuild` dispatch already runs `graph-rebuild` and `graph-status` in the
   same writer job after Knowledge readiness. Inspect both graph reports in
   the indexing artifact before serving reconciliation.
4. For rollback, restore the previously verified Knowledge and Graph pair
   and the matching runtime and source binding as one maintenance operation.
   Recheck readiness and graph binding. During an incomplete cutover or restore,
   mismatched generations fail graph compatibility.

An existing configured document embedding cache may reuse inputs when its
source scope, serialized text, serializer/projection, deployment and provider
identities all match. Preserve those checks and plan capacity for cold misses.

## Configuration and compatibility

Group options precede the subcommand:

```bash
fetchcore index --cache-root /srv/fetchcore-cache --allowed-root /srv/repos \
  --config /etc/fetchcore/runtime.yaml \
  --backend solr \
  --backend-settings '{"url":"http://127.0.0.1:8983/solr","collection":"repo-knowledge"}' \
  plan owner/project --json
```

Cache precedence and local source authorization are identical to
[repo inspect](repository-registry.md). Backend settings retain
`FETCHCORE_INDEX_BACKEND` and `FETCHCORE_INDEX_BACKEND_SETTINGS` support. Solr and
OpenSearch and Qdrant support the registered operational lifecycle through the
shared operational driver. Qdrant requires an explicit positive
`vector_dimensions` setting for operational indexing; the configured value must
match both the collection schema and the Ollama provider output.

For OpenSearch, pass the endpoint and index namespace explicitly:

```bash
fetchcore index --backend opensearch \
  --backend-settings '{"url":"http://127.0.0.1:9200","index":"fetchcore-knowledge"}' \
  plan owner/project --json
```

`bootstrap` is a read-only check of the bound alias and Projection v3 mapping.
A missing alias returns `index_missing`; `plan` reports `initial`. Explicit
`rebuild` creates a fresh generation and atomically moves the alias. The prior
generation remains available for operator rollback. A failed write before
promotion leaves the prior generation active; an ambiguous promotion keeps
staging for inspection.

OpenSearch `sync` applies a canonical document delta to a staged generation and
promotes the alias after checking its snapshot, document count, and corpus
checksum. Unchanged documents are not re-embedded or sent by FetchCore. OpenSearch
copies the active generation inside the server, so storage writes and temporary
disk use scale with the existing corpus on each sync. `backend_writes` includes
that copy, changed documents, and the snapshot. A per-repository writer lock is
an index named `<repository-alias>-write-lock`. A failed process may leave it
behind. Inspect its mapping `_meta.fetchcore_lock_token` and the active alias
before any manual recovery. `plan` and `status` never acquire the lock or write.
The [2026-10-17 operational preflight](../benchmarks/results/opensearch-operational-preflight-2026-10-17.md)
records the verified Ollama route, explicit initial OpenSearch rebuild, and
post-rebuild operational checks. It is not a comparative quality benchmark.

Qdrant `sync` uses the same explicit full-scan fallback policy for unsafe or
unavailable Git deltas, but never turns that scan into a projection rebuild.
It stages a new generation, copies existing vectors without re-embedding
unchanged documents, applies stable-ID upserts/deletes, verifies document count
and corpus checksum, then promotes the alias. Dense and hybrid searches pin the
concrete generation selected by the snapshot, so in-flight reads remain on the
old immutable generation across promotion. Previous generations are retained;
orphan cleanup is a separate, explicit maintenance operation. `sync` on an
absent or incompatible snapshot fails and requires an explicit rebuild.

Qdrant serializes rebuild/sync writers with a repository-scoped lock collection
in Qdrant, shared across processes and hosts using the same endpoint. A competing
writer receives `concurrent_write`. If a process terminates before releasing its
lock, FetchCore fails closed and reports the lock collection for operator
inspection; it does not automatically delete a possibly live lock. No-op avoids
the writer lock and performs no point, snapshot, collection, or embedding writes.
Qdrant retrieval capabilities remain dense and hybrid; targeted/exact lookup is
not advertised by this backend.
The [2026-10-18 Qdrant operational acceptance](../benchmarks/results/qdrant-operational-acceptance-2026-10-18.md)
records a real OPERATIONAL rebuild, same-revision no-op, committed Git delta
with add/update/delete/rename, dense/hybrid search, source retrieval, and P0
generation/lock checks. It is a lifecycle gate, not a ranking-quality benchmark.

Lexical indexing is the default and never resolves or calls an embedding
provider. Dense and hybrid indexing are explicit opt-ins through the shared
operator runtime contract. The same `provider`, `model`, `dimensions`, and
serializer/projection identity are used later for query embedding. For the
current Solr and OpenSearch vector schemas, `dimensions` must be `768`; a different configured or
observed dimension fails with `schema_mismatch`.

Enabling dense/hybrid over an existing lexical snapshot yields
`rebuild_required`. Run `fetchcore index ... rebuild` explicitly; `sync` never
silently vectorizes the existing corpus. Provider/model/dimension or serializer
identity changes have the same explicit rebuild requirement.

Repository-owned `.fetchcore/indexing.yaml` can bound Markdown units independently
of code and configuration chunks:

```yaml
version: 1
chunking:
  max_lines: 160
  overlap_lines: 20
  markdown_max_chars: 48000
```

The Markdown character limit and section-unit contract participate in the
indexing fingerprint. Updating either may produce `rebuild_required`; review the
plan and use the explicit rebuild operation rather than treating `sync` as a
migration.

The #60 commands remain compatible:

```bash
fetchcore index --workspace . --repository owner/project --revision COMMIT status
fetchcore index --workspace . --repository owner/project --revision COMMIT dry-run
fetchcore index --workspace . --repository owner/project --revision COMMIT sync
fetchcore index --workspace . --repository owner/project bootstrap
```

Solr commands retain their original JSON envelope and legacy initial/recovery
rebuild behavior. OpenSearch legacy `bootstrap` validates its existing alias;
its `sync` requires a compatible snapshot. Their environment variables still work. Explicit legacy
`--workspace` and `--repository` cannot be combined with a registered positional
target. `--branch` and `--revision` are available for an authorized sync branch.
Legacy identity environment variables are ignored
when a positional target is supplied; the registry/provider binding supplies all
identity information. No second repository catalog is introduced.

## Observation, plan, and execution

`RepositoryIndexApplicationService` resolves through
`RepositoryApplicationService.inspect()` → `RegisteredRepository.source_request()`
→ canonical provider → existing runtime. The CLI only routes and renders.

Without branch opt-in, local workspaces re-observe branch/HEAD on every operation. Git registrations
remain pinned to the registered revision; they materialize a temporary worktree
from the existing validated mirror with `refresh=False`, without fetch, clone,
registry updates, or repair. Normal context cleanup removes that worktree, including
on operation failures. Missing source/mirror fails explicitly. Repository identity,
branch, revision and source reference are passed to the canonical indexer; the
temporary directory is never used as repository identity.

`plan` and `status` make no persistent backend or registry writes. Planning never
calls sync, rebuild, snapshot updates, embeddings, or collection provisioning.
An authorized branch refreshes only that ref in the owned Git cache. Planning
uses the existing canonical scanner/delta preview and may read persisted documents.
Plans do not reserve a revision or lock the backend. Serialize all writers sharing
a collection: the existing Solr commit/rollback scope is collection-wide, including
when writers target different repositories. Execution rechecks snapshot
compatibility and disables the synchronizer's implicit rebuild policy.

`status` reports `current`, `stale`, `absent`, `incompatible`, or `unknown`.
With a bound source revision, `index status`, `index plan`, and `index sync` use
canonical comparison to establish a no-op in Solr, OpenSearch and Qdrant. Snapshot
compatibility, matching repository/branch/revision and complete acquisition are
required. If a sync observed dirty files, restoring those files at the same HEAD
can require a new publication. An incomplete scan reports `unsafe_snapshot` and
sync refuses publication. An unbound requested revision leaves status unknown.
Runtime readiness still checks service and snapshot compatibility separately from
the workspace comparison in explicit index status.

## Synchronize one authorized branch

Authorize a branch once with `repo add --branch`. The source can be a registered
local Git workspace or a Git remote. The option records one allowed sync branch;
its historical registration revision remains visible separately. The existing
index commands then fetch that exact branch into the owned cache and materialize
an isolated checkout of its observed commit. The developer's checkout and dirty
files stay intact. The commands use the registered identity, backend and
operator configuration.

```bash
fetchcore repo --allowed-root /path/to/projects add /path/to/projects/widgets --branch knowledge --json
# Use the identity returned by add.
fetchcore index --config "$CONFIG" --allowed-root /path/to/projects --branch knowledge plan acme/widgets --json
# Set SHA to result.target_revision from the plan.
fetchcore index --config "$CONFIG" --allowed-root /path/to/projects --branch knowledge --revision "$SHA" sync acme/widgets --json
fetchcore index --config "$CONFIG" --allowed-root /path/to/projects status acme/widgets --json
```

The plan reports `selected_ref` and `target_revision`. The optional SHA pin
blocks sync with `branch_revision_changed` if the branch moved between plan
and sync. Once acquired, the operation uses the pinned checkout throughout
publication, even if the source ref advances meanwhile. A commit that cannot
be proven to descend from the active revision requires an explicit rebuild,
including a force-push to divergent or earlier history. A different branch
requires a separate explicit rebuild decision. There is one active snapshot
per repository in each configured backend resource.

For `rebuild_required`, correct the diagnosed ownership or compatibility issue
before running `index ... --revision "$SHA" rebuild acme/widgets` explicitly.
SolrCloud needs an operator-provisioned alias before its first rebuild.
Compatibility includes the indexing and projection fingerprints, vector
deployment, serializer and dimensions. Incomplete source acquisition blocks
publication. The scoped flow supports plan, status, sync and explicit rebuild.

Read `published_revision` on a successful sync. When a new commit contributes
no changed knowledge, `reason: revision_advanced` records a snapshot publication
with zero canonical document mutations and zero new embeddings. SolrCloud can
copy existing records into the staged generation for that publication. A second
sync of the same commit and corpus returns `noop` without staging another
generation. Source admission and safety checks can still run on revision-only
updates. Writers retain the backend's existing publication and rollback
controls. Standalone Solr scoped writes also reuse the local reconciliation lock.
Serialize writers outside that lock that share the standalone collection.

For registered CLI search and source, set `runtime.revision` in the serving
YAML to the published SHA. `runtime.branch` can repeat the authorized branch
for an explicit check. The CLI uses the cached commit without a network fetch.
The published commit must remain available in the Git cache for this path.
For `readiness` or a separately configured API/MCP process, set
`runtime.workspace` to a clean, operator-owned checkout of that same SHA and
set `runtime.repository`, `runtime.branch` and `runtime.revision`.
The active snapshot must match the serving branch and revision. A separate
checkout can be a manual clone of the source. Update its binding only after
publication succeeds.

```bash
fetchcore readiness --config "$SERVING_CONFIG" --json
fetchcore search 'target symbol' --repo acme/widgets --config "$SERVING_CONFIG" --allowed-root /path/to/projects --json
fetchcore source "$SOURCE_REF" --repo acme/widgets --config "$SERVING_CONFIG" --allowed-root /path/to/projects --revision "$SHA" --checksum "$SOURCE_CHECKSUM" --json
```

Use the returned source reference, revision, and source checksum. A manually
provisioned lexical Solr resource needs Git and FetchCore with neither Docker
nor an embedding provider as a runtime dependency. The CLI is the trigger.
If an operator invokes it externally, remove that invocation to stop the
trigger. Serving startup performs no indexing. See [Developer Local](developer-local.md)
for the installed runtime and [repository registry](repository-registry.md)
for source authorization.

### Branch sync audit

Baseline `60daee9d847183d5d40e08b31830ddd87d5a14a1` already included the #41
canonical delta, #37 document embedding reuse, and the Developer Local
installation and serving gates from #209, #210, and #213.

| Capability at baseline | Status | Scope of the change |
| --- | --- | --- |
| Registry and source authorization | IMPLEMENTED | Record one optional authorized sync branch. |
| Branch selection | PARTIAL | Accept a selected branch instead of relying on registration-time observation. |
| Immutable commit resolution | IMPLEMENTED | Resolve the exact refreshed ref once and allow a plan-to-sync SHA pin. |
| Isolated materialization | IMPLEMENTED | Reuse detached checkout and cleanup for the refreshed branch. |
| Incremental indexing | IMPLEMENTED | Keep the existing Git and canonical delta, including revision-only updates. |
| Publication and readiness | IMPLEMENTED | Check branch compatibility before publication and in serving readiness. |
| Writer serialization | IMPLEMENTED | Retain generation locks and reuse local reconciliation locking for scoped standalone writes. |
| Local branch trigger | MISSING | Use the existing explicit CLI operations with branch authorization. |
| Serving revision binding | PARTIAL | Bind serving to both the published commit and authorized branch. |

The [SolrCloud lifecycle test](../../tests/integration/test_solrcloud_operational_lifecycle.py)
contains the disposable branch fixture. Point `FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL`
at a test cluster with the FetchCore Projection v3 configset and run
`pytest tests/integration/test_solrcloud_operational_lifecycle.py -k live_authorized_branch_sync -s`.
It uses an instrumented provider, a source checkout on another branch with
uncommitted changes, and an isolated writer. The case covers publication,
serving and source provenance, provider failure, an incompatible deployment,
a competing writer, a ref advance during sync, a revision-only publication
and a true no-op.

In the isolated SolrCloud run, `refs/heads/knowledge` published
`0ba70ec624af6080c5daa4ee797753c1159c458e` → `a2e2a63e2900b17620050e81bbdfdb295d180fa7`
→ `83321c485bb89b451df69962d866b68b079d5bb9`.

| Sync | Files extracted | Document upserts / deletes | Embeddings generated / reused from cache | Git discovery / persistence / generation copy |
| --- | ---: | ---: | ---: | ---: |
| Source change | 1 | 1 / 0 | 1 / 0 | 16 / 306 / 118 ms |
| Revision-only change | 0 | 0 / 0 | 0 / 0 | 24 / 191 / 166 ms |
| Repeat | — | 0 / 0 | 0 / 0 | 15 / 0 / — ms |

The provider was instrumented in process and made no HTTP requests. The stage
timings describe this fixture, including SolrCloud staging work where applicable.

`plan` modes are `initial`, `incremental`, `noop`, and `rebuild_required`. A full
canonical **scan** may be necessary for document changes or unavailable Git history;
it remains distinct from full projection **replacement**. The existing runtime
reports that discovery reason and applies a canonical document diff. A no-op sync
leaves knowledge and snapshot records untouched.

### Canonical text deltas

The generic Git delta uses the configured indexer and scans the current text
corpus with the same path admission, sanitization and byte/file limits as a
rebuild. It reuses prior chunks when the exact repository-relative path is still
admitted and its raw source checksum matches. Editing a root `README.md` leaves
the chunks and observation provenance of an unchanged `docs/README.md` intact.
The import-bound resolver recomputes relations over the assembled corpus before
the canonical diff. An incomplete acquisition blocks publication.

An enabled binary document policy or an extension with corpus-wide dependencies
uses the full indexing pipeline. Standalone OpenAPI/Swagger retains its bounded
source-local optimization. Incompatible Git history also uses a full scan.
### Migrate a snapshot to indexing contract v30

1. Run `fetchcore index plan <repo>` against the intended backend, source and revision.
   An older indexing fingerprint reports `rebuild_required` with reason
   `indexing_contract_changed`. A normal sync refuses that transition.
2. Run `fetchcore index rebuild <repo>` after authorizing that target. Managed
   backends validate a separate generation before activating it. Use a disposable
   repository binding and collection for rehearsals.
3. Check `fetchcore readiness --json` with the same serving configuration. Confirm
   the expected indexing fingerprint and revision, then verify a search or a
   structural lookup through the serving interface.
4. If GraphProjection is enabled, publish it for the new active knowledge generation
   and check graph status. The previous graph binding becomes unavailable after
   knowledge promotion while lexical retrieval continues through the knowledge alias.

Lexical rebuilds use no embedding provider. An explicit vector rebuild regenerates
vectors through the configured provider. The existing Qdrant reconciliation path
can retain proven compatible vectors while rewriting derived payloads. Cache reuse
across rebuilds by serialized input remains tracked in #37. Document IDs and the
Projection v3 schema retain their definitions. [Equivalence and measurements](../benchmarks/incremental-canonical-m2-m3.md)

A historical read-only reproduction of the failed
[OPERATIONAL Qdrant run](https://github.com/oalangomes/fetchcore/actions/runs/40044231851)
used source revision `d5ac384bed6a4478c89002cd318c5ee918376bea` and the compatible
5,188-document snapshot at `487cbb5bdac3d4e5dcb1c8797dee7fe13606ea0c`.
The only experimental change was bounding delta extraction to exact paths.
The original delta produced 5,341 documents with 5,229 unique IDs and failed
`unsafe_snapshot`. The corrected delta produces 5,229 unique documents
(41 added, 81 updated, 5,107 unchanged, none removed); its corpus checksum matches
a full canonical scan of the same revision. The reproduction made zero backend
writes and zero embedding requests. It establishes corpus equivalence, not a
retrieval-quality or latency improvement. The persistent snapshot was preserved;
the normal incremental lifecycle can be retried after deploying the correction.

## Output

Targeted commands support human output or `--json`, representing identical facts:

```json
{"operation":"plan","status":"succeeded","result":{}}
```

The result contains `repository`, `provider`, `source`, `source_ref`, `branch`,
`registered_revision`, `target_revision`, `indexed_revision`, `mode`, `currentness`,
`reason`, `incremental_possible`, `schema_compatible`, `projection_compatible`,
`indexing_fingerprint`, and `projection_fingerprint`. Null means unavailable, not
compatible/current. Incompatibility can prevent decoding the indexed revision.
`projection_compatible` concerns persisted projection serialization; an indexing
policy or embedding identity mismatch is separately exposed by `reason`.

Compatible plans also include the existing `planned_mutations`, `discovery`, and
available `indexing_telemetry` (scan/chunk counts). The optional
`discovery.discovery_duration_ms` measures the complete Git change-detection step;
`discovery.git_diff_duration_ms` measures the accumulated execution/parsing time of
the committed-revision and working-tree `git diff` commands. Both use a monotonic
clock, are measured in milliseconds, and are exposed in `plan`, `status`, and
`sync` discovery observations. The `git_diff` field is omitted if no successful
Git delta could be established (including full-scan fallback); an absent field is
**unmeasured**, not zero. These numbers are not total plan/sync durations, and
they do not include canonical document comparison, materialization, or persistence.
Solr, OpenSearch and Qdrant use the same backend-neutral `IndexStageTelemetry`
contract. The optional `stage_timings_ms` fields appear in registered
`plan.stage_timings_ms` and `sync/rebuild.execution.stage_timings_ms`:

- `snapshot_load_ms`: successful snapshot read during the operation's observation;
- `previous_documents_load_ms`: reading and decoding the previous canonical
  documents (OpenSearch/Qdrant also include snapshot-corpus validation);
- `canonical_delta_index_ms`: incremental canonical delta/full-scan fallback;
- `canonical_full_index_ms`: initial/full-rebuild canonical extraction;
- `persistence_call_ms`: adapter persistence *call* including its validation and
  possible no-op result (not proof of backend writes).

Measurements are monotonic integer milliseconds and **only present when that
phase executed and completed successfully**. Zero is a rounded measurement,
not an invented unmeasured duration; absent means not executed or unmeasured.
Solr plan and sync compare the acquired corpus with the active records before
returning a no-op. This catches restoration of clean files after a sync recorded
dirty files at the same Git revision. When the active corpus matches a clean
same-revision workspace, SolrCloud skips the generation copy and publication.
`execution.duration_ms` measures
storage work, with the adapter call measured separately by `persistence_call_ms`.
These phase spans do **not** add up to the total CLI/CI time: repository
materialization, schema validation, repeated status/readiness checks, Git delta
(which has its own measured discovery fields), startup and result rendering
remain outside the measured stages. Qdrant and OpenSearch may validate the
active corpus as part of the previous-document stage; their persistence
strategies and embedding costs differ. Failure paths never publish success
telemetry; incompatible projection states remain fail-closed. This
observability change does not affect index/projection/serializer fingerprints.

Full-scan discovery placeholder counts are omitted rather than presented as
measured zero changes. With an absent snapshot, prior document
and delete counts are null because orphan backend records cannot be ruled out.
Counts describe canonical documents, not backend HTTP requests. In vector mode,
execution telemetry reports measured embedding requests/vectors/duration and
backend writes/deletes. No-op reports observed zeros. Plans still omit
unmeasured vector work and FetchCore does not implement a cross-rebuild embedding
cache here.

Execution returns `mode: rebuild|incremental|noop` and `execution`, with mutation
counts, measured execution telemetry where available, and a normalized `snapshot`
containing repository/branch/revision, count, indexed time, status, fingerprints,
and embedding/serializer identity when available. `previous_indexed_revision` and
`previous_currentness` explicitly retain observations made before execution; call
`status` to re-observe the source afterward.

Failures exit 1 with
`{"operation":"sync","status":"failed","error":{"category":"...","message":"..."}}`.
Registry categories are reused, including `repository_not_found`,
`ambiguous_repository`, `missing_materialization`, and `materialization_failure`.
Indexing categories include `unsupported_backend`, `incremental_unsupported`,
`snapshot_missing`, `rebuild_required`, `schema_mismatch`, and adapter failure
categories such as `index_update_failure`. Raw backend error messages and settings
are not printed. When measured failure metadata is available, `error.diagnostics`
adds selected typed observations: HTTP status, attempt/max attempts, retries
exhausted, input count, batch offset/total input count, maximum/total input
characters, and a recognized transport cause type/errno. Known provider messages
can contribute `provider_error_type: context_length_exceeded |
provider_resource_exhausted | transient_provider_failure`; this is an observation,
not a recovery decision. Raw provider responses, URLs, input text and arbitrary
metadata remain excluded. Missing fields mean unobserved, never zero.

The optional diagnostics object round-trips through indexing artifacts; older
failure envelopes remain valid. Strict consumers must accept and validate this
optional field before consuming new failures. Snapshot identities, embedding
inputs and retry policy are unchanged. Syntax errors retain Click's usage-error
exit 2.
