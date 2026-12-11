# Bounded Impact Analysis v1 qualification

Qualification for [issue #26](https://github.com/oalangomes/fetchcore/issues/26)
starts at FetchCore revision `a33de83fe47db8d12ca2d8bcad52821a8c9ee25d`. The
local adoption snapshots supplied four incoming-navigation cases. Their
measured incoming extraction coverage was partial across the four corpora.

## Structural Ground Truth

| Case | Independent source observation | Qualified relation in each direction, before → after | Reverse-key documents, before → after |
| --- | --- | --- | --- |
| alan-tools | A direct `install_one → safe_source` call at line 184 in `codex/wire-catalog.py` | Missing → resolved | 0 → 1 |
| FetchCore | A direct call from `RepositoryIndexApplicationService.run` to `build_index_context` at line 788 in `src/fetchcore/application/indexing.py` | Missing → resolved | 0 → 1 |
| RunnerOps | `build_review` selects a callable through an injected provider or conditional alias at line 920, then invokes that alias at line 922 | No resolved `build_review → invoke_ollama` in either arm | 0 → 0 |
| NeuroTrack_MS | An imported JavaScript function called directly by the server startup routine | Resolved → resolved | 2 → 2 |

Ground Truth was established from the committed source at the indexed revisions
before using the navigation results. The local evidence includes revisions,
source checksums, identities and SQLite snapshot digests. The table publishes
the observations and aggregate measurements. Private source traces stay local.

For the mandatory case, the original lexical Python pass omitted the bare
non-imported call. The candidate AST observes it and verifies lexical global
lookup against the same module's single earlier undecorated declaration. The
existing corpus resolver joins the two canonical declaration identities.
Projection v3 round-trips the complete semantic relation. The SQLite generation
contains its reverse key. Outgoing and incoming return the exact edge with the
source line and both checksums at the selected revision. The FetchCore case took
the same path. The NeuroTrack_MS call already reached both directions through
the existing import resolver. Partial repo-wide coverage persisted even where
the targeted call was found.

Per direction, recall in the reviewed positive cells moved from **1/3 to 3/3**.
Precision among returned expected-pair links was **1/1 before and 3/3 after**.
The conditional RunnerOps pair contributed zero false links in each arm.
Automated controls cover local shadowing, a second file with the same name,
non-direct aliases, forward call sites, duplicate declarations, competing
assignments/imports, and dynamic test evidence. These metrics describe the
labeled cases. Incoming coverage from the adoption snapshots ranged from
14/139 supported sources in alan-tools to 670/887 in NeuroTrack_MS. The adoption
run included local source state. The controlled arm used tracked source
archives, which accounts for the different RunnerOps and NeuroTrack_MS document
counts between the adoption receipt and the controlled corpus.

## Acquisition and context

Both controlled arms rebuilt the same pinned Git archives into disposable
SQLite lexical stores. The four corpus sizes were 668, 6,960, 1,788 and 9,131
documents respectively. The same Python executable ran both arms. Navigation
used the SDK against the stored generation. One warm-up preceded 15 timed
samples for each operation. JSON size is the compact response excluding
transport envelope. Samples share the workstation and describe only the tested
calls.

| Repository | Outgoing p50 ms, before → after | Incoming p50 ms, before → after | Outgoing bytes, before → after | Incoming bytes, before → after |
| --- | ---: | ---: | ---: | ---: |
| alan-tools | 10.36 → 7.79 | 9.30 → 7.11 | 16,711 → 21,908 | 1,428 → 2,725 |
| FetchCore | 49.93 → 55.76 | 62.51 → 73.58 | 27,232 → 35,260 | 2,257 → 3,623 |
| RunnerOps | 17.13 → 18.82 | 17.34 → 11.97 | 3,483 → 34,263 | 1,467 → 1,467 |
| NeuroTrack_MS | 47.11 → 45.66 | 56.10 → 50.02 | 26,717 → 26,717 | 2,738 → 2,738 |

The RunnerOps outgoing request starts from `build_review`. It returns more
same-module helper calls. The selected reverse lookup for `invoke_ollama`
still has zero candidates. A bounded impact response can include more
provenance than a single relation lookup, so clients can reduce the type,
path, depth and result limits for routine tasks.

| Repository | Impact p50 / p95 ms | Symbol / relation lookups | Compact JSON bytes |
| --- | ---: | ---: | ---: |
| alan-tools | 20.15 / 25.55 | 1 / 3 | 23,183 |
| FetchCore | 126.10 / 154.10 | 1 / 3 | 22,965 |
| RunnerOps | 48.67 / 72.55 | 1 / 2 | 16,321 |
| NeuroTrack_MS | 84.98 / 96.31 | 1 / 3 | 14,229 |

The impact probe selected one span in the target declaration, requested calls
and tests, and used depth 2, limit 12 and an expansion budget of 12. The SQLite
regressions cover Git changes, rename and removal, retained base evidence,
canonical checksum/revision, and equality of impact output after incremental
publication and rebuild. They also exercise SDK, CLI and MCP output parity.
The live backend CI fixtures verify the same structural contract with native
storage. This qualification measures exact relations. RetrievalGate was
unnecessary for the ranking-independent comparison.

## Coverage limits and self-dogfood

Python proof covers direct calls with a statically supported same-module
binding. Aliases selected at runtime, reflective rebinding, decorated targets,
shadowing, and ambiguous or unsupported forms limit the resulting evidence.
Existing providers continue to determine coverage for imports, dependencies,
references, inheritance and tests. Git discovery selects whole paths. A caller
that already has a line diff can supply side-specific spans. Historical
observations require a retained compatible generation.

The prior [self-dogfood run](https://github.com/oalangomes/fetchcore/actions/runs/48858174842)
failed in **Discover and prepare Solr resource**. Its archived preflight
reported `service_unavailable` (HTTP 503) against the standalone endpoint.
At that boundary the tool propagates a response from a reachable endpoint.
Provisioning is reserved for connection refusals, connection failures and
timeouts. Indexing and evaluation were skipped. The artifact establishes the
failure stage and category, with insufficient detail to attribute the server's
503. The separate [operational workflow](https://github.com/oalangomes/fetchcore/actions/runs/48858473174)
completed sync and serving reconciliation.
