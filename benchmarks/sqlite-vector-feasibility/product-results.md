# SQLite Vector v2 product qualification

The existing SQLite adapter now offers optional exact dense and hybrid
retrieval. The qualified configuration uses sqlite-vec 0.1.9 and 64-position
vec0 chunks. The [scalar DEFER report](RESULTS.md) and
[vec0 BENCH qualification](performance/RESULTS.md) remain frozen.

## Installed contracts

An installed FetchCore wheel published a lexical index, explicitly rebuilt
it with the vector projection enabled and reported a no-op on compatible
sync. The publication reproduced the archived canonical revision, document
count, corpus checksum, semantic corpus digest and projection fingerprints.
The existing document cache supplied every distinct frozen serializer input.
The product persisted the original float32 vector bytes for all 9,002
NeuroTrack documents. The measured publication generated zero document
embeddings.

The operator-authored config used the same embeddinggemma deployment.
All 27 query embeddings matched the frozen float32 receipt before the
comparison. The SDK, CLI and stdio MCP returned identical ranked IDs,
source references, revision and source checksums for each measured mode.
The six independent holdout queries remain historical because the archived
holdout has no query vector checksums.

| Open search corpus | Cutoff | Lexical | Dense | Hybrid/RRF | Dense recall at 20 / 80 |
| --- | ---: | ---: | ---: | ---: | --- |
| NeuroTrack canonical | 20 | 29/42 | 35/42 | 38/42 | 1.00 / 1.00 |
| FetchCore | 5 | 4/8 | 4/8 | 5/8 | 1.00 / 1.00 |
| RetrievalGate | 5 | 6/6 | 6/6 | 6/6 | 1.00 / 1.00 |

There were zero ranked-list differences from the frozen SQLite controls for
these cases. Registered exact-targeted and structural operations, lexical
operation without the extension, model identity rejection, delta, restart,
rollback and concurrent reads were also exercised in the adapter tests.

## Operational gates

The original latency gate measures the SDK search and response construction
with provider time removed. The qualified path passed all original latency
gates on the primary corpus. The 20 queries supplied 200 timed SDK samples
per mode after the first observations. The CLI and MCP checks used one
observation per case. Backend stages are recorded independently from CLI
process start and the full MCP round trip.

| NeuroTrack hybrid | Acquisition p95 | Backend without provider p95 / p99 | Wall without provider p95 / p99 |
| --- | ---: | ---: | ---: |
| SDK | 32.1 ms | 91.0 / 118.2 ms | 117.8 / 246.4 ms |
| CLI | 34.2 ms | 148.6 / 157.7 ms | 556.8 / 577.2 ms |
| stdio MCP | 28.0 ms | 87.2 / 135.8 ms | 292.5 / 504.1 ms |

SDK acquisition p95 was 35 ms in dense and 32.1 ms in hybrid, below 80 ms.
The SDK hybrid wall p95 and p99 meet the 150 ms and 250 ms limits. The cold
CLI and MCP wall percentiles describe additional process and transport costs.
Those wall percentiles exceed the original SDK limits. The measured scope
does not establish an equivalent transport latency guarantee.

The persisted vector projection was 1.10×, 1.11× and 1.40× the raw vector
volume in NeuroTrack, FetchCore and RetrievalGate respectively. The
installed SDK's hybrid RSS increased by 15.9 MiB in an isolated probe
against a compatible NeuroTrack snapshot. These meet the 2× and 256 MiB
limits. The vector extra installs one pinned wheel.

## Native wheel smoke

| Platform executed | Python / SQLite | Installed operations |
| --- | --- | --- |
| Linux x86-64 on WSL | 3.15.3 / 3.55.0 | Doctor, lexical rebuild, dense rebuild, no-op sync and SDK/CLI/MCP search in all three modes |
| Windows AMD64 | 3.12.1 / 3.43.1 | Doctor, lexical rebuild, dense rebuild, no-op sync and SDK/CLI/MCP search in all three modes |

The corpus qualification used the wheel from the SQLite runtime
implementation commit. The native smoke used a later wheel with Windows
local path normalization and binary file reads. The SQLite adapter and
application retrieval source are identical across these revisions. The
Windows smoke verifies that CRLF files are read as bytes and accepted
without relaxing source traversal checks. Other wheel targets listed by
[sqlite-vec 0.1.9](https://pypi.org/project/sqlite-vec/0.1.9/#files) have
documentary distribution coverage. They were outside the executed matrix.

## Reproduction and evidence

Run [product.py](product.py) with the original installed producer environment
and a built FetchCore wheel that includes the runtime change. Provide the
authorized workspace, archived SQLite database, private receipt, lexical
capture and verified query receipt from the prior BENCH. The script checks
these inputs, seeds the existing document cache and uses the installed
CLI to publish to a new data directory. Invoke [wheel_smoke.py](wheel_smoke.py)
with an installed wheel and the matching localhost Ollama deployment for a
small native-platform check.

Publish only the [aggregate results](product-evidence/aggregate.json),
[manifest](product-evidence/manifest.json) and
[checksums](product-evidence/SHA256SUMS). Source material, queries, vectors
and individual retrieval evidence remain in the authorized BENCH workspace.
