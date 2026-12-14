# Encerramento do piloto exploratório da #304

A coleta foi encerrada após 36 de 36 sessões, em 12 blocos A/B/C, sem reposição. A Etapa 2 teve zero inícios e não será executada nesta fase.

O MCP permanece disponível como ferramenta opcional. A skill oficial v1.3.0 segue sem promoção a estratégia padrão de eficiência. A qualidade comparativa permanece inconclusiva. A eficiência do payload de busca será avaliada em uma entrega independente. A revisão da skill é uma variável posterior.

## Evidência descritiva

Os dois pareceres de IA foram produzidos separadamente e usados como subsídios exploratórios. O responsável autorizou a abertura da chave para consolidar os pareceres existentes após a coleta. A avaliação humana ficou incompleta, com zero notas humanas finais. O piloto não estabelece não inferioridade, equivalência ou superioridade.

| Medida | A · ferramentas nativas | B · MCP opcional | C · MCP e skill |
| --- | ---: | ---: | ---: |
| Atende provisoriamente no parecer inicial | 10/12 | 10/12 | 11/12 |
| Atende provisoriamente no parecer adicional | 6/12 | 6/12 | 6/12 |
| Sessões com chamadas MCP | 0/12 | 3/12 | 12/12 |
| Tokens de entrada | 1.007.207 | 1.026.416 | 1.585.502 |
| Tokens de entrada sem cache | 238.201 | 254.257 | 305.108 |
| Créditos equivalentes estimados | 0,902 | 0,946 | 1,203 |

Os pareceres concordaram em 59 de 78 avaliações de fatos e 23 de 36 classificações por resposta. Ambos sinalizaram erro crítico em R3 nos três braços, sem atribuição causal ao tratamento. A mediana pareada de tokens de entrada em C foi 1,636× B e 2,007× A. O `search` respondeu por 98,29% dos 8.724.125 bytes de conteúdo MCP medidos pelo cliente. Houve 46 chamadas de busca e 45 com payload. A medida usa o campo de conteúdo recebido pelo cliente, antes de eventuais transformações para o contexto do modelo.

## Limitações e custódia

Houve uma repetição por tarefa e braço, dois corpora em revisões congeladas, perfis de busca distintos por corpus e uma combinação de cliente e modelo participantes. A skill foi injetada explicitamente no braço C. A escolha de chamar MCP ocorreu durante a sessão. Os pareceres podem compartilhar vieses. A verificação de referências conferiu identidade e coordenadas, com pendências de cobertura e suporte semântico. Os dados de contexto após truncamento e a contribuição de cada ferramenta para os tokens faturados ficaram indisponíveis.

Os resultados completos, limitações, recibos, respostas individuais, referência factual, chave de correspondência e pareceres permanecem preservados no acervo restrito. Este registro público apresenta agregados e a decisão de produto. O [protocolo em etapas](STAGED-PROTOCOL.md) documenta o desenho anterior à execução. A [issue #304](https://github.com/oalangomes/fetchcore/issues/304) registra o encerramento.
