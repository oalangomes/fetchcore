# FetchCore v0.0.1 — initial technical preview

The first FetchCore release establishes a standalone, backend-neutral repository knowledge and retrieval baseline. It consolidates work merged **before the first tag**; it is not a reconstruction of earlier releases.

## Included capabilities

- **Canonical repository knowledge and provenance:** repository identity, revision, paths, typed evidence and traceable source references. Extracted in [#2](https://github.com/oalangomes/fetchcore/pull/2) and made standalone in [#20](https://github.com/oalangomes/fetchcore/pull/20).
- **Backend-neutral retrieval contracts and projection:** typed search contracts, Projection v3 and ranking primitives ([#4](https://github.com/oalangomes/fetchcore/pull/4), [#6](https://github.com/oalangomes/fetchcore/pull/6)); retrieval adapters for local semantic, Solr, OpenSearch and Qdrant vector ([#9](https://github.com/oalangomes/fetchcore/pull/9)).
- **Explicit query semantics:** SearchIntent v2, required anchors, observable translation and fail-closed handling of unsupported semantics ([#83](https://github.com/oalangomes/fetchcore/pull/83)); targeted path/source_ref retrieval for supported backends ([#85](https://github.com/oalangomes/fetchcore/pull/85)).
- **Incremental indexing and repository operations:** operational incremental indexing ([#10](https://github.com/oalangomes/fetchcore/pull/10)), canonical repository registration and inspection ([#87](https://github.com/oalangomes/fetchcore/pull/87)), and repository-targeted indexing lifecycle ([#91](https://github.com/oalangomes/fetchcore/pull/91)).
- **Headless serving and developer workflow:** MCP search/source access ([#14](https://github.com/oalangomes/fetchcore/pull/14)), reproducible developer runtime ([#59](https://github.com/oalangomes/fetchcore/pull/59)), and self-dogfood indexing/MCP evaluation ([#63](https://github.com/oalangomes/fetchcore/pull/63)).
- **Measurable baseline:** retrieval telemetry and frozen benchmark contracts ([#46](https://github.com/oalangomes/fetchcore/pull/46), [#47](https://github.com/oalangomes/fetchcore/pull/47), [#82](https://github.com/oalangomes/fetchcore/pull/82)).

## Architectural boundaries

FetchCore retrieves technical **evidence and candidates**. It does not decide whether a downstream task is satisfied or which evidence has execution authority: **retrieval ≠ satisfaction ≠ authority**. Repository knowledge is canonical and backend-neutral; lexical, vector and other stores are replaceable projections. Graph and agent orchestration are not required for this release.

## Scope and limitations

- This is an initial technical preview, not a stability or performance superiority claim. The [Codex pilot](../../studies/codex-utility/CLOSEOUT.md) was inconclusive; MCP remains optional and the skill is not promoted as a default efficiency strategy.
- Developer Local supports explicit SQLite indexing, incremental sync, FTS5/BM25 and bounded symbol/relation navigation. Exact dense and hybrid/RRF on SQLite require the optional vector extra and a configured embedding deployment. The Server profile supports SolrCloud. See [Developer Local](../guides/developer-local-sqlite.md) and [developer profiles](../guides/developer-local.md).
- Bounded structural navigation and impact evidence build on [#267](https://github.com/oalangomes/fetchcore/issues/267) and [#26](https://github.com/oalangomes/fetchcore/issues/26). Graph navigation is optional and requires supported SolrCloud configuration; coverage is partial and backend-dependent. Experimental federated retrieval (#42/#298) has not been promoted.
- Qdrant exact path/source_ref parity remains a follow-up ([#86](https://github.com/oalangomes/fetchcore/issues/86)).
- CI, dogfood and the release gate must be validated against the final release commit before publication.

Install the wheel or source distribution from the GitHub Release. The Docker archive contains the same validated wheel and is loaded with `docker load`. The release automation appends GitHub-generated PR history using the repository's changelog configuration. Earlier revisions remain traceable in Git.
