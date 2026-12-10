# ADR-0005 — Developer Local installation and operational ownership

## Status

Accepted.

## Context

FetchCore already has a Python distribution, operator runtime YAML v1, a persistent repository registry, explicit index operations, and CLI/MCP serving. Those pieces need one installation contract. A checkout-based contributor setup and the shared DEV/BENCH Compose topology are useful, but neither is a suitable default contract for a fresh installed user.

## Decision

Developer Local uses an isolated wheel installation with an optional `mcp` extra.
The Local profile uses the built-in `local-semantic` lexical workspace scan.
It persists the repository registration and reads available checked-out bytes
on each query. The Server profile selects an external persistent backend. The
first persistent onboarding path is lexical Solr, with Docker optional if
an operator supplies a compatible resource. Solr resource creation, schema
provisioning and the first index write require explicit operator actions.

The operator owns runtime YAML v1 and chooses an absolute workspace, canonical repository identity, backend endpoint and resource. Precedence remains safe defaults < explicit YAML < environment < explicit caller overrides (ADR-0003). Repository-owned `.fetchcore` files may control source admission and indexing policy but may not select endpoints, credentials or providers. Credentials belong in environment or a protected operator secret store, never in repository policy.

The existing repository cache root owns `registry.json`, Git mirrors and temporary worktrees. Its default is `~/.cache/fetchcore/repositories`; `--cache-root` or `FETCHCORE_REPOSITORY_CACHE` selects an operator-owned location. Backend data and index snapshots belong to the selected backend volume/resource and must survive ordinary process/container restarts. Moving the registry or backend data is an explicit migration, not an automatic discovery. Persisted schema, projection, serializer, indexing and embedding identities retain their existing versions and fail closed on incompatibility (ADR-0004).

Local source authorization uses explicit `--allowed-root` boundaries; the CLI default is the current directory. `repo add` records a source and its observed identity without indexing. Git registration may create a mirror; it does not create an index. Index `plan` and `status` inspect; `rebuild` creates an initial projection or intentionally replaces an incompatible one; `sync` updates only a compatible snapshot. No serving operation starts index work. The initially supported update cadence is manual.

CLI repository retrieval uses `RepositoryRetrievalApplicationService`. Stdio MCP
and readiness can select one registered local workspace by explicit repository
identity and allowed root. With this selection the application resolves the
same workspace and observed revision for both transports. A supplied operator
repository, workspace or revision still constrains the binding. Stdio verifies
the selected registration on each request. Other materializations continue to
use the explicit runtime binding. MCP startup and retrieval are read-only.

Readiness is a read-only conjunction of service, schema, snapshot, currentness, indexing fingerprint, embedding when required, and retrieval compatibility. `unknown`, stale, absent and incompatible are not ready. A failed configured backend does not silently select another. A snapshot incompatibility requires an operator decision to keep the old projection, migrate through a documented path, or explicitly rebuild in an owned resource. No automatic deletion or migration occurs during upgrade.

Developer Local supports one operator and explicitly authorized repositories/resources. It does not specify multi-tenant authorization, managed secrets, high availability, tenant isolation, automated scheduling or enterprise policy enforcement; those require separate design and acceptance.

## Consequences

The installed wheel and its console entry points become a testable product surface. Local startup uses the registry directly for authorized workspaces. Server can share one operator YAML across the registry-backed entry points. Installation alone does not mutate an index. The [profile guide](../guides/developer-local.md) documents the distinct persistence and navigation capabilities.

## Alternatives considered

An editable checkout was rejected as the user installation contract because it couples the runtime to source layout. ENV-only configuration obscures structured retrieval settings. Automatic Compose provisioning and implicit indexing were rejected because they obscure ownership and make read operations mutate data. A new registry/configuration system was rejected because existing typed boundaries cover the needed semantics.

## Related issues/PRs

[#284](https://github.com/oalangomes/fetchcore/issues/284), [#200](https://github.com/oalangomes/fetchcore/issues/200), [#99](https://github.com/oalangomes/fetchcore/issues/99), [#98](https://github.com/oalangomes/fetchcore/issues/98), [#132](https://github.com/oalangomes/fetchcore/issues/132), [ADR-0003](ADR-0003-operator-runtime-configuration.md), [ADR-0004](ADR-0004-versioned-persisted-identities.md).
