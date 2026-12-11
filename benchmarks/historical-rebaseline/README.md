# Historical rebaseline

Estudo de FetchCore no master `00031d2c65a45e2326d49c71df5fd09f2cd4228e`.
Os protocolos e resultados de origem permanecem nos diretórios do catálogo.
Os artefatos deste estudo incluem o manifesto da execução e as tabelas por
amostra, consulta, classe de intenção e corpus. Cada perfil mantém seu
próprio K, escopo, número de repetições e rubrica.

- [Resultado do estudo](artifacts/master-00031d2-v1/README.md)
- [Adaptador de captura BENCH](capture.py)
- [Consolidação offline](summarize.py)

## Reprodução

Use os clones limpos nos commits fixados em cada Ground Truth. A captura
verifica o HEAD do checkout que contém o script. Para reproduzir a medição
a partir deste PR, faça uma cópia separada do FetchCore no master de referência
e copie para ela o diretório `benchmarks/historical-rebaseline` desta entrega.
Execute a captura a partir dessa cópia. Instale o wheel do master de referência
em um ambiente CPython 3.15.3 com o extra `structure` e
`infra/operational-extraction-constraints.txt`. Provisione um Solr 9.10.1
standalone em loopback, com um core vazio e próprio por perfil e condição.
Use o configset versionado em `infra/solr/configset/conf`. A captura verifica a
porta, a identidade do core, o diretório de dados e o inventário antes de
escrever. Guarde a extração e as publicações fora do checkout do corpus.

```sh
python benchmarks/historical-rebaseline/capture.py fetchcore \
  "$BENCH_CORPUS" "$BENCH_STATE" --solr-port "$BENCH_SOLR_PORT" \
  --solr-core "$BENCH_SOLR_CORE" --solr-data "$BENCH_SOLR_DATA"
```

Perfis `neurotrack`, `typed`, `fetchcore` e `retrievalgate`. Cada repetição de
publicação com `--ollama-port` usa outro core vazio. O Ollama é dedicado e
escuta em loopback. A captura valida `embeddinggemma:latest` pela identidade
congelada e usa a dimensão 768. Só as consultas compatíveis recebem dense ou
hybrid. Os mesmos presets e limites permanecem nos snapshots comparáveis.

Guarde cada `capture.json.gz` como `current-<perfil>-<lexical|vectors>.json.gz`
em um diretório de versão novo. O consolidado usa os avaliadores nativos,
verifica os fingerprints RRF disponíveis e compara o inventário canônico das
publicações. Ele também lê os resultados anteriores, sem executá-los novamente.

```sh
python benchmarks/historical-rebaseline/summarize.py "$BENCH_ARTIFACTS" \
  --query-csv "$BENCH_ARTIFACTS/current-per-query.csv" \
  > "$BENCH_ARTIFACTS/summary.json.gz"
```

- [Sync e probes estruturais](lifecycle.py) usam exclusivamente cópias e
  índices BENCH. O probe altera o estado dos índices selecionados para a
  revisão delta; execute depois da aquisição ou com `--prepare-fresh`.
- [Amostra exata](targeted.py) e [lookup de rotas tipadas](typed_routes.py)
  usam os snapshots BENCH já publicados.
- O [runner de grafo existente](../../scripts/experiments/automatic_knowledge_mapping.py)
  recebe o checkout congelado de Open WebUI com a política de admissão do
  protocolo e seu próprio SolrCloud. Use o configset de conhecimento e
  `src/fetchcore/operational/graph_configset/conf`. Instale as dependências
  em `tools/explorer/api/requirements.txt` e o MCP 2.3.0 para a verificação
  de equivalência de transporte.
- Aplique `sha256sum -c SHA256SUMS` dentro do diretório do pacote para conferir
  os arquivos da entrega.
