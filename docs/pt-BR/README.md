<!-- fetchcore-localization: {"body_sha256":"58830607de9c8c80fbf2fe16c0b6213a9e55724d9ba52a3123725dca3c91e4cf","fingerprint":"f122ee105fb78f0955ef489136e0a1b25fda448ef28bfc3b686db6d945e6b341","glossary_sha256":"5cb83196075b9648d2d58285161323dbb0f59eea97c728e83e111d6e9497d705","locale":"pt-BR","model":"sanitized-release-v0.0.2","provider":"reviewed-manual","schema":1,"source":"docs/README.md","source_sha256":"42d9a4c2596577ab03c1cc2728f1f071ac82a95943c80c319ce271abd4737b79"} -->
# <a id="fetchcore-documentation"></a>Documentação do FetchCore

[English](../README.md) | [Português (Brasil)](README.md)

Use este índice para consultar o contrato atual. Notas históricas de extração e resultados de experimentos registram trabalhos anteriores.

O [site oficial](https://oalangomes.github.io/fetchcore/pt-br/) e o índice da documentação estão disponíveis em inglês e português do Brasil. A maior parte da documentação detalhada está em inglês.

## <a id="public-demo-v002"></a>Demonstração pública da v0.0.2

Comece pela [prévia técnica v0.0.2 e pelos artefatos da release (página em inglês)](https://github.com/oalangomes/fetchcore/releases/tag/v0.0.2) e siga o [passo a passo com revisão fixa (em inglês)](../guides/public-demo-v0.0.2.md). A demonstração usa o wheel após a publicação e uma revisão fixa de `pallets/itsdangerous`. O guia cobre indexação local com SQLite, busca lexical, símbolos e relações em Python, verificação do código-fonte por revisão e checksum e configuração do MCP.

A busca federada entre repositórios segue planejada. A navegação por grafo requer uma geração compatível do SolrCloud.

## <a id="guides-and-references"></a>Guias e referências em inglês

| Quero… | Comece aqui |
| --- | --- |
| Entender o produto e seus limites | [Visão geral da arquitetura](../architecture/overview.md) e [limites dos módulos](../architecture/module-boundaries.md) |
| Entender o conhecimento canônico e as projeções | [Repository Knowledge](../architecture/repository-knowledge.md) e [projeção](../architecture/projection.md) |
| Compor um mapa de conhecimento técnico com limites explícitos | [GraphProjection v1](../architecture/graph-projection-v1.md) e [contrato da CLI e do MCP](../reference/cli-mcp.md) |
| Consultar evidências tipadas de contratos de API e a checagem prévia de formatos | [Evidências de API v1](../architecture/api-contract-evidence-v1.md) |
| Implementar a aquisição segura de OpenAPI/Swagger | [Extração de OpenAPI](../architecture/openapi-extraction.md) |
| Implementar a aquisição segura de coleções Postman 2.1 | [Extração de Postman](../architecture/postman-collection-extraction.md) |
| Recuperar seções rastreáveis de Markdown | [Evidências em Markdown técnico](../architecture/markdown-evidence.md) |
| Resolver referências locais exatas | [Relações locais com limites explícitos](../architecture/local-reference-resolution.md) |
| Entender a recuperação e os adaptadores | [Recuperação de evidências](../architecture/retrieval.md) e [adaptadores e composição](../architecture/adapters-and-composition.md) |
| Entender as interfaces de acesso | [Limites das interfaces](../architecture/serving.md) |
| Consultar contratos e capacidades | [Contratos](../reference/contracts.md) e [capacidades](../reference/capabilities.md) |
| Instalar e indexar um repositório | [Primeiros passos](../guides/getting-started.md) e [indexação self-hosted](../guides/self-hosted-indexing.md) |
| Seguir o contrato de instalação do Developer Local | [Guia do Developer Local](../guides/developer-local.md) e [auditoria P0.0](../operations/p00-installation-contract-2026-10-19.md) |
| Adotar SQLite embarcado em repositórios existentes | [Developer Local com SQLite](../guides/developer-local-sqlite.md#adopt-across-existing-repositories) |
| Revisar os critérios de aceitação do Developer Local | [Aceitação P0.1](../operations/p01-developer-local-acceptance-2026-10-19.md) |
| Comparar os primeiros passos dos perfis Local e Server após a instalação | [Aceitação da experiência Developer Local](../operations/developer-local-experience-2026-12-10.md) |
| Compartilhar serviços locais com segurança | [Infraestrutura compartilhada de desenvolvimento](../guides/shared-development-infrastructure.md) |
| Revisar o ponto de partida da migração de consumidores | [Auditoria dos consumidores da infraestrutura compartilhada](../operations/shared-infra-consumer-audit.md) |
| Revisar a validação da migração de consumidores | [Validação dos consumidores da infraestrutura compartilhada](../operations/shared-infra-consumer-validation.md) |
| Revisar as verificações prévias do Qdrant operacional | [Verificações do Qdrant de 17/10/2026](../operations/qdrant-operational-preflight-2026-10-17.md) |
| Revisar as evidências de reconciliação dos backends | [Reconciliação dos backends de 09/11/2026](../operations/backend-reconciliation-2026-11-09.md) |
| Revisar o baseline de dezembro do SolrCloud e os resultados sobre o runtime de extração | [Aceitação operacional de 08/12/2026](../operations/operational-closure-2026-12-08.md) |
| Consultar o baseline adotado na #300 e revisar o protocolo de avaliação do Codex | [Baseline funcional de 14/12/2026](../operations/functional-baseline-2026-12-14.md), [protocolo de avaliação do Codex](../../studies/codex-utility/PROTOCOL.md), [resultados da qualificação](../../studies/codex-utility/QUALIFICATION.md), [acompanhamento do MCP](../../studies/codex-utility/FOLLOWUP.md) e [encerramento do piloto](../../studies/codex-utility/CLOSEOUT.md) |
| Revisar a aceitação operacional da P0.2 | [Aceitação P0.2](../operations/p02-operational-acceptance-2026-10-19.md) |
| Revisar o inventário inicial de leitura da P0.2 | [Verificações prévias da P0.2](../operations/p02-operational-preflight-2026-10-19.md) |
| Revisar a aceitação operacional do Qdrant | [Aceitação do ciclo de vida do Qdrant em 18/10/2026](../benchmarks/results/qdrant-operational-acceptance-2026-10-18.md) |
| Entender os gatilhos, runners e a confiabilidade de containers na CI | [Workflows de CI](../guides/ci-workflows.md) |
| Registrar ou inspecionar a fonte de um repositório | [Registro de repositórios](../guides/repository-registry.md) |
| Planejar, sincronizar ou reconstruir o índice de um repositório registrado | [Ciclo de indexação](../guides/repository-indexing.md) |
| Buscar evidências ou executar o MCP | [Busca](../guides/searching.md) e [MCP](../guides/mcp.md) |
| Orientar a recuperação de evidências por um consumidor | [Skill de recuperação para consumidores](../guides/consumer-retrieval-skill.md) |
| Configurar ou adicionar um backend | [Configuração de runtime](../guides/runtime-configuration.md), [referência de configuração](../reference/configuration.md) e [adição de backend](../guides/adding-a-backend.md) |
| Manter a documentação em PT-BR | [Localização da documentação](../guides/documentation-localization.md) |
| Entender os critérios e rótulos de publicação e a versão inicial | [Política de releases](../release-policy.md) e [visão técnica da v0.0.2](../releases/initial-release.md) |
| Revisar a auditoria de exposição pública e a condição pendente do lançamento | [Revisão de exposição pública de 22/10/2026](../operations/public-exposure-review-2026-10-22.md) |
| Consultar o estado congelado da indexação operacional | [Registro da indexação operacional de 18/10/2026](../benchmarks/operational-indexing-freeze-2026-10-18.md) |
| Revisar a validação do conhecimento canônico tipado | [Resultados do conhecimento canônico tipado](../benchmarks/results/typed-knowledge-canonical.md) |
| Revisar a validação da recuperação de conhecimento tipado | [Resultados da recuperação de conhecimento tipado](../benchmarks/results/typed-knowledge-retrieval.md) |
| Explorar benchmarks, testes de aquisição e estudos | [Convenção de experimentos](../benchmarks/protocol.md), [protocolo do baseline v1](../benchmarks/baseline-v1.md), [teste de aceitação de Markdown](../../tests/acceptance/acquisition/markdown/README.md), [teste de aceitação de relações locais](../../tests/acceptance/acquisition/local-relations/README.md), [experimento SearchIntent v2](../benchmarks/search-intent-v2.md) e [estudo sobre aprendizado de repositórios](../../studies/repository-learning/STUDY.md) |
| Revisar o custo da busca estrutural com limites explícitos | [Verificação da aquisição por busca estrutural](../benchmarks/structural-lookup-2026-11-07.md) |
| Reproduzir mapas automáticos de rotas e persistência | [Benchmark de mapeamento automático de conhecimento](../benchmarks/automatic-knowledge-mapping.md) |
| Revisar a cobertura estrutural e o custo da análise de impacto limitada | [Qualificação da análise de impacto](../benchmarks/bounded-impact-analysis.md) |
| Revisar a qualificação do SQLite embarcado | [Avaliação do SQLite v1](../benchmarks/results/embedded-sqlite-v1.md) e [baseline congelado do SQLite Vector v2](../../benchmarks/sqlite-vector-feasibility/product-baseline.md) |
| Inspecionar recall de evidências, rendimento por linha e custo de aquisição | [Baseline de eficiência de evidências no SolrCloud](../benchmarks/results/evidence-context-yield.md) e [replay de respostas de busca via MCP](../benchmarks/results/search-mcp-payload.md) |
| Comparar volume de resposta e evidências preservadas com candidatos fixos | [Eficiência do volume das evidências](../benchmarks/results/evidence-payload-efficiency.md) |
| Verificar a indexação canônica incremental | [Baseline OpenAPI M1](../benchmarks/incremental-canonical-m1.md) e [equivalência M2/M3 e medições do resolvedor](../benchmarks/incremental-canonical-m2-m3.md) |
| Verificar o reaproveitamento de embeddings de documentos | [Comparação controlada do ciclo de vida](../benchmarks/document-embedding-reuse.md) |
| Verificar a integridade do corpus canônico | [Integridade do corpus canônico](../architecture/semantic-corpus-integrity.md) |
| Entender uma decisão duradoura | [Índice de ADRs](../adr/README.md) |
| Entender a política oficial de backends de recuperação | [ADR do backend Solr](../adr/ADR-0006-solr-official-backend.md) e [arquitetura dos adaptadores](../architecture/adapters-and-composition.md) |
| Acompanhar uma migração ou consultar a proveniência da extração | [Migração de namespace](../migrations/fetchcore-namespace.md) e [extração histórica](../history/extraction/README.md) |

## <a id="vocabulary"></a>Vocabulário (referências em inglês)

[Evidência e proveniência](../concepts/evidence-and-provenance.md) explica observações de origem, correspondências de consulta e rastreabilidade. [Intenção e escopo de busca](../concepts/search-intent.md) descreve os contratos de aquisição atuais e as mudanças planejadas. [Identidade do repositório](../concepts/repository-identity.md) explica os limites de cada repositório.

## <a id="documentation-rules"></a>Regras da documentação

Use nomes de arquivo em minúsculas e kebab-case, exceto ADRs numeradas, um H1 por página, links internos relativos, rótulos explícitos para comportamento histórico ou proposto, diagramas de texto portáveis e comandos copiáveis. A arquitetura registra limites, os conceitos definem o vocabulário, os guias descrevem tarefas, as referências declaram os contratos atuais e os benchmarks preservam evidências reproduzíveis. As ADRs registram decisões duradouras e as alternativas avaliadas. Evite linguagem promocional nas referências e duplicação de explicações canônicas.

- [Recuperação exata direcionada (em inglês)](../concepts/targeted-retrieval.md)
- [Protocolo de benchmark da navegação estrutural em backends reais (em inglês)](../benchmarks/structural-live-2026-11-09.md)
- [Baseline determinístico de um salto para get_related (em inglês)](../benchmarks/get-related-1hop-2026-11-16.md)
