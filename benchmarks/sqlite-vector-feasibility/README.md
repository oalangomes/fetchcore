# SQLite Vector Feasibility

Benchmarks da issue [#291](https://github.com/oalangomes/fetchcore/issues/291) para avaliar dense e hybrid no perfil Developer Local. A reprodução mantém os insumos privados fora do Git. O produto continua usando as entradas e a configuração existentes.

## Protocolo congelado antes da medição

A compara SQLite FTS5/BM25. B usa aquisição exata com SQLite e sqlite-vec. C combina as duas janelas SQLite com o RRF existente. D e E usam o Solr dense e hybrid como referência. Todos partem da Projection v3 e do mesmo conjunto canônico por corpus. A matriz controla embeddings, métrica, escopo e janelas de candidatos. Usa float32 e cosseno, com o mesmo vetor de consulta fornecido aos braços que usam dense. A consulta lexical permanece no backend existente. O oráculo independente calcula o cosseno em precisão dupla sobre os mesmos vetores float32 e aplica as mesmas restrições de escopo antes do corte.

A avaliação primária usa as 20 consultas SearchIntent canonical e os 42 requisitos congelados do NeuroTrack. A referência histórica em K=20 é A 29/42, D 32/42 e E 33/42, com ContextYield@100L de 0,21, 0,55 e 0,39. Reusar as capturas históricas quando suas identidades permitirem comparação e manter seus números e tempos identificados como históricos. Fazer a comparação pareada adicional com vetores idênticos se o hash do vetor histórico não puder ser recuperado ou reproduzido. Aplicar as seis consultas independentes se o pacote autorizado corresponder à pré-inscrição. Quando houver benefício primário, testar os recortes congelados FetchCore e RetrievalGate antes de promover.

Registrar Recall@5/10/20, MRR, nDCG, ContextYield@100/250/500/1000L e o recall de aquisição nos cortes 20 e 80. Aquecer uma vez e alternar a ordem dos braços por repetição, com dez observações medidas por consulta. Registrar p50/p95/p99 de provedor, aquisição, fusão, resposta e caminho completo. Medir construção, sync, disco, RSS, reutilização e custo de instalar a extensão. Medir a geração de documentos separadamente da importação de vetores já existentes.

## Critérios de aceitação

- **Ganho local.** C ganha pelo menos 2 requisitos sobre A em K=20 e 0,10 absoluto em ContextYield@100L. O ganho mínimo cobre uma diferença observável além de um único requisito.
- **Competitividade.** B versus D e C versus E ficam, cada um, a no máximo 1 requisito em K=20 e 0,08 em ContextYield@100L. Para os conjuntos secundários, C perde no máximo 1 requisito para A no corte congelado de cada corpus. O holdout é descritivo pelo tamanho.
- **Correção.** Recall médio da aquisição exata de pelo menos 0,99 em ambos os cortes. Todos os probes de filtros obrigatórios, reabertura, atualização/exclusão, reaproveitamento, delta versus rebuild, rejeição de identidades incompatíveis, integridade e publicação atômica devem passar. Zero chamadas ao provedor em lookup exato e lexical. A deve preservar a ordem e a identidade dos resultados lexicais.
- **Custo local.** Aquisição vetorial p95 de até 80 ms e caminho local híbrido, descontado o tempo do provedor, com p95 de até 150 ms e p99 de até 250 ms no corpus primário. Projeção vetorial de até 2 vezes o tamanho bruto dos vetores float32 e RSS incremental de até 256 MiB. Uma instalação de wheel fixado, sem compilação nem serviço adicional para a aquisição. A latência de inferência é reportada separadamente.
- **Decisão.** PROMOTE exige todos os gates e a validação dos dois corpora secundários. DEFER cobre qualidade competitiva com limite operacional, de distribuição ou de evidência de integridade pendente. REJECT cobre ganho insuficiente sobre A. Os limites de custo também determinam se há motivo para investigar ANN em outro ciclo.

## Escolha da extensão

| Alternativa | Distribuição e licença | Aquisição, filtros e lifecycle |
| --- | --- | --- |
| sqlite-vec 0.1.9 | Pré-1.0, MIT ou Apache-2.0, C sem dependências externas ao SQLite. Wheels publicados para Windows, Linux e macOS nas arquiteturas listadas na release. | Distância cosseno exata sobre BLOBs float32. A POC usa tabela SQLite comum e função escalar, com filtros relacionais antes do corte e DML na transação existente. |
| SQLite Vec1 0.8 | Código em domínio público conforme o cabeçalho de `vec1.c`. C portátil sem dependências externas. O SQLite documenta a build em Unix e Windows e opções SIMD que dependem da CPU. | Oferece ANN e modo exato flat, metadados e filtragem conforme o modo. A documentação desta distribuição destaca a compilação da extensão. |
| Oráculo exato independente | Python da POC e biblioteca padrão, sem extensão. | Referência independente para validar vetores, filtros, distância e conjunto de candidatos. |

Selecionado **sqlite-vec 0.1.9** pela distribuição em wheel e pelo caminho de aquisição exata com filtros SQL sobre uma tabela comum. A extensão deve vir do pacote fixado. O carregamento só fica habilitado durante a chamada à biblioteca e depois é desabilitado. O modo lexical funciona sem carregar extensão nem inicializar o provedor.

Fontes para a seleção. [Release e wheels de sqlite-vec](https://pypi.org/project/sqlite-vec/0.1.9/) · [API sqlite-vec](https://github.com/asg017/sqlite-vec/blob/main/site/api-reference.md) · [Vec1](https://www.sqlite.org/vec1.html) · [Manual Vec1](https://www.sqlite.org/vec1doc.html) · [Código Vec1](https://www.sqlite.org/src/raw?ci=trunk&filename=ext/vec1/vec1.c)

## Reprodução no BENCH

Use o ambiente do produtor congelado, com CPython 3.15.3, SQLite 3.55.0 e o wheel FetchCore do rebaseline. Disponibilize cópias locais dos snapshots publicados pelo BENCH original, o checkout limpo na revisão congelada do corpus, a captura lexical e a captura vetorial originais, e a extensão instalada no diretório privado da execução. O script confere os hashes das capturas e a identidade da fonte antes do teste. A versão da extensão foi verificada em Linux x86-64 no WSL.

Use uma instância Solr 9.10.1 de BENCH em loopback com cópia do core `fc-rebaseline-<corpus>-vectors`. O exportador usa os vetores float32 armazenados junto com IDs e checksums canônicos comprovados. Use Ollama 0.40.8 em loopback com o digest do modelo registrado no protocolo. Os dois endpoints recebem somente consultas ou leituras durante a comparação. A POC roda em diretórios novos e rejeita endpoints fora de loopback pela composição dos endereços.

```sh
"$PRODUCER_PYTHON" -m pip install --only-binary=:all: --no-deps --require-hashes \
  --target "$BENCH_DEPS" -r benchmarks/sqlite-vector-feasibility/requirements-linux-x86_64.txt

PYTHONPATH="$BENCH_DEPS" "$PRODUCER_PYTHON" benchmarks/sqlite-vector-feasibility/run.py \
  --corpus neurotrack --workspace "$CORPUS_WORKSPACE" --sqlite "$LEXICAL_DB" \
  --lexical-capture "$LEXICAL_CAPTURE" --vector-capture "$VECTOR_CAPTURE" \
  --solr-port "$BENCH_SOLR_PORT" --ollama-port "$BENCH_OLLAMA_PORT" \
  --holdout "$AUTHORIZED_HOLDOUT" --state "$NEW_BENCH_RUN"

PYTHONPATH="$BENCH_DEPS" "$PRODUCER_PYTHON" benchmarks/sqlite-vector-feasibility/lifecycle.py \
  --ollama-port "$BENCH_OLLAMA_PORT" --state "$NEW_LIFECYCLE_RUN"
```

Remova o argumento `--holdout` quando o pacote autorizado estiver indisponível. Use `--corpus fetchcore` ou `--corpus retrievalgate` e seus próprios fixtures nos braços secundários. Para a memória incremental do worker vetorial, use `lifecycle.py --probe-database` com a cópia SQLite produzida pelo teste primário.

O comparador escreve `aggregate.json` e `private.json` no diretório do BENCH. Publique somente os agregados. O arquivo privado registra IDs, resultados por consulta e a identidade completa do corpus. O arquivo SQLite também contém o corpus e os vetores e deve ficar no diretório autorizado.
