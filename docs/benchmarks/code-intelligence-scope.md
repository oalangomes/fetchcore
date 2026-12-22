# Code Intelligence v2 · repository scope replay

## Incident and intervention

The restricted Stage 1 record contains one completed `find_symbol` call. It
supplied an explicit repository distinct from the one bound to the frozen
SQLite lexical publication and returned `unauthorized_repository`. The session's
publication receipt matched the prepared publication, including the pinned
revision and database digest. The request had no explicit revision or padded
symbol selector. The telemetry and the original repository ID, source path,
symbol and revision stay in restricted custody. [Pilot closeout](../../studies/codex-utility/CLOSEOUT.md) · [#304](https://github.com/oalangomes/fetchcore/issues/304)

The [pilot adapter](../../studies/codex-utility/corpus.py) starts the MCP server
with the receipt's repository, revision and source scope.
`find_symbol` forwards the caller's repository unchanged. The application
validates the request, trims symbol whitespace and checks the repository
binding before path validation, snapshot access or structural lookup. An
explicit foreign ID stops there. The sanitized replay reproduced the category
with a single bound repository and a foreign ID, then recovered the declaration
with the exact bound ID and with the field omitted. On the registered CLI, the
synthetic foreign ID is unregistered and yields `repository_not_found` before
the lookup. [Application boundary](../../src/fetchcore/application/service.py) · [MCP adapter](../../src/fetchcore/serving/mcp.py)

The baseline MCP tool description described exact symbol matching and coverage
but gave no rule for choosing the repository. The candidate advertises the
existing scope rule in `tools/list`: for the repository bound to a
single-repository server, omit the field or send the exact canonical ID. The
wrong explicit ID continues to fail closed. Keep requests for other
repositories on servers authorized for those repositories.

This is distinct from the whitespace selector defect already fixed by
[#311](https://github.com/oalangomes/fetchcore/pull/311) in v0.0.2. The replay
found no loss in extraction, canonical identity, relation construction,
projection or lookup on the authorized controls. It uses synthetic Git
materializations and does not replay private corpora or run an agent pilot.

## Trace and acceptance criteria

| Layer | Control and expected outcome |
| --- | --- |
| Acquisition and extraction | Four fixed source files in Git. The qualified Python declaration is `catalog.publish` at `src/catalog.py:1–2`. Java package `demo` contains two overloads at `Types.java:3–4`. |
| Identity and canonical knowledge | A simple `publish` returns both source locations. A qualified name, exact path or canonical key narrows the result. Overloads have distinct IDs. Missing, wrong-case and wrong-package selectors yield a supported empty result. Preserve both Git revisions and the source digest calculated independently from the fixture bytes. |
| Relation resolution | `src/order.py:4` calls the named import from `src/catalog.py`. The call on line 5 has a dynamic receiver and must stay unresolved. The exact target has one incoming call. The unresolved observation has no target identity or target source reference. |
| Projection and retrieval | Canonical declaration and reverse lookup keys contain the expected identity. The two real publications recover identical definitions and relation evidence. Remove the exact call in the next commit, retain the unresolved observation, then require sync and rebuild to agree on snapshot digests, fingerprints and navigation results. |
| Serving | Compare full decoded SDK, CLI JSON and MCP stdio evidence for the authorized declaration, lookup controls, directed relations and bounded source. Preserve error categories and the MCP request and result schemas. Test optional graph readiness and fail-closed behavior by profile. |

The ground truth uses the fixture text, not a baseline result as the oracle.
Seven expected declaration occurrences span eight selectors. A declaration
can count more than once when selected by different keys. Precision and recall
must both be 7/7 within those selectors. The expected outgoing exact-call set
contains one occurrence, and its reverse lookup must recover the same
identities. A second observed call must remain unresolved. Source checks require
the same repository, revision, line bounds and whole-file checksum. Zero
unexpected exact links and stable payloads are acceptance gates. A timing change
requires investigation when reproducible on repeated passes. This small fixture
has no production latency SLA.

## Capability matrix

Each cell applies to the evaluated SDK, CLI and MCP stdio surfaces. The CLI
requires a registered repository argument for `find-symbol`. Capability
claims apply to the indicated profiles and fixture, with other extraction
languages and hybrid/remote deployments outside this replay.

| Capability | SQLite lexical | SolrCloud lexical |
| --- | --- | --- |
| `find_symbol`, including homonyms, package qualification, overloads and identity | Supported and validated. Returns all matching canonical definitions up to the bound. | Supported and validated with the same controls. |
| `get_related` outgoing, cross-file call | Supported and validated. The direct named import resolves. The dynamic receiver stays unresolved. | Supported and validated with the same distinction. |
| `get_related` incoming, cross-file call | Partially supported. The fixture returns the exact reverse call with 3/4 sources supporting cross-file resolution. | Partially supported with the same coverage. |
| Other relation families and their directions, including `references` | Not validated in this replay. The contract defines filters and coverage per family. Incoming edges require a resolved target and an incoming index key. | Not validated in this replay, with the same contract and proof requirements. |
| Navigate across files and modules | Supported and validated for the fixed Python named import and exact qualified lookups. | Supported and validated for those controls. |
| `get_source`, source provenance | Supported and validated with exact revision, span and checksum. SQLite can return a physical publication generation. | Supported and validated with exact revision, span and checksum. Source reads in this profile omit the SQLite generation field. |
| `navigate_graph` | Unsupported. The graph request fails explicitly, while one-hop queries work. | Supported and validated with an explicitly built compatible graph. SDK rejects the stale graph after a knowledge-only sync. |

Two definitions with the same simple name are legitimate multiple results, not
a defective selection. Observed calls and resolved links have different
guarantees. One tested relation family does not qualify every static relation.
The accepted scope of [#26](https://github.com/oalangomes/fetchcore/issues/26)
and [#267](https://github.com/oalangomes/fetchcore/issues/267) supplies broader
impact and mapping evidence, including published limits. The semantic digest
and graph binding from [#268](https://github.com/oalangomes/fetchcore/issues/268)
are exercised through existing publication contracts.

## Reproduce

Use the same Python environment with the repository's `[dev]` dependencies.
Run from this checkout so that both arms use the same replay script. The
SolrCloud endpoint must be an explicitly disposable instance with both
`fetchcore-projection-v3` and `fetchcore-graph-v1` configsets. The probe
creates isolated aliases and generations. Dispose of the cluster when finished.
The SQLite arm uses a temporary directory.

```bash
baseline=$(mktemp -d)
git archive 523d251e285a73ec1c151ec63d3d2104829a5a5f src | tar -x -C "$baseline"
PYTHONPATH="$baseline/src" python -m scripts.bench.code_intelligence_scope
PYTHONPATH="$baseline/src" python -m scripts.bench.code_intelligence_scope \
  --solr-url http://127.0.0.1:8983/solr
PYTHONPATH="$PWD/src" python -m scripts.bench.code_intelligence_scope
PYTHONPATH="$PWD/src" python -m scripts.bench.code_intelligence_scope \
  --solr-url http://127.0.0.1:8983/solr
```

Expected fixture commits are `b48ac5bc1d68244170f5abb8c061e1e65286eed2`
and `fdac14bdaa73e8018b797ed8e5d6adfe9080f6ec`. The first arm loads v0.0.2
source from the public tag commit. The changed variable is the advertised
description. Same environment, inputs and limits apply to both arms.

The script prints schema, fingerprints, quality counts, compact evidence
volume, hashes of the decoded payloads and p50/p95 from 25 successful
`find_symbol` lookups after controls. SDK and MCP timings use initialized
services, MCP includes the stdio round trip, and CLI includes subprocess startup.
The evidence comparison excludes the independently generated SQLite source
publication ID and compares graph edges rather than timing and generation
diagnostics. Published times are descriptive for a tiny fixture.

## v0.0.2 comparison

Sequential runs used CPython 3.11.16, SQLite 3.53.1, MCP 2.3.0 and a
loopback SolrCloud 9.10.1 instance running the Apache binary distribution.
Each arm recovered 7/7 expected declaration occurrences, with no unexpected
declarations. Outgoing and incoming each recovered 1/1 expected exact call,
with zero false exact links. The forward read retained the unresolved call
as evidence. The declaration path had 1/1 supported sources, outbound call
observations 1/1, and incoming resolution 3/4. Incremental and rebuild snapshots
agreed after the call removal on both profiles.

| Profile and surface | v0.0.2 p50 / p95 (ms) | Candidate p50 / p95 (ms) |
| --- | ---: | ---: |
| SQLite SDK | 6.33 / 6.91 | 6.43 / 6.99 |
| SQLite CLI JSON | 269.85 / 274.67 | 270.23 / 285.73 |
| SQLite MCP stdio | 8.61 / 9.42 | 8.66 / 9.08 |
| SolrCloud SDK | 10.04 / 11.72 | 9.76 / 10.97 |
| SolrCloud CLI JSON | 259.24 / 263.62 | 262.66 / 275.99 |
| SolrCloud MCP stdio | 12.67 / 13.75 | 12.40 / 13.36 |

The canonicalized `find_symbol` response stayed at 1,388 bytes with the same
digest across both profiles and arms. Within each profile the aggregate
evidence digest and the MCP input and output schemas also matched exactly.
The lookup-time directions varied by surface. The measurements give no basis
for a performance improvement claim. The separate catalog regression failed
on v0.0.2 and passed after the description changed.

| Profile | Evidence digest, identical before and after |
| --- | --- |
| SQLite | `1d0651446fb2101c42994c8831cdb5d9274efc9f7cc665a5fa0bfce9ee9ec8c3` |
| SolrCloud | `8375032407254c4a1c40c9050f4f0f4f78c9a4b5849ba734d4b03349bc5038a3` |

The experiment does not measure whether a coding agent chooses the correct
scope more often after reading the description. It establishes that clients
can discover the binding rule, that following the rule recovers the control,
and that a foreign ID continues to be rejected.

## Independent review and decision

The independent reviewer traced the guard and exercised it with a store that
would fail if consulted. The foreign ID was refused before store access on
SDK and MCP. Omitting the repository with multiple SDK bindings also failed
before store access. The reviewer compared all four sanitized reports and ran
55 focused tests. The review caught an incorrect initial Python qualifier
expectation, which the replay now tests with `catalog.publish`. The reviewer
did not access the restricted record.

**ACCEPT for the technical scope of #307.** The incident is attributable to
repository binding and the intervention is confined to the MCP catalog. The
candidate has equivalent structural and source evidence on the two evaluated
profiles. The results do not establish behavior for all languages, relation
types or deployments, or a lower error rate in future agent sessions.
