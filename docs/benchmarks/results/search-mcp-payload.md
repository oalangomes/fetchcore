# Payload de search no MCP

A [#305](https://github.com/oalangomes/fetchcore/issues/305) mede o custo de serialização observado no piloto [#304](../../../studies/codex-utility/CLOSEOUT.md). A hipótese é que o formato de texto do MCP pode ser compactado mantendo o mesmo objeto JSON e que o F1 existente pode reduzir a proveniência repetida sem remover observações. O replay mantém os resultados em memória, com ordem, multiplicidade e metadados da captura. A aquisição fica fora da medição.

## Inventário dos recibos

Houve 46 chamadas de `search`, 45 com conteúdo. Todas enviaram `query`, `limit` e `response_format` explicitamente. A seleção de formato foi 33 F1 e 13 Full, incluindo a chamada Full sem payload. `repository` foi omitido em 31 chamadas, identificou um dos dois corpora em 14 e teve um valor fora desse conjunto na chamada que falhou. Nenhuma chamada enviou `intent` ou `knowledge_types`.

| Limite | 1 | 2 | 3 | 4 | 5 | 6 | 8 | 10 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Chamadas | 1 | 5 | 21 | 5 | 9 | 3 | 1 | 1 |

Em 43 retornos, o texto pôde ser decodificado e coincidiu integralmente com `structuredContent`. Em F3, o objeto estruturado foi recuperado de um envelope aninhado, embora o texto interno não pudesse ser decodificado. Em F5, o recibo traz texto interrompido e nenhum objeto estruturado recuperável. A distribuição histórica mantém os 45 payloads. As comparações pareadas usam os 44 objetos completos. Assim, F5 entra no replay com 7 dos 8 retornos.

| Bytes UTF-8 | Total | Mín. | p50 | p95 | Máx. |
| --- | ---: | ---: | ---: | ---: | ---: |
| Conteúdo histórico no app-server do Codex, 45 | 8.574.880 | 10.453 | 110.460 | 527.942 | 1.048.548 |
| Resultado MCP reserializado do evento do Codex, 45 | 12.846.201 | 16.589 | 174.279 | 916.673 | 1.048.598 |
| Conteúdo antes, replay de 44 | 7.124.028 | 10.453 | 110.044 | 446.794 | 644.111 |
| Conteúdo depois, replay de 44 | 5.166.078 | 6.796 | 71.839 | 354.506 | 511.162 |
| Envelope JSON-RPC antes, replay de 44 | 11.875.152 | 16.610 | 171.647 | 779.014 | 1.123.111 |
| Envelope JSON-RPC depois, replay de 44 | 9.917.202 | 12.953 | 136.349 | 686.726 | 990.162 |

A primeira linha reproduz exatamente a métrica usada na #304, que conta `content` como JSON compacto. A segunda inclui o objeto estruturado quando presente. O replay usa o serializador do SDK MCP 2.3.0 para o resultado JSON-RPC, com identificador fixo e sem framing ou compressão HTTP. Nos 43 pares diretos o conteúdo histórico soma 6.479.917 B, idêntico ao conteúdo anterior reconstituído. Para esses mesmos pares, o envelope anterior reconstituído soma 10.752.041 B. A diferença inclui a segunda representação e o envelope. Os recibos registram a fronteira do app-server do cliente e não contêm os bytes brutos da conexão MCP histórica nem os bytes incorporados ao contexto do modelo. As economias posteriores são medições do replay naquelas fronteiras, com os mesmos dados.

## Composição e redundância

A expansão para Full dos 44 retornos completos soma 10.015.277 B de JSON compacto. O F1 existente representa integralmente os mesmos resultados em 2.478.563 B, redução de 75,3%. Os bytes abaixo são atribuições a cada par chave/valor em Full, sem os delimitadores do objeto. As linhas com recuo detalham componentes já contados.

| Campo ou componente | Bytes |
| --- | ---: |
| Candidatos · `observations` | 8.890.331 |
| ↳ `slice_ref` / `source_ref` / `checksum` | 2.384.363 / 1.457.538 / 1.424.304 |
| ↳ `revision` / `provenance` / limites de linha | 898.668 / 830.844 / 494.978 |
| ↳ `subtype` / `category` / `value` / `attributes` | 479.422 / 382.283 / 328.798 / 3.006 |
| Candidatos · `relationships` | 517.696 |
| Candidatos · `content` (snippets) | 422.905 |
| Candidatos · `metadata` | 61.771 |
| Candidatos · `source_ref` / `checksum` / `id` | 13.814 / 13.524 / 12.236 |
| Resposta · `metadata` / `telemetry` | 21.962 / 12.442 |
| ↳ `intent_translation` / `output_truncated` / estágios de telemetria | 6.430 / 1.012 / 4.311 |

Foram 161 ocorrências de candidatos, 16.956 observações, 3.226 relacionamentos e 161 snippets, dos quais 112 distintos. Valores repetidos de snippets somaram 135.149 B entre chamadas. Grupos de proveniência idêntica repetidos dentro de cada candidato somaram 7.520.436 B em membros de observações em Full. Esses números descrevem repetição e não são abatidos das duas representações. O [script de replay](../../../benchmarks/evidence-context-yield/search_mcp_replay.py) também emite o inventário de campos menores.

## Intervenção e resultado

O adaptador de `search` entrega um bloco de texto JSON compacto e o mesmo objeto normalizado em `structuredContent`. O bloco textual continua disponível a clientes que só consomem texto. O formato padrão segue Full, e o F1 continua opt-in e decodificável para Full. Os limites, evidências, diagnósticos e identidades são os de cada resposta original.

| Casos | Retornos | Conteúdo antes → depois | Envelope MCP antes → depois | Envelope MCP com F1 em todos |
| --- | ---: | ---: | ---: | ---: |
| Piloto completo recuperável | 44 | 7.124.028 → 5.166.078 (−27,5%) | 11.875.152 → 9.917.202 (−16,5%) | 5.256.278 (−55,7%) |
| Quartil mais volumoso no conteúdo anterior | 11 | 4.179.439 → 3.225.236 (−22,8%) | 7.181.797 → 6.227.594 (−13,3%) | 1.973.322 (−72,5%) |
| Retornos originalmente F1 | 33 | 3.068.391 → 1.961.543 (−36,1%) | 4.824.563 → 3.717.715 (−22,9%) | 3.717.715 (−22,9%) |
| F1, tarefa | 2 | 189.243 → 146.223 (−22,7%) | 325.224 → 282.204 (−13,2%) | 86.528 (−73,4%) |
| F5, tarefa | 7 | 1.237.643 → 862.835 (−30,3%) | 2.026.947 → 1.652.139 (−18,5%) | 1.141.925 (−43,7%) |
| R3, tarefa | 8 | 966.937 → 707.121 (−26,9%) | 1.615.385 → 1.355.569 (−16,1%) | 768.431 (−52,4%) |
| Benchmark anterior, Full | 130 | 39.782.561 → 31.375.771 (−21,1%) | 69.123.922 → 60.717.132 (−12,2%) | |
| Benchmark anterior, mesmas amostras em F1 | 130 | 13.506.681 → 8.569.571 (−36,6%) | 21.187.182 → 16.250.072 (−23,3%) | |

As colunas antes/depois mantêm o formato original em cada chamada do piloto. A última aplica o F1 existente a todos os resultados recuperáveis e usa o envelope anterior como referência. A meta de 50% foi atingida no agregado do quartil superior somente com a combinação. Para as 43 respostas diretas, retirar o envelope excepcional da comparação ainda produz −17,0% no MCP com a mudança isolada e −53,0% com F1 em todos.

## Verificação e adoção

O replay conferiu igualdade do objeto JSON completo e da sequência de candidatos em 44 de 44 retornos do piloto e em 130 amostras do [benchmark anterior](evidence-payload-efficiency.md) em cada formato. Os 44 retornos preservaram a indicação de truncamento na origem. Os 161 candidatos tiveram fonte relida no corpus congelado com repositório, revisão, geração, intervalo e checksum de arquivo completo conferidos. Os testes de `get_source` exercitam o contrato de checksum e rejeição de divergências. Um cliente MCP 2.3.0 em subprocesso stdio confirmou a paridade de Full padrão, Full explícito e F1 com texto e objeto estruturado. A igualdade preserva o que estava acessível nos resultados. R3 continua com o problema factual comparativo observado no piloto, e o retorno truncado de F5 fica fora da equivalência.

A medição de CPU usa 12 repetições alternadas por objeto para a serialização textual, sem busca, embeddings, E/S ou codificação F1. Em uma execução local, o p50/p95 por objeto caiu de 0,253/0,910 ms para 0,163/0,646 ms. O tempo de ferramenta no piloto histórico teve p50/p95 de 73/125 ms e inclui etapas que o replay não repete. Não há medida posterior de latência do cliente, tokens ou custo faturado.

Recomenda-se adotar a compactação após revisão da PR. Ela reduz o volume no caminho textual e preserva o formato lógico dos consumidores MCP, CLI, HTTP e SDK. Clientes capazes de decodificar F1 podem escolhê-lo para obter a redução maior observada no replay. As evidências sustentam manter observações, diagnósticos, snippets e as duas representações do MCP. A compatibilidade real do Codex com o novo texto, o volume que chega ao modelo e a eventual revisão da skill ficam fora deste replay.

Para repetir o diagnóstico autorizado com a cópia restrita e os dois corpora congelados:

```bash
.venv/bin/python benchmarks/evidence-context-yield/search_mcp_replay.py \
  <arquivo-restrito-etapa-1> <corpus-fetchcore> <corpus-runnerops>
```

Os diretórios de corpus precisam conter `publication.json` e `workspace/`. O script verifica os hashes dos recibos e da captura pública usada no replay e emite apenas agregados.

A [comparação da #308](bounded-evidence-delivery.md) mede a redundância remanescente depois do F1 em um replay separado.
