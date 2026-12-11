# Rebaseline do FetchCore v31

Master `00031d2c65a45e2326d49c71df5fd09f2cd4228e`. Execução de 11 de dezembro de
2026, em BENCH privado. O estudo reaplica as rubricas congeladas aos resultados
do produtor atual, conserva as amostras anteriores e mede o custo dos braços
compatíveis no mesmo host.

[Manifesto](manifest.json) · [Observações por consulta](current-per-query.csv) ·
[Agregados, classes, histórico e diagnósticos](summary.json.gz) · [Checksums](SHA256SUMS)

## Evolução em relação aos protocolos congelados

Cada célula de qualidade mostra requisitos integralmente cobertos no top-K.
NeuroTrack usa K=20. FetchCore e RetrievalGate usam K=5. A linha de aquisição
exata por caminho aparece separada quando o protocolo fornece esse caso. As
repetições não multiplicam o denominador.

<!-- matrix:start -->
| Protocolo de origem | Corpus | Congelado | SQLite atual | Solr lexical atual | Solr dense atual | Solr hybrid/RRF atual |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Baseline v1 V0.1/V0.2 | NeuroTrack | lexical 12/42, dense 34/42, hybrid 33/42 | 10/42 | 12/42 | 31/42 | 30/42 |
| Baseline v1 V0.3/V0.4 | NeuroTrack | lexical 12/42, dense 31/42, hybrid 30/42 | 10/42 | 12/42 | 31/42 | 30/42 |
| SearchIntent v2 legacy V0.2 | NeuroTrack | lexical 0/42, dense 33/42, hybrid 33/42 | 0/42 | 0/42 | 30/42 | 30/42 |
| SearchIntent v2 canonical V0.2 | NeuroTrack | lexical 12/42, dense 34/42, hybrid 33/42 | 29/42 | 11/42 | 32/42 | 33/42 |
| Typed v1 r3 | NeuroTrack tipado | lexical 17/17, dense 15/17, hybrid 17/17 | — | 17/17 | 16/17 | 17/17 |
| Typed v1 r4/quiescente | NeuroTrack tipado | lexical 17/17, dense 17/17, hybrid 17/17 | — | 17/17 | 16/17 | 17/17 |
| Evidence/ContextYield v31 | FetchCore | lexical 4/9 com exact, dense 2/8, hybrid 4/8 | 5/9 | 4/9 | 2/8 | 4/8 |
| Embedded SQLite v1 #287 | FetchCore | SQLite 5/9, Solr lexical 4/9 | 5/9 | 4/9 | 2/8 | 4/8 |
| Embedded SQLite v1 #287 | RetrievalGate | SQLite 7/7, Solr lexical 5/7 | 7/7 | 5/7 | 4/6 | 6/6 |

O braço lexical de FetchCore inclui 1/1 por caminho exato, além de 3/8 em busca aberta. RetrievalGate inclui 1/1 por caminho exato, além de 4/6 lexical e 6/6 SQLite em busca aberta. Dense e hybrid mantêm somente as consultas abertas.
<!-- matrix:end -->

O ganho em uma célula histórica representa a diferença entre pontos
observados. O estudo anterior de viabilidade, #286, publicou 9/21 para
SQLite e 10/21 para Solr lexical. A qualificação #287 documenta que os
insumos e rankings congelados de #286 estavam indisponíveis. A série
quantitativa usa #287, com 9 consultas e 16 requisitos recuperáveis do bundle. Em Typed v1, `SpanCoverage` e `ContextYield` só se aplicam onde
a rubrica tem coordenadas de linha válidas. A identidade de um resultado por
ponteiro OpenAPI/Postman é avaliada pelo ID canônico. A comparação independente
de rotas no Solr recuperou 11/12 IDs @2, incluindo **6/6 rotas únicas**,
reproduzindo o resultado r4. O SQLite v1 aceita caminho ou source ref no lookup
exato. A leitura SQLite recompõe o fingerprint a partir da política de runtime do
repositório. A receita tipada histórica usa um recorte explícito e o produtor
`ApiContractRepositoryIndexer`, sem uma composição correspondente pela entrada
normal de leitura SQLite. O braço tipado SQLite ficou indisponível pela receita
preservada. [Amostras do lookup](typed-routes.json.gz)

