# Evidence recall and context yield on SolrCloud

**PASS for the evaluation baseline.** The SolrCloud v31 sample answers which
of its paths recovered the reviewed evidence, where it appeared, and what it
cost. The results do not establish acceptance thresholds for general retrieval
quality. Four unanchored queries across three channels, one exact lookup and
four structured operations produced 170 measured observations. The operational
knowledge and graph aliases and the knowledge snapshot matched before and
after collection. The protocol, raw timing observations, pinned identities,
and offline results are in the [benchmark directory](../../../benchmarks/evidence-context-yield/).

## Evidence inventory

| Source | Reused evidence | Comparability and limits |
| --- | --- | --- |
| [#74](https://github.com/oalangomes/fetchcore/issues/74), [#75](https://github.com/oalangomes/fetchcore/issues/75), [baseline V0.1–V0.4](../../../benchmarks/baseline-v1/artifacts/README.md) | Existing scoring and frozen NeuroTrack_MS `74ce3244956a65baed61f1dae6f498cb2be4f3b7` Ground Truth. Reproduced the JSON and Markdown for each release byte for byte with the offline evaluator. | Reuse within each release and compatible arms. The release corpus, configuration and producer differ from the current v31 sample. |
| [#34 targeted/exact](../../../benchmarks/targeted-exact/README.md) | Replayed the canonical and legacy ranked spans. Both anchor representations yield 1.00 at 100L for medication update and 0.00 for architecture overview. The latter reaches 1.00 at 250L. Identical budgeted EvidenceRecall. | Per representation, 80 successful exact observations and 80 typed rejections in the disabled control. The rejected control has no evidence or line payload to measure. Exact uniqueness does not guarantee a fit at 100L. |
| [SearchIntent v2](../search-intent-v2.md) | The six-query serving comparison has path-level outcomes. The NeuroTrack evidence matrix separately preserves ranked spans, Ground Truth/configuration fingerprints and per-query ContextYield by representation. | Use the original paired representation comparison only. The path-only evidence cannot establish span coverage or line density. |
| [Typed knowledge](typed-knowledge-retrieval.md) | The quiescent r4 capture separates API route canonical-ID recovery from Markdown span yield. Six unique route paths recovered in both targeted adapters. | API pointers lack reviewed line ranges. Keep entity metrics and the original isolation attestation. The r4 run has its own projection, fixture and producer. |
| [Knowledge mapping / K3](../automatic-knowledge-mapping.md) and [one-hop relations](../get-related-1hop-2026-11-16.md) | Reviewed entity, relation and path identities, fixed-request payloads, and 40 consumer trajectories across pinned Open WebUI and green-gis-server. Verified all 293 files in the K3 evidence manifest. | Consumer answer grading and graph proof identity are distinct from ContextYield over ordered spans. No new K3 consumer session was required. |
| [PR #232](https://github.com/oalangomes/fetchcore/pull/232) | Checked the sealed channel-analysis file, then replayed both Solr arms for all 20 frozen queries with the existing evaluator. Matched all 160 published ContextYield values and derived budgeted EvidenceRecall. | Corrected consolidation is separate from the two stale-seal historical envelopes. The frozen experiments use the NeuroTrack producer at `4a7af87429310fc6169856583c37085702f5cb20` and K=20. |
| [Earlier smoke](../../operations/operational-closure-2026-12-08.md), [#261 closure](https://github.com/oalangomes/fetchcore/issues/261#issuecomment-7538337954) and [#277 closure](https://github.com/oalangomes/fetchcore/issues/277#issuecomment-7557659544) | Verified 49, 53 and 125 checksums in the corresponding three capture bundles. Reused the single digest query and persisted candidate identities without running homologation. | Producer and corpus changes prevent causal attribution across operating points. The earlier captures preserve fused lexical/dense ranks but do not supply standalone dense responses. |

The evaluator provides the requested span and budget metrics already. There are
no benchmark results to adopt from [#39](https://github.com/oalangomes/fetchcore/issues/39)
or [#40](https://github.com/oalangomes/fetchcore/issues/40), both closed as
`not_planned`. [#54](https://github.com/oalangomes/fetchcore/issues/54) provides
the scorer-facing protocol and deterministic bounded contract.
[#234](https://github.com/oalangomes/fetchcore/issues/234) specifies a fixed
top-40 replay design and records that it was never executed. A functional scorer
with a compatible frozen run is unavailable, so bounded reranker quality and
cost are unmeasured. The Solr v31 profile had reranking disabled.

On V0.4, lexical/dense/hybrid Solr EvidenceRecall@20 was 0.333/0.717/0.700.
ContextYield@100L was 0.217/0.632/0.493. Those measurements belong to V0.4.
In the PR #232 control versus dense, hybrid Solr MRR fell on 9/20 queries
and rose on 1/20. The two useful dense chunks beyond fused K=20 included
one complete requirement lost on `docker-local-runtime`. Lexical-only
evidence added a complete requirement on `health-controller-tests`.
Hybrid's mean full recall rose from 0.767 to 0.800 while ContextYield@100L
fell from 0.548 to 0.389. The [frozen replay](../../../benchmarks/evidence-context-yield/artifacts/frozen-replay.json)
keeps query-level results. The tested RRF-30 variant used a separate
comparison against hybrid control.

## Current ranked baseline

The pinned point uses SolrCloud 9.10.1 with 6,429 canonical documents and 265
graph edges. The capture attests CPython 3.15.3, contract v31, the homologated
extraction constraints, and active physical collections
`fcg-0226c0ce8a-79737643ccb0` and `fcg-81c09778e3-dae977033888`.
The [raw artifact](../../../benchmarks/evidence-context-yield/artifacts/solrcloud-v31.json.gz)
records complete producer, snapshot, projection, embedding-serializer and
metric identities. Search hit source checksums were checked against Git.

Each table row is one query and acquisition path. `S/E/C` are
SourceRecall/EvidenceRecall/SpanCoverage at K=5. `CY` lists
100/250/500/1,000L. Budgeted EvidenceRecall has the same values in these
specific rows because every recovered requirement was fully covered.
`Line ratio` is UsefulContextLineRatio. Each cell had one distinct ranked
outcome across all ten repetitions.

| Intent / case | Arm | S/E/C | MRR / nDCG | CY | Line ratio |
| --- | --- | --- | --- | --- | --- |
| Exact identity / retrieval package | Targeted | 1/1/1 | 1/1 | 1/1/1/1 | 100% |
| Lexical discovery / parse source ref | Lexical | 1/1/1 | 1/1 | 1/1/1/1 | 11.3% |
| | Dense | 0/0/0 | 0/0 | 0/0/0/0 | 0% |
| | Hybrid | 1/1/1 | .50/.631 | 1/1/1/1 | 15.9% |
| Semantic discovery / evidence-only integrity | Lexical | 1/.5/.5 | .20/.387 | 0/.5/.5/.5 | 3.7% |
| | Dense | 0/0/0 | 0/0 | 0/0/0/0 | 0% |
| | Hybrid | 1/0/0 | 0/0 | 0/0/0/0 | 0% |
| Semantic discovery / digest implementation | Lexical | .5/0/0 | 0/0 | 0/0/0/0 | 0% |
| | Dense | 1/1/1 | 1/.920 | 1/1/1/1 | 24.6% |
| | Hybrid | 1/1/1 | .50/.624 | 1/1/1/1 | 21.5% |
| Multi-evidence mapping / source read | Lexical | .5/0/0 | 0/0 | 0/0/0/0 | 0% |
| | Dense | 0/0/0 | 0/0 | 0/0/0/0 | 0% |
| | Hybrid | 0/0/0 | 0/0 | 0/0/0/0 | 0% |

Across the four broad queries, lexical recovered 3/8 requirements, dense
2/8 and hybrid 4/8. Lexical recovered both parser requirements at rank 1
with the lowest SDK time. Dense recovered both digest requirements with
earlier evidence, fewer bytes and lower SDK time than hybrid. The
evidence-only paraphrase found one of two requirements via lexical at rank
5, beyond 100L. Hybrid found the correct file but returned other spans.
For the source-read mapping question all arms missed both reviewed spans.
The lexical result included an adjacent request declaration at
`application/service.py:118–128`, outside the reviewed lines 752–760.

## Cost per acquisition path

SDK p50/p95/p99 cover the application call. Encoding p50 measures
`to_mapping()` plus compact JSON. Source lines and chars measure ranked
content. JSON kB is median total bytes divided by 1,000. Solr calls include
snapshot and schema/alias reads where applicable. One embedding provider call
is implicit in each dense/hybrid broad retrieval. Candidate counts report
what the adapter acquired or fused. Scanned Solr document counts are unavailable.

| Case | Arm | Candidates / Solr calls | SDK ms p50/p95/p99 | Encoding p50 ms | Source lines/chars | JSON kB | Requirements |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Exact package | Targeted | 1 / 2 | 3.08/4.11/4.11 | .23 | 6/151 | 14.3 | 1/1 |
| Parse ref | Lexical | 5 / 2 | 6.82/9.30/9.30 | 5.52 | 194/9,432 | 314.7 | 2/2 |
| | Dense | 5 / 2 | 20.24/35,668.29/35,668.29 | .62 | 5/135 | 34.3 | 0/2 |
| | Hybrid | 10 / 3 | 24.38/31.43/31.43 | 3.21 | 138/6,373 | 186.9 | 2/2 |
| Evidence-only | Lexical | 5 / 2 | 7.44/9.84/9.84 | 8.47 | 188/11,986 | 485.4 | 1/2 |
| | Dense | 5 / 2 | 21.61/24.64/24.64 | 3.48 | 79/4,295 | 196.0 | 0/2 |
| | Hybrid | 10 / 3 | 28.10/33.66/33.66 | 5.82 | 120/7,023 | 328.1 | 0/2 |
| Digest | Lexical | 5 / 2 | 6.40/13.25/13.25 | 6.20 | 72/5,450 | 247.1 | 0/2 |
| | Dense | 5 / 2 | 22.20/27.58/27.58 | 3.98 | 69/3,527 | 214.4 | 2/2 |
| | Hybrid | 10 / 3 | 26.22/75.94/75.94 | 5.66 | 79/5,524 | 294.8 | 2/2 |
| Source read map | Lexical | 5 / 2 | 7.54/11.13/11.13 | 4.99 | 428/16,770 | 292.6 | 0/2 |
| | Dense | 5 / 2 | 23.83/29.38/29.38 | 2.23 | 10/544 | 113.5 | 0/2 |
| | Hybrid | 10 / 3 | 27.81/33.44/33.44 | 3.65 | 213/8,314 | 211.2 | 0/2 |

One parser dense repetition spent 35,661 ms in embedding with 6.03 ms
in Solr transport. The cause inside the provider was unobserved. Median
embedding by case/arm was 13–16 ms. The fusion stage measured 0 ms in 39/40
observations and 1 ms in one at the adapter timer's integer resolution. A Solr request
includes round trip, backend execution and decoding. The SDK wall time also
covers in-process work. It cannot be decomposed by subtracting independently
computed percentiles.

| Structural or exact source operation | Reviewed unit recovered / returned | Solr calls | SDK ms p50/p95/p99 | Encoding p50 ms | JSON kB |
| --- | --- | --- | --- | --- | --- |
| `find_symbol` | 1/1 known symbol, exact provenance | 4 | 28.44/32.78/32.78 | .04 | 1.6 |
| `get_related` | 1/1 resolved call and target | 6 | 32.24/41.57/41.57 | .06 | 2.3 |
| `navigate_graph` | 1/1 one-hop path, `partial` coverage | 20 | 75.56/86.00/86.00 | .11 | 7.7 |
| `get_source` | 1/1 requested line, 83 chars | 0 | .14/.18/.18 | .01 | .4 |

The graph used 14 selects, one schema read and five Collections API
calls. It returned the reviewed path despite partial extraction coverage and
inconclusive observations. The source-read case used a known reference,
revision and checksum without a backend lookup under this binding. Graph,
relation lookup, symbol lookup and direct reading each returned their
declared unit. None was scored as a ranked search stream.

## Digest ranking chronology

For the historical smoke targets, the replay scores the verification line
containing evidence-only corruption and line 17 of
`SemanticEvidenceEnvelope`. Git confirms both markers per revision. The new
digest implementation case above has a distinct Ground Truth version and
scores the documented wire format and implementation body.

| Operating point | Canonical docs / contract / Python | Verification doc lexical / hybrid rank | Envelope dense / hybrid rank | Hybrid EvidenceRecall@5 | Hybrid CY 100/250/500/1000L |
| --- | --- | --- | --- | --- | --- |
| `de1981a` | 6,376 / v30 / 3.11.17 | 2 / 3 | 1 / 2 | 1.00 | 1/1/1/1 |
| `337bbdd`, #261 | 6,405 / v30 / 3.11.17 | 2 / 3 | 2 / 4 | 1.00 | .5/1/1/1 |
| `3bad35e`, #277 | 6,429 / v31 / 3.15.3 | 2 / 4 | outside 5 / outside 5 | .50 | .5/.5/.5/.5 |

The envelope retained its same record ID, lines 16–95, text checksum,
full-source checksum and canonical evidence hash across all three captures.
The query vector SHA-256, projection fingerprint, embedding serializer
fingerprint and RRF `k=60` also matched. The first transition preserved the
lexical top five and admitted `evidenceCoverage.ts:104–108` at dense rank 1.
The second changed the corpus checksum, semantic digest and indexing
fingerprint. The admission of other dense candidates displaced the envelope
before RRF. Current dense rank 4 / fused rank 8 belongs to
`semantic.py:258–262`, a different chunk from the envelope. The digest wire
format at dense rank 1 / fused rank 2 and digest body at dense rank 3 /
fused rank 5 recover 2/2 requirements of the new case. Both earlier dense
ranks come from the hybrid capture. The current standalone dense prefix
matches the admitted hybrid dense order for this query.

The paired #277 producer study established a canonical difference on a frozen
revision, 294 records and one edge, before migrating to CPython 3.15.3.
It did not hold the retrieval corpus fixed across these operational
rankings. Corpus content, extraction output, reindexing and ANN state can
change neighbors even when one candidate and the query vector match. The
recorded input/output fingerprints verify the current RRF calculation and
localize the original-envelope miss to admission into its top-five inputs.
They do not isolate the producer's contribution to that shift. The historical
rubric loses one of two exact targets. The newly reviewed digest body answers
a separate requirement. [Producer comparison](../python-extraction-identity.md) ·
[Sequence of captures](../../../benchmarks/evidence-context-yield/artifacts/digest-history.json.gz)

## Bottlenecks and next experiments

| Priority / bottleneck | Evidence and frequency | Quality impact | Time and context impact | Hypothesis / confidence | Next experiment |
| --- | --- | --- | --- | --- | --- |
| **NOW** / payload composition | All 12 broad cells emitted 34–485 kB. At the #277 digest point, observations accounted for 224/247 kB lexical and 264/295 kB hybrid. K3 saw both MCP representations rendered in 25/40 sessions. | High volume can bury useful evidence. A task-level quality effect remains unmeasured. | Encoding took 0.62–8.47 ms p50. The follow-up K3 compact encoding cut envelope bytes 10.7–14.2% with equivalent decoded evidence. | Observations and client-side duplicate rendering amplify context. High for observed volume, low for end-to-end quality impact. | **1.** Compare payload field relevance and single-representation consumption on the same saved responses. Predeclare required provenance/observations, compare useful facts, bytes and encoding time. |
| **NEXT** / acquisition and ordering | Hybrid reverses direction against the best alternate across these four queries. One 2-requirement map misses in 3/3 arms. Frozen Solr PR #232 has 9/20 MRR regressions and one complete requirement displaced on the Docker case. | Wrong source/span and late evidence are distinct. The paraphrase already demonstrates a right-file/wrong-span miss. | Dense adds provider time and one observed 35.66 s tail. On the frozen pool, fusion can displace useful admitted candidates. | Multi-evidence discovery may require different queries or reviewed selectors. High for observed misses and captured fusion changes, low for generalization. | **2.** Freeze more source-reviewed paraphrase and mapping cases on both existing corpora. Capture independent channels and fusion; measure evidence absent from the pool separately from evidence ranked below the cutoff. |
| **NEXT** / low-budget packing and expansion | Architecture-overview misses 100L in both #34 representations and both anchor kinds. Graph used 20 Solr calls for one v31 path; K3 observed 12 failed graph attempts in 20 baseline attempts and shared facts across two fragments. | Whole-span overflow delays exact evidence. The graph recovered the requested path with partial coverage. | One-hop graph wall p50 was 75.56 ms. The K3 direct source probes were smaller on their particular requests. | Granularity sets the exact case's cost. Graph guards, fetches and repeat traversal can dominate structural cost. High for measured case, limited for generalization. | **3.** On fixed route/storage questions, compare bounded source/relation/graph plans with adjudicated path completeness. Record unique coverage, repeated lines, backend calls and wall time per complete proof. |
| **LATER** / span overlap and chunk changes | Zero repeated source coordinates within all 13 current ranked cells. K3 conventional Open WebUI reread 62 lines across five sessions and its two graph fragments shared one method declaration. | No evidence of a recurring same-query overlap defect here. Multi-call duplication remains visible. | No v31 rank-stream overlap cost measured. K3 transport compaction preserved the duplicated facts. | The opportunity observed here is cross-call reuse. Medium, limited to the historical trajectory. | Include cross-call overlap in experiment 3. |
| **DO NOT DO YET** / adaptive budgets, router, new reranking, fixed boost/fusion changes and token budgets | The digest is one query and #234 is preregistration. The historical 100L and MRR findings vary by case and producer. | A new policy could trade away legitimate lexical evidence or structural coverage. | Additional scoring and context cost are unmeasured. | No supported general advantage. | Reconsider through the preceding controlled experiments. |

## Limitations and disposition

The live comparison uses four broad queries, one exact path, and one
structural family in one current repository. NeuroTrack_MS, the typed
fixtures and the two K3 corpora extend the diagnostic only through their
frozen experiments. The report keeps their revisions, producers, selectors,
protocols and Ground Truth separate. A full backend matrix, independent
holdout, production tail guarantee and functional reranker result are outside
this evidence. Coverage of a reviewed subset is not a judgment of consumer
satisfaction or authority. Issue [#77](https://github.com/oalangomes/fetchcore/issues/77)
remains parked.
