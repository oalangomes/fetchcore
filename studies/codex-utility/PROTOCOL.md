# Avaliação de utilidade do FetchCore no Codex CLI

Esta proposta está em revisão. A hipótese é que o FetchCore permite ao Codex concluir investigações técnicas com qualidade igual ou superior e reduzir exploração, contexto, tempo ou custo. Os cenários, o orçamento e a execução dependem de nova revisão.

## Evidência reaproveitada

A [#89](https://github.com/oalangomes/fetchcore/issues/89) e a [PR #90](https://github.com/oalangomes/fetchcore/pull/90) já mediram aquisição, memória durável, recuperação e respostas de um avaliador novo. O replay V2 isolou a recuperação de páginas completas, reaproveitando a aquisição. A auditoria da régua corrigiu falsos negativos naqueles textos. No V2 fresh, o braço direto usou 108.112 tokens de entrada e obteve 6/6 na resposta. FetchCore usou 171.472 e obteve 5/6. FetchCore bounded usou 51.859 e obteve 4/6 sob a régua original. As restrições históricas de ferramenta eram diferentes das propostas aqui. [Catálogo dos resultados](../repository-learning/.artifacts/repository-learning/INDEX.md) · [Relato V2 fresh](../repository-learning/.artifacts/repository-learning/codex-20261009-003-v2-fresh/run/EXPERIMENT.md)

A [#117](https://github.com/oalangomes/fetchcore/issues/117) permanece parcial e estacionada. As #118, #119 e #120 entregaram política canônica e integração com Codex e Copilot, com smokes operacionais. A comparação controlada por consumidor ficou pendente. #121 e #122 foram encerradas como `not_planned`. O piloto proposto mede a investigação na sessão atual e dispensa a etapa de memória durável. [Smoke Codex da #119](../../docs/operations/codex-retrieval-smoke-2026-12-02.md)

## Braços e protocolo

| Braço | Ambiente | Contraste |
| --- | --- | --- |
| A | Codex CLI com ferramentas nativas de shell, Git e leitura. | Baseline direto. |
| B | Mesmas ferramentas nativas e FetchCore MCP, com a skill oficial desativada. | B versus A mede o efeito de oferecer o MCP. |
| C | Mesmas ferramentas nativas, mesmo MCP e skill oficial carregada pelo Codex. | C versus B mede o efeito incremental da skill. C versus A mede a experiência combinada. |

O Codex tem liberdade de escolher ferramentas. Os enunciados e instruções comuns são idênticos. Não há quota, sequência ou chamada obrigatória ao FetchCore. O overhead de descoberta do MCP entra nos braços B e C. A ativação da skill no braço C deve ser verificada no cliente, com versão e hash do texto canônico registrado. A e B devem demonstrar que a skill permaneceu desativada. O harness de C aplica a ativação como conduta do tratamento, fora do enunciado comum. Se o cliente não permitir comprovar a ativação isolada, a comparação C−B fica bloqueada até adequação do harness.

1. Congelar modelo, provedor, versão do Codex, reasoning effort, revisões, prompts, documentos comuns, testes locais permitidos, tempo e limites de chamada. Congelar versão do FetchCore, schema MCP, perfil, fingerprints, geração e corpus por repositório. Usar o mesmo material inicial limpo nos braços, com índice de leitura em B/C verificado contra o checkout e separado do workspace da sessão. Propor os perfis do baseline, SQLite hybrid para FetchCore e SQLite lexical para RunnerOps. Tratar o perfil como fixo por repo e registrar capacidades suportadas e recusas do MCP.
2. Criar sessões frescas, com perfis de configuração temporários e checkouts dispensáveis. Isolar memória, históricos, plugins, outras skills, MCPs e acesso externo. A habilitação de FetchCore e da skill são as únicas diferenças permitidas. As tarefas investigativas são somente leitura. O runner pode executar verificações locais previamente permitidas em todos os braços.
3. Executar **12 tarefas × 3 repetições × 3 braços = 108 sessões**, com 36 blocos completos. Cada bloco executa os três braços para uma tarefa e repetição. Sortear as seis permutações de A/B/C uma vez por estrato de repo e tipo e congelar semente e ordem. Registrar cache observado e fase fria ou recorrente. Registrar todos os inícios efetivos, inclusive falhas, timeouts e desistências. Definir antes da coleta a regra comum de incidentes externos que admitem repetição.
4. Propor 8 minutos e 40 chamadas totais por sessão como limites externos comuns. Fechar o teto de tokens, tempo e custo antes da primeira execução. O teto nominal de 108 × 8 minutos corresponde a 14 h 24 min de sessões somadas, antes de incidentes. As ferramentas nativas continuam disponíveis nos braços B e C. Os registros preservam se o MCP ficou sem uso.
5. Dois avaliadores externos recebem respostas, referências normalizadas e resultados verificáveis com IDs aleatórios. Ocultar braço, uso de ferramenta e custo. Um terceiro avaliador resolve divergências antes de revelar o braço. Se a resposta revelar o tratamento, registrar perda de cegamento e fazer análise de sensibilidade.

## Cenários e Ground Truth propostos

Os repositórios candidatos são FetchCore na revisão `f938244cf7b8d6683285e264bfb339147c053f88` e RunnerOps na revisão `5a72fa122d5664e217299e16420fcd7d48b67a92`. A tabela contém enunciados e a rubrica preliminar. Cada repositório inclui dois controles favoráveis às ferramentas nativas, duas investigações estruturais e duas perguntas sem identificadores exatos. Os paths abreviados de F3–F6 partem de `src/fetchcore/` e os de R3–R6 de `src/runnerops/`.

| ID / estrato | Enunciado proposto | Fatos e fontes esperados |
| --- | --- | --- |
| F1 · nativo | Em `pyproject.toml`, identifique os entry points distribuídos e o extra da extensão SQLite vetorial. | `fetchcore.cli:main`, `fetchcore.mcp_server:main` e extra `sqlite-vector` com `sqlite-vec==0.1.9`. |
| F2 · nativo | Em `tests/test_benchmark_catalog.py`, explique quando um diretório ignorado pelo Git quebra o catálogo local. | O teste enumera diretórios físicos abaixo de `benchmarks/`, exceto `__pycache__`, então compara com os IDs declarados. A lista do Git não participa. |
| F3 · estruturado | Rastreie a releitura de fonte do MCP até a autorização por checksum de uma publicação SQLite. Onde divergir os bytes causa recusa? | `serving/mcp.py:get_source_tool` delega. `application/service.py:get_source` lê checksums autorizados na vista SQLite e valida os bytes. A geração na resposta é a que autorizou o checksum. |
| F4 · estruturado | Rastreie o resultado exato e a aquisição plural. Que observação distingue uma publicação concorrente no intervalo? | `application/targeted.py:search_with_targeted` preserva o ID dos resultados. `adapters/retrieval/sqlite/backend.py` usa uma transação para cada aquisição. A diferença conhecida aparece em `lookup_snapshot_generation`. |
| F5 · sem ID | Após uma sincronização, a busca textual funciona, mas a navegação de múltiplos saltos falha. Quais evidências discriminam a causa? | A projeção opcional é vinculada ao corpus/evidência e à coleção ativa. `application/graph_publication.py` protege o vínculo. Status independente em `application/indexing.py` e readiness principal em `application/readiness.py`. |
| F6 · sem ID | Um checkout conserva o mesmo commit de uma busca anterior. Por que a releitura pode falhar após editar um arquivo? | HEAD, materialização, geração, checksum do arquivo e checksum do documento são identidades distintas. `application/index_store.py:can_skip_publication` verifica identidade e conteúdo. `application/service.py:get_source` recusa bytes divergentes. |
| R1 · nativo | Em `src/runnerops/autoscale/scheduler.py`, indique a origem da periodicidade padrão e da identidade da unit. | `interval_seconds`, `unit_identity`, `unit_contents`. O padrão é 60 s. O nome usa slug do repo em minúsculas e 12 caracteres do SHA-256 do identificador. |
| R2 · nativo | Em `src/runnerops/autoscale/pressure.py`, localize a transição acionada por coleta incompleta. | `observe_pressure` suspende qualificações ativas, registra o instante e retorna antes de alimentar os escopos correntes. |
| R3 · estruturado | Trace como fila e capacidade observada determinam o vínculo entre jobs aguardando e runners antes do plano. | `capacity.py:collect_queue/correlate/match_jobs` coleta e correlaciona. `autoscale/planner.py:plan` usa somente o escopo e os fatos disponíveis. Observar cobertura incompleta e suas consequências. |
| R4 · estruturado | Siga a ativação de um runner até o recibo. O que confirma a ação quando o comando e a verificação discordam? | `autoscale/controller.py:_finish_start_attempt` verifica alvo e registro. Verificação positiva permite sucesso após erro do start. Sucesso do comando com verificação inconclusiva mantém ação inconclusiva. |
| R5 · sem ID | Uma coleta incompleta interrompe a observação da fila. Em quais condições observações posteriores ainda pertencem ao mesmo período de pressão? | `autoscale/pressure.py:observe_pressure` trata suspensão, retomada, janela de gap, mudança de evidência e saída de escopo. Conferir `tests/autoscale/test-autoscale-pressure-contracts.py`. |
| R6 · sem ID | Um resumo produzido por modelo faz uma afirmação operacional. Como auditar a base dessa afirmação e quem pode agir? | `operational/review.py` valida evidência, calcula digest e assenta referências em folhas do recibo. As observações do modelo ficam separadas das ações do controller. |

Dois revisores devem validar cada fato nos commits congelados, registrar path, spans e SHA-256, marcar fatos essenciais e fontes alternativas equivalentes. Congelar os hashes dos enunciados, Ground Truth completo, casos negativos e critérios antes das sessões. Os caminhos da rubrica ficam fora do prompt, do workspace e do índice que os braços usam. A proposta pública pode conter a rubrica preliminar. O gabarito definitivo fica separado das entradas do agente.

## Harness

Reusar de `studies/repository-learning/protocol.py` validação da identidade Git, hashes, timeout do subprocesso e parsing estrito. Reusar de `wrappers/codex_harness.py` parsing de JSONL, identificação de ferramentas, referências, métricas e esquema de resultado. O wrapper histórico restringe braços a shell ou MCP e descarta cache na soma de uso. Adaptar o runner externo para permitir nativas nos três braços, validar isolamento e ativação da skill, estender telemetria por evento e avaliar a resposta direta. Validar parsers com fixtures representativas da versão aprovada antes dos runs. O runner de `run.py` pressupõe escrita e recall pelo ai-memory. Reutilizar a parte comum de orquestração e artefatos. Nenhuma adaptação do runtime de produto é necessária.

## Métricas e consumo previsto

| Medida | Método |
| --- | --- |
| Correção, completude e afirmações sem evidência | Classificar cada fato como correto, ausente, incorreto ou extra. Uma sessão passa com todos os fatos essenciais, pelo menos 80% dos fatos devidos e nenhuma falha crítica. Uma falha é crítica quando altera a conclusão central, fabrica provenance ou apresenta uma verificação falha como aprovada. Reportar fatos e erros por tarefa. |
| Provenance | Comparar repo, revisão, path, span e checksum quando publicado. Validar que o trecho sustenta a afirmação. |
| Tokens e overhead | Registrar input total, cached, uncached, output e reasoning tokens quando observáveis. Contabilizar bytes e estimativa de tokens da skill e das descrições MCP separadamente. Não somar duas vezes os subconjuntos do uso total. |
| Tempo | Medir até a resposta final e até a primeira saída que sustente fato essencial. Registrar sessões sem evidência e separar tempos de ferramenta e modelo quando disponíveis. |
| Ferramentas e exploração | Registrar chamadas por tipo, falhas, arquivos distintos, bytes transmitidos e bytes úteis, fontes e evidências recuperadas. Marcar leituras de shell não observáveis. |
| Custo | Medir inferência com as tarifas aplicáveis e cache real. Custos não observáveis ficam explícitos. Registrar construção inicial e deltas de indexação, tempo, embeddings e armazenamento. Custo recorrente por tarefa soma inferência e (construção + deltas do intervalo) / N tarefas. O cenário frio atribui provisionamento à primeira tarefa e reporta também a latência de preparo. |

Estimativa de planejamento por sessão de 70–200 mil tokens de entrada e 2–7 mil de saída, baseada na ordem de grandeza histórica. Para 108 sessões são **7,56–21,60 milhões de entrada** e **216–756 mil de saída**. O ponto central de 120 mil + 4 mil produz 12,96 milhões de entrada e 432 mil de saída. Usando tarifas hipotéticas de US$ 3 por milhão de input uncached, US$ 0,30 cached e US$ 15 de output, o ponto central custaria US$ 45,36 sem cache ou US$ 27,86 com metade do input em cache. A ponta superior sem cache daria US$ 76,14, excluindo indexação e incidentes. Isso é uma simulação, não uma tarifa observada. O orçamento final depende do modelo aprovado e dos custos medidos de indexação por corpus. Usar custo zero somente quando o sistema de medição confirmar que a cobrança aplicável é zero.

## Decisão pré-especificada

Avaliar B−A e C−B individualmente. Informar C−A como experiência combinada. Usar a tarefa como unidade e agrupar as repetições. Comparar taxas de sucesso e medianas de razões pareadas de tokens com IC de 95% por bootstrap estratificado por repositório. Mostrar pares discordantes, resultados por estrato, falhas críticas e cobertura de telemetria.

- **Promover** no escopo medido se o limite inferior da diferença de sucesso ficar acima de −5 pontos percentuais, sem nova falha crítica, e os tokens de entrada caírem pelo menos 15% na mediana pareada, com IC indicando redução. Tempo e custo real são reportados para a decisão operacional.
- **Rejeitar** se houver falha crítica nova atribuível ao tratamento, se todo o IC da diferença de sucesso estiver abaixo da margem, ou se o IC excluir o ganho de tokens proposto sem sinal de benefício material em tempo ou custo. Os limiares secundários propostos são 20% de redução do tempo total e 15% no custo recorrente.
- **Inconclusivo** se os intervalos cruzarem as margens relevantes, faltar telemetria insubstituível, ou houver ganho secundário com o resultado primário pendente. Indicar o dado faltante e redimensionar a amostra antes de uma decisão de adoção. Qualidade, latência, tokens e dinheiro permanecem em tabelas próprias.

## Ameaças à validade e organização

Doze tarefas podem deixar a não inferioridade subdimensionada. Dois projetos públicos da mesma organização delimitam generalização. O modelo pode ter visto o código em treino e reconhecer o braço por referências. A seleção e redação dos cenários, cobertura do índice por linguagem, ordem de execução, cache do provedor e carga interferem nos resultados. Publicar variação entre tarefas e ensaios, análise sem casos não cegos e os limites de comparação frio/recorrente. Os efeitos estimam disponibilidade do MCP e orientação da skill para o Codex CLI. O protocolo não infere benefício de memória, outros clientes ou autoridade semântica.

Propor uma issue independente para o piloto, vinculada à #117, com revisão de Ground Truth, orçamento, artefatos e decisão próprios. Preservar o status e os critérios históricos da #117. #121 e #122 ficam `not_planned`. A primeira execução depende de nova revisão e autorização.
