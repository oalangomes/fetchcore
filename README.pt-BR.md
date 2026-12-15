<!-- fetchcore-localization: {"body_sha256":"d38d5aa5bea289b0861f1cb706fa09fecba30fcbf95c813fd3579d8db2e40497","fingerprint":"de110f55e29b4787d3c32ae38d2c218c3823ed38fd78043363eee29a64257b0d","glossary_sha256":"5cb83196075b9648d2d58285161323dbb0f59eea97c728e83e111d6e9497d705","locale":"pt-BR","model":"issue-309-ptbr-v1","provider":"reviewed-manual","schema":1,"source":"README.md","source_sha256":"64a05f4f1a5d04dfc8da18aea287d0b5423e5d28dea6a4075707d92ba8d5b910"} -->
# FetchCore

[English](README.md) | [Português (Brasil)](README.pt-BR.md)

O FetchCore constrói automaticamente conhecimento técnico estruturado a partir de repositórios e permite compor mapas rastreáveis e navegáveis desse conhecimento para agentes e outros consumidores. As evidências preservam identidade e proveniência da fonte por meio de contratos independentes de backend. Os consumidores decidem se a evidência atende à tarefa e qual autoridade atribuir a ela.

O FetchCore é responsável pela varredura de repositórios, extração, conhecimento canônico, projeção, contratos e adaptadores de retrieval, indexação incremental e interfaces CLI/MCP. Ele não é responsável por planejamento de agentes, conclusão de tarefas, aprovação ou autoridade de execução.

## Início rápido

Use CPython 3.11–3.15, Git e um [wheel verificado](docs/guides/developer-local.md#install-a-wheel). Substitua `WHEEL_FILENAME.whl` pelo nome do arquivo baixado e rode os comandos a partir do repositório que você quer consultar.

```bash
uv tool install "fetchcore[mcp] @ file:///caminho/absoluto/WHEEL_FILENAME.whl"
fetchcore repo add .
fetchcore search "authenticate" --repo owner/project
```

Use a identidade exibida pelo registro no lugar de `owner/project` e troque `authenticate` por um termo do repositório. Copie o comando de fonte exibido no resultado para recuperar as linhas exatas. O backend padrão, `local-semantic`, faz busca lexical diretamente no workspace e lê alterações na próxima consulta.

No cliente MCP, use o caminho absoluto de `fetchcore-mcp` e os argumentos `--repo owner/project --allowed-root /caminho/absoluto/do/projeto`. O stdio usa o mesmo registro do CLI.

Para índice persistente, sincronização incremental, símbolos e relações, use o [Developer Local com SQLite](docs/guides/developer-local-sqlite.md) ou o [perfil Server com um recurso Solr próprio](docs/guides/developer-local.md#server-with-an-owned-solr-resource). Configure o backend e execute `fetchcore index rebuild owner/project` explicitamente antes da primeira busca. No SQLite, a busca lexical é o padrão e os modos vetorial exato e híbrido/RRF são opcionais.

## Arquitetura em resumo

```text
Repository sources → registry / indexer → canonical Repository Knowledge
    → KnowledgePacks and typed relations → rebuildable search/vector/graph projections
    → backend-neutral retrieval → application service → CLI / MCP / SDK consumers
```

O Repository Knowledge canônico mantém a identidade e a proveniência da fonte; os armazenamentos de backend são projeções substituíveis. Os adaptadores de retrieval atuais são local semantic, Solr, OpenSearch e Qdrant vector. O adaptador de embedding atual é Ollama. O retrieval oferece caminhos lexical, dense e hybrid quando o backend escolhido declara suporte; a indexação operacional pela CLI precisa de um backend persistente compatível. `find_symbol` e `get_related` de um hop usam a projeção estrutural disponível no backend. A GraphProjection v1 opcional usa SolrCloud para mapas de até três hops com relações resolvidas e limites explícitos; extração de fluxos de negócio completos e busca federada ainda não são capacidades gerais.

O FetchCore está na versão `0.1.0.dev0`. A **prévia técnica** tem APIs em evolução e capacidades que variam por backend. Consulte a [política de releases](docs/release-policy.md) para a primeira publicação e o [índice da documentação](docs/pt-BR/README.md) para arquitetura, contratos, guias, benchmarks, decisões e migrações.
