# FetchCore — homologação operacional de 8 de dezembro de 2026

**PASS operacional e GO para o próximo ciclo com o runtime homologado.** A referência é `oalangomes/fetchcore` em `de1981a34f0456a2f674dd0518313c6db183ab8b`. A mesma revisão foi confirmada na `master` remota, no checkout local, na árvore operacional e no snapshot servido. A extração com o tokenizador nativo de CPython 3.12.3 fica bloqueada para publicação sobre este snapshot.

| Ressalva | Resultado | Evidência |
| --- | --- | --- |
| R1 · Runtime de extração | PASS | Matriz 2 × 2 reproduziu os dois digests e fingerprints. Substituir somente o tokenizador em 3.12 reproduziu os 6.376 registros semânticos e as 249 arestas operacionais. |
| R2 · Smokes no SolrCloud real | PASS | 66 verificações positivas em 22 combinações de superfície e operação, quatro controles negativos e paridade das superfícies disponíveis. O alvo do grafo foi alcançado com `partial` e os dois diagnósticos explicados abaixo. |
| R3 · Arquitetura | PASS para a avaliação | A projeção em memória a partir do corpus hidratado reproduziu as 249 arestas e a identidade do grafo. A medição inclui hidratação e mostra o custo de leitura. |
| R4 · Baseline | PASS | CI, proteção da branch, identidade do snapshot e inventário antes/depois verificados. Evidência bruta congelada com SHA-256. |

## Identidade operacional e gates

