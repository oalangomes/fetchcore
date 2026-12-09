# ADR-0008 — Python extraction policy and producer compatibility

## Status

Accepted.

## Context

CPython 3.11 emits a complete f-string as a string token. Starting with 3.12,
the tokenizer exposes interpolation tokens and literal text separately. Error
recovery and native AST behavior also depend on the Python release. On the
frozen 6,376-document corpus, 3.11.16 and 3.12.3 produced the same v30 indexing
fingerprint with the same extractor registry but differed in 294 semantic
records and one resolved edge. The Semantic Corpus Digest caught the graph
mismatch after acquisition. Incremental planning needed an earlier check.

Python lexical projection runs from whole-source tokenization. The calls
and references consumers then tokenize each masked chunk. A chunk boundary
can lose the context of a multi-line interpolation, and error positions can
refer to the end of a line with invalid indentation. Fixtures showed that both
situations could expose literal or untrusted text as a call.

## Decision

Version the policy as `native-ast-and-tokenizer-v1`. Keep native AST and
tokenization for extraction. Mask interpolated literal text using its source
coordinates before chunk projection, including escaped braces. Mask from the
start of a line with invalid indentation. Preserve geometry and observations
before the failure. The native release still determines which interpolation
expressions are observable and how a token stream recovers from incomplete syntax.

Indexing contract v31 hashes the policy ID, Python implementation, language
release and implementation release alongside the existing corpus configuration,
extractor contracts, document source contract and structural lookup identity.
Use the full upstream release, including patch and prerelease, because native
fixes can affect AST and tokenizer behavior within a minor series. Compatibility
requires matching producers under the existing configuration and plugin
contracts. Across releases the supported CLI can produce its own index, and
snapshots require an explicit rebuild before reuse. The contract assumes the
upstream behavior of the declared release. Locally patched interpreters require
independent validation before use as interchangeable producers.

The `extraction_runtime` manifest reports the producer used by the operation.
It adds the effective Python release, selected parser distribution versions,
extractor versions/capabilities and active KnowledgePack IDs/versions. An
uninstalled distribution is `null`. Parser details in the manifest are
diagnostic. Tree-sitter language pack identity already affects the structural
extractor registry and its versioned contracts. Build timestamps, executable
paths and OS details stay outside the compatibility hash.

## Consequences

All v30 snapshots require explicit rebuild under v31. Writer, graph publisher
and serving readiness must agree on the Python release, effective extraction
configuration and extractor contracts. The digest still validates the produced
canonical records. The projection and embedding serializer fingerprints retain
their independent meanings. See the [migration procedure](../guides/repository-indexing.md#migrate-to-a-python-extraction-policy).

The Python AST consumers include declarations and symbol spans, imports,
documentation, framework discovery, and FastAPI and SQLAlchemy interpreters.
Expression rendering uses the native AST unparser. Tree-sitter and the optional
TypeScript Language Service have their own extractor/resolver identities.
KnowledgePack versions and configuration participate through the existing
semantic document contract. The Python policy applies even without a registered
Python symbol extractor because lexical analysis can still run.

## Alternatives considered

| Option | Correctness and coverage | Cost and compatibility |
| --- | --- | --- |
| Shared deterministic tokenizer | Could establish equivalent facts, including interpolation and recovery, with its own grammar and Unicode behavior. AST consumers would still need a common policy. | Requires a maintained implementation and extensive parity and performance work. Copying the CPython 3.11 tokenizer only showed the historical causal link. A new contract and rebuild would still be needed. |
| Normalize native token streams | Could preserve interpolations on versions that expose them and unify some coordinates. Opaque 3.11 f-strings, version-specific syntax and recoverable prefixes would need additional parsing and Ground Truth. | Keeps stdlib dependencies. Costs precision and provenance work for partial input, plus migration for changed facts. |
| Version native policies | Bounds snapshot reuse to a declared producer, keeps existing coverage per release and allows targeted fixes where a fixture proves false relations. Historical 3.11 interpolation omissions remain visible. | Adds a small identity and diagnostics surface. Requires rebuild on contract or upstream Python release changes. |
| Project observations from a larger syntactic unit | Would remove chunk re-tokenization as a source of lost context. Full AST parsing alone can discard valid prefixes of malformed files, and source-wide tokens would still need runtime qualification. | Changes calls, references, coordinates and resolution across chunks. The two reproduced false relations can be removed with a narrower projection change. |

## Related issues/PRs

[Issue #277](https://github.com/oalangomes/fetchcore/issues/277),
[compatibility replay and fixtures](../benchmarks/python-extraction-identity.md),
[historical reproduction](../operations/operational-closure-2026-12-08.md),
[canonical corpus integrity](../architecture/semantic-corpus-integrity.md).
