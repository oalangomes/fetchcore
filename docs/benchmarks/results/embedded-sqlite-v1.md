# Embedded SQLite v1 qualification

**BLOCK for promotion.** The adapter smoke and storage tests passed. The
feasibility prototype, its exact corpus manifests, frozen 21-requirement
Ground Truth and raw runs were unavailable in this task's workspace and
repository references. The direct qualification required by
[issue #286](https://github.com/oalangomes/fetchcore/issues/286) remains open.

## Published feasibility study

Issue #286 records EvidenceRecall@5 of 9/21 for SQLite, 0/21 for the scanner
and 10/21 for Solr lexical. It records median latencies of 6.81 ms in
FetchCore and 1.77 ms in RetrievalGate, first evidence in 15.67 s, incremental
sync in 8.50 s, and a 75.97 MiB SQLite file. Those figures are reported
study results. The corpus and transport below have their own identities.

## Adapter measurement on the published evidence suite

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

## Installed wheel smoke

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

## Integrity and platform coverage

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
