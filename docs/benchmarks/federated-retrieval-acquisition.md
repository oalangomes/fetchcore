# Fixed acquisition forms on the federated pilot

Two explicit foci increased independent global coverage from **2/9 to 3/9 groups**. The only additional group came from one question. On the three original questions, that arm fell from **1/7 to 0/7** in the top ten. It doubled retrieval calls and query embeddings. None of the tested strategies met the predeclared promotion gates.

This experiment follows the [causal investigation](federated-retrieval-causal.md). It uses the original producer `5e140c2`, causal code and receipt from `4d658f7`, the same four SQLite generations and profile hashes, and the original Ground Truth checksum. The observer confirmed physical SQLite bytes, fingerprints and generations before and after acquisition. The diff adds benchmark scripts, frozen inputs and documentation. [Reproduction](../../benchmarks/federated-retrieval/README.md#fixed-acquisition-form-experiment).

## Protocol and independent questions

The [frozen input manifest](../../benchmarks/federated-retrieval/acquisition-inputs.json) was committed as `75d2126` before retrieval. It contains all prompts, their derivations, the exact Git revisions, source spans and full-file checksums. The original three questions and labels are untouched. For the seven independent questions, the operator tasks were authored from real code, configuration and documented workflows. The authors knew the sources before measuring, so this is a disjoint, prospectively frozen evaluation with no external blinded assessment. All nine additional spans were verified in Git and have qualifying indexed chunks with their expected source checksum.

| Case | Task origin | Required groups |
| --- | --- | ---: |
| I1 | Read-only preflight with FetchCore index planning and RunnerOps autoscale planning across two repositories | 2 |
| I2 | Opt-in catalog skill and a workspace-bound MCP for one Codex session across two repositories | 2 |
| I3 | NeuroTrack_MS login limiter and response handling, one repository | 2 |
| I4 | Safely reading a search hit after source changes, one repository and no exact identifier | 1 |
| I5 | Cleanup eligibility for ephemeral runner capacity, one repository and no exact identifier | 1 |
| I6 | Hardware-signed evidence per federated hit with offline verification, no known relevant evidence | 0 |
| I7 | Repository and Solr collection binding in a Developer Local YAML example, one repository | 1 |

A0 replays the full Portuguese question. A1 preserves its meaning and identifiers in a shorter Portuguese form. A2 uses the full equivalent English translation and a concise English form. The 2×2 comparison isolates the measured effects of concision within each language and language at each form length. A3 uses two explicit Portuguese clauses derived only from the question. The ordinary arms each send one K=6 request per repository. A3 sends two K=3 requests, interleaves the resulting lists by position in caller order and deduplicates by repository-qualified ID. Every arm visits the same four repositories. A3 records every focus contribution, including candidates lost to duplication, with no budget redistribution. The global step uses the existing reciprocal-rank function, a window of at most 24 distinct candidates, and top ten output.

There are five balanced arm-order rotations per case, for 15 original and 35 independent latency samples per arm. The first warm-up call set is accounted for separately. The original matching rule still requires exact repository, revision, source reference and full-file checksum, plus at least 50% line-span overlap. All groups are singletons here, so evidence group recall and individual label recall coincide. Precision and nDCG use the existing partial labels. I6 has no recall denominator and returned ten candidates in every arm. Its observations cannot establish an exhaustive false-positive rate.

The rules frozen for a recommendation to advance require at least two additional independent groups across at least two independent cases, preservation of baseline groups, and a ratio of at most 1.5× for p95 latency, median examined candidates and median query embeddings. Refusals or a changed caller contract require review. A strategy with zero net independent global gain is rejected for this comparison. An observed gain below the gates is deferred.

## Coverage and decision

Numbers are recovered groups before fusion → within the global top ten.

| Arm | Original, seven labels | Independent, nine labels | Independent judged P@10 | Decision |
| --- | ---: | ---: | ---: | --- |
| A0 · full PT | 1 → 1 | 2 → 2 | 2.86% | Frozen reference |
| A1 · concise PT | 1 → 1 | 2 → 2 | 2.86% | **REJECT** |
| A2 · full EN | 2 → 1 | 2 → 2 | 2.86% | **REJECT** |
| A2 · concise EN | 1 → 1 | 3 → 2 | 2.86% | **REJECT** |
| A3 · two explicit PT foci | 1 → 0 | 3 → 3 | 4.29% | **DEFER** |

| Independent case | A0 | A1 | A2 full EN | A2 concise EN | A3 |
| --- | ---: | ---: | ---: | ---: | ---: |
| I1 · planning | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| I2 · Codex setup | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 1 → 1 |
| I3 · login | 1 → 1 | 1 → 1 | 1 → 1 | 1 → 1 | 1 → 1 |
| I4 · source bytes | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| I5 · runner cleanup | 0 → 0 | 0 → 0 | 0 → 0 | 1 → 0 | 0 → 0 |
| I6 · negative | — | — | — | — | — |
| I7 · runtime example | 1 → 1 | 1 → 1 | 1 → 1 | 1 → 1 | 1 → 1 |

- Original Q1 and Q3 stayed empty of labeled evidence. For Q2, full English recovered `runner-capacity` locally at rank 4. It reached global rank 14 and fell outside the top ten. Tightening the English form removed that acquisition gain. With two foci, `neuro-route` moved from local and global rank 1 to local rank 4 and global rank 13, outside the top ten. Focus 2 produced it at rank 2 before interleaving.
- Independent I2 gained `i-mcp-binding` only through the second focus. It was first in that call, second after local interleaving and eighth globally. `i-skill-select` stayed absent. In I3, the single-query alternatives moved the known login group to global rank 1 from 5. The two-focus arm moved it to 9. I7's YAML group remained at local rank 2 and global rank 8 in all arms.
- Independent I5 gained `i-runner-cleanup` only in concise English, at local rank 4 and global rank 14. The global cutoff removed it. The three observed cases of candidate-to-global loss therefore include two additional acquisitions and one regression of a known baseline hit. The raw receipt records the exact rank in the full fusion order as well as top-ten inclusion.
- A0–A3 recorded zero intent refusals. The hybrid response declared the canonical dense translation and the lexical response declared the lexical translation. A4 exercised real structured refusal controls separately.

## Cost and latency

Compact payload sizes refer to the ranked global hit array only. The observer also records the compact envelopes of the individual backend calls, candidates examined, counts received and distinct, local p50/p95 inputs, focus contributions and full timing samples.

| Arm | Original wall p50 / p95 ms | Independent wall p50 / p95 ms | Calls / query embeddings | Examined / distinct p50 | Independent global bytes p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A0 · full PT | 114.1 / 135.2 | 114.6 / 141.2 | 4 / 2 | 186 / 24 | 703,268 / 900,356 |
| A1 · concise PT | 106.7 / 117.6 | 109.5 / 133.2 | 4 / 2 | 186 / 24 | 787,584 / 994,146 |
| A2 · full EN | 121.6 / 138.4 | 126.3 / 164.0 | 4 / 2 | 186 / 24 | 469,080 / 750,220 |
| A2 · concise EN | 120.2 / 146.8 | 118.0 / 136.3 | 4 / 2 | 186 / 24 | 513,573 / 676,569 |
| A3 · two foci | 182.4 / 219.6 | 183.3 / 221.0 | 8 / 4 | 348 / 22 | 516,221 / 699,937 |

A3 requested and received 24 candidates per acquisition, with a median of 22 distinct candidates after independent-set deduplication. The original-set median was 23 distinct. The observed p95 independent latency was 1.56× A0 and median candidates examined were 1.87×. The SQLite execution path completed one fresh query encoding per hybrid call and recorded zero query-embedding reuse in every arm. Each additional hybrid call still examined its dense window of 80. Candidate telemetry reports adapter-observed work and does not count internal SQLite index probes or provider transport retries. Independent global fusion p95 ranged from 0.021 to 0.033 ms. These timings describe one host and a small, fixed suite.

## A4 and backlog

The explicit positive controls remain separate from end-to-end quality. A single indexed chunk in FetchCore's repository-identity document was recovered at rank 1 through both path and source_ref. The exact lookup succeeded directly on the hybrid binding. With several chunks, the known path and source_ref were refused by the hybrid profile after an ambiguous probe. The lexical profile could continue with the required path filter and recovered the three lexical control labels at ranks 1, 1 and 6. Structural lookup found the pinned `loginLimiter`, `createRateLimiter` and `get_source` declarations. These observations demonstrate available entry points for caller-supplied exact identities. **DEFER** combining this behavior with the general federated request because the identity is known only in the control and plural hybrid path acquisition has a separate contract question. [Path-scoped retrieval #299](https://github.com/oalangomes/fetchcore/issues/299)

The existing SQLite contract supports publishing dirty workspace bytes at the same observed Git HEAD. The NeuroTrack_MS README's indexed checksum matches the observed workspace and differs from its Git blob checksum. The file checksum and the recorded corpus/generation distinguish the materialization from a Git HEAD alone. The fail-closed source precondition behaved as documented. The follow-up concerns clarity and proof of which bytes were materialized across surfaces. Searches found scope-adjacent issues #34, #86, #123 and #220. Their scopes leave these two follow-ups independent. [Snapshot identity #300](https://github.com/oalangomes/fetchcore/issues/300)

The [historical enrichment experiment](https://github.com/oalangomes/fetchcore/pull/290) for [#289](https://github.com/oalangomes/fetchcore/issues/289) reported 29/42 at K=20 in both arms and 0/6 on its independent cases. It serves as past evidence only. This experiment uses the existing canonical representation.

## Disposition

Keep the existing draft and its original single-request acceptance criterion. A3 showed a narrow acquisition benefit at higher observed cost and lost the original control's only recovered group. Requiring multiple explicit queries would change the caller contract, which remains a review decision. A1 and A2 showed rank or payload differences with no independent global coverage gain. There is no demonstrated production intervention to promote. Keep the pilot as experimental evidence and park further acquisition changes under #42 pending review.

## Reproduction evidence

A second launch repeated all 250 measured acquisitions. Every rank, checksum binding, local translation, refusal status and candidate count reproduced. The second receipt also records rank before the final top-ten cutoff. Timings varied across the two launches. The independent A3/A0 wall p95 ratio was 1.56× and 1.65×, respectively.

On the first launch, independent per-repository cumulative local time p50/p95 moved from 80.7/100.9 ms to 139.9/160.1 ms for NeuroTrack_MS and from 75.1/91.9 ms to 132.0/161.8 ms for FetchCore. The two lexical bindings moved from 22.6/29.7 to 29.7/37.7 ms for RunnerOps and from 13.2/17.1 to 18.6/23.1 ms for alan-tools. Each pair uses 35 samples. A4 records individual control calls and the historical causal controls separately from these latency populations.

| Receipt | SHA-256 |
| --- | --- |
| Initial acquisition | `d36685b6a7ad8628a22ae952912bee3b8b354c3f71f692f05ef539d31ebe82cd` |
| Reproduction | `09a147d1e1043dc9e5f343cbd2841761eabd9ef9f14b2e61` |
