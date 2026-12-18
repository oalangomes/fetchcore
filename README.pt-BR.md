<!-- fetchcore-localization: {"body_sha256":"665f531f270c03e9f5be0822bea97fe16a111ae5fe6be37271740c311cbcf534","fingerprint":"04e4409d36471737418ee514c7b09de8c710ae572416b6e8f939708ad87bb284","glossary_sha256":"5cb83196075b9648d2d58285161323dbb0f59eea97c728e83e111d6e9497d705","locale":"pt-BR","model":"sanitized-release-v0.0.2","provider":"reviewed-manual","schema":1,"source":"README.md","source_sha256":"029c979b1489439770a31530a7e7d36d5aae3a992082f6b8413752f678771623"} -->
# FetchCore

[English](README.md) | [Português (Brasil)](README.pt-BR.md)

[Site oficial em português](https://oalangomes.github.io/fetchcore/pt-br/) · [Documentação em português](docs/pt-BR/README.md)

O FetchCore transforma repositórios em conhecimento técnico canônico, tipado e rastreável. As evidências preservam identidade do repositório, revisão, caminho, span e checksum; índices lexical, vetorial e de grafo são projeções reconstruíveis. CLI, SDK Python e MCP expõem retrieval limitado para ferramentas de desenvolvimento e coding agents.

O FetchCore é responsável pela varredura de repositórios, extração, conhecimento canônico, projeção, contratos e adaptadores de retrieval, indexação incremental e interfaces CLI/MCP. Ele não é responsável por planejamento de agentes, conclusão de tarefas, aprovação ou autoridade de execução.

## Release pública: v0.0.2

O FetchCore está na versão `0.0.2`.

A prévia técnica sanitizada é distribuída no GitHub após aprovação da release. A release inclui wheel Python, distribuição de código-fonte, arquivo de container validado, manifesto SHA-256 e evidências da publicação. O FetchCore **não foi publicado no PyPI nem no GHCR**; a instalação é feita pelos artefatos da release.

- [Notas da release e todos os artefatos (página em inglês)](https://github.com/oalangomes/fetchcore/releases/tag/v0.0.2)
- [Baixar o wheel Python](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/fetchcore-0.0.2-py3-none-any.whl)
- [Distribuição de código-fonte](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/fetchcore-0.0.2.tar.gz)
- [Arquivo de container validado](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/fetchcore-v0.0.2-container.tar)
- [Manifesto SHA-256](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/SHA256SUMS)
- [Evidências da release](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/release-evidence.json)

Confira o wheel com o manifesto SHA-256 da v0.0.2 depois da publicação.

A [demonstração pública da v0.0.2](docs/pt-BR/README.md#public-demo-v002) percorre registro, indexação SQLite, busca lexical, símbolos, relações, proveniência e configuração MCP usando uma revisão pública fixa.

## Início rápido

Use CPython 3.11–3.15, Git e um [wheel verificado (guia em inglês)](docs/guides/developer-local.md#install-a-wheel). Substitua `WHEEL_FILENAME.whl` pelo nome do arquivo baixado e rode os comandos a partir do repositório que você quer consultar.

```bash
uv tool install "fetchcore[mcp] @ file:///caminho/absoluto/WHEEL_FILENAME.whl"
fetchcore repo add .
fetchcore search "authenticate" --repo owner/project
```

Use a identidade exibida pelo registro no lugar de `owner/project` e troque `authenticate` por um termo do repositório. Copie o comando abaixo de `Open source` para recuperar as linhas exatas. O backend padrão, `local-semantic`, faz busca lexical diretamente no workspace e lê alterações na próxima consulta.

No cliente MCP, use o caminho absoluto de `fetchcore-mcp` e os argumentos `--repo owner/project --allowed-root /caminho/absoluto/do/projeto`. O stdio usa o mesmo registro do CLI.

Para índice persistente, sincronização incremental, símbolos e relações, use o [Developer Local com SQLite (em inglês)](docs/guides/developer-local-sqlite.md) ou o [perfil Server com um recurso Solr próprio (em inglês)](docs/guides/developer-local.md#server-with-an-owned-solr-resource). Configure o backend e execute `fetchcore index rebuild owner/project` explicitamente antes da primeira busca. No SQLite, a busca lexical é o padrão e os modos vetorial exato e híbrido/RRF são opcionais. O [passo a passo da demonstração (em inglês)](docs/guides/public-demo-v0.0.2.md) contém os comandos completos e a configuração MCP para Codex.

## Limitações conhecidas

- A cobertura estrutural depende do extrator disponível para cada linguagem; respostas expõem cobertura parcial ou desconhecida em vez de sugerir suporte universal a AST.
- SQLite é um perfil local persistente, com busca lexical por padrão e modos dense/híbrido opcionais; navegação por grafo não é uma capacidade do SQLite.
- Mapas de conhecimento por grafo são opcionais, limitados e atualmente dependem de uma geração compatível do SolrCloud.
- Retrieval federado entre múltiplos repositórios continua planejado.
- Scores de busca ordenam candidatos. Eles não estabelecem correção semântica, satisfação da tarefa ou autoridade de execução.

## Arquitetura em resumo

```text
Repository sources → registry / indexer → canonical Repository Knowledge
    → KnowledgePacks and typed relations → rebuildable search/vector/graph projections
    → backend-neutral retrieval → application service → CLI / MCP / SDK consumers
```

O Repository Knowledge canônico mantém a identidade e a proveniência da fonte; os armazenamentos de backend são projeções substituíveis. Os adaptadores de retrieval atuais são local semantic, Solr, OpenSearch e Qdrant vector. O adaptador de embedding atual é Ollama. O retrieval oferece caminhos lexical, dense e hybrid quando o backend escolhido declara suporte; a indexação operacional pela CLI precisa de um backend persistente compatível. `find_symbol` e `get_related` de um hop usam a projeção estrutural disponível no backend. A GraphProjection v1 opcional usa SolrCloud para mapas de até três hops com relações resolvidas e limites explícitos; extração de fluxos de negócio completos e busca federada ainda não são capacidades gerais.

O FetchCore `v0.0.2` é a **prévia técnica** sanitizada; os artefatos ficam disponíveis na página da release após aprovação. As APIs continuam evoluindo e as capacidades variam por backend. Consulte a [política de releases (em inglês)](docs/release-policy.md) e o [índice da documentação em português](docs/pt-BR/README.md) para encontrar arquitetura, contratos, guias, benchmarks, decisões e migrações.