### Identidade e comparabilidade

- Os quatro perfis usaram o mesmo wheel do master, CPython 3.15.3, contrato de
  indexação 31 e versões fixadas nas constraints. SQLite vinculou 3.55.0.
  O manifesto de extração registra os parsers, os KnowledgePacks e o fingerprint
  efetivamente ativos. Os três perfis de ranking geral usaram a composição
  padrão autorizada pelo corpus. O resolvedor TypeScript completo exige opt-in
  e um compilador autorizado e ficou inativo neste BENCH. O perfil tipado reteve
  seu escopo de admissão e seu produtor especializado.
- Cada publicação atestou conjuntos completos de IDs e checksums, revisão,
  contagem, fingerprint de indexação, fingerprint de projeção, `corpus_checksum`
  e Semantic Corpus Digest contra os documentos canônicos. A consolidação
  também confrontou as duas publicações independentes, com e sem vetores.
  Os Serializers de embedding só se aplicam ao índice vetorial.
- Os usos de dense e hybrid compartilharam um snapshot Solr por perfil. O
  modelo Ollama `embeddinggemma`, seus blobs e a dimensão 768 correspondem ao
  modelo congelado. O motor BENCH era Ollama 0.40.8/ROCm em Windows acessado
  por ponte local a partir do WSL. SearchIntent v2 congelou Ollama 0.35.1. Uma
  diferença de resultado vetorial pode incluir motor, dispositivo, serialização,
  extração e projeção. O digest do modelo identifica os pesos.
- A Baseline V0.4 registra CPython 3.11.16 e 9.002 documentos. SearchIntent
  V0.2 registra CPython 3.12.3, 9.620 documentos e outra projeção. O master
  produziu 9.002 documentos na composição geral. Contagem igual à V0.4
  fornece apenas uma dimensão da comparação. A qualificação SQLite #287 foi
  executada com CPython 3.12.16 e SQLite 3.46.1. As versões anteriores de
  Typed não registravam toda a identidade canônica v31.
- O protocolo histórico de Evidence/ContextYield usou SolrCloud e o binding
  de serving da época. Os braços atuais de ranking usam Solr standalone. Para
  FetchCore, o checksum canônico e o Semantic Corpus Digest podem ser
  confrontados diretamente com a captura v31 congelada. A topologia e o acesso
  ao provedor continuam sendo variáveis de custo.
- Baseline e SearchIntent mantiveram o escopo e a busca direta originais.
  Evidence e a amostra RetrievalGate usam o serviço de aplicação para
  preservar aquisição exata. Os braços Solr vetoriais de RetrievalGate
  estendem a rubrica de #287 nas três consultas abertas. A qualificação #287
  usava o SDK registrado; o BENCH usa o serviço vinculado e mede publicação
  separadamente. Nenhuma diferença de tempo mede aceleração histórica.
- As classes semânticas de NeuroTrack foram anotadas a partir dos IDs e das
  perguntas congeladas, para leitura descritiva por comportamento de código,
  testes, configuração, e arquitetura/orientação. A classe publicada de
  Evidence e os tipos publicados de Typed continuaram como estavam.

## Aquisição, ranking e uso de contexto

