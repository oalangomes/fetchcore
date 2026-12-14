# Piloto exploratório em duas etapas

Esta revisão da [#304](https://github.com/oalangomes/fetchcore/issues/304) substitui o desenho de autorização única e a avaliação com dois humanos e arbitragem. O [protocolo original](PROTOCOL.md), seu [congelamento](freeze.json) e os [recibos da requalificação](followup-result.json) são registros históricos. O gate técnico B/C está aceito após quatro chamadas MCP espontâneas bem-sucedidas. **Não há autorização para novas sessões de inferência, incluindo avaliação assistida. A Etapa 1 está NO-GO.**

## Alocação prévia

| Etapa | Tarefas | Repetições por tarefa e braço | Blocos completos | Inícios máximos | Condição |
| --- | ---: | ---: | ---: | ---: | --- |
| 1 | 12 | 1 | 12 | 36 | Aprovação do desenho, revisão da rubrica e autorização explícita |
| 2 | 12 | 2 adicionais | 24 | 72 | Revisão da Etapa 1, registro do recibo da etapa e nova autorização |

O [plano congelado](stage-plan.json) usa os números de bloco, começando em 1, do `schedule` original. Preserva a ordem original entre os blocos de cada etapa e dentro de cada bloco. A Etapa 1 tem uma repetição de cada tarefa e inclui cada uma das seis permutações de A/B/C uma vez por repositório. Cada braço ocupa cada posição duas vezes em cada repositório e quatro vezes no total. Por categoria e posição, as frequências são 1/1/2. A Etapa 2 é o complemento fixo e inclui duas ocorrências de cada permutação por repositório. Essa alocação foi escolhida apenas a partir da agenda, antes de observar as tarefas oficiais.

Mantêm-se os 12 enunciados, artefato da rubrica, commits dos corpora, manifestos, wheel, retriever, skill, cliente, modelo, provider e effort congelados. O estilo de injeção oficial de skill e o acesso às ferramentas seguem A/B/C do protocolo original. A Etapa 2 usa todos os 24 blocos previstos ou fica encerrada sem extensão. O relatório exploratório pode orientar a decisão de continuar, sem escolher blocos a partir dos resultados. Mudança em tarefa, Ground Truth, skill, modelo, provider, effort ou retrieval exige novo experimento e análise separada. Correções aprovadas na primeira revisão da rubrica, antes de sessões oficiais, ficam em versão identificada e recongelada para as duas etapas. Aprovar uma versão exige registro humano. O plano atual aponta para a rubrica existente, com revisão ainda em aberto.

## Avaliação técnica humana com assistência de IA

O pacote restrito reúne os 12 enunciados, os 28 fatos, os 53 spans verificados, alternativas, checksums, classificação essencial/complementar e definições de erros críticos. O responsável humano aprova, corrige ou contesta cada fato e registra o motivo e a referência. A IA pode oferecer uma segunda leitura da rubrica quando houver autorização específica, com recibo e sem autoridade para aprovar ou alterar o material. Verificar suporte no código, se o enunciado permite inferir cada resposta e se a rubrica aceita formulações semanticamente equivalentes.

Para avaliar respostas oficiais, separar as etapas abaixo antes de abrir a chave de atribuição.

1. Fornecer ao revisor técnico humano e ao avaliador IA o conjunto cego, com IDs opacos, tarefa, resposta, citações e rubrica aprovada. Omitir braço, ordem, logs, uso do MCP, diretórios de sessão, tokens e custo. O avaliador IA usa sessão distinta dos participantes, sem histórico, credenciais, skills ou contexto das sessões experimentais. Permitir apenas o pacote de avaliação em canal autorizado. Registrar provider, modelo, sessão, instruções e recibos, além de qualquer sinal de quebra de cegamento.
2. O revisor humano registra o parecer inicial antes de receber o parecer IA. As duas entradas ficam preservadas com sua origem. Marcar cada fato previsto como correto, ausente ou incorreto, descrever extras e sinalizar erros críticos e saída do cegamento. Aceitar uma explicação semanticamente equivalente apoiada em fonte verificável. Preservar a regra original de qualidade.
3. A conferência determinística valida repositório, revisão, caminho, span e SHA-256 de cada referência contra o manifesto congelado e os bytes recuperados. O resultado atesta identidade e limites de linha. O suporte semântico da fonte à afirmação continua sob responsabilidade do revisor. Referências inválidas ou ausentes, qualquer erro crítico sinalizado e divergências exigem decisão humana com justificativa. A chave de braços permanece separada até resolver os pareceres.
4. O humano é responsável pelo julgamento final. Se ambos concordarem e não houver flags, vale o julgamento humano registrado. Ausência de uma avaliação, divergência sem resolução, erro crítico sem revisão ou referência pendente ficam sem nota final. Depois de revelar o braço, registrar separadamente uma atribuição fundamentada de erro crítico ao tratamento, quando cabível.

Avaliação assistida por IA não equivale a dois julgamentos humanos independentes. A IA pode reproduzir vieses da mesma família de modelos, errar grounding e inferir o tratamento por marcas do texto. O responsável humano pode conhecer a hipótese e detalhes do projeto. Registrar essas limitações, as quebras de cegamento e a concordância observada. O Ground Truth fica com os avaliadores, fora do ambiente, índice, prompt e credenciais de agentes participantes. Nenhum julgamento humano ou IA foi realizado para esta revisão.

## Interpretação

Na Etapa 1, relatar por tarefa e braço a qualidade factual, as falhas críticas, regressões observadas, adoção espontânea de MCP, chamadas, tempo, input total e cache, output e custo estimado. Relatar separadamente os três contrastes pareados B−A, C−B, C−A, com cobertura e registros faltantes. A etapa pode motivar hipóteses ou apontar problemas de instrumentação e qualidade. O relatório é descritivo, sem intervalos de inferência, alegação de não inferioridade, promoção ou generalização. A decisão de financiar a Etapa 2 considera viabilidade e evidência exploratória com o desenho intacto.

No estudo integral, reter a tarefa como unidade para as três repetições. Aplicar os gates originais de qualidade e ganho de input, a comparação pareada e o bootstrap estratificado por repositório. Preservar o tratamento de intervalos degenerados, falta de discordâncias e resultado INCONCLUSIVO. Reportar os contrastes completos junto da decisão de extensão tomada após a etapa exploratória. Os resultados integrais continuam exploratórios e a extensão condicionada limita a interpretação nominal dos intervalos. A análise integral deve manter a sensibilidade a quebras de cegamento e deixar explícita qualquer cobertura parcial.

## Orçamento de planejamento

| Recurso | Etapa 1 | Etapa 2 condicional |
| --- | ---: | ---: |
| Inícios participantes | 36, sem reposição | 72, sem reposição |
| Input acumulado | 7,2 milhões | 14,4 milhões |
| Output acumulado | 252 mil | 504 mil |
| Tempo acumulado de participantes | 5 horas | 10 horas |
| Teto em créditos equivalentes dos participantes | 22 | 43 |
| Avaliação adicional IA, separada | até 1,08 milhão de input e 72 mil de output, até 4 créditos | até 2,16 milhões de input e 144 mil de output, até 8 créditos |
| Trabalho humano proposto, separado | até 2 h de rubrica, 3 h de avaliação e 1 h 48 min de divergências | até 6 h de avaliação e 3 h 36 min de divergências |

Os tetos participantes somam 65 créditos equivalentes. O orçamento de IA é ilustrativo com a tarifa Standard de referência, sem depender de cache. O cálculo usa 2,5 créditos por milhão de input uncached e 12,5 por milhão de output. O avaliador e o regime aplicável precisam de confirmação. As horas humanas são estimativas, com um revisor disponível e carga horária ainda não confirmada. A revisão humana não tem custo monetário apurado nesta proposta. Nenhum teto autoriza execução ou compra de créditos. [Tarifa de referência](https://learn.chatgpt.com/docs/pricing?codex-pricing-plans=individual)

O runner interrompe novas alocações por limite, consumo desconhecido ou falha de isolamento. Preserva uso tardio e registra ultrapassagem por requisição em voo. A Etapa 2 verifica a correspondência com o recibo autorizado da Etapa 1 e sua alocação completa com uso medido e sem ultrapassagem. Um incidente fica contabilizado sem reposição automática.

## Hipótese de produto registrada

Na requalificação, `search` respondeu por **98,66%** dos bytes de conteúdo MCP serializado, 884.400 de 896.446 bytes. O percentual também arredonda a 98,66% em texto UTF-8. C recebeu menos bytes de conteúdo MCP serializado que B, 324.451 contra 571.995, e consumiu mais input total, 67.078 contra 66.403 tokens. Os bytes efetivamente inseridos no contexto do modelo após truncamento continuam desconhecidos. A concentração do payload em `search` motiva hipótese futura sobre volume da busca. Os dois turnos de qualificação não estabelecem benefício de compressão. [Dados da requalificação](followup-result.json)

## Verificação offline

```bash
python studies/codex-utility/study.py plan --output <plano.json>
python studies/codex-utility/study.py replay --stage 1 --fixture tests/fixtures/codex_utility/replay.json --output <etapa1-sintetica>
python studies/codex-utility/study.py replay --stage 2 --fixture tests/fixtures/codex_utility/replay.json --output <etapa2-sintetica>
```

`verify-references` recebe `--execution`, `--fetchcore`, `--runnerops` e `--output`, com `--second-execution` somente para reunir as etapas. Os caminhos dos corpora apontam para as cópias congeladas com `files.json` e `workspace/`. `analyse` recebe os mesmos argumentos e `--rubric` e `--ratings`. Sem `--second-execution` entrega análise exploratória. Com os dois recibos, valida que pertencem ao mesmo registro e preserva a ordem e o inventário de cada etapa. As verificações de referência acontecem sob IDs cegos, antes de consultar a atribuição de braços.

As avaliações reais declaram `data_kind: human-ai-assisted`. As sintéticas declaram `synthetic`. Cada entrada de `reviews` tem `id`, `reviewer`, `role` (`human`, `ai` ou `human_resolution`), `facts` indexados a partir de 1 com `correct`, `absent` ou `incorrect`, `critical_error`, `unblinded` e `extras` opcionais. Entradas IA registram `model`, `provider` e `session_id`. A resolução pertence ao mesmo humano e acrescenta `rationale`. Os recibos externos sustentam a origem de cada parecer. O runner valida campos e coerência, sem certificar independência metodológica. `live` exige escolher uma etapa, atualmente ambas bloqueadas.

**NO-GO para as primeiras 36 sessões.** Falta aprovar o desenho em etapas, revisar e aprovar a rubrica restrita e autorizar separadamente a execução da Etapa 1 e a avaliação por IA. A autorização da Etapa 2 será uma decisão posterior.
