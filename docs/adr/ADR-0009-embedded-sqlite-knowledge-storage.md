# ADR-0009 Embedded SQLite knowledge storage

## Status

Proposed for the opt-in Developer Local backend. Promotion is deferred
pending the matched lexical Solr measurement. The
[qualification report](../benchmarks/results/embedded-sqlite-v1.md) records
the artifact search, runtime checks and controlled baseline.

## Context

Developer Local has a workspace scanner and can connect to a separately
operated server. The feasibility study in [issue #286](https://github.com/oalangomes/fetchcore/issues/286)
identified SQLite FTS5 as a way to persist lexical and structural evidence in
the same process as FetchCore. Canonical extraction, projection, currentness
and repository authorization already have shared contracts.

## Decision

Use one operator-owned SQLite file per canonical repository identity. Store
the canonical payload emitted by Projection v3, its lexical FTS5 and exact-key
derivatives, and the published snapshot in the same database. Persist canonical
relationships inside the payload and index their incoming identities for
one-hop lookup. Bind the database to the authorized source as well as the
canonical repository identity. Keep the file outside the corpus.

Publish a revision, its corpus checksum, its Semantic Corpus Digest and the
derived rows in one WAL transaction. Use a single writer with an immediate
transaction and recheck the publication token before writing a computed
delta or rebuild. Open serving connections in read-only mode and pin each
snapshot and the rows it authorizes to one read transaction. A commit makes
the new revision visible to subsequent readers. SQLite's journal and shared
memory sidecars belong to the same database.

Use the canonical indexer, Git delta detector, Projection v3 compiler and
reader, and the existing operational store and driver ports. Keep SQL, FTS5
syntax, SQLite schema validation and commit behavior within the adapter.
Compose serving and indexing through the existing runtime, registry and
application services.

## Consequences

Python must link to SQLite 3.35.0 or later with functional FTS5, BM25,
WAL, `AS MATERIALIZED`, and `RETURNING`. The runtime probe exercises
these operations in a disposable database. The configured data directory
must be private and support WAL. Each database serves one authorized repository identity, with
one current publication. Reader transactions can retain WAL pages while open.
Back up the database with SQLite's backup API or after closing all clients and
allowing SQLite to checkpoint. A schema incompatibility requires the operator
to preserve the old database and choose a compatible runtime or provision a
fresh directory and explicitly rebuild. An incompatible indexing fingerprint
can be replaced by an explicit rebuild against a compatible schema.

## Alternatives considered

- The workspace scanner serves immediately with no index lifecycle. Each
  query pays for the scan and cannot use a persistent canonical projection.
- A separate lexical database and canonical cache can be deployed independently.
  Their revision and derived evidence would require a cross-store publication
  protocol.
- A dedicated Solr deployment already supports operational retrieval. It adds
  an independently managed service to the Developer Local installation.

## Related issues/PRs

- [SQLite Knowledge Backend v1, issue #286](https://github.com/oalangomes/fetchcore/issues/286)
- [Installed-wheel Developer Local binding, PR #285](https://github.com/oalangomes/fetchcore/pull/285)
- [Developer Local SQLite guide](../guides/developer-local-sqlite.md)
