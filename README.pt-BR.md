<!-- fetchcore-localization: {"body_sha256":"13af0911076ac5cbe7e7d5dd0d404e30366394866b9fd861a7c2a39fd8635439","fingerprint":"3358a04ad235304f6569c9806e6dcf183fbb4e67e5656623c302d9b56179cd39","glossary_sha256":"5cb83196075b9648d2d58285161323dbb0f59eea97c728e83e111d6e9497d705","locale":"pt-BR","model":"issue-30-ptbr-v1","provider":"reviewed-manual","schema":1,"source":"README.md","source_sha256":"3e3ad89fb035cf0e207f5d9129110470f3ae3a8da79debf20faf76c44d74c719"} -->
# FetchCore

[English](README.md) | [Português (Brasil)](README.pt-BR.md)

O FetchCore constrói automaticamente conhecimento técnico estruturado a partir de repositórios e permite compor mapas rastreáveis e navegáveis desse conhecimento para agentes e outros consumidores. As evidências preservam identidade e proveniência da fonte por meio de contratos independentes de backend. Os consumidores decidem se a evidência atende à tarefa e qual autoridade atribuir a ela.

O FetchCore é responsável pela varredura de repositórios, extração, conhecimento canônico, projeção, contratos e adaptadores de retrieval, indexação incremental e interfaces CLI/MCP. Ele não é responsável por planejamento de agentes, conclusão de tarefas, aprovação ou autoridade de execução.

## Início rápido

Use CPython 3.11–3.15, Git e um wheel de uma revisão conhecida. Rode os comandos a partir do repositório que você quer consultar.

```bash
uv tool install "fetchcore[mcp] @ file:///caminho/absoluto/fetchcore-0.1.0.dev0-py3-none-any.whl"
fetchcore repo add .
fetchcore search "authenticate" --repo owner/project
```

Use a identidade exibida pelo registro no lugar de `owner/project`. Copie o comando de fonte exibido no resultado para recuperar as linhas exatas. O backend padrão, `local-semantic`, faz busca lexical diretamente no workspace e lê alterações na próxima consulta.

No cliente MCP, use o caminho absoluto de `fetchcore-mcp` e os argumentos `--repo owner/project --allowed-root /caminho/absoluto/do/projeto`. O stdio usa o mesmo registro do CLI.

Use o perfil Server para índice persistente, sincronização incremental, símbolos e relações dedicados. Prepare um recurso Solr próprio, configure o backend e execute `fetchcore index rebuild owner/project` explicitamente antes da primeira busca. O [guia Developer Local](docs/guides/developer-local.md) descreve os dois perfis, instalação por wheel ou pipx e configuração MCP.

## Arquitetura em resumo

```text
Repository sources → registry / indexer → canonical Repository Knowledge
    → KnowledgePacks and typed relations → rebuildable search/vector/graph projections
    → backend-neutral retrieval → application service → CLI / MCP / SDK consumers
```

O Repository Knowledge canônico mantém a identidade e a proveniência da fonte; os armazenamentos de backend são projeções substituíveis. Os adaptadores de retrieval atuais são local semantic, Solr, OpenSearch e Qdrant vector. O adaptador de embedding atual é Ollama. O retrieval oferece caminhos lexical, dense e hybrid quando o backend escolhido declara suporte; a indexação operacional pela CLI precisa de um backend persistente compatível. `find_symbol` e `get_related` de um hop usam a projeção estrutural disponível no backend. A GraphProjection v1 opcional usa SolrCloud para mapas de até três hops com relações resolvidas e limites explícitos; extração de fluxos de negócio completos e busca federada ainda não são capacidades gerais.

O FetchCore está na versão `0.1.0.dev0`. Os contratos e a baseline são versionados, enquanto integrações públicas e capacidades ainda evoluem. Consulte a [política de releases](docs/release-policy.md) para o bootstrap inicial de `v0.0.1` e releases automatizadas posteriores. Comece pelo [índice da documentação](docs/pt-BR/README.md) para arquitetura, contratos, guias, benchmarks, decisões, migrações e registros históricos de extração.
