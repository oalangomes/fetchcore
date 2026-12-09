# Self-hosted repository indexing

FetchCore can index a repository from GitHub Actions on a self-hosted runner while keeping indexing semantics inside FetchCore. The path below describes the Solr-specific reusable workflow. Under [ADR-0006](../adr/ADR-0006-solr-official-backend.md), Solr is the only official, automatically maintained operational backend; the OpenSearch and Qdrant OPERATIONAL workflows have been removed, including manual dispatch.

```text
GitHub Actions
    ↓
fetchcore index bootstrap / status / plan / sync / rebuild
    ↓
RepositoryIndexRuntime
    ↓
TargetedGitAwareSolrSynchronizer
    ↓
Solr snapshot + repository knowledge
```

The workflow is transport and scheduling only. It does not reimplement Git delta discovery, fingerprint compatibility, canonical indexing, or persistence rules.

## Operational indexing: Solr only

Under [ADR-0006](../adr/ADR-0006-solr-official-backend.md), the only current OPERATIONAL workflow is [Solr](../../.github/workflows/operational-index.yml). It runs incremental `sync` only after successful CI on `master` or on explicit manual dispatch. `.github/workflows/repository-index.yml` remains the reusable Solr workflow.

**OpenSearch and Qdrant are disabled for OPERATIONAL:** their GitHub Actions workflows were removed, and `scripts/shared_infra.py` rejects `--environment operational --backend opensearch|qdrant` before attempting any service or index action. No manual OPERATIONAL recovery workflow remains for either adapter. Their DEV/BENCH adapter and historical benchmark support are separate from OPERATIONAL. This source-code change does not itself stop previously running containers or delete stored indices; host-level retirement requires a separately authorized operator operation.

**Solr retrieval mode policy:** `operational-index.yml` defaults to `hybrid`, with `dense` as an explicit alternative. For manual execution select `retrieval_mode`; for automatic post-CI execution the optional repository variable `FETCHCORE_OPERATIONAL_RETRIEVAL_MODE` accepts `hybrid` (default) or `dense`. Invalid values fail explicitly. Embedding identity is `ollama/embeddinggemma` (768 dimensions). Dense/hybrid needs an aligned persisted vector snapshot and compatible provider; this selection does not automatically reconfigure consumers.

Consumers must separately configure their `retrieval.dense.enabled` / `retrieval.hybrid.enabled` policy through `FETCHCORE_CONFIG` or `FETCHCORE_RETRIEVAL`. A lexical-only Solr snapshot cannot be silently promoted by `sync`: perform a separately authorized explicit vector rebuild and inspect the updated fingerprint/readiness. No workflow silently pulls models, repairs schema or recovers a missing snapshot by rebuilding it.

### SolrCloud OPERATIONAL migration gate

The Solr OPERATIONAL workflow remains Standalone by default. It selects SolrCloud
only when an operator explicitly sets the repository variable
`FETCHCORE_OPERATIONAL_SOLR_MODE=solrcloud` and configures
`FETCHCORE_OPERATIONAL_SOLRCLOUD_URL` and
`FETCHCORE_OPERATIONAL_SOLRCLOUD_ALIAS`. The Cloud alias must be dedicated to
the registered repository and resolve to exactly one collection. Its configset
defaults to `fetchcore-projection-v3`; override it with
`FETCHCORE_OPERATIONAL_SOLRCLOUD_CONFIGSET` only when that configset has been
independently validated. Until the variables are deliberately changed after
the migration gate, automatic indexing continues against the existing
Standalone endpoint and volume.

In SolrCloud, `rebuild` writes a new versioned collection, validates its schema,
repository snapshot, revision, document count and corpus checksum, then changes
the stable alias. The prior generation is retained. `sync` reuses the active
alias and the existing Git-aware incremental synchronizer, under a distributed
collection lock; it refuses an unexpected alias target or an incompatible
snapshot. A lost alias-update response is resolved by reading the alias and
validating the generation, not by assuming the update failed.

The lock collection is named `fetchcore-lock-<sha256-prefix>` from the alias and
repository identity. A crashed process can leave that collection behind; all
subsequent writers then fail closed with `concurrent_write`. Before manual
recovery, confirm the indexing run has stopped and inspect the lock record at
`/solr/<lock-collection>/select?q=id:%22fetchcore-writer-lock%22&wt=json`.
Verify its repository and alias ownership before deleting that exact lock
collection through the SolrCloud Collections API. If ownership is uncertain,
do not delete it. Unpublished generations are retained for inspection; this
workflow does not automatically delete generations or orphaned staging
collections.

