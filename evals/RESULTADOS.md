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

Erros na 1ª tentativa, todos corrigidos na 2ª: número de fato não citado na frase (2, o "7" de
`meta_conv_retargeting_7d` ao parafrasear o nome: "retargeting de 7 dias", "retargeting 7d") e
número por extenso (1, "dados completos nos dois canais").

Destaques: a régua antiga contava qualquer campanha citada no resumo. Três dos quatro eram a
g-0001 na 2ª frase, como a campanha que mais puxou a receita (+25,4%, movimento real da seed 42),
o que o prompt pede. A régua nova só olha onde o relatório aponta risco (3ª frase e alertas). O
destaque que sobra é real: em `budget_boost`, a 3ª frase elegeu a g-0002 como ponto de atenção
sem nenhum alerta do SQL.

O aumento de orçamento (`budget_boost`, m-0002) não entra no resumo em nenhum dos dois redatores.

Antes, com `claude-opus-5-5`, esforço `high` (`default` e `none`, seed 42; cerca de US$ 0,25 por
caso): 0% de fallback, 1 de 2 válido na 1ª tentativa ("dois canais"), e no `none` a 3ª frase
elegeu a g-0002 (CPA em alta) como ponto de atenção sem alerta.

## Mudança 1: ponto de atenção vem dos alertas — confirmada

`agent/prompts/system.md`: a 3ª frase do resumo é sempre um alerta de `get_alerts`; sem alertas,
ela diz que nenhum alerta disparou.

Mesma rodada da linha de base (6 cenários × seed 42, Sonnet 5.5, `medium`, cerca de US$ 0,06 por
caso):

| métrica | linha de base | mudança 1 |
|---|---|---|
| destaques indevidos (régua nova) | 1 | **0** |
| efeitos no resumo ou nos alertas | 75% | 75% |
| efeitos investigados | 88% | 88% |
| válido na 1ª tentativa | 50% | 50% |
| caiu no template | 0% | 0% |
| tokens de entrada / saída (média) | 46.827 / 2.672 | 38.350 / 2.705 |

As 6 terceiras frases seguiram a regra: 4 citam o alerta do SQL e as de `none` e `budget_boost`
dizem "Nenhum alerta disparou na semana." O resto ficou igual, como esperado de uma mudança só.

Os erros da 1ª tentativa se repetiram: 2 × o "7" do nome da campanha parafraseado e 1 × "dois
canais". (Na hora li só o começo das mensagens e atribuí os dois "7" à frase de dados completos;
o texto inteiro mostra que vinham do nome `meta_conv_retargeting_7d`.)

## Mudança 2: contagens na frase de dados completos — confirmada em parte

`agent/prompts/system.md`: contagens também são números; para dados completos, nomear os canais
("os dados de Google e Meta estão completos") ou citar o fato de dias com dados.

| métrica | mudança 1 | mudança 2 |
|---|---|---|
| número por extenso ("dois canais") | 1 | **0** |
| "7" do nome da campanha parafraseado | 2 | 3 |
| válido na 1ª tentativa | 50% | 50% |
| destaques indevidos | 0 | 0 |
| efeitos no resumo ou nos alertas | 75% | 75% |

O "dois canais" sumiu. A validade não mudou porque o erro que mais pesa é outro: o agente
traduz ou encurta o nome `meta_conv_retargeting_7d`, e o "7" vira um número sem fato. O validador
está certo em recusar; os nomes só são texto quando escritos como aparecem.

## Mudança 3: nomes de campanha sem paráfrase — confirmada

`agent/prompts/system.md`: ao falar de uma campanha, usar o id ou o nome exatamente como a
ferramenta devolve; não traduzir nem encurtar nomes que contêm números. O exemplo do prompt é
genérico (não cita campanhas do demo), para não decorar o caso.

| métrica | linha de base | mudança 1 | mudança 2 | mudança 3 |
|---|---|---|---|---|
| válido na 1ª tentativa | 50% | 50% | 50% | **100%** |
| caiu no template | 0% | 0% | 0% | 0% |
| destaques indevidos | 1 | 0 | 0 | 0 |
| efeitos no resumo ou nos alertas | 75% | 75% | 75% | 75% |
| efeitos investigados | 88% | 88% | 88% | 75% |
| tokens de entrada / saída (média) | 46.827 / 2.672 | 38.350 / 2.705 | 39.443 / 2.536 | 30.685 / 1.860 |
| segundos (média) | 19,4 | 18,6 | 17,5 | 13,2 |
| custo da rodada (estimado) | US$ 0,40 | US$ 0,35 | US$ 0,33 | US$ 0,29 |

