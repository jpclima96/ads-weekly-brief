# Resultados das avaliações do agente

Resumos das rodadas do `Agent eval` (workflow manual, API via federação). Data final do demo:
13/12/2026. O template é a linha de base e roda junto, nos mesmos casos. Custos estimados pelos
tokens do `trace.json` e pelos preços de tabela, não pela fatura.

## 2026-12-20 — linha de base (antes de ajustar o prompt)

Rodada: 6 cenários × seed 42, `claude-sonnet-5-5`, esforço `medium`. Cerca de US$ 0,07 por caso.

| métrica | agente | template |
|---|---|---|
| efeitos detectados | 100% | 100% |
| efeitos no resumo ou nos alertas | 75% | 75% |
| efeitos investigados | 88% | 100% |
| válido na 1ª tentativa | 50% | 100% |
| caiu no template | 0% | 0% |
| destaques indevidos (régua antiga / nova) | 4 / 1 | 0 / 0 |
| chamadas de ferramenta (média) | 9,0 | 12,8 |
| tokens de entrada / saída (média) | 46.827 / 2.672 | 0 |
| segundos (média) | 19,4 | 0,1 |

Erros na 1ª tentativa, todos corrigidos na 2ª: número de fato não citado na frase (2, "7 dias"
de dados sem citar o fato) e número por extenso (1, "dois canais").

Destaques: a régua antiga contava qualquer campanha citada no resumo. Três dos quatro eram a
g-0001 na 2ª frase, como a campanha que mais puxou a receita (+25,4%, movimento real da seed 42),
o que o prompt pede. A régua nova só olha onde o relatório aponta risco (3ª frase e alertas). O
destaque que sobra é real: em `budget_boost`, a 3ª frase elegeu a g-0002 como ponto de atenção
sem nenhum alerta do SQL.

O aumento de orçamento (`budget_boost`, m-0002) não entra no resumo em nenhum dos dois redatores.

Antes, com `claude-opus-5-5`, esforço `high` (`default` e `none`, seed 42; cerca de US$ 0,25 por
caso): 0% de fallback, 1 de 2 válido na 1ª tentativa ("dois canais"), e no `none` a 3ª frase
elegeu a g-0002 (CPA em alta) como ponto de atenção sem alerta.

## Mudança 1: ponto de atenção vem dos alertas

`agent/prompts/system.md`: a 3ª frase do resumo é sempre um alerta de `get_alerts`; sem alertas,
ela diz que nenhum alerta disparou. Confirmação pendente: mesma rodada (6 cenários × seed 42,
Sonnet 5.5, `medium`).
