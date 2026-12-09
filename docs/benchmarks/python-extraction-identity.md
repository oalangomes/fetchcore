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