<!-- metrics:start -->
| Suite e braço atual | SourceRecall | SpanCoverage | MRR | nDCG | Yield 100/250/500/1000L | Linhas úteis | p50/p95/p99 ms | Evidência / 1.000 linhas | Evidência / s SDK |
| --- | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | ---: |
| Baseline v1 · SQLite | 0.350 | 0.314 | 0.104 | 0.152 | 0.04/0.11/0.24/0.31 | 0.015 | 20.3/40.6/49.7 | 2.15 | 21.31 |
| Baseline v1 · lexical | 0.550 | 0.333 | 0.188 | 0.252 | 0.22/0.26/0.33/0.33 | 0.011 | 22.8/38.4/109.2 | 0.93 | 24.01 |
| Baseline v1 · dense | 0.800 | 0.748 | 0.646 | 0.657 | 0.63/0.71/0.74/0.75 | 0.046 | 144.7/183.1/206.6 | 2.13 | 10.46 |
| Baseline v1 · hybrid | 0.800 | 0.722 | 0.562 | 0.582 | 0.49/0.62/0.69/0.71 | 0.035 | 161.7/198.3/224.5 | 2.11 | 9.07 |
| Intent legacy · SQLite | 0.000 | 0.000 | 0.000 | 0.000 | 0.00/0.00/0.00/0.00 | 0.000 | 19.6/27.4/35.4 | — | 0.00 |
| Intent legacy · lexical | 0.000 | 0.000 | 0.000 | 0.000 | 0.00/0.00/0.00/0.00 | 0.000 | 3.1/5.6/10.9 | — | 0.00 |
| Intent legacy · dense | 0.800 | 0.732 | 0.608 | 0.613 | 0.52/0.71/0.72/0.73 | 0.060 | 154.2/225.9/286.7 | 2.64 | 9.21 |
| Intent legacy · hybrid | 0.800 | 0.732 | 0.608 | 0.613 | 0.52/0.71/0.72/0.73 | 0.060 | 157.4/212.6/262.1 | 2.64 | 9.08 |
| Intent canonical · SQLite | 0.850 | 0.749 | 0.487 | 0.554 | 0.21/0.51/0.70/0.72 | 0.038 | 50.6/68.1/84.6 | 1.71 | 27.93 |
| Intent canonical · lexical | 0.650 | 0.294 | 0.221 | 0.248 | 0.07/0.24/0.29/0.29 | 0.012 | 23.6/40.0/142.5 | 0.91 | 20.08 |
| Intent canonical · dense | 0.850 | 0.798 | 0.709 | 0.715 | 0.55/0.75/0.79/0.80 | 0.058 | 152.9/196.6/243.1 | 2.64 | 10.16 |
| Intent canonical · hybrid | 0.850 | 0.822 | 0.498 | 0.564 | 0.39/0.74/0.78/0.79 | 0.042 | 171.1/215.1/274.9 | 2.41 | 9.37 |
| Typed v1 · lexical | 1.000 | 1.000 | 0.686 | 0.766 | 0.40/0.40/0.40/0.40 | — | 4.1/6.7/8.4 | — | 230.20 |
| Typed v1 · dense | 1.000 | 1.000 | 0.668 | 0.733 | 1.00/1.00/1.00/1.00 | — | 163.5/231.9/718.5 | — | 5.29 |
| Typed v1 · hybrid | 1.000 | 1.000 | 0.718 | 0.788 | 1.00/1.00/1.00/1.00 | — | 169.5/248.6/324.4 | — | 5.62 |
| Evidence · SQLite | 0.700 | 0.600 | 0.567 | 0.626 | 0.50/0.60/0.60/0.60 | 0.240 | 35.3/51.6/56.1 | 5.50 | 28.15 |
| Evidence · lexical | 0.800 | 0.500 | 0.440 | 0.477 | 0.40/0.50/0.50/0.50 | 0.230 | 7.8/11.4/13.5 | 4.50 | 98.57 |
| Evidence · dense | 0.250 | 0.250 | 0.250 | 0.230 | 0.25/0.25/0.25/0.25 | 0.062 | 146.0/224.0/274.2 | 12.27 | 3.17 |
| Evidence · hybrid | 0.750 | 0.500 | 0.250 | 0.314 | 0.50/0.50/0.50/0.50 | 0.094 | 147.6/297.3/353.3 | 7.27 | 5.97 |
| RetrievalGate · SQLite | 1.000 | 1.000 | 0.875 | 0.908 | 1.00/1.00/1.00/1.00 | 0.118 | 14.0/21.7/25.8 | 16.02 | 118.70 |
| RetrievalGate · lexical | 0.750 | 0.750 | 0.625 | 0.658 | 0.75/0.75/0.75/0.75 | 0.075 | 9.6/15.4/20.6 | 13.93 | 113.09 |
| RetrievalGate · dense | 0.667 | 0.667 | 0.444 | 0.500 | 0.67/0.67/0.67/0.67 | 0.102 | 165.3/251.9/305.9 | 13.51 | 7.44 |
| RetrievalGate · hybrid | 1.000 | 1.000 | 0.733 | 0.755 | 0.67/1.00/1.00/1.00 | 0.151 | 173.2/255.5/288.7 | 17.96 | 10.83 |
<!-- metrics:end -->

