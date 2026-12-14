# Federated retrieval pilot results

The 2026-12-11 run across four pinned Developer Local SQLite snapshots recovered **one of seven expected evidence groups** across the three engineering questions at top 10. The shared local pools already lacked the other six groups. All three strategies returned the single available group. The experiment validates the bounded federated contract and leaves the retrieval quality gate open for review.

The [protocol](../../benchmarks/federated-retrieval/README.md) defines evidence overlap, labeled metrics, timing and replay. The [Ground Truth](../../benchmarks/federated-retrieval/ground-truth.json) pins the profile hashes, SQLite generations, repository revisions, scope and expected spans. The suite uses two lexical and two hybrid profiles.

## Quality at top 10

Under the declared labels, group recall and individual evidence recall coincide because each group has one label. The table reports recall for all three arms and precision and nDCG for reciprocal rank. Precision is judged against the available labels. nDCG uses the ideal order of judged evidence within the shared pool.

| Case | Labeled groups in shared pool | Concatenation recall | Round-robin recall | Reciprocal-rank recall | Reciprocal-rank precision | Reciprocal-rank nDCG |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Q1, sync and CI | 0/2 | 0 | 0 | 0 | 0 | — |
| Q2, routing and capacity | 1/2 | 0.50 | 0.50 | 0.50 | 0.10 | 1.000 |
| Q3, source guard and impact | 0/3 | 0 | 0 | 0 | 0 | — |
| Exclusive, `safe_source` | 2/2 | 0 | 0.50 | 0.50 | 0.10 | 0.204 |
| Homonyms, `README.md` | 0/4 | 0 | 0 | 0 | 0 | — |
| No evidence, nonce | 0/0 | — | — | — | 0 | — |

- Q1 missed `fc-workflow` and `runner-watch` before fusion. Q2 retrieved `neuro-route` at local and global rank 1. `runner-capacity` was absent from the shared pool. Q3 missed `alan-safe`, `alan-call` and `fc-impact` before fusion.
- For the exclusive query, alan-tools contributed both labels. `alan-safe` reached reciprocal rank and round-robin top 10 at global rank 7. `alan-call` fell outside the global return limit. All three Q1–Q3 runs included four repositories and returned six local candidates from each.
- The path-homonym control produced partial coverage. The hybrid profiles rejected translation of the required path after their exact probes returned ambiguous results. The two lexical profiles completed with zero hits. The application contract fixture exercised identical IDs and paths in two repositories and kept both results separately addressable.
- For the nonce, lexical profiles returned zero results and each hybrid profile returned six candidates. All returned candidates were unlabeled. The federated service reports retrieval observations without inferring evidence satisfaction from rank.
- External RetrievalGate at `784d6e77db381960aebca5e6f944768a135b83e3` replayed the five labeled cases across all three arms. The 100% recall gate passed 0/15. The evaluator reported MRR 0.219 for the combined replay.

## Work and cost

Five warm acquisition pairs per case. Values are wall time in milliseconds. Both concurrency arms acquired the same ranked evidence and local outcomes in every trial.

| Case | Serial p50 / p95 ms | Two workers p50 / p95 ms | Concatenation bytes | Round-robin and reciprocal-rank bytes |
| --- | ---: | ---: | ---: | ---: |
| Q1 | 196.4 / 216.2 | 134.7 / 143.1 | 500,972 | 672,457 |
| Q2 | 191.8 / 199.4 | 135.3 / 147.7 | 777,168 | 867,229 |
| Q3 | 192.6 / 225.8 | 134.3 / 185.9 | 523,033 | 774,394 |
| Exclusive | 198.0 / 212.8 | 138.3 / 144.3 | 144,190 | 227,387 |
| Homonyms | 79.0 / 88.1 | 74.0 / 81.2 | 2 | 2 |
| No evidence | 166.6 / 173.6 | 116.9 / 138.3 | 1,547,915 | 1,789,644 |

For Q1–Q3, each hybrid backend reported 86 examined candidates and each lexical backend reported seven. Each contributed at most six hits to the 24-candidate global window. Backend telemetry counts observed candidates and can omit work inside the engine.

Across Q1–Q3, per-case fusion p95 ranged from 0.1–0.2 µs for concatenation, 2.1–5.3 µs for round-robin, and 6.3–7.8 µs for reciprocal rank. These timings cover only ranking the in-memory candidate lists. Byte counts cover the minified hit array with full evidence. Q1 also measured 675,181 bytes for the complete SDK envelope, 920,236 bytes for formatted CLI JSON and 1,424,244 bytes for the serialized MCP tool result, which carries structured and text content. The CLI and a separate MCP stdio process returned identical ranked Q1 evidence.

## Contract controls and decision

Reversing the caller's Q1 repository order preserved the entire ranked result. Reversing the input lists changed concatenation and conventional round-robin order for each populated case. Reciprocal rank used canonical IDs to resolve rank ties and preserved every result order. With one list per repository and disjoint qualified identities, canonical round-robin and reciprocal rank produce the same ordering. Canonical round-robin also uses fewer operations for these small windows.

The authorized source-ref control only queried its origin. SDK exact reads checked all 11 expected spans. Nine matched the pinned bytes. The serving checksum precondition blocked two working-tree divergences, in FetchCore's MCP module edited for this pilot and the NeuroTrack_MS README. Their original blob checksums still matched Ground Truth. MCP separately verified one source from each repository and rejected both an out-of-scope search and a cross-binding source read. A missing SQLite snapshot yielded partial coverage, and unavailable snapshots for all selected bindings produced `federation_all_failed`. The benchmark used the original index generations and kept their identities stable across the run.

**Recommendation.** Keep reciprocal rank as the draft's experimental strategy with its deterministic tie-break. It provided no quality gain over canonical round-robin. Canonical round-robin is sufficient for these disjoint lists, and the pilot's seven-group acceptance criterion remains unmet. The experiment spans six cases on one host with warm latencies, partially judged relevance, and no governance-specific corpus. Leave promotion and fusion changes for review.

The run receipt has SHA-256 `6562c84a44446ee1953f85135099016bd54e6343278c8afe68a4d8c96f0797a0`. The evaluated Ground Truth has SHA-256 `9949d63e8e43af8f62308e0e7afbef827367f837e4d0f0de3c68433a487cb459`.

## Causal follow-up

The experimental pilot remains a draft. The [E0–E6 report](federated-retrieval-causal.md) traces each missing group through canonical knowledge, Projection v3, SQLite acquisition, local ranking and evidence matching. It preserves this run as the comparison baseline.

## Acquisition-form follow-up

The [A0–A4 acquisition report](federated-retrieval-acquisition.md) compares fixed language, concision and caller-supplied foci across the original and independently frozen questions. It preserves the original 1/7 result, the matching rule and the experimental status of the pilot.
