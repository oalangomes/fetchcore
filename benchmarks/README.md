# FetchCore benchmarks

This directory contains **repeatable measurements of retrieval behavior** on
pinned repository sources with a stated hypothesis, control, Ground Truth and
explicit measurement protocol. Benchmarks yield observations, never consumer
satisfaction or semantic authority.

| Suite | Class | Purpose |
| --- | --- | --- |
| [baseline-v1](baseline-v1/) | Official, frozen | Nine-backend/mode retrieval matrix and ContextYield |
| [embedded-sqlite-v1](embedded-sqlite-v1/) | Controlled experiment | Registered lexical and targeted acquisition on pinned FetchCore and RetrievalGate corpora |
| [evidence-context-yield](evidence-context-yield/) | Diagnostic baseline | Read-only SolrCloud acquisition costs, reviewed line budgets and frozen replay |
| [historical-rebaseline](historical-rebaseline/) | Controlled experiment | Historical replay and paired BENCH measurements on the v31 producer |
| [knowledge-mapping](knowledge-mapping/) | Controlled experiment | Route, call and storage maps on pinned sources |
| [search-intent-v2](search-intent-v2/) | Controlled experiment | Paired serving/query representation comparison |
| [targeted-exact](targeted-exact/) | Controlled experiment | Exact acquisition and constrained fallback measurements |
| [sqlite-vector-feasibility](sqlite-vector-feasibility/) | Controlled experiment | Embedded exact vector acquisition and RRF compared with SQLite lexical and Solr. See the [frozen SQLite Vector v2 product baseline](sqlite-vector-feasibility/product-baseline.md). |
| [typed-knowledge-retrieval](typed-knowledge-retrieval/) | Controlled experiment | Pinned typed evidence and isolated backend retrieval |

The machine-readable [catalog](catalog.json) is a small inventory, not a new
benchmark runner. Experiment-specific results remain versioned under their
respective protocols. The frozen baseline and artifact checksums are unchanged.

**Not benchmarks:** synthetic extraction/security/provenance checks are under
[tests/acceptance/acquisition](../tests/acceptance/acquisition/). They may
collect timing diagnostics, but these are not promoted as retrieval/performance
benchmarks. Consumer agent/memory studies live under
[studies/repository-learning](../studies/repository-learning/).

Rules for a new benchmark: stable capability name (never an issue ID or work
slice), explicit hypothesis, corpus/revision, controlled variable, Ground
Truth, runner/environment identity, metrics, limitations, raw evidence and
comparability statement. One change at a time; no implicit backend rebuild.
See [experiment conventions](../docs/benchmarks/protocol.md).

## Operational standard

All **new** runs may use the shared [BENCH lifecycle and infrastructure standard](../docs/benchmarks/infrastructure.md). `benchmark_ops.py` creates a sidecar `bundle.json` with the native runner's output, verifies hashes and status, and enforces explicit review before immutable publication. `benchmark_infra.py` plans existing functional BENCH resources or run-scoped ephemeral performance Compose projects; neither runner nor ordinary CI creates Docker resources implicitly.

The native protocols retain their own scoring, Ground Truth and run semantics. The official baseline V0.1–V0.4 is not rewritten. A completed smoke or a successful offline preflight is not a promoted benchmark result.
