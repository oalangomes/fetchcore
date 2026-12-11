# PROMOTE em BENCH para vec0 exato com blocos de 64

A configuração de 64 posições por bloco atingiu os limites de latência, armazenamento, qualidade e integridade. Recuperou **38/42** requisitos em K=20 no NeuroTrack, com **zero perdas** em relação à #292 e as mesmas 20 listas híbridas em ordem. A varredura escalar original continua com parecer **DEFER**. [Baseline da #292](../RESULTS.md) · [Protocolo desta qualificação](README.md)

## Latência no corpus primário

Valores em milissegundos. Cada medição nova inclui 20 consultas e dez pares de observações por consulta, depois do aquecimento. Os vetores foram preparados antes da medição. O tempo híbrido inclui aquisição lexical, aquisição vetorial, RRF, montagem e serialização da resposta.

| Configuração | Aquisição p95 | Híbrido sem provedor p95 | Híbrido sem provedor p99 |
| --- | ---: | ---: | ---: |
| Escalar congelado na #292 | 211,2 | 290,5 | 385,1 |
| Escalar pareado com a rodada de 64 | 172,5 | 239,9 | 362,8 |
| vec0, blocos de 1.024 | 27,8 | 89,2 | 104,3 |
| **vec0, blocos de 64** | **28,5** | **90,0** | **105,7** |
| Limites de aceitação | 80,0 | 150,0 | 250,0 |

Em relação ao escalar pareado, o p95 de aquisição caiu **83,5%** e o p95 híbrido caiu **62,5%**. A comparação com a #292 é histórica. As duas rodadas novas alternaram o escalar e o candidato no mesmo host.

## Profiling da aquisição escalar

| Consulta de diagnóstico | p50 (ms) | p95 (ms) |
| --- | ---: | ---: |
| Contagem com filtro de escopo | 8,2 | 10,5 |
| Contagem com filtro e JOIN | 140,0 | 168,3 |
| JOIN com acesso ao final de cada BLOB | 152,8 | 209,9 |
| JOIN e soma das distâncias, sem ordenação | 158,3 | 177,1 |
| JOIN, cosseno e corte ordenado | 259,9 | 290,0 |

O plano escalar percorre `documents`, faz uma busca por chave no B-tree de vetores para cada documento elegível e usa um B-tree temporário para a ordenação. O JOIN explica a maior diferença entre contagens. O predicado que toca os BLOBs mostra a diferença de acesso ao conteúdo em relação à contagem. O teste com soma confirma que a distância tem custo adicional, e o plano do top-K evidencia o custo associado à ordem. Os valores são latências de consultas completas, com materialização e efeitos de cache próprios. Diferenças entre linhas são diagnósticas e não devem ser somadas como cronômetro de estágios.

O `vec0` faz KNN exato sobre os BLOBs float32 agrupados. Aplica o filtro obrigatório por `rowid IN (SELECT ...)` dentro da consulta KNN e faz o JOIN necessário para retornar IDs canônicos somente após selecionar candidatos. Nos empates de corte, expande a leitura exata até fechar o grupo e aplica ordem por ID canônico. A versão fixada limita a expansão demonstrada pelo harness a 4.096 candidatos e falha explicitamente se o grupo exceder esse limite.

## Armazenamento e qualidade

| Corpus | Vetores | Espaço extra / bruto, blocos 1.024 | Espaço extra / bruto, blocos 64 | Dense, blocos 64 | Híbrido, blocos 64 |
| --- | ---: | ---: | ---: | ---: | ---: |
| NeuroTrack, K=20 | 9.002 | 1,11× | 1,09× | 35/42 | 38/42 |
| FetchCore, K=5 | 6.429 | 1,20× | 1,09× | 4/8 | 5/8 |
| RetrievalGate, K=5 | 155 | 6,79× | 1,40× | 6/6 | 6/6 |

Em RetrievalGate, o primeiro bloco de 1.024 posições impôs custo fixo alto para 155 vetores. Com blocos de 64, o espaço extra caiu de 3,08 MiB para 0,64 MiB. Os três corpora ficaram abaixo de 2×. A maior diferença de pico RSS do worker com a configuração escolhida foi 2,89 MiB, medida com `VmHWM` em subprocesso Linux/WSL, abaixo do teto de 256 MiB. A instalação foi verificada com um único wheel fixado de sqlite-vec 0.1.9, sem compilação. O arquivo foi medido após checkpoint.

O recall da aquisição foi **1,00 em K=20 e K=80** nos três corpora. MRR, nDCG e ContextYield coincidiram com os do escalar pareado. No NeuroTrack, o híbrido manteve ContextYield de 0,499 / 0,773 / 0,894 / 0,907 nos orçamentos de 100 / 250 / 500 / 1.000 linhas. Nos recortes secundários, as buscas abertas foram pareadas e o híbrido preservou os requisitos recuperados na #292. A qualificação compara 27 consultas com checksums de embedding históricos verificados. O holdout de seis consultas da #292 permanece como evidência histórica por falta dos hashes dos vetores de consulta.

O inventário do `vec0` foi comparado byte a byte com os vetores congelados. Os probes passaram para filtros obrigatórios de tipo, caminho exato e prefixo, escopo vazio e bloqueio de extensão arbitrária. O fixture de lifecycle verificou rollback, visão consistente de leitor concorrente, reabertura, fingerprint incompatível e equivalência entre delta e rebuild. As mesmas embeddings do fixture foram reutilizadas e o delta com inclusão, atualização e remoção levou 8,0 ms.

## Decisão

**PROMOTE** para aquisição exata em BENCH com sqlite-vec 0.1.9, blocos de 64 e o perfil WSL x86-64 medido. A investigação encerrou no primeiro candidato que passou todos os gates. A evidência e o harness ficam em BENCH, e a implementação de runtime permanece uma decisão posterior. [Agregados por corpus e variante](artifacts/aggregate.json) · [Manifesto](artifacts/manifest.json) · [Checksums](artifacts/SHA256SUMS)