This gate prepares the code and workflow for an operator-authorized migration;
it does not itself authorize or perform the operational cutover. Validate a
disposable SolrCloud full rebuild, subsequent incremental sync, readiness and
retrieval before changing the variables above.
Use the [SolrCloud OPERATIONAL cutover runbook](solrcloud-operational-cutover.md)
for the audited environment state, Cloud validation protocol, activation gates,
consumer updates, and rollback procedure.

### Manual operational recovery

Use [Solr operational workflow](../../.github/workflows/operational-index.yml) with **Run workflow** from `master`. Manual dispatch from other branches is rejected.

1. Select `index_lifecycle: plan` and the intended retrieval mode. Inspect the published plan/status evidence: resource identity, target/indexed revisions, fingerprints and proposed operations. This step does not write an index snapshot.
2. Validate ownership and compatibility against the [snapshot recovery runbook](repository-indexing.md#missing-or-incompatible-snapshot-runbook). Missing or incompatible resources require explicit inspection; a failed `sync` never authorizes automatic replacement.
3. Only with explicit authorization, dispatch the same Solr workflow using `index_lifecycle: rebuild` and the same retrieval profile. Recheck the target `master` SHA and settings if the environment changed since the plan.
4. Validate the resulting execution, persisted revision, fingerprints and readiness evidence. Abort and investigate if any invariant is unproven.

Subsequent Solr runs use strict incremental `sync`; schema migration and serving revision reconciliation remain separate operator actions. An embedding preflight checks only bounded provider reachability, not all future corpus batches. A failed embedding operation must remain visible and nonzero; do not infer a specific timeout or repair by silent fallback.

### Operational acceptance (2026-10-20)

> Historical evidence only: the three-backend operational workflows described below were active in October 2026. Since ADR-0006, Solr is the **only** current OPERATIONAL backend; historical OpenSearch/Qdrant results are not evidence that those workflows remain enabled.

At the accepted `master` revision
[`0d7c856a1d6083b6bfb27804e15283a94c448e43`](https://github.com/oalangomes/fetchcore/commit/0d7c856a1d6083b6bfb27804e15283a94c448e43),
GitHub Actions reports successful, independent post-CI runs for all three backends:

| Backend | Successful run | Directly verified |
| --- | --- | --- |
| Solr | [39483667899](https://github.com/oalangomes/fetchcore/actions/runs/39483667899) | Existing-snapshot gate, sync, and retrieval-readiness steps succeeded. |
| OpenSearch | [39483667532](https://github.com/oalangomes/fetchcore/actions/runs/39483667532) | Existing-snapshot gate and sync/readiness verification steps succeeded. |
| Qdrant | [39483667568](https://github.com/oalangomes/fetchcore/actions/runs/39483667568) | Existing-snapshot gate and sync/readiness verification steps succeeded. |

The operator separately confirmed a completed **manual explicit rebuild** of all
three incompatible OPERATIONAL snapshots and `readiness` returning `ready: true`
for each backend. The linked runs verify the subsequent workflow path; they do
not themselves document the earlier manual rebuild. In the code,
`PROJECTION_VERSION` remains `"3"` while the internal
`_PROJECTION_CONTRACT_REVISION` changed to `"4"`; this changed the Projection
contract fingerprint and required the explicit rebuild. See the
[Projection contract](../architecture/projection.md). This is not a public
Projection schema version bump.

The accepted operating cycle is **explicit rebuild when needed → automatic
incremental sync → readiness**. OPERATIONAL resources remain isolated from DEV
and BENCH. These runs establish operational function, not equivalence of
retrieval quality, recall, latency or cost between backends.

Historically the indexed repository was `oalangomes/fetchcore`, with backend-specific serialized writers and JSON evidence. These October 2026 runs are historical acceptance evidence, not active OpenSearch/Qdrant OPERATIONAL workflows, BENCH results, retrieval relevance certification or authorization to modify DEV/BENCH namespaces.

## Operational CLI

The public automation surface is:

```bash
fetchcore index \
  --workspace . \
  --repository owner/repository \
  --branch main \
  --revision "$(git rev-parse HEAD)" \
  --backend solr \
  --backend-settings '{"url":"http://127.0.0.1:8983/solr","collection":"repo-knowledge"}' \
  status

fetchcore index ... dry-run
fetchcore index ... sync
```

Every successful command emits JSON. `bootstrap` validates the active Solr
resource against the FetchCore Projection v3 schema. Explicit owned provisioning
uses the bundled copy of `infra/solr/configset` from an installed wheel by default, which preserves the behavior-proven analyzers, BM25
parameters and vector field contract extracted from AgentsOrchNext. The CLI never
silently rewrites an incompatible schema. `dry-run` performs no persistent writes.
With explicit dense/hybrid retrieval configuration, bootstrap also requires the
vector field, resolves the provider through application composition, and performs
one counted embedding probe to verify provider/model reachability and 768 output
dimensions. It does not download a model, generate document vectors, or write to
Solr.

Equivalent environment variables are available:

- `FETCHCORE_INDEX_WORKSPACE`;
- `FETCHCORE_INDEX_REPOSITORY`;
- `FETCHCORE_INDEX_BRANCH`;
- `FETCHCORE_INDEX_REVISION`;
- `FETCHCORE_INDEX_BACKEND`;
- `FETCHCORE_INDEX_BACKEND_SETTINGS`.

The repository-targeted [indexing lifecycle](repository-indexing.md) is the
workflow execution surface. The legacy explicit workspace/identity surface remains
available for compatibility, but the workflow registers its checked-out workspace
and uses strict `plan <repo>`, `sync <repo>`, and `rebuild <repo>` commands.
Registered `sync <repo>` requires an existing compatible index and never inherits
legacy recovery behavior.

## Reusable workflow

The repository provides `.github/workflows/repository-index.yml` as a reusable workflow and manual workflow.

An adopting repository can call a healthy existing Solr service:

```yaml
jobs:
  index:
    uses: oalangomes/fetchcore/.github/workflows/repository-index.yml@master
    with:
      runner_labels_json: '["self-hosted","Linux","X64"]'
      target_repository: ${{ github.repository }}
      target_ref: ${{ github.sha }}
      target_branch: ${{ github.ref_name }}
      fetchcore_ref: master
      solr_url: ${{ vars.FETCHCORE_SOLR_URL || 'http://127.0.0.1:8983/solr' }}
      solr_deployment_mode: auto
      collection: my-project-knowledge
      create_if_missing: false
      solr_provision_mode: reuse_only
      index_lifecycle: sync
      evaluate: false
      evaluation_modes_json: '["lexical"]'
```

A complete example lives at `examples/github-actions/fetchcore-index.yml`.

For a vector-enabled run, the model must already exist at the operator-owned
endpoint and the initial lifecycle must be an explicit rebuild:

```yaml
      index_lifecycle: rebuild
      evaluate: true
      evaluation_modes_json: '["lexical","dense","hybrid"]'
      embedding_provider: ollama
      embedding_model: embeddinggemma
      embedding_dimensions: 768
      ollama_url: http://127.0.0.1:11434
```

The workflow passes this backend-neutral embedding contract to FetchCore. It
does not pull a model, repair schema, or implement vectorization in YAML.

## Runner selection

`runner_labels_json` is a JSON array passed directly to `runs-on`.

For FetchCore's post-merge operational index, set the repository variable:

```text
FETCHCORE_INDEX_RUNNER_LABELS_JSON
```

Example:

```json
["self-hosted","Linux","X64","local-runner","fetchcore"]
```

If the variable is absent, the operational-index workflow defaults to:

```json
["self-hosted","Linux","X64","fetchcore"]
```

The repository-specific label prevents an unrelated self-hosted runner from
claiming the operational job. Runner lifecycle remains an operator concern.
Pull-request self-dogfood runs on GitHub-hosted runners with an owned ephemeral
Solr runtime and never writes to the persistent operational resource.

## Reuse-first Solr lifecycle

The safe default is `solr_provision_mode: reuse_only`. The workflow probes the
configured URL's System Information API and validates the response as Solr; an
open TCP port alone is not readiness. It distinguishes connection refusal,
timeout, authentication denial, server errors, a non-Solr HTTP endpoint, and an
unknown or mismatched deployment mode. Endpoint diagnostics never include URL
credentials; credential-bearing URLs are rejected.

Deployment mode selects the resource API explicitly:

```text
standalone (`mode=std`) → CoreAdmin → dedicated core
SolrCloud               → Collections API → dedicated collection
```

An existing compatible service is always reused. That path performs no Docker
start, stop, restart, volume, or cleanup operation. Resource existence is checked
separately from service health. Existing resources are never recreated or have
their schema replaced. FetchCore's public `index bootstrap` validates Projection
v3 compatibility, while `index plan/status` validate snapshot identity,
fingerprints, repository binding, and currentness.

### Creating a missing core or collection

Creation requires `create_if_missing: true`. When reusing an existing service, it
creates only `collection` and uses the named, server-side `solr_configset`
(default `fetchcore`). An external Solr operator must install that configset
first. If it is unavailable, creation fails explicitly; reuse-only service
preparation does not upload, repair, or replace a configset.

For an initial dedicated resource, manually dispatch
`.github/workflows/repository-index.yml` as a separate initialization run. Set
`collection` to the repository's dedicated resource, keep
`solr_provision_mode: reuse_only`, and explicitly set:

```yaml
create_if_missing: true
index_lifecycle: rebuild
```

This authorizes creation of only that resource using the already-installed
`fetchcore` configset, followed by the explicitly requested initial rebuild.
The operation is idempotent: if the resource already exists, it is reused and
is not recreated. Schema and repository-binding incompatibilities remain
fail-closed. If no initial indexing is needed, select `plan` instead.

After that succeeds, change the normal workflow to:

```yaml
create_if_missing: false
index_lifecycle: sync
```

The second and later runs preserve `noop` and incremental behavior. `sync` never
falls back to rebuilding: an absent snapshot fails with `snapshot_missing`, and
an incompatible snapshot fails with `rebuild_required`.

### Opt-in backend reconciliation

`fetchcore index reconcile REPOSITORY --json` reads the same operator runtime YAML
as indexing and reports schema differences, persisted fingerprints, source
currentness, the proposed action, and whether it can run. The default policy is
`inspect` and makes no writes. For a repository-bound local command, omit the
positional repository and pass the existing `index --workspace`, `--repository`,
`--revision`, `--backend`, and `--backend-settings` options.

```yaml
reconciliation:
  mode: safe-auto          # inspect | safe-auto | explicit-rebuild
  managed: true            # explicit opt-in for this dedicated resource
  solr_configset: fetchcore-structural-v3
```

Run the command from a clean materialized Git source whose HEAD equals the
requested revision. Each mutating reconciliation indexes from a private,
temporary Git clone checked out at that commit; it creates no persistent Git
worktree. The source is checked again before publication, so a concurrent
working-tree change blocks the operation. `safe-auto` refuses unowned or shared
resources and dirty or unverifiable source revisions. `explicit-rebuild` uses
the same source and snapshot checks. A configured `safe-auto` policy also applies to `index
bootstrap` in the local command surface; search, structural navigation, source
reads, and serving never invoke reconciliation.

OpenSearch and Qdrant stage a new repository generation, validate count,
checksum, fingerprint and snapshot, then switch the alias. Qdrant reuses vectors
only when provider, model, serializer, dimensions and the serialized embedding
input match; missing payload indexes can be added in place when every existing
payload already has the required keys. Existing generations remain available
for recovery. Every Solr reconstruction, including an additive structural-field
upgrade, stages a separate core from the named, server-side versioned configset.
Standalone uses CoreAdmin `SWAP` after validation. A complete interrupted stage
can be reused after restart; an incomplete stage and a retained prior core are
never overwritten. A failed post-cutover validation restores the prior core
when its identity can be proven. SolrCloud has no
automatic cutover in this command and requires operator action.

For the Docker/WSL Standalone stack, install the current `infra/solr/configset`
under a **new** name in the Solr server's configset directory before enabling
`safe-auto`. Keep the existing configset and volume intact. The named configset
must expose the exact current schema; a staged core fails validation before any
cutover if it does not. The operator YAML should point at the host-reachable
backend and embedding endpoints, for example `http://localhost:38983/solr` and
`http://host.docker.internal:11434` in this environment. Inspect first, then
set `mode: safe-auto` and run `fetchcore index reconcile` or `index bootstrap`.
The result lists the changed resource and retained prior generation. Repeat the
command to verify an idempotent `action: none` result.

### Optional owned provisioning

If no service exists at a loopback HTTP endpoint, provisioning is available only
with both explicit authorizations:

```yaml
solr_provision_mode: provision_if_missing
create_if_missing: true
```

That path selects a free loopback port, creates a uniquely named ephemeral
container from the digest-pinned Solr image, and records it as owned by the run.
For SolrCloud, the container starts with `solr -c`, uploads the explicitly named
versioned configset to its ZooKeeper, then creates the collection through the
Collections API. This disposable path has no persistent volume and does not
migrate or modify any existing service. Standalone remains available only when
selected explicitly. The owned startup probe retries a temporary HTTP 503 while
the container starts; other server errors still fail the preflight explicitly.
Cleanup removes only that exact owned container. It never deletes a pre-existing
container or volume. `managed_solr: true` remains as a deprecated compatibility
alias for this opt-in policy. Nonempty `solr_port` and `solr_volume` inputs fail
explicitly: configure `solr_url` for persistent service ownership. Fixed ports
and shared-volume ownership are unsupported.

## Isolating a second repository

Every persistent repository index gets its own core/collection. For example, a
second repository must not use FetchCore's operational `fetchcore` core:

```yaml
jobs:
  widgets-index:
    uses: oalangomes/fetchcore/.github/workflows/repository-index.yml@master
    with:
      target_repository: acme/widgets
      target_ref: ${{ github.sha }}
      target_branch: main
      solr_url: ${{ vars.FETCHCORE_SOLR_URL }}
      collection: acme-widgets-knowledge
      solr_provision_mode: reuse_only
      create_if_missing: false
      index_lifecycle: sync
```

This proves operational isolation, not federated retrieval. A resource containing
documents belonging to a different repository, or documents without repository
identity, fails with `repository_resource_collision`; the resource is never silently
repurposed.

## Explicit index lifecycle

For missing, incompatible, invalid or ambiguous snapshots, follow the
[snapshot recovery runbook](repository-indexing.md#missing-or-incompatible-snapshot-runbook):
inspect `status`/`plan`, decide with verified resource binding and schema,
authorize any rebuild separately, then verify persisted currentness and
fingerprints. Existing-snapshot OPERATIONAL jobs stop on failure; they never
turn that failure into rebuild or schema repair authorization.

The reusable input `index_lifecycle` is one of `plan`, `sync`, or `rebuild`. The
workflow always runs:

```text
Solr preflight
→ schema bootstrap/validation
→ status
→ plan
→ requested sync or explicit rebuild (unless plan-only)
→ status
→ optional evaluation
```

The registered repository application service owns `initial`, `incremental`,
`noop`, and `rebuild_required` semantics. YAML selects an explicit public command;
it does not import adapters or implement a second indexer.

For a persistent compatible snapshot:

```text
workflow run N, explicit rebuild
    ↓
Solr snapshot revision N

workflow run N+1
    ↓
same dedicated resource
    ↓
Git delta N..N+1
    ↓
targeted incremental persistence
```

## Workflow evidence

Each run executes:

```text
service/resource preflight
→ explicit schema bootstrap/validation
→ status before
→ plan
→ requested lifecycle
→ status after
```

Every piped command enables `pipefail`, so report capture with `tee` cannot turn a failed FetchCore command into a successful workflow step.

The bounded `run-evidence.json` records repository, revision, sanitized Solr
endpoint, deployment mode, reused/provisioned instance, existing/created resource,
repository binding, schema compatibility, observed snapshot/currentness, requested
and executed lifecycle, embedding snapshot identity, measured index/embedding
telemetry, the bounded bootstrap probe, and evaluation modes. It composes existing facts and does
not anticipate the generic telemetry platform tracked by #137.

The Solr preflight also writes `solr-preflight.json` before returning a known
failure, including `resource_missing`, service connectivity/authentication
failures, and repository-binding collisions. The artifact is bounded and omits
credential-bearing URLs. A missing resource is reported separately from an
unavailable or incompatible Solr service.

Writers are serialized by core/collection identity within the caller repository's
GitHub Actions concurrency scope. GitHub does not provide a cross-repository global
concurrency group. Cross-repository callers must therefore use distinct resources;
the workflow does not pretend to provide a distributed lock.

## FetchCore self-dogfood

`.github/workflows/self-dogfood.yml` runs for pull requests and can also be
dispatched manually. It checks out the candidate revision as both the target
repository and FetchCore runtime, provisions only an owned ephemeral local Solr
when the configured endpoint is unavailable, creates the disposable
`fetchcore-self-dogfood` resource explicitly, performs an explicit rebuild, and
evaluates the result through the real MCP path.

The pull-request flow is:

```text
PR candidate revision
→ GitHub-hosted runner
→ owned ephemeral Solr
→ fetchcore-self-dogfood
→ explicit rebuild
→ fetchcore-mcp
→ reviewed repository-local scenarios
→ bounded evidence
→ owned cleanup
```

The disposable resource is not an operational index and is not reused between
pull requests. Pull requests never write to the persistent `fetchcore` resource.

Self-evaluation scenarios live in `dogfood/scenarios/fetchcore-self.yaml`.
At least one scenario verifies `get_source`, so the gate exercises bounded
source serving as well as search. Pull-request self-dogfood remains lexical by
default; explicit vector runs can evaluate `lexical`, `dense`, and `hybrid`
independently through the same reusable workflow when a compatible provider and
vector snapshot are configured. Provider, schema, or snapshot failures remain
typed failures and are never reported as lexical success.

For local Compose, `docker compose up` remains lexical and does not require
Ollama. To opt in to vectors: make the model available externally, set
`FETCHCORE_RETRIEVAL` and `FETCHCORE_OLLAMA_URL`, run an explicit
`fetchcore index ... rebuild`, verify `fetchcore readiness`, then execute dense
or hybrid search. Compose never pulls the model or rebuilds automatically.

## FetchCore operational Solr index

`.github/workflows/operational-index.yml` runs only after a successful `CI`
workflow for a `master` push from this repository, or by explicit manual
dispatch. It consumes the successful CI run's immutable `head_sha` and updates
the persistent `fetchcore` resource on the repository-affine self-hosted runner.

The normal operational contract is deliberately fail-closed:

```yaml
collection: fc-operational-fetchcore-635ab7352c2850f2
create_if_missing: false
solr_provision_mode: reuse_only
require_existing_snapshot: true
index_lifecycle: sync
evaluate: false
```

The existing CI workflow retains its fail-closed sync gate: it does not enable
the opt-in reconciliation policy above. An absent resource, absent snapshot, or
incompatible fingerprint stops that workflow. Operators may run the separate
reconciliation command after provisioning the versioned configset and verifying
the exact source revision. Subsequent master runs then resolve to measured
incremental work or no-op when compatible.

The operational caller checks persisted snapshot presence, indexing fingerprint
and status (`ready` or `changes_pending`) after resource preflight and before
sync. A new revision can be incrementally synchronized; an absent or
incompatible snapshot fails before writing. Hosted self-dogfood leaves this
gate off because its per-run Solr container is intentionally empty.

An explicit OPERATIONAL `rebuild` publishes and checks the associated
GraphProjection after Knowledge readiness. The indexing artifact includes
`graph-rebuild.json` and `graph-status.json`. The graph's previously published
physical generations remain available for recovery.

After a successful manual OPERATIONAL update, run the explicit
[serving reconciliation](mcp.md#reconcile-after-an-operational-index-update)
from the operator host. It validates the persisted snapshot against the
authorized workspace HEAD and only then updates the operator-owned serving
runtime and recreates the two serving containers. Index data and Solr are left
running. `readiness` and `index status` expose bounded worktree path/count
evidence when the same revision has pending changes; unknown coverage remains
not ready. Path samples are limited and sensitive names are redacted.

## What this dogfood proves

It can expose regressions in:

- repository acquisition/scanning;
- indexing policy and fingerprints;
- Git delta discovery;
- targeted Solr persistence;
- snapshot currentness;
- retrieval over the persisted index;
- MCP process startup;
- MCP `search`;
- MCP `get_source`.

It does **not** replace the frozen retrieval baseline or retrievalgate. A passing dogfood run proves that the integrated path satisfies its reviewed scenarios; it does not prove a general retrieval-quality improvement.
