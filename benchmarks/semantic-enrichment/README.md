# POC de enriquecimento semântico para recuperação lexical

O estudo da issue [#289](https://github.com/oalangomes/fetchcore/issues/289)
mede se descrições técnicas e funcionais geradas na indexação ajudam o
SQLite a recuperar evidências canônicas. A geração e a projeção são
descartáveis e o código fica em `benchmarks/`. O [resultado da execução](RESULTS.md)
contém o parecer, as métricas e o custo observado.

## Corpus e comparações

A referência é o [rebaseline preservado](../historical-rebaseline/artifacts/master-00031d2-v1/README.md)
do produtor FetchCore `00031d2c65a45e2326d49c71df5fd09f2cd4228e`. O estudo
consome a cópia SQLite BENCH do NeuroTrack_MS na revisão
`74ce3244956a65baed61f1dae6f498cb2be4f3b7`. O snapshot se vincula a 9.002
documentos e aos fingerprints e digests registrados no rebaseline.
O avaliador confere a identidade e o conteúdo canônicos antes de medir.

| Braço | Aquisição | Fonte |
| --- | --- | --- |
| A | SQLite FTS5, BM25 padrão | Cópia byte a byte do snapshot |
| B | SQLite FTS5, BM25 padrão | Segunda cópia com anotações em `lexical.content` |
| C | Solr dense | Ranking histórico, avaliado offline com o mesmo Ground Truth |
| D | Solr hybrid | Ranking histórico, avaliado offline com o mesmo Ground Truth |

A e B executam `SQLiteBackend.search` do produtor fixado. O corpus,
o chunking, os documentos e suas chaves, a revisão, os fingerprints, a
consulta, o escopo, o limite e os pesos BM25 permanecem idênticos. O
experimento acrescenta uma quebra de linha e o texto ao fim do campo
pesquisável. O resultado continua sendo reidratado do payload canônico.
O avaliador compara a ordem integral das 20 consultas de A com a
captura histórica antes de aceitar a comparação.

FTS5 inclui os tokens de todos os campos ao calcular o comprimento do
documento. O acréscimo muda o comprimento relativo de cada candidato, a
média do corpus, a frequência dos termos e a quantidade de documentos que
contêm esses termos. O efeito observado combina descoberta por vocabulário
e esses efeitos de normalização. Os pesos e a fórmula BM25 ficam fixos.
O avaliador mede a quantidade de tokens por campo nas duas cópias via
`fts5vocab`. [Documentação do SQLite FTS5](https://www.sqlite.org/fts5.html#the_bm25_function)

## Geração e independência

O gerador lê apenas a base canônica BENCH em modo imutável. O Ollama
recebe o [prompt fixo](prompt.txt) e lotes de até 16 documentos, ordenados
pelo identificador canônico. Cada excerto é um prefixo contíguo de linhas
inteiras limitado a 420 caracteres. Excertos com menos de oito palavras
ou sem coordenadas válidas recebem o estado `insufficient_excerpt`.
A mesma regra se aplica a toda a população. O modelo seleciona até três
excertos por lote. O recorte pode omitir
comportamentos que apareçam mais ao fim de documentos grandes.

O gerador aplica as opções fixas do código ao Qwen3 0.6B identificado pelo
digest `7df6b6e09427a769808717c0a93cadc4ae99ed4eb8bf5ca557c90846becea435`.
O Ollama fica em loopback. A etapa de geração recebe um único snapshot e
um diretório de destinos. O processo lê somente os arquivos de geração
desse diretório. Consultas, rankings, respostas esperadas e Ground Truth
são lidos pelo avaliador. As seis consultas adicionais e suas linhas de
evidência foram revisadas no Git e o SHA-256 foi congelado na
[pré-inscrição](pre-registration.json) antes da primeira chamada ao modelo.

Cada anotação segue o [schema](annotation.schema.json). A classe expressa
a avaliação que o modelo fez da própria afirmação. O código vincula
cada anotação à janela apresentada, seu checksum, o documento canônico
e o blob de origem. A validade do vínculo e o apoio semântico são
verificações distintas. Fatos observados e interpretações entram no
FTS5 experimental. Hipóteses ficam registradas fora da busca, e falhas
e abstenções ficam no inventário. O conteúdo gerado vive fora dos
documentos canônicos.

## Medição e decisão

- EvidenceRecall, MRR de primeiro ganho, nDCG de ganho por cobertura,
  SpanCoverage e proporção de linhas úteis em K=5, 10 e 20. Os K menores
  são prefixos da busca com o mesmo limite histórico de 20.
- ContextYield com os orçamentos nativos de 100, 250, 500 e 1.000 linhas,
  empacotando trechos canônicos inteiros na ordem de ranking.
- Vinte repetições por consulta após aquecimento, alternando a ordem
  A/B. A interface e o candidato extra utilizado para detectar corte de
  saída são os mesmos do backend canônico. C e D são referências de
  qualidade, medidas em outro ciclo de execução.
- Tempo e tokens de geração, falhas e abstenções, memória residente
  reportada por Ollama, espaço SQLite, tempo para construir a sobreposição
  e latência p50/p95 da busca. O custo incremental é estimado pelo
  tempo mediano para regenerar um lote afetado. Como a seleção depende
  dos vizinhos, o custo por documento elegível é apenas uma média de lote.
  Inserções e remoções podem deslocar os lotes subsequentes. Nessa
  configuração o custo de atualização pode se aproximar da geração
  integral, além dos custos da reextração e da publicação.
- A revisão de qualidade usa um sorteio determinístico de até três
  anotações por tipo de conhecimento. O revisor lê a janela original
  e verifica apoio, erros técnicos ou funcionais, gravidade e escopo
  das referências. Esse recorte fornece um diagnóstico, com tamanho
  insuficiente para estimar erros raros no corpus.

O limiar operacional desta POC para considerar outra fatia experimental
é ganhar pelo menos três requisitos líquidos no conjunto histórico
e um no independente, com regressões aceitáveis, provenance verificável,
custo justificável e ausência de erro grave na revisão. O resultado
complementa a meta de 33/42. Benefício insuficiente ou restrito ao
conjunto histórico leva a DEFER. Custo, regressões ou incorreções que
anulem o benefício levam a REJECT. PROMOTE, se sustentado, se refere
apenas à próxima fatia de experimento.

## Reprodução

Use o snapshot já publicado numa execução BENCH do rebaseline, a
cópia limpa do corpus no caminho associado ao snapshot e o wheel do
produtor fixado, com CPython 3.15.3, SQLite 3.55.0 e os pins de extração
da captura. Se a identidade de caminho precisar mudar, publique o
snapshot canônico uma vez para seu ambiente BENCH e verifique a
equivalência contra os digests históricos antes de iniciar a geração.
A execução medida acessa o Ollama 0.40.8 no Windows com GPU AMD Radeon
RX 7800 XT via ROCm. Use uma instância isolada com `OLLAMA_HOST` em
`127.0.0.1`, `OLLAMA_NO_CLOUD=1`, `OLLAMA_NUM_PARALLEL=1`,
`OLLAMA_MAX_LOADED_MODELS=1` e um cache dedicado. Confira os modelos
com `ollama list` antes de adquirir o modelo de geração. Em WSL, use
[windows_loopback.py](windows_loopback.py) para encaminhar a porta
loopback local à porta loopback do Windows dentro da mesma máquina.

```sh
python benchmarks/semantic-enrichment/windows_loopback.py \
  --curl-exe "$WINDOWS_CURL" --windows-port "$WINDOWS_OLLAMA_PORT" \
  --wsl-port "$BENCH_OLLAMA_PORT"
```

O diagnóstico inicial em CPU com o Ollama 0.12.6 foi isolado da
medição. As primeiras respostas repetiram as definições do prompt.
O formato foi corrigido e verificado com excertos sintéticos. Somente
a execução integral com a identidade congelada em GPU alimenta A/B.

Os arquivos `holdout.json`, `generation.json`, `batches/`,
`generation-summary.json`, `results-by-query.json`, `quality-sample.json`
e os demais registros de qualidade e checksums pertencem ao pacote
privado da execução. NeuroTrack_MS é um repositório privado. Obtenha
esse pacote no workspace autorizado e verifique o holdout com o SHA-256
da pré-inscrição. O diretório local `artifacts/private/` é ignorado pelo
Git.

```sh
python benchmarks/semantic-enrichment/generate.py "$BENCH_SQLITE" "$BENCH_RUN" \
  --port "$BENCH_OLLAMA_PORT" \
  --model-digest 7df6b6e09427a769808717c0a93cadc4ae99ed4eb8bf5ca557c90846becea435

python benchmarks/semantic-enrichment/evaluate.py "$BENCH_SQLITE" "$BENCH_CORPUS" "$BENCH_RUN"
python benchmarks/semantic-enrichment/audit.py "$BENCH_SQLITE" "$BENCH_RUN"
```

O destino de execução deve existir. Uma retomada valida a identidade da
execução e pula lotes já registrados, inclusive os que falharam. Para
repetir com configuração diferente, use outro destino. As cópias
SQLite de avaliação são removidas ao fim.
