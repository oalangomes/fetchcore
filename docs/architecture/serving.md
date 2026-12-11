# Serving boundary

The current serving path is MCP stdio → application runtime bootstrap → `RetrievalApplicationService` → `KnowledgeSearchBackend`. The service builds a repository-scoped request, bounds search and source reads, and rejects unauthorized source paths. MCP defines transport tools and does not translate a request into Solr, OpenSearch, or Qdrant protocol.

The CLI provides repository registration (`repo add/list/inspect`) through `RepositoryApplicationService` and the existing source providers, independently of retrieval backends. The [registry guide](../guides/repository-registry.md) defines persistence and acquisition semantics. Operational Solr indexing commands (`bootstrap`, `status`, `dry-run`, `sync`) remain composed through application index operations. The SDK can construct the services directly. The federation pilot also uses the local application boundary. HTTP authentication and ACLs remain future directions. See [MCP guide](../guides/mcp.md) and [CLI/MCP reference](../reference/cli-mcp.md).

## Explicit multi-repository pilot

The local pilot adds `FederatedRetrievalService` above the existing repository-scoped service. The operator binds canonical registration IDs to runtime profiles. The caller selects two to four IDs. The service authorizes the selection and validates supported scope and budgets, acquires each ranked list through the existing application entry point, then fuses the bounded lists.

A repository-qualified mandatory anchor may narrow the plan to its binding. Other expressions retain their original semantics. Expressions containing repository-qualified source references that require evaluation across several bindings fail with `unsupported_semantics`. There is one call to the repository-scoped service per planned binding, with at most two in flight per request. Acquisition uses each adapter's own transaction, capabilities and time limits. Snapshot consistency is per repository. The pilot has no cross-repository transaction or aggregate cancellation deadline.

The experimental ordering uses reciprocal local rank with an ID tie-break. The result envelope carries the originating binding and the complete SearchResult. Equal paths and candidate IDs in different repositories remain distinct. Existing exact source reads still check the selected binding, revision and file checksum. [Contract and examples](../reference/cli-mcp.md#developer-local-federation-pilot).
