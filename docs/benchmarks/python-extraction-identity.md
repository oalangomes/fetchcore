# Python extraction identity on the frozen FetchCore corpus

## Protocol

Replay the corpus at `de1981a34f0456a2f674dd0518313c6db183ab8b` from the
[original closure](../operations/operational-closure-2026-12-08.md).
Use the committed corpus policy, no active KnowledgePacks or TypeScript Language
Service, and fixed packages. The audited environments used Click 8.5.1,
PyYAML 6.0.4, Tree-sitter 0.27.0, language pack 0.13.0, C# 0.24.0,
embedded-template 0.25.0 and YAML 0.7.2. Hold the input workspace and
dependencies fixed while changing the Python release. For the implementation
comparison, change the imported FetchCore source with `PYTHONPATH` and hold both
the interpreter and input workspace fixed.

Use the original `extraction.py` and compare sorted records by ID using the
v1 digest's canonical record mapping. Compare the complete graph edge mappings
by edge ID. Repeat extraction with different Python hash seeds. Record corpus
checksum, semantic digest and indexing fingerprint. Time uninstrumented
extraction in fresh processes. In a separate pass, time consumption of the
native token streams and report RSS and throughput. A token profile includes
instrumentation overhead. The raw reports and both the original and adapted
harness are described in the [issue](https://github.com/oalangomes/fetchcore/issues/277)
and its linked PR.

## Matrix on the frozen 6,376-document input

| CPython | Indexing fingerprint v31 prefix | Semantic digest prefix | Divergent records vs 3.11 | Edges |
| --- | --- | --- | ---: | ---: |
| 3.11.16 | `aba928a0` | `10cdcfca` | 0 | 249 |
| 3.12.3 | `e15c8847` | `d690da9f` | 294 | 250 |
| 3.13.15 | `79322298` | `d690da9f` | 294 | 250 |
| 3.14.7 | `28670b93` | `d690da9f` | 294 | 250 |
| 3.15.0rc1 | `b1180712` | `d690da9f` | 294 | 250 |

All rows share the same document IDs and corpus checksum
`715a1bfa40865249353adab11a07d2e01a38f7b4320aa6df6c6aa5f3e545e3b5`.
The four newer releases agreed on this corpus. Compatibility is release-scoped
because that result covers a fixed corpus and fixtures. Repeat runs within each
row agree by document ID and canonical record, digest, checksum, fingerprint
and full edge mapping.

On `337bbdd9cfc9a0f633fbdd8a231eb3a6e52d34d2`, an independent replay of the
operational image (CPython 3.11.17) preserved the 6,405 records by ID and all 264
edge mappings relative to the operational baseline. The digest was
`v1:sha256:540c9c47d9bf390ddf23705b61901f1d247c73b05460263c09dfd64dd4dece04`
and the corpus checksum was
`01bed4e8c3a808cd8785505d667211867efdcd5a8ed33359cdda1abcd1dd70f0`.
The candidate indexing fingerprint on this reference was
`sha256:8ec2a488ef5bca2e3ce6fad2099a67efd35f7aa255ddb9afcfd5ddc3196ab12f`.

## Ground truth and incremental controls

The [canonical fixture](../../tests/contract/repository/test_python_extraction_identity.py)
defines four real calls to a Unicode import and explicit negative calls in
comments and literals. CPython 3.11 recovers the one ordinary call. The other
tested releases recover all four, including the three interpolations. The
chunk fixtures distinguish real interpolation from literal text and confirm
safe prefix retention for incomplete strings and bad indentation. The literal
and invalid-indentation regressions both reproduced before the correction on
3.12.3. These measurements cover acquisition, with source coordinates,
checksums and resolved edge identity.

A disposable repository kept its Python inputs unchanged while committing a
Markdown-only change. In the v30 control, a sync written by 3.12 after a
3.11 rebuild reused one outdated record in `consumer.py`. The mixed corpus
and the independent 3.12 rebuild agreed on IDs and corpus checksum. The mixed
corpus had three edges and the independent rebuild had four, with different
digests. Under v31, the compatible delta and independent rebuild agreed on
the complete facts and all three edges. Both the v30-to-v31 transition and
a 3.11-to-3.12 transition under v31 returned `rebuild_required` before loading
prior documents or sending model-store writes.

The [operational guide](../guides/repository-indexing.md#migrate-to-a-python-extraction-policy)
covers staged rebuild, readiness and the paired rollback procedure.

## Operational runtime qualification

The follow-up for [#277](https://github.com/oalangomes/fetchcore/issues/277)
replayed the same frozen `de1981a` corpus with the v31 implementation from
`b87b5a5`. Each candidate used the official CPython slim image on
Linux/amd64 and the same [extraction constraints](../../infra/operational-extraction-constraints.txt).
The package installer resolved both FetchCore extras and the Search Lab HTTP
dependencies in each image. All three passed `pip check`.
The base image manifests were resolved in the registry.

| CPython | Docker tag | OCI index digest |
| --- | --- | --- |
| [3.11.17](https://www.python.org/downloads/release/python-31117/) | `3.11.17-slim` | `sha256:b7a9e5f6a93d6d4a31f129bbd4bdee69efccb6ded0fb230d78aafaf37af98377` |
| [3.14.11](https://www.python.org/downloads/release/python-31411/) | `3.14.11-slim` | `sha256:4f5e968fa5626f4e8cd05b669f930d985d25643c98017d71e4a013f42c5debe0` |
| [3.15.3](https://www.python.org/downloads/release/python-3153/) | `3.15.3-slim` | `sha256:3d798c82cc312c95993cb79b1b22b02c838fc5fa6f43beb5cffe75d067cadc4e` |

Three fresh containers per release ran in rotated order, pinned to the same
logical CPU, with hash seeds 1, 53 and 977. Extraction time covers
`indexer.index`. Projection time covers `project_graph`. Peak RSS is the
process high-water mark at the end of projection. Measurements exclude Solr
writes and include normal host scheduling noise.

| CPython | Extraction median (range), s | Projection median, s | Peak RSS median, MiB | Semantic digest prefix | v31 fingerprint prefix | Edges |
| --- | ---: | ---: | ---: | --- | --- | ---: |
| 3.11.17 | 12.01 (11.20–12.86) | 1.22 | 100.84 | `10cdcfca` | `8ec2a488` | 249 |
| 3.14.11 | 11.94 (9.39–13.17) | 1.08 | 103.42 | `d690da9f` | `d3530de5` | 250 |
| 3.15.3 | 8.27 (8.24–10.18) | 0.82 | 104.58 | `d690da9f` | `23d9f02c` | 250 |

A second paired run with seeds 271, 641 and 997 preserved the complete results.
Python 3.15.3 was faster in all three pairs. Median extraction fell from
10.34 s on 3.14.11 to 8.75 s on 3.15.3, a 15% reduction in this repeat.

Each release repeated all 6,376 records and complete edge mappings, including
the identifiers, declarations, calls, references and relation provenance.
The three releases shared the corpus checksum above. Python 3.14.11 and
3.15.3 produced identical records and edge mappings. Their v31 producer
fingerprints differ by release, so switching between them still requires
explicit rebuild.

The two candidates reproduce the historical 294-record contrast with 3.11.
The changed fields overlap across 272 lexical records, 79 call records,
50 reference records and one semantic relation record. Declarations and
document IDs were identical. Source inspection confirmed the added
`service_from_runtime_config` call in `repository_serving.py:244` and the
`markdown_path.resolve()` call inside an f-string in
`benchmarks/baseline-v1/context_yield.py:58`. The inferred receiver
`return.rstrip` disappears from `benchmarks/baseline-v1/run.py:852`.
A valid `distribution` call in the OpenSearch adapter at line 1677 is
omitted by both newer runtimes, an observed limit of lexical recovery on
chunks. The complete contrast matches the earlier v31 replay by record and
edge ID. The observations cover the reported examples and the fixtures
below, with no corpus-wide annotation of every changed lexical fact.

All 16 extractors were available and exercised. The multilingual and optional
grammar fixtures covered 14 languages. Direct Shell and HTML fixtures checked
declarations, an HTML event call, a shell command and a static include.
KnowledgePack checks exercised explicit and default pack selection, SAP
Commerce extraction and pack scope, separately from the frozen corpus with
its empty active pack set. The Ground Truth fixture recovered 1/4 valid
Unicode calls on 3.11 and 4/4 on both candidates, with the literal and malformed
indentation controls passing. Each image passed 202 targeted tests.

In a disposable SolrCloud, each release rebuilt the same lexical fixture and
published its matching GraphProjection. SDK, CLI, MCP over Streamable HTTP
and the HTTP API agreed on search provenance, source and the resolved graph
edge. The host environment provisioned from the GitHub Actions Ubuntu 24.04
x64 Python build and the OPERATIONAL image agreed on the producer manifest,
fingerprint, records, Semantic Corpus Digest, checksum and edges on the full
frozen corpus. The OPERATIONAL image also repeated the wire smoke. The
post-merge cutover verifies the real hybrid deployment.

**Decision.** Use CPython 3.15.3 for OPERATIONAL. It gives the same extraction
quality and installation path as the more mature 3.14.11, with lower measured
extraction and projection times and about 1.2 MiB more peak RSS than 3.14.11.
The [CPython support schedule](https://devguide.python.org/versions/) ends in
October 2031 for 3.15, October 2030 for 3.14 and October 2027 for 3.11.
The pin applies to the dogfooding deployment. The package and CI continue
to support Python 3.11–3.15.

The local evidence bundle `operational-python-277.3hgDwO` contains the reused
extraction harness, complete per-seed records and edges, package resolution,
source contrasts, test logs, and disposable SolrCloud wire smoke results.
