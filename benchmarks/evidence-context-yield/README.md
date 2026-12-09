# Evidence recall and context yield

This evaluation asks which acquisition paths return reviewed evidence early,
how many source lines and serialized bytes they deliver, and where evidence
is lost. The [evaluation report](../../docs/benchmarks/results/evidence-context-yield.md)
pairs a read-only SolrCloud baseline with offline measurements. The operating
point is revision `3bad35ece268c0e8c74bef799f5640ca04dc2fbe`.

## Protocol

- Pin producer, source revision, active snapshot, retrieval profile, query
  intent and Ground Truth before capture. Use the same authorized SolrCloud
  snapshot for the lexical, dense and hybrid arms. Change only enabled channels.
  Use exact identity or declared structural selectors for their own fixtures.
- Score the first five results using the existing baseline evaluator. MRR is
  reciprocal rank of the first marginal evidence gain. nDCG uses marginal
  coverage and normalizes against the observed gains sorted by size. Use
  independent entity, relation and path identity for structured responses.
- Use the existing whole-result ranked prefix at 100, 250, 500 and 1,000
  lines. The first result that would overflow stops packing. Duplicate
  or overlapping spans consume their full line cost. Report SourceRecall,
  EvidenceRecall, SpanCoverage, ContextYield, budgeted EvidenceRecall and
  UsefulContextLineRatio alongside candidate counts and returned source volume.
  Review coverage is limited to the labeled facts. Other lines may be useful
  for different questions.
- Use one warmup per cell and ten measured sequential repetitions. Rotate
  the broad channel order between repetitions. Record repetitions and their
  result fingerprints. Nearest-rank p95 and p99 both select the slowest
  observation at this sample size. Shared-host timing is descriptive.
- Measure SDK wall time through response construction, followed by mapping
  and compact JSON encoding. Record native channel stages, the Solr calls
  visible at the transport boundary and their elapsed time, source chars,
  and the byte/char volume of the SDK mapping. Keep provider work such as
  embedding distinct from Solr calls. No HTTP or MCP wire measurement is
  implied by the SDK encoding.
- This diagnostic uses line budgets for evaluation. Scores and percentiles
  carry no consumer satisfaction, runtime routing or approval semantics.

## Reproduce the offline results

Use the existing baseline evaluator from the checkout environment. The
original artifacts stay at their published identities. This command writes
derived output under a temporary directory.

```bash
set -e
evaluation_dir=$(mktemp -d)
for version in V0.1 V0.2 V0.3 V0.4; do
  baseline="benchmarks/baseline-v1/artifacts/$version"
  python benchmarks/baseline-v1/context_yield.py \
    --artifacts "$baseline" --output "$evaluation_dir/$version.json" \
    --markdown "$evaluation_dir/$version.md"
  cmp "$evaluation_dir/$version.json" "$baseline/context-yield.json"
  cmp "$evaluation_dir/$version.md" "$baseline/context-yield.md"
done

fusion_path=benchmarks/hybrid-fusion/artifacts/runs/4d9332bf
fusion_head=e2b315182d3bcef3549f522e30216bfebf821d41
git show "$fusion_head:$fusion_path/channel-analysis.json" > "$evaluation_dir/channel-analysis.json"
git show "$fusion_head:$fusion_path/SHA256SUMS" |
  awk '$2 == "channel-analysis.json"' > "$evaluation_dir/fusion.sha256"
(cd "$evaluation_dir" && sha256sum --check fusion.sha256)
python benchmarks/evidence-context-yield/replay.py \
  --fusion-channel-analysis "$evaluation_dir/channel-analysis.json" \
  > "$evaluation_dir/frozen-replay.json"
cmp "$evaluation_dir/frozen-replay.json" \
  benchmarks/evidence-context-yield/artifacts/frozen-replay.json
```

The fusion commit belongs to [PR #232](https://github.com/oalangomes/fetchcore/pull/232).
A checkout without the object can obtain it via its published PR head.
The historic digest comparison retains the three original audit manifest and
capture hashes, candidate identities, per-revision reviewed coordinates and
the derived rankings. It uses the older smoke's doc marker and envelope
class declaration. The newer digest implementation rubric remains separately
versioned in the current Ground Truth.

## Capture the pinned point

Use CPython 3.15.3 with the checked-in operational extraction constraints,
the matching installed FetchCore, the pinned materialized source and an
authorized read-only SolrCloud binding. Start with a disposable BENCH snapshot
if the operational point is unavailable. The original capture ran in the
homologated serving image against the existing collections using SDK calls.
The SDK, backend profile and query engine were those already serving the
snapshot. The observer admits only the read endpoints used by this suite
and verifies both aliases and the knowledge snapshot before and after.

Run in that environment with a supplied absolute config path and an output
outside the source checkout:

```bash
python capture.py --ground-truth ground-truth.json --config "$FETCHCORE_READ_CONFIG" \
  > "$FETCHCORE_MEASUREMENT_OUTPUT"
```

The script rejects a different revision, producer contract or dependency set.
Its JSON is source-text-free and holds per-repetition timings, observed sizes and
calls, and one copy per distinct outcome. For the historical digest captures,
see the three linked operating records in the report. Missing fields in those
captures remain unavailable. Verify the published files from this directory
with `sha256sum -c artifacts/SHA256SUMS`.

- [Versioned Ground Truth](ground-truth.json)
- [SolrCloud v31 capture](artifacts/solrcloud-v31.json.gz)
- [Frozen targeted and fusion replay](artifacts/frozen-replay.json)
- [Digest chronology](artifacts/digest-history.json.gz)

## Payload efficiency replay

[Issue #280's report](../../docs/benchmarks/results/evidence-payload-efficiency.md)
adds a paired replay on the full response mappings from the same #76 operating
point. The SDK capture also records real bound source reads with the
whole-file checksum, revision and exact coordinates for cost attribution.
The source reader verifies the checksum and returns the actually served
bounds. The offline replay compares those bounds and content with the
original projection.

`artifacts/SHA256SUMS` continues to identify the original capture and replay.
Verify this study's files from this directory with
`sha256sum -c artifacts/PAYLOAD-SHA256SUMS`. Use the repository Python
environment with the MCP 2.3.0 optional dependency. From the repository root:

```bash
benchmark=benchmarks/evidence-context-yield
python "$benchmark/payload_efficiency.py" \
  "$benchmark/artifacts/solrcloud-v31-full-response.json.xz" > /tmp/payload-efficiency.json
```

Encoding timings vary between runs. All other reported fields can be compared
after removing `.cells[].replay_serialization` from both outputs. The volume
metrics use full mappings. The replay will reject a drifted revision, profile,
producer, order, identity, or mismatched duplicate representation.

For a new capture at the still-active #76 operating point, run
`capture_payloads.py` with the same arguments and process restrictions as
`capture.py`. Verify the operating point and compare against the frozen
baseline before using the results. Compress the JSON with `xz -c`. Portable
baseline files keep source-free evidence and should continue to be used for
#76 replays.

The K3 replay needs the original verified evidence directory from
[#267](../../docs/benchmarks/automatic-knowledge-mapping.md).
Run `python "$benchmark/k3_payload_replay.py" "$K3_EVIDENCE"` and compare with
`artifacts/k3-payload-replay.json`. The checked-in result contains counts and
size statistics. K3's agent traces are kept with their original bundle.