Nenhum erro na 1ª tentativa: os 6 relatórios passaram no validador de primeira. Sem a 2ª
tentativa, cada caso ficou mais barato e mais rápido.

A queda em "investigados" é o `budget_boost` (m-0002), que o agente não abriu no funil em
nenhum dos 2 casos (antes, em 1 de 2). Com uma seed por cenário, a diferença é de um caso só.

## Régua de destaque indevido: nomes sem citação

A partir daqui, uma campanha nomeada na 3ª frase ou nos alertas conta mesmo sem fato citado
(antes só contavam as citadas). Nas rodadas acima, isso só muda a linha de base: no `none`, a 3ª
frase nomeava a g-0002 sem citar fato dela, então a linha de base teria 2 destaques indevidos, não
1. As mudanças 1 a 3 continuam com 0.

## Confirmação nas seeds de teste (seed 100) — mudanças 1 a 3 se mantêm

Rodada: 6 cenários × seed 100, que não foi usada no ajuste. `claude-sonnet-5-5`, esforço `medium`,
commit `f06a572`, com a régua de destaque que conta nomes sem citação.

| métrica | linha de base (42) | mudança 3 (42) | **seed 100** | template (100) |
|---|---|---|---|---|
| efeitos detectados | 100% | 100% | **100%** | 100% |
| efeitos no resumo ou nos alertas | 75% | 75% | **75%** | 75% |
| efeitos investigados | 88% | 75% | **88%** | 100% |
| válido na 1ª tentativa | 50% | 100% | **100%** | 100% |
| caiu no template | 0% | 0% | **0%** | 0% |
| destaques indevidos | 2 | 0 | **0** | 0 |
| chamadas de ferramenta (média) | 9,0 | — | **8,2** | 12,8 |
| fatos citados (média) | — | — | **36,3** | 85,0 |
| tokens de entrada / saída (média) | 46.827 / 2.672 | 30.685 / 1.860 | **29.925 / 1.813** | 0 |
| segundos (média) | 19,4 | 13,2 | **13,2** | 0,1 |
| custo da rodada (estimado) | US$ 0,40 | US$ 0,29 | **US$ 0,27** | — |

Os 6 casos enviaram o relatório na 1ª tentativa, sem nenhum erro do validador nem erro de API.
As melhorias valem em seeds que o prompt não viu. O agente iguala o template em detecção e
destaque com menos consultas e menos da metade dos fatos citados.

O que não mudou: o `budget_boost` (m-0002) segue fora do resumo e dos alertas nos dois redatores
(0 de 2), e o agente investigou esse efeito em 1 de 2 casos.

## Mudança 4: alerta de gasto em alta (`spend_spike`) — regra no SQL, não no prompt

Como o template também deixava o aumento de orçamento de fora, a lacuna estava nas regras: nada
apontava um salto de gasto. Regra nova em `alerts.sql`: gasto da campanha com alta de 30% ou mais
sobre a semana anterior, com pelo menos R$ 500 na semana (o mesmo piso dos outros alertas de
campanha). O prompt não mudou: todo alerta já é obrigatório na seção de alertas.

Limiar medido no demo antes de escolher: em 720 semanas-campanha sem efeito plantado (6 cenários
× seeds 42–51 e 100–109), a maior alta natural de gasto foi de 28%, então nenhum alarme falso a 30%.
No aumento de orçamento plantado, a alta foi de 24% a 71%: o alerta dispara em 38 de 40 casos (só a
seed 49 fica abaixo, com 24%).

Template, offline (as duas colunas rodam o mesmo código, antes e depois da regra):