- A Baseline e Evidence retornam SourceRecall, EvidenceRecall, SpanCoverage, MRR
  de primeiro ganho marginal, nDCG de ganho observado e a proporção de linhas
  úteis da rubrica. Os números de ContextYield são as médias do prefixo
  inteiro ordenado, até o primeiro estouro de 100/250/500/1000 linhas. O CSV
  preserva métricas por consulta. O agregado por classe registra quantas
  consultas puderam contribuir com um orçamento.
- O denominador de latência é o tempo SDK desde a chamada do serviço, ou
  aquisição direta nos protocolos que o exigem, até a resposta construída.
  p50/p95/p99 usam nearest-rank. Com cinco ou dez repetições, p95 e p99 no
  nível de uma consulta selecionam a amostra mais lenta ou uma das mais lentas.
  A codificação compacta do mapping é medida em bytes fora do cronômetro. O
  índice de qualidade por segundo SDK usa a média por consulta, e por 1.000
  linhas usa o volume integral retornado. Ele mede os requisitos anotados.
  O custo financeiro e os tokens ficaram sem medição.
- SQLite conta as linhas SQL materializadas, inclusive a linha extra para
  detectar truncamento. Solr lexical conta os documentos adquiridos, dense
  conta o retorno da janela e hybrid conta candidatos distintos admitidos pela
  fusão. ANN topK configurado é um limite solicitado. O número real de
  postings visitados, nós ANN examinados e seu custo unitário ficou sem
  instrumentação. O histórico conserva a semântica nativa de cada protocolo.
- A representação F1 do SDK/MCP esteve fora da comparação de ranking. Uma
  diferença de bytes de representação deve ser avaliada em replay de
  candidatos idênticos e segue separada dos resultados de Recall.

### Diagnóstico por consulta

<!-- diagnosis:start -->
- **FetchCore.** Em `digest-implementation`, SQLite recuperou o ponto de
  entrada que o lexical perdeu. Dense e hybrid recuperaram também o formato
  determinístico. Em `evidence-only-integrity`, SQLite e lexical preservaram
  `why-content-checksum-is-insufficient` e RRF deixou essa evidência fora do
  top-5. No agregado aberto, o hybrid acrescentou um requisito frente ao
  lexical, com MRR médio menor quando comparamos apenas as quatro consultas
  abertas. Em `source-read-mapping`, nenhum braço recuperou a rota nem o
  escopo exato de leitura. As duas evidências estavam no corpus persistido e
  ficaram fora do pool RRF. Já `why-content-checksum-is-insufficient` entrou
  nesse pool e caiu apenas no corte final. [Cobertura FetchCore](coverage-fetchcore.json)
- **RetrievalGate.** Os dois requisitos de `compare-suites` foram recuperados
  por SQLite, dense e hybrid. Solr lexical perdeu ambos. `rank-recall`
  recuperou os dois requisitos com SQLite, lexical e hybrid. Dense perdeu ambos.
  `adapter-process` encontrou os dois requisitos em todos os quatro braços.
  O ganho do hybrid frente ao lexical nas consultas abertas foi 2/6 requisitos.
  O volume menor de contexto por evidência do hybrid aqui conviveu com custo
  por consulta maior por causa da aquisição vetorial. [Cobertura RetrievalGate](coverage-retrievalgate.json)
- **Typed.** Lexical e hybrid recuperaram os 17 IDs. Dense perdeu
  `openapi-health-check`. Hybrid recuperou essa perda e elevou MRR de
  0,686 para 0,718 frente ao lexical, com a mesma cobertura. O recorte correto
  da projeção de campos de rota aparece no controle de lookup de 6/6 casos
  únicos. Os negativos e relações permanecem no preflight versionado.

| Suite com braços comparáveis | SQLite vs hybrid (ganha/empata/perde) | Requisitos adicionais do dense frente ao lexical | Requisitos do pool que ficaram fora do top-K do RRF |
| --- | --- | ---: | ---: |
| Baseline v1 | 0/11/9 | 20 | 2 |
| Intent legacy | 0/5/15 | 30 | 0 |
| Intent canonical | 2/14/4 | 23 | 1 |
| Typed v1 | — | 0 | — |
| Evidence | 1/2/1 | 2 | 1 |
| RetrievalGate | 0/3/0 | 2 | 0 |