- CI no evento `push` da revisão examinada com 19/19 jobs aprovados. Self-dogfood com 1/1 job aprovado. Os disparos manuais da mesma revisão foram cancelados e não integram o gate. [CI](https://github.com/oalangomes/fetchcore/actions/runs/47903466327) · [Self-dogfood](https://github.com/oalangomes/fetchcore/actions/runs/47903466460)
- Proteção consultada na API do GitHub. Vinte checks obrigatórios do GitHub Actions em modo estrito, inclusive para administradores. São os 19 da CI e `self-index / index`. Histórico linear e resolução de conversas obrigatórios. Force-push e exclusão desabilitados. A API retornou zero aprovações humanas obrigatórias. A resposta integral está em `master-protection.json`.
- Sync operacional histórico e reconciliação concluídos em dois jobs. O artefato registra delta de cinco caminhos a partir de `fa071b4`, com 6 adições, 41 atualizações, 2 exclusões e 6.329 documentos preservados. O job histórico registra 47 vetores novos. Nesta auditoria, os únicos vetores calculados foram os vetores transitórios de consulta autorizados. O readiness público retornou `ready`, em modo hybrid e com `up_to_date`. [Indexação](https://github.com/oalangomes/fetchcore/actions/runs/47904673153/job/146926085177) · [Reconciliação](https://github.com/oalangomes/fetchcore/actions/runs/47904673153/job/146937171073)
- A idempotência de uma nova execução da reconciliação pertence à homologação anterior. Neste ciclo, a captura de estado foi idêntica antes e depois dos smokes, incluindo inode e SHA-256 do binding, revisão e limpeza do source, IDs dos quatro contêineres e aliases e inventário de coleções. O manifesto do grafo retido ainda identifica o par de rollback da revisão `fa071b43456a5895599dc6014d63051723064827`. O rollback permaneceu como verificação de identidade e presença.

| Artefato | Identidade confirmada |
| --- | --- |
| Knowledge ativo · 6.376 documentos | `fcg-0226c0ce8a-a77b01ce4b76` |
| Knowledge anterior retido | `fcg-0226c0ce8a-83bdfe066a67` |
| Graph ativo · 249 arestas | `fcg-81c09778e3-b018e1ed9d6d` · `graph-64f98cf5c7914e6d804e10e8cf51411a` |
| Graph anterior retido · manifesto com 249 arestas | `fcg-81c09778e3-2c9e0cc90b04` · `graph-b66827938dcb421496379e451ca98a64` |
| Corpus checksum | `715a1bfa40865249353adab11a07d2e01a38f7b4320aa6df6c6aa5f3e545e3b5` |
| Digest semântico | `v1:sha256:10cdcfca222615fcd79b8465f3c4f2911cbc51d1a648997e0c6ceead02ba352e` |
| Indexing fingerprint | `sha256:e4dc6c0dafecaed6ebbab816e2faabb87557e8cd8b7eb0db304f70b32e7a2205` |
| Fingerprint da projeção de Knowledge | `sha256:4390897bae3636a7d79fb5318e80d79358053c8e4de0cfb6f295b884fd4c7a20` |
| Fingerprint do serializer de embedding | `sha256:5f859289b8b3a594e924545edb1c3ae6178b77ea22cf3ff224d43c5ec7aeb43a` |
| Fingerprint do GraphProjection | `sha256:bfced55de6ae2b272246b9d231ba859fd031ffa5943ec8835645a3c3f14c1bba` |
| Checksum das arestas ativas | `sha256:71839f821825c2e51299b8193c206700bc350b44255b108a80f5433eeeae768a` |

## R1 · Duas causas independentes

A fonte dos experimentos foi um clone descartável da mesma revisão, com a política Git `.fetchcore/indexing.yaml` no blob `0b1457162878028d3876eda1facee34b3da7754f`. A política admite até 2.500 arquivos, com limite por arquivo de 1.000.000 bytes, orçamento total de 64.000.000 bytes e chunks de 160 linhas com 20 de sobreposição. Todos os ambientes usaram a mesma política, o mesmo resolver de relações por importação, zero KnowledgePacks e extração documental opcional desabilitada. O TypeScript Language Service não estava ativo. Os ambientes controlados usaram PATH sem Node e sem variáveis de seleção de runtime FetchCore. Foram registrados os nomes das variáveis pertinentes, sem os valores de credenciais. O binding foi usado apenas para leitura e smokes.

Foram fixados Click 8.5.1, PyYAML 6.0.4, Tree-sitter 0.27.0, C# 0.24.0, embedded-template 0.25.0 e YAML 0.7.2 nos quatro venvs. Apenas a presença do `tree-sitter-language-pack==0.13.0` variou no eixo do extra `structure`. As listas completas da imagem e da `.venv` observada neste ciclo estão no bundle. A imagem descartável extraída pela mesma identidade usada pelo MCP operava em CPython 3.11.17. A `.venv` atual do checkout operava em 3.11.16, com Tree-sitter 0.26.0, C# 0.23.5 e PyYAML 6.0.3, e reproduziu o resultado operacional. O caso histórico atribuído ao Python 3.12 foi reproduzido em venv descartável 3.12.3.

| CPython | Language pack | Extratores | Indexing fingerprint | Digest semântico | Arestas |
| --- | --- | ---: | --- | --- | ---: |
| 3.11.16 | 0.13.0 | 16 | `e4dc6c0d…` | `10cdcfca…` | 249 |
| 3.11.16 | ausente | 9 | `534dd32b…` | `10cdcfca…` | 249 |
| 3.12.3 | 0.13.0 | 16 | `e4dc6c0d…` | `d690da9f…` | 250 |
| 3.12.3 | ausente | 9 | `534dd32b…` | `d690da9f…` | 250 |
| 3.12.3 com tokenizador 3.11.16 em processo de diagnóstico | 0.13.0 | 16 | `e4dc6c0d…` | `10cdcfca…` | 249 |

1. **Fingerprint.** O payload capturado dentro de `indexing_contract_fingerprint` inclui versão do contrato 30, configuração efetiva, tipo/versão/capabilities dos extratores, contrato de fontes documentais e fingerprint do lookup estrutural. Instalar o pacote muda somente `extractors`. Entram C#, Kotlin, PHP, Ruby, Rust, Scala e Swift, todos na versão de contrato `4:0.13.0`. Esses extratores declaram `declarations`, `imports` e `calls_observed`, salvo Ruby, que declara `declarations` e `calls_observed`. O digest e as arestas deste corpus permaneceram iguais em ambas as versões do Python quando só o pacote variou. [Implementação do fingerprint](../../src/fetchcore/repository/index_fingerprint.py) · [Registro de extratores](../../src/fetchcore/repository/structure.py)
2. **Digest e grafo.** Os 6.376 IDs, checksums individuais e o corpus checksum são os mesmos nas quatro células. A troca de tokenizador altera 294 documentos em quatro campos sobrepostos, com 272 mudanças em identificadores lexicais, 79 em chamadas, 50 em referências e uma em relações semânticas. Entre os comportamentos reproduzidos, 3.11 emite uma f-string como `STRING` e 3.12 expõe os tokens internos do campo interpolado. No chunk iniciado na linha 177 de `repository_serving.py`, que começa com o fechamento dos parâmetros, 3.11 interrompe a leitura com `IndentationError` na linha 185. 3.12 chega à linha 244 e observa `_retrieval_service → service_from_runtime_config`. A declaração canônica e o import dão origem à aresta `graph-edge:v1:sha256:24b07000a6f5310ed6df4e7c0e12c5a7e819c5da139b333cbbbabf04a6c34849`. O diff tem uma adição, zero remoções e zero alterações nas 249 arestas comuns. A troca isolada de `tokenize.generate_tokens` no processo 3.12, com adaptação da classe de exceção do harness, restaurou a igualdade integral de registros semânticos e arestas com a imagem e com o corpus persistido. [Análise léxica](../../src/fetchcore/repository/lexical.py) · [Chamadas](../../src/fetchcore/repository/calls.py) · [Referências](../../src/fetchcore/repository/references.py)

Os valores locais reproduzidos integralmente foram `sha256:534dd32bca2e08f506af7bb5c46ea8408e4397b1406af2ba84e954f06405c571` e `v1:sha256:d690da9fb31681ba6da2757b29ffc0ebbb7a2a18accda5defcc71913b67ff48a`.

### Defeito reproduzido e proposta mínima

O tokenizador pode mudar a evidência mantendo o mesmo indexing fingerprint. O contraste entre 3.11.16 e 3.12.3 com o mesmo extra prova essa lacuna. A publicação do grafo compara também o digest semântico e rejeita a projeção incompatível. O risco de misturar semânticas em um eventual sync incremental com runtimes alternados deve ser avaliado separadamente. Esse cenário não foi executado.

Preservar a imagem e dependências homologadas para operações de escrita é a contenção imediata. Para suportar extração reproduzível entre versões de Python, a menor correção proposta é tornar explícita uma política versionada de tokenização do extrator Python, aplicada aos três consumidores, e testá-la com f-strings e chunks que começam no meio de uma construção. Se a mudança alterar fatos, validar rebuild e delta em um ambiente descartável antes de evoluir o contrato de compatibilidade. A cópia do tokenizador antigo foi uma intervenção experimental.

## R2 · Smokes e paridade

As verificações usaram o mesmo SolrCloud e o mesmo snapshot. SDK e CLI foram executados em um contêiner descartável com a imagem operacional da API. Hybrid/RRF e navegação usaram MCP e API operacionais. Lexical usou um YAML temporário para SDK/CLI e instâncias MCP/HTTP descartáveis na mesma rede. A paridade de busca comparou ordem, IDs, refs, spans, conteúdo, checksums e ranks dos canais quando presentes. As operações estruturais e a leitura de fonte tiveram paridade das respostas, descontado apenas o tempo interno do backend no grafo.

| Operação | Ground truth e resultado | SDK / CLI / MCP / HTTP, mediana em ms |
| --- | --- | --- |
| Lexical, `limit=5` | A consulta em modo discovery recuperou `docs/architecture/semantic-corpus-integrity.md:128–134`, que explica testes de corrupção de evidência e incompatibilidade da geração. Telemetria com estágio lexical e candidatos reais. | 31,6 / 541,7 / 35,1 / 30,6 |
| Hybrid/RRF, `limit=5` | Mesma evidência lexical e `SemanticEvidenceEnvelope` em `src/fetchcore/repository/semantic.py:16–95` pela via densa. Telemetria registrou embedding de consulta, 5 candidatos lexicais, 5 densos, 10 na fusão e corte em 5. Nenhum dos resultados foi inferido a partir do targeted fast path. | 41,5 / 745,7 / 58,0 / 47,5 |
| `find_symbol`, `limit=1` | Identidade exata de `RepositoryRetrievalApplicationService.get_related`, linhas 96–105, ref e checksum Git. `partial` com cobertura global de declarações 416/698 e scan completo. | 33,4 / 591,5 / 28,1 / — |
| `get_related`, `limit=1` | `calls` para `SourceReadRequest`, linha 100, `resolved` / `exact-unique`, com IDs canônicos, revisão e checksum nas duas pontas e prova por import e declaração. | 32,9 / 584,5 / 33,9 / — |
| `get_source`, linhas 100–100 | Linha inteira idêntica ao blob Git. SDK/CLI/MCP receberam o checksum esperado e o MCP rejeitou um checksum errado. HTTP valida a revisão e o intervalo. Seu contrato não expõe parâmetro de checksum. `truncated=true` descreve o recorte de uma linha de um arquivo de 257. | 0,2 / 523,6 / 2,1 / 1,5 |
| `navigate_graph`, profundidade 1 | Alvo explícito alcançado com uma aresta, `graph-edge:v1:sha256:e359e509066de0bae63a78f9520cf4c40cd4119e4b3fcff59bedd736d9cca5f0`, e um caminho. Provenance e checksums de origem e destino coincidem com a relação canônica e com os blobs Git. O JSON compacto MCP de 7.671 bytes decodificou para o conteúdo estruturado integral. | 84,4 / 610,3 / 70,2 / 71,3 |

As medições são três amostras por célula, sem controle de carga e com inicialização de processo incluída no CLI. São latências de smoke. A API HTTP disponível não expõe `find_symbol` ou `get_related`. O README histórico de mapeamento mantém seu próprio protocolo e suas métricas. [Benchmark histórico de mapeamento](../benchmarks/automatic-knowledge-mapping.md) · [Contrato CLI/MCP](../reference/cli-mcp.md)

O `navigate_graph` retornou `partial` com `target_reached=true` por dois motivos observados:

- `extraction_coverage_partial`. A cobertura global de `calls_observed` foi 411 de 698 fontes, com zero fontes de cobertura desconhecida. Essa métrica inclui tipos de arquivo e extratores que não afirmam observar chamadas.
- `inconclusive_observations_present`. A semente também contém seis observações sem destino canônico resolvido. São `self._navigation_repository` (98), `request.source.startswith` (99), `self._resolve_source_repository` (100), `self._retrieval_service` (102), `replace` (105, import) e `service.get_related` (105). A aresta validada é independente dessas observações.

Os controles negativos confirmaram `max_nodes_reached` e alvo inalcançado com um nó, `output_budget_exceeded` com 100 bytes, rejeição da revisão anterior e rejeição de checksum de fonte divergente. O smoke principal manteve o limite de 100.000 bytes. [Composição do status e limites](../../src/fetchcore/application/graph_navigation.py)

## R3 · Avaliação técnica

### A. Manifesto reproduzível do runtime

`RepositoryIndexRuntime.to_mapping()` já expõe extratores por nome, KnowledgePacks com versão, política de indexação, política documental e fingerprint. O payload interno do fingerprint já descreve versão, tipo e capabilities de cada extrator e o contrato dos resolvers. O manifesto operacional de CI já transporta revisão e identidade da projeção. A informação nova que vale capturar é a identidade do ambiente efetivo de extração, sobretudo versão/implementação do Python e perfil do tokenizador, versões do pacote de linguagens e parsers, digest de imagem e referência/hash do lock de dependências. O manifesto pode reutilizar os dados existentes, com flag de disponibilidade para extras e seletores de features sem valores sensíveis. Evitar a lista de dependências de serving inteira quando o runtime de extração puder ser resolvido por um lock específico. Tempos, caminhos da máquina e IDs efêmeros ficam como telemetria. [Inspeção do runtime](../../src/fetchcore/application/index_operations.py) · [Integridade do corpus semântico](../architecture/semantic-corpus-integrity.md)

Manter o manifesto de diagnóstico com versão própria permite comparar e reconstruir a proveniência de uma execução. Uma identidade semântica de tokenização só pertence ao fingerprint quando for uma política estável e explícita. A matriz mostra por que inserir a versão completa do Python no hash seria mais amplo que o necessário para os runtimes testados.

### B. Projeção a partir do corpus canônico validado

O caminho atual reextrai o repositório. Durante a publicação, o mesmo serviço já carrega documentos da geração física de Knowledge, materializa a revisão ativa para a projeção e compara integralmente o grafo candidato. O PoC repetiu só a parte de leitura e projeção. Fixou a coleção física, verificou schema, repositório, revisão, contagem, corpus checksum, digest semântico e compatibilidade entre a geração e o manifesto. Após `project_graph`, confirmou identidade, ordenação e igualdade integral das 249 arestas, inclusive checksums e provenance. Releu o snapshot e os aliases ao final. Os registros de extrações incrementais conservam revisões de observação anteriores. A revisão atribuída ao grafo é a do snapshot, como no caminho atual. [Publicação e leitura](../../src/fetchcore/application/graph_publication.py) · [Contrato da projeção](../architecture/graph-projection-v1.md)

O SolrCloud atuou como adaptador da prova de conceito. A fronteira para uma implementação futura é um leitor de uma visão completa e validada de `KnowledgeDocument` mais a identidade do snapshot. Resultados de busca paginados e sem prova de completude são insuficientes para alimentar essa fronteira. Um backend só pode fornecer essa capacidade quando preservar todos os fatos e passar na validação semântica. A operação deve rejeitar dados sem digest compatível, IDs duplicados, contagem incompleta e divergência de proveniência ou de schema.

Para publicação futura, reaproveitar o writer lock por repositório. Uma leitura otimista fora do lock teria de usar uma geração física imutável e revalidar o par de aliases e o manifesto dentro do lock antes de publicar, além de prever a vida útil da coleção durante a leitura. Manter criação e verificação em staging, troca atômica do alias de grafo, confirmação pós-ativação e retenção do par de rollback. Um grafo antigo deve falhar fechado se apontar para outra geração de Knowledge. Nenhuma dessas operações de escrita foi exercida pelo PoC.

| Caminho observado | Latência e memória |
| --- | --- |
| Reextração isolada na imagem equivalente à operacional | 17,8 s de extração, 1,23 s de projeção, 100 MiB de pico de RSS do processo |
| Hidratação da geração operacional e projeção em memória | 35,0 s de leitura, 0,81 s de validação, 1,01 s de projeção, 166 MiB de pico de RSS do processo |

São amostras exploratórias com ambientes e carga diferentes. A hidratação isolada foi mais lenta nesta observação. A etapa atual de publicação já incorre nessa leitura para comparar a projeção. Eliminar a reextração pode remover trabalho redundante do caminho completo, mas o ganho ponta a ponta, a memória sob carga e a concorrência precisam de medição dedicada antes de promover a mudança.

## R4 · Registro de auditoria

O bundle local `operational-closure-20261208.O6XEQt` contém os scripts de extração, comparação, PoC e smoke, os fingerprints e fatos divergentes, manifestos ativos/retidos, as respostas completas, amostras individuais, proteção da branch, evidência da CI e capturas de estado. O `SHA256SUMS` tem 49 entradas e SHA-256 `90d38c60ab6cfd26d166d330b076d75aba58e9d30e7c769daf8cf7dba93ecd72`. A auditoria anterior da geração `fa071b4` teve seu manifesto histórico verificado separadamente. Os 34 testes focados de digest, publicação, navegação e reconciliação passaram.

A reprodução deve partir do commit e das dependências fixados acima. Na matriz, executar `extraction.py` sobre o clone em cada venv e `diff-extraction.py` sobre o diretório de evidências. `persisted-poc.py` e `smokes.py` têm asserções para a identidade congelada. Uma mudança de geração invalida a repetição deste baseline e exige novo registro. Os dados medidos isolam o defeito de reprodutibilidade e sustentam o **GO com a imagem e as dependências homologadas**. A implementação das propostas e o início da #261 ficam para o próximo ciclo.
