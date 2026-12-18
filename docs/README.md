# FetchCore documentation

[English](README.md) | [Português (Brasil)](pt-BR/README.md)

Use this index to find the current contract. Historical extraction notes and individual experiment results are evidence of earlier work, not the current architecture.

The [official website](https://oalangomes.github.io/fetchcore/) and the documentation index are available in English and Brazilian Portuguese. Detailed documentation is primarily in English.

## Public demo v0.0.2

Start with the [v0.0.2 technical preview and release assets](https://github.com/oalangomes/fetchcore/releases/tag/v0.0.2) and the [pinned public walkthrough](guides/public-demo-v0.0.2.md). The walkthrough uses the wheel once published and a fixed revision of `pallets/itsdangerous`. It covers local SQLite indexing, lexical search, Python symbols and relations, source verification by revision and checksum, and MCP configuration.

Federated multi-repository retrieval remains planned. Graph navigation requires a compatible SolrCloud generation.

## Guides and references

| I want to… | Start here |
| --- | --- |
| Understand the product and its boundaries | [Architecture overview](architecture/overview.md) and [module boundaries](architecture/module-boundaries.md) |
| Understand canonical knowledge and projections | [Repository Knowledge](architecture/repository-knowledge.md) and [projection](architecture/projection.md) |
| Compose a bounded technical knowledge map | [GraphProjection v1](architecture/graph-projection-v1.md) and [CLI/MCP contract](reference/cli-mcp.md) |
| Review typed API-contract evidence and format preflight | [API evidence v1](architecture/api-contract-evidence-v1.md) |
| Implement safe OpenAPI/Swagger acquisition | [OpenAPI extraction](architecture/openapi-extraction.md) |
| Implement safe Postman Collection 2.1 acquisition | [Postman extraction](architecture/postman-collection-extraction.md) |
| Retrieve traceable Markdown sections | [Technical Markdown evidence](architecture/markdown-evidence.md) |
| Resolve exact local references | [Bounded local relations](architecture/local-reference-resolution.md) |
| Understand retrieval and adapters | [Retrieval](architecture/retrieval.md) and [adapters/composition](architecture/adapters-and-composition.md) |
| Understand serving | [Serving boundary](architecture/serving.md) |
| Look up contracts and capabilities | [Contracts](reference/contracts.md) and [capabilities](reference/capabilities.md) |
| Install and index a repository | [Getting started](guides/getting-started.md) and [self-hosted indexing](guides/self-hosted-indexing.md) |
| Follow the Developer Local installation contract | [Developer Local guide](guides/developer-local.md) and [P0.0 audit](operations/p00-installation-contract-2026-10-19.md) |
| Adopt embedded SQLite across existing repositories | [Developer Local with SQLite](guides/developer-local-sqlite.md#adopt-across-existing-repositories) |
| Review the Developer Local acceptance gate | [P0.1 acceptance](operations/p01-developer-local-acceptance-2026-10-19.md) |
| Compare installed Local and Server onboarding | [Developer Local Experience acceptance](operations/developer-local-experience-2026-12-10.md) |
| Share local services safely | [Shared development infrastructure](guides/shared-development-infrastructure.md) |
| Review consumer migration starting state | [Shared infrastructure consumer audit](operations/shared-infra-consumer-audit.md) |
| Review consumer migration validation | [Shared infrastructure consumer validation](operations/shared-infra-consumer-validation.md) |
| Review Qdrant OPERATIONAL preflight | [Qdrant preflight 2026-10-17](operations/qdrant-operational-preflight-2026-10-17.md) |
| Review backend reconciliation evidence | [Backend reconciliation 2026-11-09](operations/backend-reconciliation-2026-11-09.md) |
| Review the December SolrCloud baseline and extraction-runtime findings | [Operational acceptance 2026-12-08](operations/operational-closure-2026-12-08.md) |
| Inspect the adopted #300 baseline and review the Codex utility protocol | [Functional baseline 2026-12-14](operations/functional-baseline-2026-12-14.md) and [Codex utility protocol](../studies/codex-utility/PROTOCOL.md) and [qualification results](../studies/codex-utility/QUALIFICATION.md) and [MCP follow-up](../studies/codex-utility/FOLLOWUP.md) and [pilot closeout](../studies/codex-utility/CLOSEOUT.md) |
| Review P0.2 operational acceptance | [P0.2 acceptance](operations/p02-operational-acceptance-2026-10-19.md) |
| Review the initial P0.2 read-only inventory | [P0.2 preflight](operations/p02-operational-preflight-2026-10-19.md) |
| Review Qdrant OPERATIONAL acceptance | [Qdrant lifecycle gate 2026-10-18](benchmarks/results/qdrant-operational-acceptance-2026-10-18.md) |
| Understand CI triggers, runners and container reliability | [CI workflows](guides/ci-workflows.md) |
| Register or inspect a repository source | [Repository registry](guides/repository-registry.md) |
| Plan, sync or rebuild a registered repository | [Repository indexing lifecycle](guides/repository-indexing.md) |
| Search or run MCP | [Searching](guides/searching.md) and [MCP](guides/mcp.md) |
| Guide a consumer's evidence retrieval | [Consumer retrieval skill](guides/consumer-retrieval-skill.md) |
| Configure or add a backend | [Runtime configuration](guides/runtime-configuration.md), [configuration reference](reference/configuration.md), and [adding a backend](guides/adding-a-backend.md) |
| Maintain PT-BR documentation | [Documentation localization](guides/documentation-localization.md) |
| Understand release gates, labels and the initial version | [Release policy](release-policy.md) and [v0.0.2 technical overview](releases/initial-release.md) |
| Review the launch exposure audit and remaining gate | [Public exposure review 2026-10-22](operations/public-exposure-review-2026-10-22.md) |
| Inspect the frozen operational indexing checkpoint | [Operational indexing freeze 2026-10-18](benchmarks/operational-indexing-freeze-2026-10-18.md) |
| Review typed knowledge canonical validation | [Typed knowledge canonical result](benchmarks/results/typed-knowledge-canonical.md) |
| Review typed knowledge retrieval validation | [Typed knowledge retrieval result](benchmarks/results/typed-knowledge-retrieval.md) |
| Explore benchmarks, acquisition tests and studies | [Experiment convention](benchmarks/protocol.md), [baseline v1 protocol](benchmarks/baseline-v1.md), [Markdown acceptance test](../tests/acceptance/acquisition/markdown/README.md), [Local-relations acceptance test](../tests/acceptance/acquisition/local-relations/README.md), [SearchIntent v2 experiment](benchmarks/search-intent-v2.md), and [repository-learning consumer study](../studies/repository-learning/STUDY.md) |
| Review bounded structural lookup cost | [Structural lookup acquisition check](benchmarks/structural-lookup-2026-11-07.md) |
| Reproduce automatic route and persistence maps | [Automatic Knowledge Mapping benchmark](benchmarks/automatic-knowledge-mapping.md) |
| Review structural coverage and bounded impact cost | [Bounded Impact Analysis qualification](benchmarks/bounded-impact-analysis.md) |
| Review embedded SQLite qualification | [SQLite v1 evaluation](benchmarks/results/embedded-sqlite-v1.md) and [frozen SQLite Vector v2 baseline](../benchmarks/sqlite-vector-feasibility/product-baseline.md) |
| Inspect evidence recall, line yield and acquisition cost | [SolrCloud evidence-efficiency baseline](benchmarks/results/evidence-context-yield.md) and [MCP search payload replay](benchmarks/results/search-mcp-payload.md) |
| Compare payload volume and retained evidence on fixed candidates | [Evidence payload efficiency](benchmarks/results/evidence-payload-efficiency.md) |
| Verify incremental canonical indexing | [M1 OpenAPI baseline](benchmarks/incremental-canonical-m1.md) and [M2/M3 equivalence and resolver measurements](benchmarks/incremental-canonical-m2-m3.md) |
| Verify document embedding reuse | [Controlled lifecycle comparison](benchmarks/document-embedding-reuse.md) |
| Verify canonical corpus integrity | [Canonical corpus integrity](architecture/semantic-corpus-integrity.md) |
| Understand a durable decision | [ADR index](adr/README.md) |
| Understand the official retrieval backend policy | [Solr backend ADR](adr/ADR-0006-solr-official-backend.md) and [adapter architecture](architecture/adapters-and-composition.md) |
| Follow a migration or inspect extraction provenance | [Namespace migration](migrations/fetchcore-namespace.md) and [historical extraction](history/extraction/README.md) |

## Vocabulary

[Evidence and provenance](concepts/evidence-and-provenance.md) explains source observations, query matches, and traceability. [Search intent and scope](concepts/search-intent.md) distinguishes current acquisition contracts from planned changes. [Repository identity](concepts/repository-identity.md) explains the repository boundary.

## Documentation rules

Use lowercase kebab-case filenames (except numbered ADRs), one H1 per page, relative internal links, explicit status labels for historical or proposed behavior, portable text diagrams, and copyable commands. Architecture records boundaries; concepts define vocabulary; guides give tasks; reference states current contracts; benchmarks preserve reproducible evidence; ADRs record durable decisions and alternatives. Keep marketing language out of reference pages and avoid duplicating a canonical explanation.

- [Targeted exact retrieval](concepts/targeted-retrieval.md)
- [Live structural navigation benchmark protocol](benchmarks/structural-live-2026-11-09.md)
- [Deterministic get_related one-hop baseline](benchmarks/get-related-1hop-2026-11-16.md)
