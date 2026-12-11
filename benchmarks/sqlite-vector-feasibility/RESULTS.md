# Parecer DEFER para a projeção SQLite avaliada

A aquisição exata embarcada preservou o ganho do embeddinggemma e aumentou a recuperação no corpus primário. O SQLite híbrido recuperou **38/42** requisitos em K=20, ante **29/42** do SQLite lexical e **33/42** do Solr híbrido. O custo da varredura vetorial excedeu os limites para o perfil Developer Local. A integração definitiva fica adiada. [Protocolo pré-registrado](protocol.json)

## NeuroTrack com SearchIntent canonical

| Braço | Recall@5 | Recall@10 | Recall@20 | MRR@20 | nDCG@20 | ContextYield@100 / 250 / 500 / 1000L |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A · SQLite lexical | 22/42 | 26/42 | 29/42 | 0,487 | 0,554 | 0,208 / 0,508 / 0,699 / 0,724 |
| B · SQLite dense | 30/42 | 33/42 | 35/42 | 0,729 | 0,751 | 0,548 / 0,749 / 0,861 / 0,873 |
| C · SQLite hybrid/RRF | 29/42 | 34/42 | 38/42 | 0,735 | 0,759 | 0,499 / 0,773 / 0,894 / 0,907 |
| D · Solr dense | 28/42 | 31/42 | 32/42 | 0,709 | 0,715 | 0,548 / 0,749 / 0,786 / 0,798 |
| E · Solr hybrid/RRF | 25/42 | 31/42 | 33/42 | 0,498 | 0,564 | 0,389 / 0,739 / 0,776 / 0,789 |

- Em K=20, B recuperou nove requisitos adicionais e perdeu três em relação a A. C recuperou os nove requisitos adicionais e preservou todos os 29 de A. C acrescentou três requisitos sobre B. No orçamento de 100 linhas, B teve o melhor aproveitamento de contexto entre os braços SQLite, com 0,548 ante 0,499 de C.
- A reproduziu os IDs em ordem nas 20 listas históricas. D e E também reproduziram suas 20 listas. B coincidiu com o oráculo exato em todos os candidatos nos cortes 20 e 80. D recuperou em média 92,25% e 86,88% dos candidatos do oráculo nesses cortes. Os motores receberam vetores de consulta idênticos e usaram os mesmos vetores de documentos. Isso separa a divergência de aquisição da geração do embedding. A comparação entre C e E também inclui a diferença de aquisição lexical dos dois motores.
- Nas seis consultas independentes, A recuperou 0/6 requisitos em K=20, B e C 2/6, D 3/6 e E 2/6. Todos os braços tiveram ContextYield@100L igual a zero. O conjunto pequeno serve como teste independente e cobertura descritiva.

## Tempo e custo

Valores p50 / p95 / p99 em ms das 200 observações do conjunto primário. O caminho do braço inclui montagem e serialização da resposta. Os braços vetoriais compartilham a amostra do provedor por repetição. O Ollama 0.40.8 rodou em processo BENCH no Windows e foi acessado do WSL por relay em loopback. A coluna do provedor inclui esse transporte. O Solr 9.10.1 rodou em uma cópia local do índice congelado.

| Braço | Caminho sem provedor | Provedor | Aquisição vetorial | Fusão | Caminho com provedor |
| --- | --- | --- | --- | --- | --- |
| A | 51,4 / 80,0 / 100,0 | — | — | — | — |
| B | 175,7 / 229,0 / 273,4 | 53,8 / 72,1 / 108,5 | 154,8 / 209,8 / 238,0 | — | 230,3 / 295,4 / 343,0 |
| C | 211,5 / 290,5 / 385,1 | 53,8 / 72,1 / 108,5 | 156,4 / 211,2 / 231,0 | 0,37 / 0,59 / 1,21 | 268,5 / 377,9 / 433,7 |
| D | 26,3 / 39,5 / 163,8 | 53,8 / 72,1 / 108,5 | 10,0 / 15,0 / 24,0 | — | 83,0 / 109,5 / 227,4 |
| E | 45,0 / 68,6 / 171,5 | 53,8 / 72,1 / 108,5 | 10,0 / 15,0 / 19,0 | 0,0 / 1,0 / 1,0 | 102,2 / 138,4 / 225,2 |

