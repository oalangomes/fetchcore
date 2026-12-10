# Embedded SQLite v1 qualification

**DEFER.** The SQLite runtime and local verification gates passed. Promotion
is pending a live Solr lexical arm on the frozen replacement baseline.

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
ordered spans and raw runs. The FetchCore labels come from the published
evidence suite. RetrievalGate uses a newly frozen source-span rubric.
Both arms used the same installed CPython 3.12.14 FetchCore wheel and
registered SDK boundary on Linux x86-64. The SQLite arm used SQLite 3.53.1.
The scanner used its native bounded workspace scan. These results characterize
the new baseline.

| Corpus | Arm | EvidenceRecall@5 | Mean ContextYield at 100 / 250 / 500 / 1,000 lines | Warm SDK p50 / p95 ms | First evidence ms | Rebuild / sync ms | Peak SDK RSS MiB | Index MiB |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| FetchCore | Scanner | 1/9 | .20 / .20 / .20 / .20 | 1285.32 / 1604.79 | 15.99 | N/A | 43.21 | 0 |
| FetchCore | SQLite | 5/9 | .50 / .60 / .60 / .60 | 17.27 / 22.13 | 13567.80 | 7981.98 / 3449.36 | 160.53 | 103.59 |
| RetrievalGate | Scanner | 1/7 | .25 / .25 / .25 / .25 | 17.97 / 19.42 | 14.20 | N/A | 30.45 | 0 |
| RetrievalGate | SQLite | 7/7 | 1.00 / 1.00 / 1.00 / 1.00 | 6.31 / 7.99 | 219.87 | 120.79 / 92.36 | 35.55 | 1.46 |
| Both | Solr lexical | Unmeasured | Unmeasured | Unmeasured | Unmeasured | Unmeasured | Unmeasured | Unmeasured |

Latencies pool ten warm calls per query, including targeted lookups. First
evidence includes the indexed arms' plan and rebuild. The scanner found both
exact paths. Its native line matcher treats the seven multiword canonical
queries as phrases and returned no candidates for them. SQLite's BM25
translation admits individual query tokens. On FetchCore, it found both
parser requirements but neither source-read mapping requirement at K=5.
Those misses and the returned spans remain in the raw cells. Backend ranking
and acquisition settings held constant throughout.

Both SQLite cells found the expected definition and checksum-bound source.
The FetchCore SQLite cell recovered the reviewed call in 25.58 ms. The
RetrievalGate SQLite cell returned zero resolved calls for the expected
same-module call in 5.11 ms. The canonical producer omitted that call before
indexing, as verified on the pinned source document. Scanner source lookup
passed in both corpora. Dedicated symbol and relation lookup require a
persisted structural projection.

The environment had no running Solr or cached image. Docker Hub and the
Apache and Maven download routes returned HTTP 503. The archived Solr
numbers below are historical measurements. The current comparable Solr arm
remains pending.

## Runtime and final verification

The actual adapter needs SQLite **3.35.0** or later for `DELETE ... RETURNING`
and `AS MATERIALIZED`. The linked version is reported by doctor. A functional
file-backed probe exercises WAL, FTS5/BM25, a read-only materialized join
and deletion with foreign-key cascades. The adapter also checks WAL when
initializing the configured index. The probe passed on Linux x86-64 with
CPython 3.12.14 / SQLite 3.53.1 and CPython 3.13.5 / SQLite 3.46.1.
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
