# Requalificação MCP e prontidão do estudo principal · 14 de dezembro de 2026

Este é o registro da requalificação técnica. Para alocação, avaliação e comandos atuais, consulte o [protocolo em duas etapas](STAGED-PROTOCOL.md).

As duas sessões adicionais de Q2 concluíram com uso espontâneo do MCP. B e C escolheram `search` e `get_source`. As quatro chamadas passaram pela política de leitura e entregaram resultados. A skill oficial foi explicitamente injetada em C, e B apresentou catálogo de skills vazio. A etapa técnica de utilização pelos modelos recebe **GO**. O estudo principal continua **NO-GO** por revisão humana e autorização pendentes. [Issue #304](https://github.com/oalangomes/fetchcore/issues/304) · [PR #303](https://github.com/oalangomes/fetchcore/pull/303)

## Sessões adicionais

As sessões independentes usaram a mesma questão descartável sobre extração de URLs do Postman, sem sugestão de ferramenta no enunciado. Mantiveram o Codex CLI 0.172.0, `gpt-6-luna`, OpenAI, effort `low`, o wheel em `f938244` e a geração hybrid experimental `acc49e3338374b388752ceb36ebfbad2`. A política efetiva e o catálogo exibiram somente as seis operações de leitura autorizadas. Em cada sessão, o controle de busca e releitura, a recusa do caminho excluído e os testes de rede e montagem passaram antes de `turn/start`. [Registro congelado](freeze.json)

| Braço | Input | Cached | Uncached | Output | Total | Turno | Texto UTF-8 entregue pelo MCP | JSON do conteúdo MCP |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 66.403 | 37.632 | 28.771 | 454 | 66.857 | 11,69 s | 533.321 B | 571.995 B |
| C | 67.078 | 42.368 | 24.710 | 510 | 67.588 | 13,84 s | 302.220 B | 324.451 B |
| **Total** | **133.481** | **80.000** | **53.481** | **964** | **134.445** | **25,53 s** | **835.541 B** | **896.446 B** |

O Codex registrou `search/get_source` a 213/43 ms em B e 148/56 ms em C no app-server. Em ambos, o `source_ref` de `postman_extraction.py` apareceu na busca e foi usado na releitura. A geração, a revisão e o SHA-256 do arquivo coincidiram com a materialização. O span retornado foi de 1 a 229 em B e de 119 a 190 em C. Todas as citações finais ficaram dentro do span de releitura da respectiva sessão. Cada `call_id` com resultado do app-server foi correlacionado com um `codex.tool_result` bem-sucedido e uma conclusão posterior do provedor.

Os bytes medem conteúdo entregue ao cliente, em texto UTF-8 e no envelope JSON do campo `content`. O Codex transforma esse conteúdo em itens de resposta de ferramenta e aplica seu próprio limite ao histórico de contexto. Os bytes exatos após essa transformação, por chamada, não são observáveis nesses recibos. O catálogo observado ocupou 6.861 B em cada braço. O texto da skill ocupou 3.560 B em C. Os custos de tokens desses componentes não podem ser isolados dos totais. [Evidência por chamada](followup-result.json) · [Formação do item de contexto no Codex 0.172.0](https://github.com/openai/codex/blob/rust-v0.172.0/codex-rs/core/src/tools/context.rs)

A rodada consumiu o equivalente estimado de **0,1658 créditos Standard**, em 34,45 s de processo. Foram observadas quatro atualizações de quota por sessão, sem mudança de percentual na resolução apresentada. Os recibos não contêm débito por sessão nem cobrança financeira efetiva. Nenhum teto foi ultrapassado. Foram iniciados dois turnos, um em B e um em C. O braço A e as 108 sessões oficiais tiveram zero inícios nesta rodada. Os seis recibos anteriores continuam classificados como **tratamento inválido** e fotografam a falha de autorização. [Rodada anterior](QUALIFICATION.md) · [Tarifas Standard de referência](https://learn.chatgpt.com/docs/pricing?codex-pricing-plans=individual)

## Projeção para 108 inícios

| Base | Input | Cached | Uncached | Output | Créditos equivalentes estimados |
| --- | ---: | ---: | ---: | ---: | ---: |
| Seis sessões anteriores, tratamento inválido | 242.479 | 177.792 | 64.687 | 2.256 | 0,2344 |
| Duas sessões adicionais, MCP funcional | 133.481 | 80.000 | 53.481 | 964 | 0,1658 |
| Projeção, 36 de cada braço | 7.201.476 | 4.732.416 | 2.469.060 | 56.880 | 8,07 |

A projeção usa a média dos dois controles A anteriores e o valor único de B e C na mesma Q2 corrigida. Sem cache, o equivalente sobe a 18,71 créditos. A projeção de tempo é 31 min 19 s somando processos. As tarefas descartáveis diferem das 12 tarefas oficiais, e os regimes de cache e de carga podem mudar. A diferença entre os braços nesta rodada não é evidência de eficiência. O teto proposto continua em 108 inícios, 21,6 milhões de tokens de input, 756 mil de output, 15 horas e 65 créditos equivalentes, condicionado à autorização posterior.

## Gates de prontidão

| Gate | Parecer | Evidência ou pendência |
| --- | --- | --- |
| Identidade, isolamento e política B/C | **GO** | Dois threads independentes, catálogos corretos, política das seis ferramentas, direito de leitura comprovado e skill isolada. |
| Escolha, execução e entrega MCP no turno | **GO** | Quatro chamadas escolhidas pelo modelo, ligadas a resultados e conclusão posterior do provedor. Respostas citaram trechos relidos na geração autorizada. |
| Telemetria para orçamento | **GO** | Input, cache, output, duração, bytes servidos e custo equivalente observados. Contagem por ferramenta após truncamento e débito individual ficam indisponíveis. |
| Executor e análise offline | **GO** | Replay sintético dos 36 blocos completos, com 108 inícios simulados, falha e timeout sem reposição. Replay dos oito streams reais de qualificação para conferir parsing, usando seus rótulos históricos. |
| Revisão independente da rubrica | **NO-GO** | Pacote restrito preparado com 12 enunciados, 28 fatos, 53 spans e formulário. Há um revisor humano disponível. A revisão e eventuais mudanças no congelamento aguardam o parecer dele. |
| Avaliação cega e disponibilidade | **NO-GO** | A única disponibilidade informada é a do solicitante. Falta o segundo avaliador, a arbitragem independente quando necessária e a confirmação das horas. Mantém-se a estimativa de 10 h 48 min para dois julgamentos e até 5 h 24 min adicionais de arbitragem. |
| Estudo principal de 108 inícios | **NO-GO** | Revisão humana e autorização posterior. Zero sessões oficiais iniciadas. |

### Runner principal

O [runner](study.py) confere os hashes do protocolo e dos enunciados, valida cada bloco tarefa × repetição, exige os três braços e verifica as seis permutações por estrato. O executor percorre a ordem congelada uma vez. Registra dispatch, recibos, inícios efetivos, falhas, timeouts e slots de fato não iniciados. O controle de limites usa input, output, tempo e custo em créditos equivalentes. Uma interrupção no turno ainda admite a coleta de eventos de uso já em trânsito. O relatório preserva a ultrapassagem observada. Uso ausente após início interrompe a alocação seguinte. Falhas comuns com consumo conhecido ficam contabilizadas no bloco, sem substituição automática. O mecanismo offline usa o mesmo parser e orçamento da execução, com fixtures explícitas e sem conectar o Codex.

```bash
python studies/codex-utility/study.py plan --output <novo-plano.json>
python studies/codex-utility/study.py replay --fixture tests/fixtures/codex_utility/replay.json --output <novo-diretorio>
python studies/codex-utility/study.py inspect-trace <recibo-events.jsonl>
```

`analyse` recebe `--execution`, `--rubric`, `--ratings` e `--output`. Os avaliadores recebem o conteúdo de `blind-copies/` e a rubrica por acesso separado. Os IDs dos braços, os logs e `private-evaluator-key.json` ficam com quem conduz o estudo. O arquivo de avaliações indica `data_kind` como `human` para resultados reais e `synthetic` para ensaios offline. Cada registro de `reviews` traz `id`, `reviewer`, `role` (`reviewer` ou `adjudicator`), `facts` (índices de base 1 com `correct`, `absent` ou `incorrect`), `critical_error`, `unblinded` e `extras` opcionais. O programa resolve dois julgamentos e, quando divergem, exige um terceiro distinto. Faz essa resolução antes de abrir a chave dos braços. Uma resposta equivalente sustentada por fonte pode ser avaliada como correta.

Os contrastes B−A, C−B e C−A comparam repetições pareadas, agregam dentro da tarefa e apresentam grupos por repositório e categoria. O bootstrap percentil de 95% reamostra tarefas inteiras dentro do repositório, com semente fixa. Intervalos degenerados ou ausência de discordância produzem INCONCLUSIVO para promoção. Há sensibilidade à remoção de uma tarefa e às respostas marcadas como não cegas. Uma falha crítica nova exige parecer de atribuição antes de ser usada para rejeitar. Se aplicável, `--operational-evidence` aponta para evidência pós-cegamento com `adjudicated_attribution` (de contraste para slots atribuídos) e `recurrent_cost_per_slot` (custos totais comparáveis com indexação amortizada). Créditos de inferência são reportados separadamente. O CLI `live` recusa a execução com a autorização atual do registro congelado.
