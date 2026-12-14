# Qualificação do piloto Codex CLI · 14 de dezembro de 2026

A rodada adicional está registrada em [Requalificação MCP e prontidão do estudo principal](FOLLOWUP.md).

**Parecer NO-GO para as 108 sessões.** As seis sessões autorizadas concluíram os turnos e produziram respostas. As quatro tentativas de busca MCP foram recusadas pelo cliente. O catálogo estava disponível, mas a política de aprovação impediu as chamadas nas sessões B e C. Com isso, a rodada qualificou parte da instrumentação e detectou uma falha de tratamento. Ela não sustenta estimativas de efeito para B−A, C−B ou C−A. [Issue #304](https://github.com/oalangomes/fetchcore/issues/304) · [PR #303](https://github.com/oalangomes/fetchcore/pull/303)

## O que foi verificado

- Codex CLI 0.172.0, `gpt-6-luna`, OpenAI, effort `low`, cliente autenticado via ChatGPT, processo `app-server` stdio. Catálogo, identidade do thread e probes de isolamento registrados em 6/6. C carregou a skill oficial 1.3.0 por injeção explícita em 2/2. A e B apresentaram catálogo sem skills e zero eventos dessa skill.
- Isolamento por montagem Linux, home nova por sessão, checkout somente leitura, Git sem refs, bloqueio de rede nos comandos, sem acesso ao diretório de credenciais e ao canário privado. O conteúdo da rubrica, os recibos anteriores e os logs das outras sessões estavam fora das montagens. Os probes usaram o processo de comandos do próprio cliente. MCP foi anunciado apenas em B e C.
- O manifesto de arquivos e as publicações SQLite das duas cópias foram verificados antes e depois das sessões. A geração hybrid FetchCore `acc49e3338374b388752ceb36ebfbad2` cobriu 723 arquivos indexados e 6.477 documentos. A lexical RunnerOps `26158b2675344c5d9f5d1c929a2b111f` cobriu 115 arquivos e 1.718 documentos. O sync em cópias durou 29,738 s e 2,299 s respectivamente, incluindo materialização e verificação. Removeu 522 e 101 documentos, sem novas incorporações ou atualizações. O perfil hybrid gerou zero embeddings na preparação. As publicações de origem contendo recibos e arquivos de checkout local permaneceram fora das sessões. [Registro congelado](freeze.json)
- O Ground Truth dos 12 enunciados contém 28 fatos e 53 spans conferidos contra os blobs dos commits congelados, incluindo a evidência da questão preliminar retirada. A rubrica tem fatos essenciais e complementares, fontes equivalentes e erros críticos. A verificação cobriu hashes de arquivo e span. Foi feita uma revisão documental. Falta revisão humana independente antes do estudo principal.
- O pacote para avaliadores contém seis respostas com IDs aleatórios e a chave de atribuição em arquivo separado. Três respostas têm referências normalizadas válidas. Duas referências de uma mesma resposta foram marcadas inválidas. Duas respostas mencionam termos do tratamento e devem ser marcadas para sensibilidade de cegamento. Não houve inferência de avaliação.

## Consumo observado

| Tarefa | Braço | Input | Cached | Uncached | Output | Total | Turno | Ferramentas | Recusas MCP |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Q1 | A | 17.896 | 8.576 | 9.320 | 447 | 18.343 | 11,25 s | 1 | 0 |
| Q1 | B | 18.151 | 8.576 | 9.575 | 384 | 18.535 | 9,04 s | 1 | 0 |
| Q1 | C | 31.337 | 20.096 | 11.241 | 220 | 31.557 | 6,23 s | 2 | 2 |
| Q2 | A | 115.224 | 94.336 | 20.888 | 785 | 116.009 | 21,70 s | 7 | 0 |
| Q2 | B | 28.599 | 18.304 | 10.295 | 212 | 28.811 | 6,66 s | 1 | 1 |
| Q2 | C | 31.272 | 27.904 | 3.368 | 208 | 31.480 | 7,26 s | 1 | 1 |
| **Total** | | **242.479** | **177.792** | **64.687** | **2.256** | **244.735** | **62,15 s** | **13** | **4** |

As seis sessões somaram 79,70 s de tempo de processo. O cliente reportou zero tokens de reasoning. O catálogo serializado observado tinha 6.861 bytes em B/C. O `SKILL.md` injetado em C tinha 3.560 bytes. Esses valores medem artefatos, e a cobrança exata de cada parte do prompt não foi identificada. Os eventos registraram as chamadas, respostas nativas e quatro recusas MCP, sem payload de busca admitido no contexto. A latência de ferramenta atribuível a buscas bem-sucedidas não foi observada. Os streams preservam timestamps para análise de latência e primeira evidência. Ler arquivos via shell pode produzir bytes que o cliente trunca ou que nunca chegam ao modelo. Não houve timeout em inferência. O tratamento de deadline foi exercitado offline, e uma sondagem MCP avulsa também registrou timeout antes de ser substituída pelo controle direto via cliente. [Telemetria e hashes dos recibos](qualification-result.json)

## Correção verificada sem inferência adicional

O harness que executou a rodada é preservado em [3fbc0ae](https://github.com/oalangomes/fetchcore/commit/3fbc0ae733885c76f2d459f6b45d3443a08f30fa), com hash no congelamento. A versão seguinte autoriza explicitamente apenas as seis operações de leitura do FetchCore para B/C e mantém a exigência de prompt por padrão para operações sem exceção. A sandbox de comandos e a ausência de outros MCPs continuam sendo verificadas. O preflight exige a política efetiva, pesquisa, releitura por checksum na geração copiada e a recusa de um path excluído. Os quatro controles B/C passaram no cliente corrigido, e os dois controles A confirmaram ausência do MCP. Esses controles iniciaram zero turnos de modelo. O preflight direto verifica o transporte e a configuração, e uma rodada futura precisará provar uma chamada MCP bem-sucedida iniciada pelo modelo. [Referência de configuração do Codex](https://learn.chatgpt.com/docs/config-file/config-reference)

## Orçamento proposto para revisão

| Item | Projeção aritmética | Teto proposto |
| --- | ---: | ---: |
| Sessões iniciadas | 108 | 108 |
| Input total | 4.364.622 | 21.600.000 |
| Input cached incluído | 3.200.256 | reportar uso real |
| Input uncached incluído | 1.164.366 | até o teto de input |
| Output | 40.608 | 756.000 |
| Tempo somado de processo | 23 min 55 s | 15 h, com até 8 min por sessão |
| Créditos equivalentes Standard | 4,22 com o cache observado, 11,42 sem cache | 63,45 no teto de tokens sem cache, com reserva até 65 |
| Avaliação externa | humana | até 16 h 12 min de trabalho humano somado, com dois julgamentos e até uma arbitragem de 3 min por resposta |

A extrapolação multiplica os seis recibos por 18. O mix de tarefas, o cache e o transporte corrigido podem mudar bastante o consumo. O cenário com 115.224 tokens de input em Q2/A mostra por que a projeção central não serve como teto. Para as seis sessões, o equivalente foi 0,2344 créditos Standard pelas tarifas de 2,5 por milhão de input uncached, 0,25 cached e 12,5 de output. O cliente não forneceu o débito individual nem a cobrança monetária efetiva. Créditos equivalentes são uma projeção de preço, e a franquia efetiva depende do plano. A avaliação humana tem orçamento de tempo e zero chamadas de inferência. Tarifas de mão de obra e consumo elétrico do host não foram observados. [Tarifas individuais do Codex](https://learn.chatgpt.com/docs/pricing?codex-pricing-plans=individual)

Interromper ao alcançar o primeiro limite de sessão, input, output, tempo ou custo, ou ao observar contaminação, falha de identidade ou perda de medição essencial. Manter o consumo do request em voo mesmo se evento de uso ou cancelamento chegar depois do limiar. O limite de créditos pressupõe conferência do regime de cobrança e controle externo do débito, além da estimativa em tempo de execução. Para incidentes externos, guardar a tentativa e interromper o bloco de maneira comum aos três braços. O orçamento proposto exclui repetições automáticas. Qualquer bloco de reposição depende de nova autorização e de consumo contabilizado.

## Reprodução e entrega

A versão histórica do harness aceitava Q1/Q2. A versão atual da [qualificação](qualify.py) aceita somente o preflight ou a rodada adicional B/C em Q2. O preflight usa o mesmo cliente e as mesmas montagens sem enviar `turn/start`. A preparação [corpus.py](corpus.py) exige o wheel congelado, perfis SQLite de origem, commits e publicação de origem, e cria diretórios descartáveis fora dos checkouts. Use o Python do ambiente do wheel e dependências do FetchCore, com o pacote instalado do wheel primeiro em `PYTHONPATH`. O preparo autentica os arquivos instalados contra o wheel e abre o banco ativo em leitura para gerar a cópia. A sessão usa a cópia e não aciona sync. As duas rotinas expõem seus argumentos com `--help`.

O bundle local restrito mantém `freeze/ground-truth.json`, os recibos de publicação `*/publication.json`, `qualification-v1/` com JSONL, OTLP e pacote cego, e `preflight-repair-v1/` com os controles da versão seguinte. Os JSON públicos preservam hashes e medidas agregáveis sem publicar respostas, credenciais ou a rubrica. A qualificação mede funções de transporte e instrumentação. Inferir adoção requer comprovar o tratamento em uma rodada autorizada, completar a revisão independente da rubrica e manter explícita a limitação de 12 tarefas, a dependência interna dos blocos, o efeito de cache e a diferença entre disponibilidade e uso assistido da skill.