A coluna dense usa diferenças entre os conjuntos completos recuperados no top-K das buscas independentes. A última coluna usa IDs da entrada real da fusão e confirma perda no corte. O denominador de SQLite versus hybrid inclui só consultas com ambos os braços disponíveis e cobertura estável.

**NeuroTrack.** Na Baseline v1, a mudança v0.4 → master foi 31/42 → 31/42 no dense e 30/42 → 30/42 no hybrid. Com as perguntas canonical de SearchIntent v2, SQLite recuperou 29/42, lexical 11/42, dense 32/42 e hybrid 33/42. Com legacy, os mesmos braços recuperaram 0/42, 0/42, 30/42, 30/42.
SQLite venceu hybrid no conjunto canonical em `docker-local-runtime`, `runtime-config-queue-concurrency`.
SQLite empatou com hybrid em 14 casos canonical. Os IDs e requisitos de cada empate estão no bloco `current_paired` do consolidado.

A inspeção da projeção SQLite, com o mesmo digest que Solr, isolou três
requisitos de NeuroTrack cuja cobertura integral é impossível neste corpus.
`ai-queue-subject-context` tem dois spans quase completos em `aiQueue.js`.
Só as linhas em branco 29 e 52 ficaram fora dos intervalos indexados.
A rubrica congelada exige todas as linhas e marcou ambos como incompletos.
Para `ai-component-architecture`, o arquivo PlantUML revisado tem zero
documentos indexados, repetindo a lacuna de admissão identificada na Baseline
v1. Esses casos delimitam o ganho possível de ranking sob a rubrica atual.

[Cobertura NeuroTrack](coverage-neurotrack.json)
<!-- diagnosis:end -->

A tradução SQLite usa tokens individuais em OR para `canonical_query`, frases
para `intent.terms` e FTS5 BM25 sobre conteúdo, identificadores, estrutura e
caminho. Solr traduz para os campos de texto e os campos estruturais da
projeção, com seus boosts padrão. O par legacy/canonical mantém a pergunta
e o snapshot por braço e mede a representação da consulta. A comparação
SQLite/Solr confunde análise lexical, representação por campos e ranking.
Os ganhos observados não identificam o efeito isolado de qualquer um deles.
As ordens lexical-only e lexical no snapshot vetorial são confrontadas no
resumo. As entradas e saídas RRF disponíveis tiveram seus fingerprints
recalculados com o kernel existente.

## Publicação, memória, armazenamento e sync

<!-- lifecycle:start -->
| Corpus | Docs | Extração s | Publicação SQLite / Solr lexical / vetorial (s) | SQLite / Solr lexical / vetorial (MiB) | Sync SQLite / Solr lexical (s) | Pico RSS Python captura lexical/vetorial (MiB) |
| --- | ---: | ---: | --- | --- | --- | --- |
| fetchcore | 6429 | 9.33 | 6.55 / 16.27 / 365.19 | 103.56 / 105.32 / 196.33 | 8.29 / 14.64 | 383.6 / 1129.1 |
| retrievalgate | 155 | 0.12 | 0.11 / 0.44 / 6.52 | 1.43 / 1.40 / 3.60 | 0.20 / 0.43 | 50.7 / 68.2 |
| neurotrack | 9002 | 11.73 | 6.04 / 13.78 / 480.69 | 94.32 / 95.54 / 223.51 | — / — | 375.6 / 1420.4 |
| typed | 799 | 0.41 | — / 0.83 / 13.50 | — / 3.92 / 15.12 | — / — | 70.0 / 149.7 |
<!-- lifecycle:end -->

Os tempos de publicação correspondem à chamada do store sobre documentos já
extraídos. O custo da extração fica na coluna canônica. O custo Solr com vetor
inclui o provedor real e sua topologia neste host. O tamanho é a soma de
arquivos do diretório do índice após publicação, incluindo arquivos de
persistência do backend e WAL quando presente. O RSS Python é o pico por
processo da fase completa da captura, incluindo atestação e ambos os braços
quando presentes. O pico JVM é por processo BENCH e agrega todos os cores
carregados. O Solr standalone atingiu 2.546 MiB de RSS. No Windows,
Ollama atingiu 67,5 MiB e seu processo de inferência, 895,7 MiB de working set.
Esses dados também são picos de processo, sem atribuição por consulta. A reserva de máquina exclusiva não foi feita. Os resultados de
latência são descritivos.