- A construção e serialização das respostas de B e C tiveram p95 de 26,0 e 24,6 ms. A fusão de C teve p95 inferior a 1 ms. O tempo de resposta e validação do Solr está discriminado dos tempos de aquisição e fusão no agregado.
- A projeção adicionou 40,0 MiB, cerca de 1,52 vez os 26,4 MiB em float32. O worker de aquisição acrescentou 2,42 MiB ao pico RSS na sondagem isolada. O processo do benchmark completo, que também mantém documentos, vetores e resultados para avaliação, atingiu 275,6 MiB.
- Os 9.002 vetores de documentos foram reutilizados com dimensão, norma, provedor, modelo, serializer e identidade do snapshot conferidos. A exportação levou 3,95 s. A cópia SQLite levou 0,68 s, e a publicação e o checkpoint vetorial levaram 1,94 s. O custo de gerar os 9.002 documentos fica registrado historicamente no rebaseline. Esta POC mediu geração incremental no fixture de lifecycle e reutilizou os vetores do corpus.
- A instalação isolada do wheel Linux com hash fixado levou 0,56 s a partir do cache local. O teste executou em WSL x86-64. As plataformas disponíveis na publicação do pacote foram levantadas documentalmente.

## Integridade e atomicidade

A POC adiciona tabelas comuns ao arquivo de BENCH. Uma única transação WAL grava a projeção lexical, os vetores e a identidade da geração. A chave estrangeira remove vetores de documentos excluídos, e a publicação exige um vetor compatível para cada documento novo. A leitura confere a identidade esperada e o número de linhas. Os checksums dos BLOBs são verificados no inventário após reabrir.

O fixture incluiu uma atualização, uma inclusão, uma exclusão e um documento inalterado. O cache registrou um hit em três textos e reusou o vetor inalterado byte a byte. O provedor levou 95,8 ms para os dois misses. A publicação delta levou 12,4 ms e o rebuild 17,8 ms. Ambos produziram o mesmo corpus canônico, os mesmos vetores e os mesmos rankings observados. Um leitor concorrente manteve a geração anterior consistente durante o commit. A falta de um vetor reverteu as duas projeções. Uma conexão nova reabriu os vetores, a leitura recusou um fingerprint incompatível e o carregamento arbitrário retornou erro. Os probes confirmaram filtros de tipo e caminho, rejeição de âncora obrigatória que o canal não suporta e caminho lexical e exato sem chamada ao provedor.

## Validação secundária

| Corpus | A · SQLite lexical | B · SQLite dense | C · SQLite hybrid | D · Solr dense | E · Solr hybrid |
| --- | ---: | ---: | ---: | ---: | ---: |
| FetchCore em K=5 | 4/8 | 4/8 | 5/8 | 4/8 | 3/8 |
| RetrievalGate em K=5 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |

A tabela inclui só as buscas abertas compatíveis com os cinco braços. As duas buscas com âncora ficaram no braço lexical e recuperaram 1/1 em cada corpus. O ganho líquido de C sobre A foi +1 em FetchCore e zero em RetrievalGate, ambos dentro do limite secundário de regressão. A janela de aquisição de 80 foi aplicada aos controles Solr também nesses recortes, com corte de saída em K=5.

O arquivo lexical original de FetchCore havia avançado após a captura. Foi reconstituído em diretório de BENCH a partir da revisão congelada em 16,66 s, incluindo extração e publicação. A revisão, a contagem, os fingerprints, o checksum do corpus e o Semantic Corpus Digest conferiram com o manifesto. Para RetrievalGate foi encontrada uma cópia correspondente à captura congelada. A execução reaproveitou os vetores de ambos os índices Solr arquivados.

## Decisão contra os limites pré-registrados

| Critério | Observação | Resultado |
| --- | --- | --- |
| C versus A com ganho mínimo de 2 requisitos e 0,10 em ContextYield@100L | +9 requisitos e +0,291 | PASS |
| B versus D e C versus E dentro das margens de qualidade | +3 e +5 requisitos. Diferenças de ContextYield@100L de 0,000 e +0,111 | PASS |
| Sem perda maior que 1 requisito nos corpora secundários | +1 e 0 | PASS |
| Recall exato de pelo menos 0,99 e probes de integridade | 1,00 nos dois cortes e todos os probes aprovados | PASS |
| Disco até 2 vezes o bruto, RSS incremental até 256 MiB e uma instalação de wheel | 1,52 vez, 2,42 MiB e uma instalação observada | PASS |
| Aquisição vetorial p95 de até 80 ms | 209,8 ms em B e 211,2 ms em C | FAIL |
| Caminho híbrido local p95 de até 150 ms e p99 de até 250 ms | 290,5 e 385,1 ms | FAIL |

O perfil de qualidade qualifica a evidência de recuperação, mas a latência adia a integração. O parecer se aplica à função escalar de cosseno sobre tabela comum, com a extensão e o host medidos. A POC manteve a varredura exata até o fim do protocolo. [Agregados completos](artifacts/aggregate.json) · [Manifesto](artifacts/manifest.json) · [Checksums](artifacts/SHA256SUMS)
