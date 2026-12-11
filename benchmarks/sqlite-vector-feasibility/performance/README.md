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
