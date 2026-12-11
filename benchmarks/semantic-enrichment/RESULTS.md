# Resultado no NeuroTrack_MS

**Parecer REJECT para a configuração testada.** O enriquecimento
manteve 29/42 requisitos históricos em K=20 e perdeu evidências nos
prefixos menores. As seis consultas independentes ficaram em 0/6
nos dois braços, embora todos os seis requisitos sejam recuperáveis
com os trechos canônicos do snapshot. O custo e as falhas de geração
se somaram às regressões em K=5, K=10 e ContextYield. O estudo terminou
no primeiro corpus.

## Recuperação

| Conjunto e braço | K=5 | K=10 | K=20 |
| --- | ---: | ---: | ---: |
| Histórico · SQLite canônico | 22/42 | 26/42 | 29/42 |
| Histórico · SQLite enriquecido | 20/42 | 25/42 | 29/42 |
| Histórico · Solr dense, captura anterior | 28/42 | 31/42 | 32/42 |
| Histórico · Solr hybrid, captura anterior | 25/42 | 31/42 | 33/42 |
| Independente · SQLite canônico | 0/6 | 0/6 | 0/6 |
| Independente · SQLite enriquecido | 0/6 | 0/6 | 0/6 |

O controle reproduziu a ordem completa das 20 listas congeladas.
No histórico o enriquecimento alterou 17 das 20 listas em K=20. A
identidade dos 29 requisitos recuperados permaneceu igual. Houve
zero requisitos novos e duas perdas em K=5, e zero novos e uma perda
em K=10. As seis listas independentes também mudaram sem recuperar
qualquer requisito. O histórico Solr lexical em K=20 foi 11/42.

| Média histórica em K=20 | SQLite canônico | SQLite enriquecido | Solr dense | Solr hybrid |
| --- | ---: | ---: | ---: | ---: |
| MRR | 0,4871 | 0,4850 | 0,7094 | 0,4981 |
| nDCG | 0,5544 | 0,5497 | 0,7147 | 0,5640 |
| SpanCoverage | 0,7494 | 0,7494 | 0,7983 | 0,8221 |
| UsefulContextLineRatio | 0,0385 | 0,0385 | 0,0583 | 0,0425 |
| ContextYield com 500 linhas | 0,6994 | 0,6494 | 0,7858 | 0,7762 |

O [agregado medido](artifacts/neurotrack-v1/summary.json) inclui
todas as métricas e orçamentos. A identidade dos resultados,
evidências recuperadas e perdidas por consulta, a rubrica independente,
as anotações e o snapshot de reprodução ficam no pacote privado.

## Geração, armazenamento e latência

- O Qwen3 0.6B processou os 9.002 documentos em 563 lotes. Foram
  geradas 1.521 anotações, das quais 756 foram classificadas pelo modelo
  como observações, 694 como interpretações e 71 como hipóteses.
  As primeiras duas classes somaram 1.450 entradas pesquisáveis.
- Houve 4.596 abstenções, 2.363 excertos abaixo da regra de admissão
  da geração, 504 documentos afetados por falhas de lote e 18 saídas
  individuais inválidas. Dos 44 lotes que falharam, 43 atingiram o
  limite de saída e um falhou na validação do formato.
- A geração somou 600,5 s observados nos lotes, ou 15,0 documentos do
  corpus por segundo. Ollama registrou 688.341 tokens de entrada e
  62.858 de saída. Os tempos nativos reportaram 151,8 tokens de saída
  por segundo. O modelo ocupou cerca de 683 MiB de VRAM. O pico do
  conjunto residente do processo Windows de inferência foi 8,55 GiB,
  incluindo os buffers e o cache do servidor. A avaliação SQLite teve
  pico de 295 MiB de RSS.
- A cópia experimental levou 93 ms e a sobreposição FTS5, 312 ms.
  O controle levou 120 ms para copiar. A construção canônica
  arquivada marcou 6,045 s. O SQLite cresceu 1,92 MiB (2,04%).
  O texto adicionou 6.496 tokens ao campo de conteúdo e a média
  de tokens por documento passou de 166,37 para 167,09. O estudo
  mede o efeito combinado de novas correspondências, frequência
  de termos e normalização de comprimento.
- p50/p95 histórico passou de 34,48/42,33 ms no controle para
  34,71/43,86 ms no experimental. No conjunto independente,
  passou de 30,75/42,89 ms para 31,34/41,90 ms. As latências
  foram medidas em um host compartilhado, alternando os braços.
- A mediana de geração ficou em 0,95 s por lote afetado nesse host.
  A ordem global de IDs pode realocar os documentos de lotes
  subsequentes após uma inserção ou remoção e aproximar a
  regeneração dos 10 minutos medidos no corpus integral.

## Qualidade das anotações

O schema passou em 1.521/1.521 registros. Os 9.002 documentos tiveram
seus checksums de origem conferidos e as 1.521 referências coincidiram
com as linhas do blob congelado. Na amostra estratificada de doze
anotações, dez foram sustentadas pelo trecho, uma foi parcialmente
sustentada por omitir condições e uma descreveu comportamento técnico
alheio ao teste citado. Oito reproduziram rótulos ou texto da fonte.
Foram observados zero erros funcionais e zero erros graves nessa
amostra. A revisão ficou limitada aos excertos amostrados.

Os resultados se aplicam ao modelo, à política de seleção com até
três anotações por lote e ao corpus congelado. A seleção e os recortes
limitam a cobertura da POC. O holdout pequeno e sem recuperações em
ambos os braços não estima desempenho geral em consultas funcionais.
O [manifesto](artifacts/neurotrack-v1/manifest.json) fixa as identidades
usadas nesta execução.
