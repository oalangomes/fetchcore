# Controlled SQLite v1 baseline

The hypothesis is that a persistent projection can improve lexical acquisition
over the workspace scanner and provide exact structural lookup. The intended
control is the existing Solr lexical backend. The primary
[paired run](paired-results.json.gz) covers all three arms on one GitHub
Actions runner. The initial [Cloud run](results.json.gz) covers SQLite and
the scanner. See the [qualification report](../../docs/benchmarks/results/embedded-sqlite-v1.md).

## Frozen inputs

| Corpus | Revision | Ground Truth | Ground Truth SHA-256 |
| --- | --- | --- | --- |
| FetchCore | `3bad35ece268c0e8c74bef799f5640ca04dc2fbe` | [Published 5-query suite](../evidence-context-yield/ground-truth.json) | `31897bc577c5eac7afb2e3d4f3035b37902d828244a48755c42f7aab285d139e` |
| RetrievalGate | `784d6e77db381960aebca5e6f944768a135b83e3` | [4 queries and seven requirements](retrievalgate-ground-truth.json) | `cc27366fdc9df9c851b15e7b59995bd07f138a585c3c8c17708f879e20c3b500` |

Use the same installed FetchCore producer and dependency set for each arm.
The raw cells include the corpus tree SHA, package versions, producer and
projection fingerprints in each indexed snapshot, and the SHA-256 of the
runner and Ground Truth. Both indexed arms use canonical extraction.
The scanner operates on the same committed workspace bytes using its native
scan and result windows. All arms use the same registered SDK requests with
default lexical acquisition, exact-unique routing on the one explicit path
per corpus, K=5, and the 100/250/500/1,000-line ranked-prefix budgets. No
relevance, ranking or latency threshold was set for this measurement.

Run one cell per process and use a new private state directory for each.
The runner creates a private clone at the frozen revision. It changes only
that clone for the one-file sync, then verifies a repeated sync is a no-op.

```sh
python benchmarks/embedded-sqlite-v1/run.py sqlite \
  /path/to/fetchcore-clone benchmarks/evidence-context-yield/ground-truth.json \
  /path/to/new-state
```

Repeat with `local-semantic` and `solr` and with the other repository and
Ground Truth. For Solr, use `--solr-config /path/to/operator.yaml` with the
[Developer Local Server guide](../../docs/guides/developer-local.md#server-with-an-owned-solr-resource).
Provision a fresh dedicated core for each corpus and record its version and
image digest. Supply `--solr-data /path/to/owned/core/data` to measure local
index bytes. Measure the Solr JVM separately from the SDK process when
reporting total memory. Run on a quiet host and capture all three arms in
the same measurement session.

Each query records one initial SDK call and ten warm calls. First evidence is
cumulative registration, plan and rebuild where applicable, and initial SDK
query times through the first hit set covering a complete labeled requirement.
It excludes process launch, service provisioning and checkout creation.
Sync times the registered Git delta after its commit. SDK process memory is
Linux peak RSS for the cell, including indexing and sync. Index bytes exclude
the checkout and registry. The separately recorded installed smoke includes
fresh CLI and MCP process paths.

The paired bundle includes the ranked spans, verified source checksums,
Solr image digest, container memory peak and individual capture hashes.
It came from the [successful run](https://github.com/oalangomes/fetchcore/actions/runs/48672346416)
on the [isolated benchmark workflow](https://github.com/oalangomes/fetchcore/blob/8d66d963424f167271856434f151d0a0732c6869/.github/workflows/sqlite-v1-paired-qualification.yml).
The paired gzip SHA-256 is
`13894d940279524731309709c5af613a02ebd1ae00e0a9cc8546f15d41562c06`.
Its uncompressed JSON SHA-256 is
`92cf77b443e81db5da8ba27c71069b76944a83f847e967517b0487be0d9011ba`.

The initial Cloud gzip SHA-256 is
`cc1c78adf335a6135de157ae1a6da6493976953aa1a8816bdd69497cc82e5893`.
The uncompressed JSON SHA-256 is
`197ce3d6b6c89bb39678a7a12c1655401253c6b251ff7352fe5cac4a2444da7e`.
The base and candidate failure comparison and installed smoke are in
[gate.json](gate.json).