O delta de #287 reaplicou a mesma adição de um comentário em cópias privadas.
As duas projeções chegaram ao mesmo digest e aos mesmos documentos de uma
extração completa da revisão delta. O sync repetido confirmou ausência de
mutações. A navegação estrutural confirmou declaração e fonte nos dois
backends. Ambos resolveram a chamada revisada em FetchCore e não recuperaram
a relação de RetrievalGate. [Delta FetchCore](lifecycle-fetchcore.json) ·
[Delta RetrievalGate](lifecycle-retrievalgate.json)

## Navegação exata e grafo

Nos dois casos selecionados pelo protocolo Targeted v2, os índices persistidos
sinalizaram lookup ambíguo em todos os pares backend/representação/âncora.
O fallback com a âncora original e o controle desativado produziram a mesma
cobertura. Ambos os backends recuperaram 4/4 requisitos com canonical no
conjunto de dois casos e 1/4 com a representação legacy. O controle congelado
media um scanner, com lookup único observado e rejeição tipada no controle
desativado. As latências e custos de ambos os desenhos se referem a caminhos
de execução diferentes. [Amostras targeted](targeted-exact.json.gz)

No Open WebUI, o runner congelado confirmou handler e chamada no caminho
revisado de criação, as três rotas reservadas, os dois negativos, o caminho de
armazenamento e a observação inconclusiva de emissão de evento no fluxo
update. SDK, CLI, MCP e HTTP passaram a verificação de equivalência. O
baseline antigo armazenou 0 arestas e a publicação candidata congelada
armazenou 1.034. O master publicou 1.033 arestas, com 1.911 documentos e o
Ground Truth revisado preservado. O tempo de extração canônica foi 6,48 s, a publicação de conhecimento levou
13,59 s e a publicação do grafo levou 7,45 s. O cliente atingiu 438,2 MiB
de RSS e o JVM dedicado atingiu 1.289 MiB. A diferença de uma aresta no corpus inteiro
ficou sem identificação porque o inventário completo antigo não está
disponível no artefato. A primeira chamada de criação observou 79,5 ms no
BENCH. O grafo foi medido com SolrCloud separado e sem embeddings. A
capacidade de grafo não integra a matriz de ranking. [Captura de grafo](graph-open-webui.json.gz)

## Validação do pacote

Os replays de ContextYield V0.1–V0.4 e de fusão reproduziram os arquivos
congelados byte a byte. Foram verificadas 409 linhas consulta/braço em oito
capturas atuais, 67 janelas reais RRF e os probes independentes. O conjunto
direcionado de testes passou com 119 casos. Os dois testes do catálogo
passaram em uma cópia limpa dos arquivos versionáveis. No checkout original,
um diretório ignorado de bytecode preexistente, `benchmarks/embedded-local-feasibility`,
é enumerado pelo teste do catálogo como uma suíte extra.

## Recomendações por ordem da evidência

<!-- recommendations:start -->
1. Priorizar `canonical_query` nos consumidores que enviam perguntas naturais. No mesmo snapshot, as duas traduções lexicais saíram de 0/42 e 0/42 para 29/42 e 11/42 com a representação canonical. Conservar os requisitos explícitos de escopo nos fluxos ancorados.
2. Manter SQLite como opção local para workloads lexicais e validar com a distribuição real de intenções. Ele igualou ou superou o Solr lexical em FetchCore e RetrievalGate, e recuperou menos evidência nas consultas originais de Baseline v1. Armazenamento, tempo de publicação, latência e densidade do contexto devem participar da escolha.
3. Avaliar dense e RRF por classe antes de simplificar a aquisição híbrida. Dense trouxe evidência única para `digest-implementation` e `compare-suites`. O caso `evidence-only-integrity` fornece um contraexemplo real em que o requisito entrou na fusão e caiu no corte final.
4. Priorizar o diagnóstico da aquisição de `source-read-mapping`. Os dois requisitos já existem no corpus e ficaram fora de todos os resultados e da entrada RRF. Esse caso oferece um controle para estudar tradução e formação da janela antes de mexer em extração, chunking ou volume de resposta.
<!-- recommendations:end -->
