# Bounded Evidence Delivery · #308

## Question and protocol

The [payload study](evidence-payload-efficiency.md) found useful evidence loss
when selecting observations by query signals, and higher total bytes when
deferring all snippets and reading them back. The [MCP replay](search-mcp-payload.md)
qualified compact text, with Full as the default and F1 by explicit request.
F1 shares provenance per hit and carries per-observation overrides and drops.

The public baseline is the [v0.0.2 wheel](https://github.com/oalangomes/fetchcore/releases/tag/v0.0.2)
at `523d251e285a73ec1c151ec63d3d2104829a5a5f`, verified against the release's
`SHA256SUMS`. The immediate control is `master` at
`aed34b2ce74fbfc2b54b4bb67aa0a9ee1520a6ce`. Both loaded the same replay
in CPython 3.11.16 and MCP 2.3.0. They received the same ranked v31 capture
from #280 and the same complete #305 search receipts. The manifest, the
ground-truth digest and the earlier ordered candidate identities were
verified. These are fixed-candidate comparisons.

Compare Full, F1, and two independent interventions on F1. The first
tries sharing only provenance fields invariant within the hit, retaining the
smaller hit and using the existing decoder. The second references repeated
whole F1 entries with a response-local table. Each occurrence still inherits
its own hit provenance after restoring the entry. This prototype requires a
table expansion before the public F1 decoder. Earlier F2 and F3 experiments
shared provenance or field shapes. [Roadmap #332](https://github.com/oalangomes/fetchcore/issues/332)

The acceptance gates are exact typed JSON equality, all reviewed evidence and
source checks, and a compatible contract. Further work on a distinct format
requires at least 15% fewer reconstructed MCP envelope bytes than F1 **in
each cohort**, with pack-and-encode p95 at most 1.5× F1. This threshold
precedes the measurements and applies to the aggregate envelope per cohort.

## Redundancy and compatibility

| Cohort | Responses / candidate occurrences | Observations retained | F1 responses with repetitions | F1 observation entry bytes / total |
| --- | ---: | ---: | ---: | ---: |
| #280 frozen ranked replay | 130 / 610 | 48,340 | 120 / 130 | 3,638,240 / 7,671,791 (47.4%) |
| #305 recoverable pilot receipts | 44 / 161 | 16,956 | 43 / 44 | 1,278,529 / 2,478,563 (51.6%) |

Observation entry bytes are the compact lengths of the F1 observation arrays.
They exclude the separately shared candidate provenance. The experimental
table replaced 20,700 entries with references to 8,440 rows in the #280 replay
and 6,096 entries with references to 2,560 rows in the #305 replay. These
counts are summed across per-response tables. Original occurrences and their
associated source proofs remain distinct after decoding.

The 48,340 archived observations included ten F1 provenance exceptions. The
16,956 pilot observations included zero. Sharing only invariant provenance
fields produced zero smaller responses in either input. A synthetic positive
control demonstrates that it can improve a compatible F1 representation with
many dropped fields, so zero reflects the observed inputs.

Actual MCP tool calls on the frozen mappings produced identical Full and F1
text streams on the release wheel and on `master`, with structured objects
matching the JSON text in every response. The default Full, explicit Full and
opt-in F1 contract tests also cover SDK, CLI JSON and MCP. The synthetic
regressions check multiplicity, hit-local provenance, bool vs number, absent
vs null, invalid table references, and public F1 rejection of the experimental
envelope.

## Quantitative comparison

All byte, character and token totals are identical for the v0.0.2 wheel and
the immediate control. Timing below comes from the `master` run.

| Cohort and representation | Compact bytes / chars | Evidence tokens | Reconstructed MCP envelope bytes | Pack + encode CPU p50 / p95 |
| --- | ---: | ---: | ---: | ---: |
| #280 Full | 29,332,651 / 29,332,631 | 9,185,620 | 60,717,132 | 1.26 / 2.55 ms |
| #280 F1 | 7,671,791 / 7,671,771 | 1,899,860 | 16,250,072 | 2.60 / 5.42 ms |
| #280 invariant shared fields | 7,671,791 / 7,671,771 | 1,899,860 | 16,250,072 | 2.42 / 5.39 ms |
| #280 entry table | 6,838,831 / 6,838,811 | 1,770,670 | 14,436,912 | 3.27 / 7.43 ms |
| #305 Full | 10,015,277 / 10,014,992 | 3,109,787 | 20,732,668 | 1.26 / 2.60 ms |
| #305 F1 | 2,478,563 / 2,478,278 | 569,789 | 5,256,278 | 2.58 / 5.22 ms |
| #305 invariant shared fields | 2,478,563 / 2,478,278 | 569,789 | 5,256,278 | 2.46 / 4.87 ms |
| #305 entry table | 2,240,334 / 2,240,049 | 533,523 | 4,737,456 | 3.25 / 6.49 ms |

| Cohort and representation | Compact bytes per response p50 / p95 | Compact chars per response p50 / p95 |
| --- | ---: | ---: |
| #280 Full | 214,354 / 485,367 | 214,354 / 485,365 |
| #280 F1 and invariant shared fields | 64,275 / 90,981 | 64,275 / 90,979 |
| #280 entry table | 60,768 / 78,944 | 60,768 / 78,944 |
| #305 Full | 219,058.5 / 432,065 | 219,046.5 / 432,065 |
| #305 F1 and invariant shared fields | 56,129.5 / 103,013 | 56,126.5 / 103,013 |
| #305 entry table | 50,132 / 89,138 | 50,130 / 89,134 |

The current F1 saves 79.3% and 81.7% of estimated tokens relative to Full.
The experimental table saves a further 6.8% and 6.4% relative to F1. Its
envelope savings are 11.2% and 9.9%. Gzip of the single object changes
976,399 → 975,450 bytes and 301,482 → 304,435 bytes. Table CPU p95 increases
by 37% and 24% on this run. Timing is the distribution of per-response CPU
medians from five alternating serializations. It excludes decoding,
tokenization, serving and network time.

Token counts use one compact evidence text per response, with
`tiktoken==0.12.0` and `o200k_base` loaded locally. The envelope estimate
includes both MCP representations and excludes connection framing and
transport compression. The token boundary excludes the RPC envelope, client
rendering, message framing and all other model input. Quality of agent answers,
token consumption in real Codex sessions and billing are outside the replay.
[Tokenizer source](https://github.com/openai/tiktoken/tree/0.12.0)

All 174 decoded responses matched their original typed JSON objects in both
interventions and runtime arms. The replay preserved order, identity,
every occurrence, coverage and the recorded truncation flag on 80 archived
and 44 pilot responses. The archived
review recovered the same 100 span, 120 observation and 80 relationship
occurrences, summed over repetitions. For example, the reviewed span density
rose from 13.0 to 14.6 per million compact bytes relative to F1. This is
representation density on reviewed evidence, not a change in evidence recall.
All 610 archived source-read receipts matched reference, spans, revision and
whole-file checksum against Git. For the 161 pilot hits, the existing frozen
check matched reference, publication revision and generation, file checksum
and span directly against the frozen workspace. The 44 pilot responses
exclude one call with no payload and one incomplete receipt. The pilot arm
tests representation parity. Reviewed useful-evidence counts come from #280.

The independent reviewer compared the aggregate artifacts after dropping only
CPU measurements, recalculated reductions and verified the public F1 decoder
against both prototypes. Synthetic cases covered duplicate IDs and evidence,
distinct hit provenance, absent and null fields, typed values and invalid
references. The reviewer ran 31 public tests with one custody-only skip and
worked from aggregate and synthetic inputs.

## Decision and reproduction

**DEFER a new representation.** Full and F1 remain the runtime choices. The
schema-compatible change saved zero bytes and the table fell short of the
envelope threshold on both cohorts. The review considers the table's CPU cost,
new decoder requirement and lower readability for tools that consume text
directly. These costs outweigh the measured additional savings for this
delivery. A larger or different payload distribution could change the result.

Run the [offline replay](../../../benchmarks/evidence-context-yield/bounded_evidence_replay.py)
from a checkout with the original #280 Git commit available. Supply the
authorized archived #280 replay directory containing `ground-truth.json`,
`payload-ground-truth.json` and `artifacts/`, the restricted Stage 1
root, and the two frozen corpus roots used by #305. Use the same development
environment for both runtime arms. Install the tokenizer in a temporary target
and warm its public vocabulary before pointing the replay at the receipts.

```bash
tmp=$(mktemp -d)
python -m pip install --target "$tmp/tokenizer" 'tiktoken==0.12.0'
export TIKTOKEN_CACHE_DIR="$tmp/tokenizer-cache"
PYTHONPATH="$tmp/tokenizer" python -c 'import tiktoken; tiktoken.get_encoding("o200k_base")'
# Verify the public release wheel against SHA256SUMS before unpacking it.
python -m zipfile -e "$verified_release_wheel" "$tmp/wheel"
for runtime in "$tmp/wheel" "$PWD/src"; do
  PYTHONPATH="$runtime:$tmp/tokenizer" \
    python benchmarks/evidence-context-yield/bounded_evidence_replay.py \
    "$archive_280" "$stage1_archive" "$frozen_corpus_a" "$frozen_corpus_b"
done
```

The script verifies the original manifests and prints aggregate metrics only.
The archived sources and receipts stay in their existing custody.
