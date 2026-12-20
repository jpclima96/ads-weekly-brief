# ads-weekly-brief

Agente de IA que investiga a semana de mídia paga (Google Ads + Meta Ads) e escreve o relatório
semanal em português, sem inventar número.

Ele lê a tabela `fct_campaign_daily` do [Framework-Meta-Ads](https://github.com/jpclima96/Framework-Meta-Ads),
compara a última semana completa (segunda a domingo) com a anterior e entrega Markdown e HTML.

**Regra de ouro:** a IA nunca calcula nem inventa número. Todo número sai de uma consulta SQL e
vira um fato com id (`F1`, `F2`, ...). O agente escreve citando esses ids, e um validador confere
cada número do texto contra os fatos citados na mesma frase. Se o texto falhar, o agente recebe os
erros e tem uma chance de corrigir. Se falhar de novo, o relatório sai pelo modo template.

## Como rodar

Requer Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

ads-brief demo
```

Isso gera 13 semanas de dados sintéticos num DuckDB (`data/demo.duckdb`) e escreve o relatório da
última semana em `out/<semana>/`:

| arquivo | conteúdo |
|---|---|
| `relatorio.md` | relatório em Markdown, com os fatos citados como notas de rodapé |
| `relatorio.html` | o mesmo relatório numa página HTML autocontida |
| `facts.json` | todos os fatos da execução: valor bruto, valor exibido e a consulta de origem |
| `trace.json` | auditoria: ferramentas chamadas, tentativas, tokens e a conversa do agente |

Sem credenciais da API, o texto sai pelos templates determinísticos: mesma seed e mesma data geram
o mesmo relatório. Com credenciais, quem escreve é o agente:

```bash
ant auth login                  # entra no Console pelo navegador; ou: export ANTHROPIC_API_KEY=...
ads-brief demo                  # --writer agent força o agente; --writer template, o template
```

O `ant auth login` grava um perfil em `~/.config/anthropic/`, que o SDK e o `ads-brief` reconhecem.
Não deixe `ANTHROPIC_API_KEY` definida e vazia: o SDK a usaria antes do perfil.

Outros comandos:

```bash
ads-brief demo --end-date 2026-12-13 --seed 7 --scenario conversion_drop   # outro cenário
ads-brief report --duckdb caminho/para/banco.duckdb [--week-ending 2026-12-13]
ads-brief check-contract --duckdb caminho/para/banco.duckdb
ads-brief eval --writer template    # linha de base, offline
ads-brief eval --writer agent       # precisa de credenciais (custa tokens)
```

### Com os dados do Framework-Meta-Ads

O `report` funciona direto sobre o DuckDB gerado pelo `ads-demo` do framework:

```bash
ads-brief check-contract --duckdb ../Framework-Meta-Ads/data/ads_framework.duckdb
ads-brief report --duckdb ../Framework-Meta-Ads/data/ads_framework.duckdb
```

O workflow `framework-compat.yml` faz isso no GitHub Actions: roda o demo do framework (dados
sintéticos, DuckDB e dbt) e gera o relatório em cima dele.

## Relatório de exemplo

[`examples/2026-12-07_a_2026-12-13/relatorio.md`](examples/2026-12-07_a_2026-12-13/relatorio.md)
(e a [versão HTML](examples/2026-12-07_a_2026-12-13/relatorio.html)), gerado com:

```bash
ads-brief demo --end-date 2026-12-13 --generated-at 2026-12-14T08:00 --writer template --out examples
```

Um trecho:

> **Resumo**
>
> O gasto total foi de R$ 15.592 [F5] (+20,7% [F8]) e a receita subiu 8,6% [F16] para R$ 185.869 [F13].
> O ROAS total ficou em 11,92 [F21] (antes, 13,24 [F22]) e o CPA em R$ 25,32 [F17] (+9,7% [F20]).
> O principal ponto de atenção é este: a captura server-side de Meta Ads ficou em 55,0% [F133].
>
> **Alertas**
>
> - Reconciliação de conversões em Meta Ads: a captura server-side ficou em 55,0% [F133], contra
>   79,7% [F134] na semana anterior, uma queda de 24,8 p.p. [F135]; o limiar mínimo é 70,0% [F125]. (...)
> - CPA em alta em google_search_generica_aquisicao: R$ 77,59 [F145] contra R$ 50,27 [F146] na
>   semana anterior (+54,4% [F148]), acima do limiar de alerta de 30,0% [F149].

Cada `[Fn]` aponta para um fato no fim do relatório, com o valor e o arquivo `.sql` de origem.
Um teste garante que o exemplo commitado é exatamente o que o código gera hoje.

## Como funciona

```
DuckDB (demo ou framework)
  │
  ▼
consultas SQL ──► fatos com id (F1, F2, ...)      ◄── src/ads_weekly_brief/sql/*.sql
  │
  ▼
agente (Claude + ferramentas)  ou  template       ◄── sem chave, ou depois de 2 falhas
  │  investiga chamando ferramentas; cada resultado é uma lista de fatos {id, valor}
  │  envia o relatório com submit_report
  ▼
validador ── falhou? os erros voltam para o agente (1 nova tentativa) ── falhou de novo? template
  │
  ▼
relatorio.md, relatorio.html, facts.json, trace.json
```

### O agente

O modelo recebe o período da semana e um conjunto de ferramentas. Cada ferramenta roda um arquivo
`.sql` e devolve só fatos já formatados, cada um com seu id; o modelo nunca vê as tabelas.

| ferramenta | para quê |
|---|---|
| `get_week_overview` | totais e canais: gasto, conversões, receita, CPA, ROAS, CTR, CPC, CPM |
| `rank_campaigns` | campanhas que mais subiram ou caíram numa métrica (ranking no SQL) |
| `get_funnel_breakdown` | decompõe a variação: impressões, CTR, CPC, taxa de conversão, ticket médio |
| `get_daily_series` | série diária de uma métrica, para achar o dia em que algo mudou |
| `check_conversion_reconciliation` | captura server-side vs conversões da plataforma |
| `check_data_quality` | dias sem dados, campanhas novas ou paradas, gasto sem conversão |
| `get_alerts` | alertas disparados pelas regras do SQL (de citação obrigatória) |
| `submit_report` | envia o relatório; a resposta é o resultado do validador |

O agente decide o que investigar (por exemplo: o CPA do Google subiu, então decompõe o funil da
campanha que mais piorou e olha a série diária do CPC), dentro de um limite de consultas
(`ADS_BRIEF_MAX_TOOL_CALLS`, padrão 20). O loop é próprio, sobre a Messages API da Anthropic, para
manter as regras sob controle do código: validação dentro de `submit_report`, uma única nova
tentativa, limite de consultas e queda para o template em qualquer falha (erro da API, recusa,
resposta cortada, relatório não enviado).

### O validador

Roda sobre todo texto, do agente ou do template, antes de virar relatório. Ele exige:

- cada id citado existe;
- cada número da frase é igual ao valor exibido de um fato citado **na mesma frase**
  (`R$ 1.050,00` não passa se o fato diz `R$ 1.050`; uma soma de dois fatos também não);
- nada de número por extenso ou conta implícita ("dobrou", "metade", "três");
- "subiu" não pode citar uma variação negativa, e vice-versa (checado por oração);
- 3 frases no resumo, um texto por canal citando fatos do canal, campanhas citando a própria
  campanha, próximos passos começando com "Sugestão:";
- todo alerta disparado pelo SQL aparece na seção de alertas.

### Avaliações

O demo planta efeitos conhecidos na última semana: CPC da busca genérica +35% (`cpc_spike`), taxa
de conversão do prospecting da Meta −40% (`conversion_drop`), entrega do retargeting +40%
(`budget_boost`) e captura server-side da Meta em 55% (`tracking_gap`). `ads-brief eval` roda
cenários × seeds e mede se o relatório encontrou cada efeito, se o pôs no resumo ou nos alertas, se
o investigou (funil ou série diária da campanha afetada), se passou no validador na primeira
tentativa, e quanto custou (ferramentas, tokens, tempo).

Também conta **destaques indevidos**: campanhas apontadas como risco (3ª frase do resumo, o ponto
de atenção, ou alertas), citadas ou só nomeadas, sem efeito plantado nem alerta do SQL. As frases 1
e 2 do resumo contam o resultado e o que o explica, então citar ali a campanha que puxou o
resultado não conta. Quando o agente falha na 1ª tentativa, a avaliação registra **o tipo de
erro** (número inexistente, fato não citado na frase, verbo contra o sinal, alerta faltando...). Cada caso guarda
`relatorio.md` e `trace.json` em `cases/`, para ler o que o agente escreveu e consultou.

Linha de base do template (6 cenários × 3 seeds): detecta 100% dos efeitos e põe 100% no resumo ou
nos alertas. Até a regra `spend_spike` (gasto da campanha +30% ou mais, com pelo menos R$ 500 na
semana), o aumento de orçamento não chegava lá e o template ficava em 75%. É a régua para o agente. Os
resultados do agente e cada ajuste do prompt ficam em [`evals/RESULTADOS.md`](evals/RESULTADOS.md).

```bash
ads-brief eval --writer agent --compare                      # agente e template nos mesmos casos
ads-brief eval --writer agent --compare --seed-start 100     # confirma em seeds não usadas no ajuste
```

#### Rodando a avaliação do agente no GitHub

O workflow **Agent eval** (`agent-eval.yml`) é o único que chama a API, e só roda quando alguém
dispara. Ele não usa chave de API: autentica por **federação de identidade de carga de trabalho**.
O GitHub emite um token OIDC para o job, e o SDK troca esse token por um token de acesso curto
da Anthropic.

1. No Console (*platform.claude.com → Workload identity → Conectar carga de trabalho*), registre
   o emissor do GitHub Actions e crie uma regra para este repositório (dono `jpclima96`,
   repositório `ads-weekly-brief`, audiência `https://api.anthropic.com`). Anote o id da regra
   (`fdrl_...`), o da conta de serviço (`svac_...`) e o id da organização.
2. No GitHub, em *Settings → Secrets and variables → Actions → Variables*, crie
   `ANTHROPIC_FEDERATION_RULE_ID` e `ANTHROPIC_ORGANIZATION_ID`; se quiser, também
   `ANTHROPIC_SERVICE_ACCOUNT_ID` e `ANTHROPIC_WORKSPACE_ID` (este último é obrigatório se a
   regra valer para mais de um workspace). Esses ids não são segredos.
3. Em *Actions → Agent eval → Run workflow*, escolha cenários, seeds, esforço e modelo. Comece
   pequeno (`default`, 1 seed) para ver os tokens por caso antes de uma rodada completa.
4. A comparação agente × template aparece no resumo do job e no log, junto com o resumo e os
   alertas de cada caso e o motivo de cada parada do agente; os arquivos completos ficam no
   artefato `agent-eval-N`. Se algum caso cair no template por erro de API, o job mostra um
   aviso; se nenhum chegar ao agente, o job falha. O motivo de uma falha de autenticação aparece
   no histórico da federação, no Console.

Custo medido (6 casos, 1 seed): de US$ 0,30 a 0,40 com `claude-sonnet-5-5` e esforço `medium`;
cerca de US$ 0,25 por caso com `claude-opus-5-5` e esforço `high`.

## Configuração

| variável | padrão | efeito |
|---|---|---|
| `ANTHROPIC_API_KEY` | | ativa o agente (ou um perfil do `ant auth login`, ou federação de identidade, como no workflow) |
| `ADS_BRIEF_MODEL` | `claude-opus-5-5` | modelo do agente |
| `ADS_BRIEF_EFFORT` | `high` | esforço de raciocínio: `low`, `medium`, `high`, `xhigh`, `max` |
| `ADS_BRIEF_MAX_TOOL_CALLS` | `20` | limite de consultas por relatório |
| `ADS_BRIEF_REFUSAL_FALLBACK` | `1` | `0` desliga o fallback de modelo do servidor quando a API recusa o pedido |

Os limiares dos alertas ficam em `src/ads_weekly_brief/config.py` (`Thresholds`) e entram nas
consultas como parâmetros.

## Estrutura

```
src/ads_weekly_brief/
  sql/              todas as consultas (.sql, parâmetros nomeados)
  demo/             gerador sintético com o schema do framework e os cenários
  warehouse.py      DuckDB somente leitura + checagem de contrato
  facts.py          registro de fatos e formatação pt-BR
  tools.py          ferramentas do agente (as mesmas usadas pelo template)
  agent/            loop do agente e prompt de sistema
  validator.py      o validador
  template_writer.py  redação determinística
  render/           templates Markdown e HTML
  evals.py          avaliações
tests/              pytest, sem rede (o cliente da API é um falso)
examples/           relatório de exemplo
```

## Desenvolvimento

```bash
pytest                 # sem rede: sockets bloqueados e cliente da API falso
ruff check src tests
ruff format src tests
```

O CI roda lint, testes em Python 3.11, 3.12 e 3.13, e `ads-brief demo`; o relatório gerado fica
como artefato. O CI nunca chama a API: só o workflow manual *Agent eval* faz isso.

## Fora do escopo por enquanto

Envio por e-mail ou Slack, dashboards e dados reais de clientes.
