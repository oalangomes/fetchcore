# Embedded SQLite v1 qualification

**PROMOTE the opt-in SQLite v1 backend.** The final runtime, contract and
paired qualification gates passed. SQLite recovered 12 of 16 requirements,
Solr lexical recovered 9 and the workspace scanner recovered 2. The
recommendation applies to the explicit Developer Local profile.

## Evidence recovery

The workspace checkout, registered worktrees, local refs, reflogs, stash,
unreachable Git objects, and available audit and artifact directories were
searched. GitHub code and commit searches, branch listings, the expected
paths on the relevant branches, and Actions artifact-name queries produced
no original report, prototype, corpus manifest, 16-query and 21-requirement
Ground Truth, checksums or raw run bundle. The WSL and Windows study
workspaces referenced by [issue #286](https://github.com/oalangomes/fetchcore/issues/286)
were unavailable from this Cloud environment. The issue still preserves the
historical summary.

## New controlled baseline

The [protocol and checksums](../../../benchmarks/embedded-sqlite-v1/README.md)
identify the two pinned corpora, nine queries, 16 evidence requirements,
ordered spans and both run bundles. The FetchCore labels come from the
published evidence suite. RetrievalGate uses a newly frozen source-span
rubric. These results characterize the replacement baseline.

The six comparable cells ran in one isolated
[GitHub Actions job](https://github.com/oalangomes/fetchcore/actions/runs/48672346416)
using the same installed FetchCore wheel, CPython 3.12.16 and the registered
SDK boundary. The linked SQLite version was 3.46.1. Solr used the pinned
9.10.1 standalone image with a dedicated core per corpus. The indexed
arms matched on extraction manifest, indexing fingerprint, document count,
corpus checksum and Semantic Corpus Digest for both initial snapshots. The
same fingerprints, digests and document counts matched after sync.

| Corpus | Arm | EvidenceRecall@5 | Mean ContextYield at 100 / 250 / 500 / 1,000 lines | Warm SDK p50 / p95 ms | First evidence ms | Rebuild / sync ms | Peak SDK RSS MiB | Index MiB |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| FetchCore | Scanner | 1/9 | .20 / .20 / .20 / .20 | 1630.60 / 1928.56 | 18.65 | N/A | 51.96 | 0 |
| FetchCore | SQLite | 5/9 | .50 / .60 / .60 / .60 | 21.86 / 30.83 | 18643.62 | 11653.70 / 4350.59 | 169.62 | 103.59 |
| FetchCore | Solr lexical | 4/9 | .40 / .50 / .50 / .50 | 19.59 / 29.09 | 26126.65 | 19196.08 / 9068.46 | 398.04 | 105.32 |
| RetrievalGate | Scanner | 1/7 | .25 / .25 / .25 / .25 | 23.14 / 33.75 | 16.71 | N/A | 39.20 | 0 |
| RetrievalGate | SQLite | 7/7 | 1.00 / 1.00 / 1.00 / 1.00 | 9.24 / 10.97 | 270.10 | 150.84 / 107.42 | 43.86 | 1.46 |
| RetrievalGate | Solr lexical | 5/7 | .75 / .75 / .75 / .75 | 21.20 / 42.08 | 1075.32 | 854.03 / 325.35 | 49.09 | 1.40 |

SDK latencies pool ten warm calls per query, including both exact-path
requests. First evidence includes plan and rebuild for the indexed arms.
The Solr containers separately reached peak cgroup memory of 883.80 MiB
for FetchCore and 717.98 MiB for RetrievalGate. This measurement includes
the process and page cache inside the container. The initial Cloud run
measured SQLite and scanner only because the Solr downloads returned
HTTP 503. Its raw results remain available separately.

The scanner found both exact paths. Its native line matcher treated the
seven multiword canonical queries as phrases and returned no candidates
for those queries. SQLite's BM25 translation admits individual query tokens.
Against Solr, SQLite recovered the FetchCore digest entry point at rank 2
and both RetrievalGate comparison requirements at ranks 1 and 2. Solr
returned result-format and test evidence in the top five, leaving both
reviewed spans outside the cutoff. Neither indexed arm covered the reviewed
FetchCore source-read mapping at K=5. The rankings used the existing backend
defaults throughout.

Both indexed arms returned the same expected definition and checksum-bound
source in each corpus. Both recovered the reviewed FetchCore call, at
32.92 ms for SQLite and 74.86 ms for Solr. The RetrievalGate lookup returned
zero resolved matches on both backends. The canonical producer omitted the
expected same-module call before indexing. Scanner source lookup passed in
both corpora. Dedicated symbol and relation lookup require a persisted
structural projection.

The larger corpus favored Solr for warm search latency in this run.
SQLite's exact source read also took longer on both corpora. Its source
serving path validates the published revision and file checksum against
the snapshot in addition to checking the requested checksum. The SQLite
rebuild, sync and time to first evidence were shorter than Solr on both
corpora. The scanner remained the quickest path to the two exact-path hits.

## Runtime and final verification

The actual adapter needs SQLite **3.35.0** or later for `DELETE ... RETURNING`
and `AS MATERIALIZED`. The linked version is reported by doctor. A functional
file-backed probe exercises WAL, FTS5/BM25, a read-only materialized join
and deletion with foreign-key cascades. The adapter also checks WAL when
initializing the configured index. The probe passed on Linux x86-64 with
CPython 3.12.14 / SQLite 3.53.1 and CPython 3.13.5 / SQLite 3.46.1. The
same production runtime checks passed in the paired run on CPython 3.12.16
with SQLite 3.46.1.
Negative tests exercise an older reported version and operation failures
for FTS5, WAL, `MATERIALIZED` and `RETURNING`. The 3.35.0 floor follows from
the SQL features. The oldest runtime exercised here was 3.46.1.

The [verification artifact](../../../benchmarks/embedded-sqlite-v1/gate.json)
records 1,742 passes and 47 skips for the candidate and 1,732 passes and
47 skips for base `5257fa6c354379be075d467927fa795fa4baa90e`. All 29 failures
matched by test ID, failure assertion or error, and repository traceback
location. The failures concern embedding caches and reconciliation locks
under Cloud filesystem constraints. Both runs kept the failures visible.
The focused gate covered transactional publication, concurrent writers,
reader isolation, interrupted writes, and incremental and structural
compatibility. For both corpus deltas, a separate rebuild matched revision,
document count, corpus checksum, Semantic Corpus Digest and indexing
fingerprint. The installed wheel passed CLI and MCP Full/F1, navigation
and checksum-bound source reads after restart. The existing Explorer HTTP
composition passed readiness, Full/F1 and source reads with SQLite.

[CI run 749](https://github.com/oalangomes/fetchcore/actions/runs/48666399843)
passed on `a7ed73ecce145727194568d35e0399e907c30fcf`.
See the [PR checks](https://github.com/oalangomes/fetchcore/pull/287/checks)
for the qualification commit.

## Published feasibility study

Issue #286 records EvidenceRecall@5 of 9/21 for SQLite, 0/21 for the scanner
and 10/21 for Solr lexical. It records median latencies of 6.81 ms in
FetchCore and 1.77 ms in RetrievalGate, first evidence in 15.67 s, incremental
sync in 8.50 s, and a 75.97 MiB SQLite file. Those figures are reported
study results. The corpus and transport below have their own identities.

## Earlier supplemental measurement on the published evidence suite

The supplemental run reused the
[versioned evidence suite](../../../benchmarks/evidence-context-yield/README.md)
and its capture/evaluator functions at corpus commit
`3bad35ece268c0e8c74bef799f5640ca04dc2fbe`. The Ground Truth SHA-256 was
`31897bc577c5eac7afb2e3d4f3035b37902d828244a48755c42f7aab285d139e`.
The Linux x86-64 run used CPython 3.12.14 and SQLite 3.53.1. It used one
warmup and ten in-process SDK measurements per query. The exact query uses
targeted lookup. The remaining queries use lexical acquisition.

| Query | SQLite EvidenceRecall@5 | Solr frozen EvidenceRecall@5 | SQLite ContextYield at 100 / 250 lines | SQLite SDK median |
| --- | ---: | ---: | ---: | ---: |
| Exact retrieval package | 1/1 | 1/1 | 1.0 / 1.0 | 12.23 ms |
| Parse source ref | 2/2 | 2/2 | 1.0 / 1.0 | 29.85 ms |
| Evidence-only integrity | 1/2 | 1/2 | 0.0 / 0.5 | 27.72 ms |
| Digest implementation | 1/2 | 0/2 | 0.5 / 0.5 | 34.24 ms |
| Source-read mapping | 0/2 | 0/2 | 0.0 / 0.0 | 33.12 ms |
| **Total** | **5/9** | **4/9** | | |

ContextYield at 500 and 1,000 lines matched the 250-line values. All
returned spans were checked against the pinned file checksums. The frozen
Solr run used a different producer environment and service topology. Use
its scores as a reference on the same labeled evidence suite.

Publishing 6,429 documents took 12.42 s, with first evidence at 12.45 s.
The checkpointed database occupied 103.56 MiB. The SDK measurement
process peaked at 163.30 MiB RSS over indexing, queries and sync. A
one-file Git working-tree delta took 5.05 s. Its document count, corpus
checksum and Semantic Corpus Digest matched an explicit rebuild. The
adjudicated symbol, resolved one-hop call and exact source line each
matched the frozen evidence. SQLite reports no graph capability.

## Installed wheel smoke at the original PR head

A clean working directory and separate environment loaded the built
wheel with its checked MCP dependencies. Doctor, registration, plan,
explicit rebuild, status, readiness, sync/noop and persisted search passed
through the installed CLI. Full and F1 retrieved the same evidence.
Registry-bound MCP returned search, symbol, relation and checksum-bound
source evidence. A fresh MCP process returned the same snapshot. The
current HTTP composition passed readiness, Full and F1 search, and source
retrieval in-process.

| Measurement on the same small fixture | Observed |
| --- | ---: |
| Warm registered SDK search, 10 calls, median | 4.81 ms |
| Fresh CLI process through `--help`, 5 runs, median | 261.38 ms |
| Fresh CLI process through Full search, 5 runs, median | 275.89 ms |
| MCP process launch through handshake | 597.51 ms |
| MCP F1 calls after handshake, 5 calls including the first, median | 9.34 ms |

The CLI and MCP figures include their process and protocol boundaries.
The SDK figures include application binding, SQL and response construction.

## Integrity and platform coverage at the original PR head

The adapter tests cover allowed roots, source identity, storage path
redirection, schema and fingerprint checks, incomplete snapshots, revision
and source checksum checks, query translation, concurrent publication,
rollback on process exit, removal, incremental equivalence, and a reader
holding its previous view during a sync.

The adapter's in-memory CREATE, INSERT and MATCH probe passed on Linux
x86-64 with CPython 3.12.14 / SQLite 3.53.1 and CPython 3.13.5 /
SQLite 3.46.1. The WSL and Windows probes recorded in issue #286 belong
to the feasibility study. WSL, Windows and macOS coverage for this
implementation remains documentary.
