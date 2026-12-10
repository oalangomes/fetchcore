# Developer Local Experience — 2026-12-10

Issue [#284](https://github.com/oalangomes/fetchcore/issues/284). A comparação
usa FetchCore `9b03f2a41f29bd213aa9b5556fb730520bf2d12f` e RetrievalGate
`784d6e77db381960aebca5e6f944768a135b83e3` como corpus em clones isolados.
O [guia de instalação](../guides/developer-local.md) traz os comandos para uso.

## Discovery

| Capacidade | Estado na baseline | Decisão |
| --- | --- | --- |
| Artefato instalável | Wheel e sdist com os entry points `fetchcore` e `fetchcore-mcp`. Click e PyYAML no pacote base, SDK MCP no extra opcional. | Reusar wheel mais extra. Verificar instalação fora do checkout por venv, uv tool e pipx. |
| Registro e acesso à fonte | Registry persistente, identidade de origem, allowed roots, CLI de referência exata, revisão e checksum. | Reusar o registro e a fronteira de aplicação no stdio e na prontidão. |
| Local | `local-semantic` já usa varredura lexical delimitada e busca direcionada por arquivo. O registry persiste. O conteúdo consultado vem dos bytes atuais do workspace. | Documentar as capacidades e usar esse caminho como entrada rápida. |
| Conhecimento de repositório | O indexador canônico faz extração determinística. `index corpus --deep` já inspeciona a extração em memória. | Preservar a inspeção. Symbols e relações dedicados na jornada de retrieval exigem a projeção estrutural de um backend compatível. |
| Server | ADR-0005 já define wheel e Solr lexical persistente. O wheel contém o configset. Já existem Compose, provisionamento, runtime YAML, Doctor, Readiness, Plan, Rebuild e Sync. | Configurar apenas o recurso do backend no YAML quando o workspace está registrado. |
| Skill e formato | A skill canônica usa diretórios vinculados aos clientes e manifesto próprio. Full e F1 v1 já são selecionáveis na CLI e no MCP. | A skill continua opcional para clientes conectados. O gate verifica full e F1 sobre a mesma evidência. |

O README ensinava a instalação editável com dependências de desenvolvimento.
O guia Server documentava oito comandos entre diagnóstico e primeira
evidência. O CLI local já chegava à evidência com registro e busca, mas essa
jornada não aparecia como caminho instalado. Para acompanhar buscas a partir
de uma revisão conhecida, o MCP local exigia replicar manualmente workspace,
identidade, backend e revisão. No Server, o primeiro ensaio com apenas
workspace e identidade no YAML retornou `current_revision_missing` na
prontidão mesmo após rebuild. Com a revisão fixada, um sync subsequente
produziu um snapshot novo, mas a próxima busca rejeitou a revisão antiga até
atualizarmos o YAML.

A #98 conserva as fatias entregues de CLI e as melhorias condicionais. A
#101 trata da evolução dos envelopes JSON e dos exit codes. A #135 e a #136
cobrem publicação pública e validação de artefatos de release. A #200 já
entregou sincronização explícita de um branch autorizado.

## Mudança e lacuna de persistência

`fetchcore-mcp --repo` e `fetchcore readiness --repo` selecionam uma
identidade registrada e restringem o vínculo aos roots autorizados. O CLI
de busca, o stdio e a prontidão reutilizam a materialização autorizada. O
stdio verifica o registro a cada chamada. Os caminhos Server de diagnóstico
e indexação continuam disponíveis para uso explícito. O primeiro caminho
documentado até evidência usa `repo add`, `index rebuild` e `search`, com
os diagnósticos sob demanda.

| Opção para Local | Benefício | Custo ou limite |
| --- | --- | --- |
| Varredura lexical existente | Instalação Python e evidência imediata, com persistência do registro. | Cada consulta relê o workspace. Persistência de projeção, sync incremental e lookup estrutural dedicado ficam indisponíveis. |
| Arquivo de snapshot canônico com publicação atômica | Poderia reutilizar extração e delta existentes e manter uma geração local sem serviço. | Precisa de contrato de integridade, locking, leitura estrutural delimitada e definição da busca consultável. A existência de um arquivo canônico não dá uma projeção de busca. |
| Motor lexical embutido, como SQLite FTS5 | Poderia oferecer armazenamento e consulta indexada em um processo. | Exige adaptador, avaliação de disponibilidade do runtime, schema, migração, compatibilidade, atomicidade e equivalência de retrieval. |
| Solr lexical existente no Server | Persistência, diagnóstico e sync incremental disponíveis hoje. | Exige recurso de backend, configuração e operação fora do processo. |

A implementação preserva a varredura existente e usa o perfil Server para
persistência. A adoção de um armazenamento local continua condicionada a
uma necessidade demonstrada de consultar uma projeção local persistente.

## Método

- CPython 3.12.3 em Linux x86-64. Wheels `0.1.0.dev0` instalados em venvs
  diferentes, sem extra de desenvolvimento. Os processos rodaram fora
  da árvore de código do pacote. A origem do import foi verificada em
  `site-packages`. O cenário Local não recebeu endpoint nem credencial.
- Solr 9.10.1 standalone isolado em containers descartáveis, no loopback,
  com recurso independente por caso e configset do wheel. Digest da imagem
  `sha256:81465ca1a7089fe2cb77f0e211f9b83c808ae283567b7543d986ce6bcaa7e282`.
  Imagem já presente. A amostra de espaço de índice exclui a imagem, o
  repositório e o wheelhouse.
- Ground truth por caminho. Consulta `_logical_chunk_key` em
  `src/fetchcore/repository/indexing.py` e `compare_results` em
  `src/retrievalgate/comparison.py`. Um teste preliminar de
  `RepositoryIndexer` ficou fora do top 20 do Local para a definição
  esperada. A comparação final usa os mesmos identificadores delimitados
  nas duas versões e em ambos os perfis.
- Para repetir, siga o fluxo do guia com cada wheel e o mesmo corpus limpo.
  Registre o repositório, meça as chamadas separadamente, confira o caminho
  e a revisão do hit e compare o checksum do documento com o arquivo.
  Inicie um cliente stdio de protocolo, chame `search` com full e F1, compare
  os hits após decodificar F1 e use a referência, revisão e checksum em
  `get_source`. Feche e reabra CLI e MCP. Aplique um commit alterando um
  arquivo conhecido. No Local, consulte o marcador novo. No Server, execute
  Plan, Sync, novo Sync e valide revisão e fonte na busca seguinte.
- Tempos de parede de uma execução por célula em host não exclusivo. O tempo
  até a evidência começa no primeiro comando do roteiro, após instalação e
  configuração. O RSS é pico por processo em Linux, salvo a amostra
  pontual de memória do container. O roteiro recomendado usa menos etapas
  de diagnóstico antes da busca. Os números não estabelecem ganho de
  desempenho do motor.

## Medições antes → depois

| Medida | Local FetchCore | Local RetrievalGate | Server FetchCore | Server RetrievalGate |
| --- | ---: | ---: | ---: | ---: |
| Comandos até evidência, a partir de configuração concluída | 2 → 2 | 2 → 2 | 8 → 3 | 8 → 3 |
| Provisionamento Solr com imagem disponível (s) | — | — | 7.99 → 13.22 | 10.05 → 9.75 |
| Caminho CLI até a primeira evidência (s) | 3.19 → 3.17 | 0.91 → 0.99 | 341.55 → 232.53 | 34.87 → 19.53 |
| Rebuild explícito (s) | — | — | 234.42 → 230.70 | 16.15 → 17.72 |
| Busca CLI (s) | 2.77 → 2.63 | 0.49 → 0.62 | 2.69 → 1.42 | 1.36 → 1.41 |
| Busca → fonte CLI (s) | 0.33 → 0.32 | 0.46 → 0.38 | 0.39 → 0.29 | 0.32 → 0.34 |
| Inicialização MCP (s) | 0.67 → 0.73 | 0.71 → 0.68 | 0.83 → 0.62 | 0.66 → 0.70 |
| Primeira busca após inicializar MCP (s) | 2.13 → 2.77 | 0.06 → 0.10 | 1.02 → 1.06 | 1.01 → 1.10 |
| RSS de busca via CLI (MiB) | 48.61 → 48.50 | 36.04 → 35.63 | 37.52 → 37.52 | 38.07 → 38.00 |
| Pico RSS MCP durante o primeiro ciclo (MiB) | 88.88 → 88.88 | 77.91 → 78.35 | 84.13 → 84.09 | 80.89 → 80.85 |
| Sync após o commit (s) | — | — | 89.95 → 90.89 | 12.54 → 13.03 |
| Dados do core após sync (MiB) | — | — | 108.31 → 108.32 | 1.76 → 1.76 |

A aquisição com cache de download desabilitado levou **6.19 s**
para resolver e coletar **10.95 MiB** de wheels,
incluindo o wheel FetchCore já disponível. A instalação pip offline em venv
limpa levou **3.21 → 2.99 s**
contados após a criação da venv, com pico de cerca de **66 MiB** de RSS.
A venv ocupou **69.23 → 69.24 MiB** com MCP e **26.33 MiB** só
com o CLI na baseline. Click e PyYAML são as duas dependências diretas do
CLI. Com `mcp`, a resolução instalou 29 distribuições de dependência, além do
FetchCore e do pip da venv. O registry Local ocupou 12 KiB em cada execução.
A amostra de memória dos containers Solr foi de 693–811 MiB. A imagem
Solr disponível localmente tem 1,21 GB. Nenhum download da imagem entra no
tempo de provisionamento.

A instalação isolada pelo **uv tool 0.12.8**
levou **0.47 s** e pelo
**pipx 1.4.3**, **8.65 s**,
ambas com wheels de dependências disponíveis localmente. Os dois ambientes
passaram o smoke instalado de registro, busca full/F1 e fonte por stdio.
A mesma prova passou em venv instalada do wheel e do sdist. Sem o extra,
a ajuda do comando ficou disponível e o início do stdio saiu com erro
de dependência explícito em stderr.

No Local, foram **2 → 2** comandos CLI. A seleção MCP passou de quatro
valores manuais (backend, workspace, identidade e revisão, para reproduzir
a proveniência do ensaio) a uma identidade e um root autorizado, além do
executável nos dois casos. No Server, o guia antes exigia oito comandos
incluindo cinco diagnósticos. O caminho documentado agora usa os três
comandos centrais já disponíveis, com o diagnóstico sob demanda. A
configuração medida passou de sete valores operacionais no YAML (backend,
endpoint, core, deployment mode, workspace, identidade e revisão) para
quatro valores do backend. O registro fornece o workspace e a revisão a
cada chamada. Depois do commit, a baseline precisou editar a revisão fixada
para voltar a servir. O Server candidato viu o novo SHA após o sync com o
mesmo YAML.

## Parecer

- **PASS — instalação, registro, primeira evidência e MCP Local.** Os dois
  repositórios passaram em CLI e stdio. Full e F1 recuperaram os mesmos
  candidatos em cada transporte. A leitura exata observou caminho, span,
  revisão e checksum, e um novo processo recuperou a evidência. Uma alteração
  registrada em um commit apareceu na próxima busca Local.
- **BLOCK — projeção persistente e sync incremental sem backend externo.**
  O rebuild selecionado com `local-semantic` retornou
  `unsupported_backend`. A persistência local medida é a do registry.
  A extração `index corpus --deep` instalada inspecionou 155 documentos
  canônicos do RetrievalGate em memória. Isso não habilita consulta a
  uma projeção persistente por Local.
- **PASS — jornada Server com Solr standalone lexical isolado.** Rebuild
  explícito, prontidão, busca full/F1, leitura exata, reinício de CLI e
  stdio, sync incremental e repetição `noop` foram exercitados. O smoke
  estrutural do RetrievalGate retornou uma definição e duas relações.
  Um reinício do Solr do RetrievalGate preservou a prontidão e a leitura
  exata da mesma revisão.
  Uma revisão antiga ou checksum incorreto foi rejeitado, assim como
  consulta MCP fora da identidade vinculada.
- **Verificação local.** 1.761 testes passaram, 47 foram pulados nos gates
  condicionais, cobertura de 66,42%. Ruff, mypy, links e build de wheel e
  sdist passaram. O teste de MCP usou um cliente de protocolo stdio.

Baseline instalada `9b03f2a41f29bd213aa9b5556fb730520bf2d12f`,
wheel SHA-256 `75d28e37e99fd374c564014b33b4b65d868555020d3a0be78396ba5379cff024`.
Candidato instalado `836fda1e36f63450cede11b41d4e013fefbed5bd`,
wheel SHA-256 `0b5dfd32834b261d3e5e77d4fe632cbc7b4b4f00958974eefbadb79b55a9af7a`.
O [JSON sanitizado](artifacts/developer-local-experience-2026-12-10.json)
contém comandos contados por fase, tempos, RSS e as referências exatas.
Os commits de teste foram criados independentemente em cada clone. Para cada
corpus, os bytes modificados e seu checksum correspondem entre as execuções.
O teste Server cobre a configuração standalone. O perfil SolrCloud/Compose
e os outros backends ficam fora deste gate instalado.
