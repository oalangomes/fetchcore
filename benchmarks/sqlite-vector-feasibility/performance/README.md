# Qualificação de desempenho vetorial SQLite

Baseline congelada na [PR #292](https://github.com/oalangomes/fetchcore/pull/292), commit `d706ba2444b215458450935e36de8875ec6123b0`. O parecer da varredura escalar permanece DEFER. Esta qualificação roda em BENCH e herda os limites de [#291](../protocol.json).

## Protocolo antes das medições

1. Conferir revisão, evidência, corpus, integridade dos vetores float32 e serializer contra os artefatos congelados. Reusar diretamente os vetores de documentos, sem chamar o provedor. Para consultas, exigir o SHA-256 histórico da resposta do provedor ou um arquivo original autenticado. Congelar uma vez os mesmos bytes float32 para os dois braços. Consultas sem atestado ficam fora da comparação principal.
2. Medir o SQL escalar congelado. Usar consultas cumulativas de diagnóstico para inventário e filtros, BLOBs, JOIN, cosseno e ordenação. Ler os planos SQL. Diferenças entre consultas diagnósticas são aproximações, pois o otimizador e o custo de materialização podem variar.
3. Comparar essa aquisição com a tabela virtual exata `vec0` de `sqlite-vec==0.1.9`, com os mesmos BLOBs, cosseno, budgets, filtros, documentos, FTS, RRF e construção da resposta. Aplicar escopo ao KNN com `rowid IN (SELECT ...)` antes do corte. Medir uma repetição de aquecimento e dez pares medidos, alternando a ordem. Separar a latência de aquisição da latência híbrida sem provedor.
4. Medir recall nos cortes 20 e 80 contra o oráculo independente e medir qualidade com o avaliador congelado, além de verificar os conjuntos de requisitos recuperados. Registrar qualquer perda em relação a 38/42, mesmo se houver compensação. Validar os dois corpora secundários usando seus casos pareados.
5. Demonstrar integridade da geração, filtros restritivos, reabertura, publicação atômica, delta/rebuild, rollback, rejeição de fingerprint e instalação fixada. Medir o espaço adicional do candidato sem manter uma projeção escalar duplicada e o RSS incremental em processo novo.

A primeira alternativa que cumprir todos os gates encerra a investigação. Aquisição p95 até 80 ms, híbrido p95 até 150 ms e p99 até 250 ms, recall médio de pelo menos 0,99 em K=20 e K=80, gates de qualidade e integridade de #291, espaço até duas vezes os vetores brutos, até 256 MiB de RSS adicional e um wheel fixado sem etapa de compilação. Se a primeira alternativa falhar, avaliar o caminho exato SIMD antes de considerar Vec1/ANN. PROMOTE qualifica somente a configuração medida. DEFER cabe quando integridade, evidência ou custo operacional impedem a qualificação. REJECT cabe quando o benefício de recuperação desaparece.

## Variação do tamanho dos blocos

A primeira execução com o padrão de 1.024 posições por bloco atendeu latência e qualidade, mas excedeu o teto de escala do armazenamento no RetrievalGate. A próxima medição altera apenas `chunk_size` para 64 posições, em todos os corpora. A escolha limita a alocação ociosa na projeção de 155 vetores. Os limites originais e o perfil escalar congelado continuam valendo.

## Reprodução

Use o Python e a instalação Linux x86-64 com hash fixado do [BENCH original](../README.md#reprodução-no-bench). Para cada corpus, passe o checkout congelado, as duas capturas históricas, o `private.json` da execução da #292 e o arquivo SQLite de seu overlay escalar. `--corpus` aceita `neurotrack`, `fetchcore` e `retrievalgate`. Todos os diretórios de saída são privados e ficam fora do corpus e do checkout.

A mesma lista de argumentos vai para a selagem e para a medição. A primeira chamada confere o hash original de cada resposta de embedding e grava os bytes float32 no arquivo privado indicado por `--queries`. A segunda carrega esse arquivo, compara o inventário de documentos com a #292, testa a fidelidade ao oráculo e mede os braços sem acessar o provedor.

```sh
SCRIPT=benchmarks/sqlite-vector-feasibility/performance/qualify.py
INPUTS=(--corpus neurotrack --workspace "$CORPUS_WORKSPACE"
        --lexical-capture "$LEXICAL_CAPTURE" --vector-capture "$VECTOR_CAPTURE"
        --frozen-receipt "$BASELINE_PRIVATE_RECEIPT" --database "$BASELINE_SCALAR_DB"
        --queries "$PRIVATE_QUERY_VECTORS")

PYTHONPATH="$BENCH_DEPS" "$PRODUCER_PYTHON" "$SCRIPT" "${INPUTS[@]}" \
  --state "$PRIVATE_TRIAL_1024" --ollama-port "$BENCH_OLLAMA_PORT"
PYTHONPATH="$BENCH_DEPS" "$PRODUCER_PYTHON" "$SCRIPT" "${INPUTS[@]}" \
  --state "$PRIVATE_TRIAL_1024" --chunk-size 1024
PYTHONPATH="$BENCH_DEPS" "$PRODUCER_PYTHON" "$SCRIPT" "${INPUTS[@]}" \
  --state "$PRIVATE_TRIAL_64" --chunk-size 64 --skip-profile

PYTHONPATH="$BENCH_DEPS" "$PRODUCER_PYTHON" \
  benchmarks/sqlite-vector-feasibility/performance/lifecycle_vec0.py \
  --previous "$BASELINE_LIFECYCLE_RUN" --state "$PRIVATE_LIFECYCLE_64" --chunk-size 64
```

A sondagem de memória do worker usa `VmHWM` do processo novo no Linux/WSL. Ela também pode ser executada com `qualify.py --rss <overlay-candidato> --corpus <corpus>`. As consultas independentes da #292 ficam como referência histórica porque seus vetores de consulta não tinham hashes arquivados. Os gates usam as 27 consultas históricas com checksum confirmado. Publique somente o agregado, o relatório e seus metadados.

Fontes do candidato. [sqlite-vec 0.1.9 e distribuição](https://pypi.org/project/sqlite-vec/0.1.9/) · [Consulta KNN](https://github.com/asg017/sqlite-vec/blob/v0.1.9/site/features/knn.md) · [Estrutura de blocos e filtro por rowid](https://github.com/asg017/sqlite-vec/blob/v0.1.9/ARCHITECTURE.md)