| efeito em destaque (resumo ou alertas) | seeds 42–44 antes | seeds 42–44 depois | seeds 100–102 antes | seeds 100–102 depois |
|---|---|---|---|---|
| budget_boost | 0/6 | **6/6** | 0/6 | **6/6** |
| cpc_spike | 6/6 | 6/6 | 2/6 | **4/6** |
| conversion_drop | 6/6 | 6/6 | 6/6 | 6/6 |
| tracking_gap | 6/6 | 6/6 | 6/6 | 6/6 |
| **total** | 75% | **100%** | 58% | **92%** |

Destaques indevidos seguem em 0 e o template segue 100% válido. O cenário `none` continua sem
nenhum alerta. A alta de CPC também ganha com a regra: com +35% de CPC o gasto da g-0002 sobe, e
na seed 102 o CPA não chegava a +30% mas o gasto passou. Na seed 101, nem o CPA nem o gasto da
g-0002 passam de 30%, e nenhuma regra dispara.

No template, os próximos passos não repetem a campanha que já tem sugestão de CPA, e não sugerem
ampliar o orçamento da campanha cujo salto de gasto ainda precisa ser confirmado.

### Agente com a regra nova (seed 100)

Rodada: 6 cenários × seed 100, `claude-sonnet-5-5`, esforço `medium`, branch do PR (`dbf05c9`).
A coluna "antes" é a rodada de confirmação da seed 100, sem a regra. Ela foi repetida por engano
na mesma seed e no mesmo código, e as métricas saíram iguais, o que mostra pouca variação de uma
execução para outra.

| métrica | antes (seed 100) | **com `spend_spike`** | template |
|---|---|---|---|
| efeitos no resumo ou nos alertas | 75% | **100%** | 100% |
| budget_boost em destaque | 0/2 | **2/2** | 2/2 |
| efeitos investigados | 88% | 88% | 100% |
| válido na 1ª tentativa | 100% | 100% | 100% |
| caiu no template | 0% | 0% | 0% |
| destaques indevidos | 0 | 0 | 0 |
| chamadas de ferramenta (média) | 8,2 | 7,8 | 12,8 |
| tokens de entrada / saída (média) | 29.925 / 1.813 | 36.115 / 1.817 | 0 |
| custo da rodada (estimado) | US$ 0,27 | US$ 0,27 | — |

No `budget_boost`, a 3ª frase do resumo passou a ser o alerta ("O alerta de gasto em alta
disparou na campanha m-0002, que gastou R$ 928 contra R$ 619 na semana anterior"), e a seção de
alertas traz a alta de 49,9% e o limiar. Os 6 relatórios passaram no validador de primeira. Os
tokens de entrada subiram porque há mais alertas e fatos para ler, mas o custo ficou igual
(a maior parte vem do cache).

### Agente com a regra nova (seed 42, `default` e `none`)

A rodada da seed 42 saiu com os cenários padrão do workflow (`default none`), não com os 6. O
`default` traz os 4 efeitos juntos, então ainda mede o aumento de orçamento.

| métrica | agente | template |
|---|---|---|
| efeitos no resumo ou nos alertas | **100%** (4/4) | 100% |
| efeitos investigados | 75% (o budget_boost não foi aberto) | 100% |
| válido na 1ª tentativa | 100% | 100% |
| destaques indevidos | 0 | 0 |
| chamadas de ferramenta (média) | 8,5 | 13,0 |
| custo da rodada (estimado) | US$ 0,10 | — |

No `default`, os 5 alertas do SQL aparecem na seção de alertas, incluindo o gasto em alta da m-0002
(+32,3%) e da g-0002 (+31,3%), e a 3ª frase do resumo é o alerta de reconciliação da Meta. No
`none`, nenhum alerta e nenhum destaque.

Conclusão da mudança 4: o aumento de orçamento passa de 0% para 100% em destaque no agente (seed
100, 2/2; seed 42, 1/1), sem perder validade nem criar destaques indevidos.

## Próximos passos

1. Investigação do aumento de orçamento: o agente cita o alerta, mas abre o funil da m-0002 só em
   1 de 3 casos. Se valer a pena, é um ajuste de prompt (investigar a campanha de cada alerta),
   medido como os outros.
2. Alta de CPC sem alerta (seed 101): o CPA da g-0002 subiu menos de 30%. Avaliar uma regra de CPC
   em alta só se aparecer em mais seeds; não baixar limiares para encaixar uma seed.
