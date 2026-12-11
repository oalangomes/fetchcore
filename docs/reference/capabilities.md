# Retrieval capabilities

`RetrievalBackendCapabilities` advertises `lexical`, `dense`, `hybrid`, `reranking` (compatibility field), and `ltr`. `validate_backend_retrieval` requires lexical for lexical mode, dense for dense mode, and both dense and hybrid for hybrid mode. LTR is checked when enabled. Reranking is resolved after candidate acquisition and is not a backend capability gate.

| Built-in ID | Adapter | Role |
| --- | --- | --- |
| `local-semantic` | `adapters/retrieval/local` | Local repository scanning and lexical acquisition. |
| `solr` | `adapters/retrieval/solr` | Solr retrieval and operational index synchronization. |
| `opensearch` | `adapters/retrieval/opensearch` | OpenSearch retrieval and operational index synchronization. |
| `qdrant-vector` | `adapters/retrieval/qdrant` | Qdrant dense and hybrid vector/sparse acquisition and operational index synchronization. |
| `sqlite` | `adapters/retrieval/sqlite` | Embedded lexical FTS5/BM25, optional exact dense and hybrid/RRF, targeted lookup, and persisted symbol and one-hop relation lookup. Explicit rebuild and incremental sync. |
| `ollama` | `adapters/embedding/ollama` | Embedding provider, separate from retrieval backends. |
| `litellm` / `bifrost` | `adapters/embedding/openai_compatible` | Optional external OpenAI-compatible embedding gateways (explicit source-upload opt-in). |

Inspect each adapter's `retrieval_capabilities` for exact mode support. An unsupported requested mode raises a typed error; there is no implicit dense/lexical substitution. See [retrieval configuration](configuration.md).

`canonical_query` advertises direct canonical-text consumption, independently of the backend's native analysis. `structured_anchors` and `boolean_expressions` independently advertise required anchors and declared boolean groups on the lexical channel. Solr, OpenSearch and SQLite advertise all three; local and Qdrant advertise canonical text only. Dense participation does not inherit lexical requirement support. `validate_intent_translation` rejects unsupported required constructs before execution. Unsupported optional additions are reported per channel and do not reject dense/hybrid. No expansion capability flag is needed: existing lexical/sparse translators consume expansions and dense reports them as unconsumed. See [SearchIntent v2](../concepts/search-intent.md) for the per-channel matrix and compatibility rules.

The intent capability decomposition uses `canonical_query`, `structured_anchors`, and `boolean_expressions`; acquisition flags (`lexical`, `dense`, `hybrid`, `reranking`, `ltr`) are unchanged. All default to `False`. This replaces the unmerged v2 `lexical_requirements` field: adapters implementing that draft must declare anchors and boolean expressions separately. No persisted projection or embedding identity changes.

`targeted_lookup` independently advertises bounded exact acquisition before broad channels. Local, SQLite, Solr and OpenSearch implement this optional port. Qdrant reports it unavailable. See [targeted retrieval](../concepts/targeted-retrieval.md) for policy, scope and explicit fallback.

## SQLite

Select backend `sqlite` to use the same persisted adapter through SDK, CLI and stdio MCP. Its default mode is lexical. FTS5/BM25, exact targeted lookup, `find_symbol` and one-hop `get_related` work with SQLite alone.

Dense and hybrid/RRF require the `sqlite-vector` extra, a compatible embedding provider configuration and an explicit index rebuild to publish the vector projection. The exact acquisition path applies required scope filters before the cutoff and orders distance ties by canonical document ID. A compatible sync publishes lexical and vector changes in one transaction and reuses unchanged embeddings. See the [configuration and lifecycle guide](../guides/developer-local-sqlite.md#enable-dense-or-hybrid-retrieval) and the [frozen product baseline](../../benchmarks/sqlite-vector-feasibility/product-baseline.md).

The global default backend is `local-semantic`. The [OPERATIONAL profile](../operations/operational-closure-2026-12-08.md) uses SolrCloud hybrid. Multi-repository registration is available. Each bound retrieval request uses one repository. Federated ranking and fusion are planned.
