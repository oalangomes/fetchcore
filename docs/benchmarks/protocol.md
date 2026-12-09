# Retrieval experiment convention

A promoted experiment records its **hypothesis**, **controlled variable**, **corpus and repository revision**, **Ground Truth**, **configuration and fingerprints**, **metrics**, **baseline**, **result**, **regressions**, and **conclusion**. Change one variable when possible; preserve raw artifacts and exact commands so results can be re-evaluated. Measure quality alongside p50/p95 latency, indexing throughput, context volume, and cost when applicable.

The frozen [baseline v1 protocol](baseline-v1.md) defines its own corpus, arms, metrics, and promotion rules. [Baseline results](results/baseline-v1.md), the [Solr latency investigation](results/solr-latency-investigation.md), and the [Solr ANN breadth gate](results/solr-ann-breadth.md) are point-in-time evidence, not current architecture or universal tuning guidance. Generic external regression tooling such as retrievalgate remains outside FetchCore; FetchCore owns deterministic retrieval behavior and metrics.

## Operational execution and publication

New suite measurements follow the [BENCH infrastructure and run-bundle standard](infrastructure.md). Artifact identity and integrity, execution completeness, operator review and native benchmark quality are separate decisions. Functional BENCH uses suite-specific logical resources on shared BENCH backends; performance uses explicitly authorized isolated Compose projects with external host-load attestation. Neither mode changes native metrics or claims consumer satisfaction.

The [Solr graph M0 spike](solr-graph-m0-2026-11-11.md) is a disposable
compatibility experiment for issue #30, not a promoted retrieval benchmark.

## Evidence efficiency

Use the frozen [ContextYield evaluator](../../benchmarks/baseline-v1/context_yield.py)
where a compatible artifact has ranked source spans and reviewed Ground Truth.
Record recall, rank, and useful line density at K alongside whole-result
prefix coverage and budgeted evidence recall at 100, 250, 500 and 1,000 lines.
Keep per-query misses and lower-budget regressions visible. Pair source-line
cost with candidate and backend calls, returned characters, serialized size
and stage latency when the acquisition exposes them.

For symbols, relations and maps, use reviewed canonical entity, relation
and path identities. Report proof coverage, output volume and traversal calls
under the declared selector and limits. When the response supplies an exact
source range, verify the requested revision and checksum. The
[SolrCloud diagnostic](results/evidence-context-yield.md) shows both
measurement approaches on a pinned corpus.
