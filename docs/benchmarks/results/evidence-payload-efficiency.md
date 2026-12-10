# Evidence payload efficiency

**PASS for the controlled experiment. BLOCK for promoting a reduced server payload.**
Consumers that receive both MCP forms can render only one and keep the complete
decoded evidence. The current SDK, CLI, MCP and HTTP contracts stay in force.
Issue [#280](https://github.com/oalangomes/fetchcore/issues/280) follows the
[#76 baseline](evidence-context-yield.md) published in
[PR #279](https://github.com/oalangomes/fetchcore/pull/279).

## Composition and hypotheses

| Boundary | Current composition |
| --- | --- |
| Python SDK | `RetrievalApplicationService.search` returns `KnowledgeSearchResponse`. Its mapping includes ordered `SearchResult` objects, execution metadata and optional telemetry. The hit carries source text, slice and file identity, and typed evidence. |
| CLI | `search --json` wraps the SDK mapping with repository and command status. Human output already renders a 1,000-character preview, location, revision and an exact source command when available. |
| MCP | Search, symbol lookup, related lookup and source reads return a mapping. MCP 2.3.0 exposes it as structured content and as indented JSON text. Graph navigation already supplies compact JSON text plus the same full structured graph. |
| Search Lab HTTP | `POST /api/search` returns the SDK mapping as one object. Source and structural endpoints have their own bounded contracts. |

- **Evidence and provenance.** Hit text, type, repository-qualified source
  reference, revision, coordinates, slice checksum, file checksum and chunk
  reference identify a citation. `EvidenceObservation` adds subtype, value,
  observation provenance and its own coordinates and attributes. Projection
  v3 repeats these provenance keys on each identifier, path segment, import
  and target. Equal field values are redundant encoding. Distinct observations
  sharing a value or span can still express different facts.
- **Query match and relations.** `QueryMatchEvidence` names a signal, matched
  values, channel and derivation. Many plain queries had no typed matches.
  `SearchRelationship` carries a type, target and discovery reference, without
  resolution proof. A resolved `get_related` result and a graph path carry
  stronger, separately reviewed provenance. Graph coverage and inconclusive
  observations qualify the path. Ambiguous entities must remain explicit.
- **Diagnostics and follow-up.** Query translation, candidate traces, raw
  provider scores and latency support diagnosis. Truncation, coverage,
  statuses and fingerprints qualify what was observed, so the experiment
  keeps them. `get_source` can retrieve text using the whole-file checksum.
  It cannot reconstruct omitted typed observations or exact acquisition traces.

Hypotheses were that one MCP representation preserves all evidence, optional
diagnostic fields offer a small reduction, selecting observations by query
signals offers a larger reduction with a risk to indirectly relevant facts,
and deferring source text trades first-response size for later reads.

## Controlled replay

Captured the full mappings in read-only SolrCloud at
`3bad35ece268c0e8c74bef799f5640ca04dc2fbe` using the pinned production image
and CPython 3.15.3. The knowledge alias, graph alias, snapshot, producer and
retrieval configuration match #76. All 130 ranked samples matched the #76
candidate IDs, order and source provenance. The four structural operations
each reproduced their adjudicated unit across ten repetitions. The
[protocol and artifacts](../../../benchmarks/evidence-context-yield/README.md#payload-efficiency-replay)
contain raw mappings, measured source reads and replay results.

The ranked rubric uses #76's Git-reviewed required spans and adds
[source-reviewed typed observations and observed relationships](../../../benchmarks/evidence-context-yield/payload-ground-truth.json).
The observations and relationship predicates use source path, containing span
and typed identity. The rubric does not depend on backend scores or which
variant returned a field. The structural check uses #76's reviewed exact
entity, resolved call, path with partial extraction coverage, and bounded
source line. The available structured fixture has no ambiguous-entity case.
C–E operate only on ranked results. The four structural shapes are compared
under A/B and stay complete.

| Arm | Difference |
| --- | --- |
| A | Current MCP tool-result body with both forms. Both are decoded and compared to the same SDK mapping. |
| B | Client renders one complete structured object. The MCP server still sends A. B also represents the single-object comparison point for SDK/HTTP and C–E. |
| C | Explicit diagnostic field selection on B. Exclude named candidate traces, backend query bodies, score distributions and raw hit scores. Include omitted field names. |
| D | Keep the full fields of B and select observations by exact normalized values from canonical query tokens, anchors, matched signals and typed match values. Include counts for available and omitted observations. Keep every observation when the request has no usable signals. |
| E | Keep B's typed payload and defer each hit's text with explicit source reference, file checksum, revision and bounds. Read those ranges using the existing `get_source` contract. |

All variants keep the same candidates and order. The replay checks identity,
types, coordinates, both checksums, typed matches and relationships. Search
uses the same live acquisition duration for all five arms. The timing columns
below are offline encoding on complete mappings, including variant selection
for C–E. They exclude HTTP framing, network, and model processing.

## Ranked results

Volume columns sum the per-cell medians for 13 ranked cases. A is the MCP
tool-result body and the other rows are the single compact object. Evidence,
observations and relationships count reviewed rubric entries per case,
including repeated entries across acquisition arms. Lines count the ranked
source stream once. A client that prints both MCP forms can see each content
span twice. Counts for A/B/C/D/E refer to the first response unless specified.

| Arm | MB / M chars | All source / code lines | Reviewed spans complete / 25 | Useful observations / 12 present in A | Useful relations / 8 present in A | Encoding p50 range |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 6.912 / 6.912 | 1,601 / 457 | 10 | 12 | 8 | 0.14–2.87 ms |
| B | 2.933 / 2.933 | 1,601 / 457 | 10 | 12 | 8 | 0.10–2.12 ms |
| C | 2.892 / 2.892 | 1,601 / 457 | 10 | 12 | 8 | 0.08–2.14 ms |
| D | 0.458 / 0.458 | 1,601 / 457 | 10 | 2 | 8 | 0.08–0.35 ms |
| E | 2.870 / 2.870 | 0 / 0 | 0 | 12 | 8 | 0.09–1.97 ms |
| E after all source reads | 2.971 / 2.971 | 1,601 / 457 | 10 | 12 | 8 | Additional 0.012–0.157 ms of SDK encoding per case |

The first A–D source streams carry 79,524 chars. The E follow-ups carry
79,463, reflecting the source reader's final newline convention. Every
range from E matched the original bounded text after removing one final
LF from the search projection. Review thresholds concern the delivered
facts and spans, independent of that encoding detail.

| Source-evidence metric | A, B, C, D | E first | E after reads |
| --- | ---: | ---: | ---: |
| EvidenceRecall (10/25 across cases) | 40.0% | 0% | 40.0% |
| Mean per-case EvidenceRecall | 42.3% | 0% | 42.3% |
| Mean per-case SpanCoverage@5 | 42.3% | 0% | 42.3% |
| Mean ContextYield at 100/250/500/1,000 lines | 38.5/42.3/42.3/42.3% | 0/0/0/0% | 38.5/42.3/42.3/42.3% |

These source metrics do not credit typed observations a second time.
D loses 10 of the 12 useful observations that were present in A, including
`_LINE_FRAGMENT`, the `unquote` observation, the digest declaration, its
`sha256` format marker, and the package filename observation. The text and
observed call relations in those cases remain available. The source-read
mapping case still misses both #76 spans across all three acquisition arms.
The [per-case data](../../../benchmarks/evidence-context-yield/artifacts/payload-efficiency.json)
identifies regressions and full counts, including cases with no recovered fact.

## Volume and follow-up costs

- **B, duplicate rendering.** Rendering both forms would deliver 6.638 M
  chars across the ranked cases. Rendering only the compact structured object
  yields 2.933 M chars, a 55.8% reduction in rendered characters in that
  comparison. At the same compact encoding the duplicate alone costs one
  extra copy, so removing it saves 50%. Decoded evidence, unique lines and
  semantics are equal. MCP traffic remains the A size. K3 confirmed equal
  decoded content for 167 successful calls across Open WebUI and green-gis
  and both forms were rendered in 25/40 sessions. K3 search medians fell from
  801,263 to 350,016 and 126,943 to 54,838 rendered chars respectively in the
  offline B replay. K3's earlier compact graph encoding results were transport
  measurements. Neither result measures new model-session token savings.
- **C, diagnostics.** 1.4% smaller across ranked cases, with approximately
  0.4–3.6% saved for broad queries and 16.9% in the one exact lookup.
  It retains the reviewed proof and omits data needed for backend debugging
  or fusion replay. Initial C plus a full repeat is 5.825 MB if the consumer
  then asks for all omitted diagnostics. This total is a measured-size
  full-repeat model. It cannot restore the original request's transient
  timings exactly.
- **D, observations.** 84.4% smaller in aggregate. The 12 broad queries
  saved 62.1–92.2%. Observations occupy about 2.56 MB of the 2.93 MB single
  mappings, with 2.13 MB in repeated provenance keys within hit observation
  lists. This last figure is field attribution, with braces and separators
  excluded, and is not a measured savings claim. Normalized relationship
  objects account for 103 kB, hit metadata 82 kB, ranked text 84 kB and
  response metadata 60 kB. Typed query matches account for 580 bytes. D
  has no existing endpoint for the omitted typed observations. A repeated
  full search, modeled using the same pinned samples, would raise the total
  to 3.392 MB and incur another acquisition.
- **E, source follow-up.** The initial aggregate saves 2.2%, with three
  cases growing due to selectors. Reading every original range adds 61
  sequential source calls across the 13 case medians, 1–5 per case, and
  102 kB. Additional SDK acquisition p50 ranges from 0.20 to 7.91 ms
  per case and made zero Solr calls under this binding. Total bytes are
  1.3% higher than B. A client reading only some ranges can spend less, at
  the cost of receiving only those ranges. The benchmark does not assume
  that the client knows which references are sufficient.

Initial ranked SDK acquisition p50 ranges from 3.25 to 26.14 ms, the same
per paired response. Acquisition p95/p99, serialization p50/p95/p99 and
additional source-read costs are recorded per case. Ten samples per cell,
a single live corpus for C–E, repeated candidates across acquisition arms,
and a reviewed subset of facts limit generalization. K3 is separate replay
evidence for B. No fresh model-session behavior or semantic satisfaction was
measured.

## Architecture decision

Use one existing MCP representation at the point of consumption when the
client supports it. Preserve the fallback and full payload for text-only
clients. The [CLI/MCP reference](../../reference/cli-mcp.md#consume-mcp-results)
documents the choice. This has zero runtime contract cost.

Keep C, D and E as offline variants. C's broad-query savings do not justify
an additional cross-transport diagnostics contract in this slice. D fails
typed-observation retention despite identical span recall. E delays all source
facts on the first response for a small size benefit and increases total cost
when every original span is needed. Its source read remains available to
consumers for deeper investigation. This PR records the benchmark and
consumer guidance.
