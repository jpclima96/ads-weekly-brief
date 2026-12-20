# CLAUDE.md — ads-weekly-brief

## Objetivo

Agente de IA que investiga a tabela `fct_campaign_daily` do [Framework-Meta-Ads](https://github.com/jpclima96/Framework-Meta-Ads)
(Google Ads + Meta Ads), compara a última semana com a anterior e escreve um relatório semanal
de mídia em português. A IA investiga e redige; todo número vem de SQL e passa por um validador.

## Regra de ouro

1. **Números só de SQL.** Todo número que aparece no relatório (totais, variações, KPIs,
   rankings, contagens, datas do período) é calculado por uma consulta num arquivo `.sql`.
   O Python executa as consultas, monta os fatos e formata os valores para exibição
   (arredondar e formatar em pt-BR não conta como calcular). O Python não calcula métricas.
2. **A IA escreve a partir de fatos com id.** O modelo recebe só a lista de fatos já calculados
   e formatados (`F1`, `F2`, ...) e cita os ids no texto. Ele nunca recebe as tabelas e nunca
   soma, subtrai, arredonda, compara numericamente nem infere um número novo.
3. **O validador é obrigatório.** Todo texto, da IA ou dos templates, passa pelo validador antes
   de virar relatório. Cada número do texto precisa ser igual ao valor exibido de um fato citado
   na mesma frase, e todo id citado precisa existir. Se a validação falhar, o texto é regerado
   uma vez, com os erros enviados ao modelo. Se falhar de novo, o relatório inteiro sai pelo
   modo template. Nunca desligue, contorne ou afrouxe o validador para um teste passar.
4. **KPIs de período vêm das somas.** CPA, ROAS, CTR, CPC e CPM da semana são recalculados no
   SQL a partir das somas do período (`sum(spend) / sum(conversions)`), nunca como média das
   razões diárias. Divisões usam `x / nullif(y, 0)`, como no framework.

## Fluxo

```
dados          DuckDB do modo demo (padrão) ou do framework; BigQuery depois
  ↓
ferramentas    cada uma roda um .sql e devolve fatos {id, valor exibido}; o modelo nunca vê tabelas
  ↓
redação        agente (Claude chama as ferramentas e envia com submit_report),
               ou template determinístico (mesmas ferramentas) quando não há chave
  ↓
validador      dentro de submit_report: números do texto ⊆ fatos citados na frase; ids existem;
               1 nova tentativa com os erros; senão, o relatório inteiro sai pelo template
  ↓
relatório      relatorio.md, relatorio.html, facts.json (fatos) e trace.json (auditoria)
```

## Agente

- Loop próprio sobre a Messages API (`agent/loop.py`), não o tool runner nem Managed Agents:
  o código controla a validação, a nova tentativa única e o fallback.
- Ferramentas em `tools.py` (`Toolbox`): `get_week_overview`, `rank_campaigns`,
  `get_funnel_breakdown`, `get_daily_series`, `check_conversion_reconciliation`,
  `check_data_quality`, `get_alerts`, mais `submit_report` (`report.py`). Todas com `strict`.
  O template usa os mesmos métodos, então os dois registram fatos do mesmo jeito.
- Limite de consultas (`ADS_BRIEF_MAX_TOOL_CALLS`, padrão 20) e de turnos. Qualquer parada
  sem relatório válido (erro da API, recusa, `max_tokens`, não enviou, 2 falhas na validação)
  vira `template_fallback`, com o motivo no rodapé.
- Pedido: sem `temperature`, sem `tool_choice` forçado, `output_config.effort`, cache no topo,
  fallback de recusa do servidor (desligável). O conteúdo da resposta volta inteiro ao histórico.
- Prompt de sistema em `agent/prompts/system.md` (português).
- Avaliações em `evals.py` (`ads-brief eval`): os cenários do demo plantam efeitos conhecidos;
  mede detecção, destaque (resumo/alertas), destaques indevidos, investigação, validade na 1ª
  tentativa (erros por tipo), fallback, ferramentas, tokens e tempo. O template é a linha de base;
  `--compare` roda os dois nos mesmos casos e escreve `comparacao.md`.
- Ajuste de prompt: meça nas seeds 42–44 e confirme nas seeds 100+ (`--seed-start 100`), uma
  mudança por vez. Resumos que valem guardar vão para `evals/RESULTADOS.md`; `evals/results/`
  é ignorada pelo git. Nunca afrouxe o validador para melhorar uma métrica.

## Relatório

Seções, nesta ordem:

1. **Resumo**: exatamente 3 frases.
2. **O que mudou em cada canal**: Google e Meta (gasto, conversões, receita, CPA, ROAS, CTR,
   CPC, CPM), sempre semana atual vs anterior.
3. **Campanhas que mais puxaram para cima e para baixo**: o ranking é feito no SQL.
4. **Alertas**: por exemplo, divergência na reconciliação de conversões (server-side vs
   plataforma), dias sem dados, CPA disparando, gasto da campanha em alta, campanha com gasto e
   sem conversão. A regra de cada alerta
   (limiar) é aplicada no SQL.
5. **Próximos passos**: cada item começa com "Sugestão:". Sugestão não é fato e não pode trazer
   número que não esteja nos fatos.

O rodapé informa o período, o modo de redação (IA validada, template ou template após falha
da IA), o modelo usado e a data de geração.

## Stack

- Python 3.11+
- DuckDB
- SQL em arquivos `.sql` (dentro do pacote, carregados por nome, com parâmetros nomeados;
  nunca interpolar valores em strings SQL)
- SDK da Anthropic (`anthropic`)
- Jinja2: templates do Markdown e do HTML, com escape automático no HTML (o texto vem do modelo)
- pytest
- ruff (lint e formatação)
- GitHub Actions

Mantenha as dependências no mínimo. Uma dependência nova precisa de justificativa.

## Modo demo

- Roda sem nenhuma credencial.
- Sem credenciais da API (chave, perfil do `ant auth login` ou federação), o texto sai pelos templates determinísticos: mesma seed e mesma data
  geram o mesmo relatório.
- O modelo da API fica numa variável de ambiente (`ADS_BRIEF_MODEL`, padrão `claude-opus-5-5`).
  Nenhum nome de modelo fica fixo no código fora desse padrão. Outras: `ADS_BRIEF_EFFORT`,
  `ADS_BRIEF_MAX_TOOL_CALLS`, `ADS_BRIEF_REFUSAL_FALLBACK` (ver `.env.example`).
- Cenários do demo em `demo/scenarios.py`; a data final é sempre um domingo.
- O DuckDB roda com 1 thread para que somas de float (e o arredondamento exibido) sejam iguais
  em toda execução.

## Comandos

```
pip install -e ".[dev]"
ads-brief demo [--writer auto|agent|template] [--end-date AAAA-MM-DD] [--scenario ...]
ads-brief report --duckdb banco.duckdb [--week-ending AAAA-MM-DD]
ads-brief check-contract --duckdb banco.duckdb
ads-brief eval --writer template|agent [--compare] [--seeds N] [--seed-start 42]
pytest && ruff check src tests && ruff format --check src tests
```

Se mudar o texto do template ou dos renderizadores, regenere o exemplo (o teste
`test_committed_example_is_up_to_date` falha até lá):
`ads-brief demo --end-date 2026-12-13 --generated-at 2026-12-14T08:00 --writer template --out examples`

## Convenções

- Código, nomes de arquivos, funções, variáveis e colunas em inglês.
- README, relatório, prompts de redação e textos dos templates em português.
- Os testes não acessam a rede. O cliente da Anthropic é injetado e substituído por um falso nos
  testes. O CI (push/PR) nunca chama a API. A única exceção é `agent-eval.yml`, que só roda
  quando uma pessoa dispara (`workflow_dispatch`) e autentica por federação de identidade
  (OIDC do GitHub, sem chave guardada; ids em variáveis do repositório);
  `tests/test_workflows.py` garante isso.
- Nenhum segredo no repositório. `.env` fica no `.gitignore`; só existe `.env.example`.
- Clones de outros repositórios ficam em `.external/` (ignorada pelo git), só para leitura.
  Nada deste projeto importa código de lá.

## Definição de pronto

- Um único comando gera o relatório da última semana do demo (Markdown e HTML).
- Os testes passam no CI.
- O README explica como rodar e traz um relatório de exemplo.

## Fora do escopo por enquanto

- Envio por e-mail ou Slack.
- Dashboards.
- Dados reais de clientes.

## Referência: dados do Framework-Meta-Ads

Lido do clone em `.external/Framework-Meta-Ads` (commit `cf53ff4`).

**`fct_campaign_daily`** (dbt, materializada como tabela): uma linha por
`event_date × channel × account_id × campaign_id × campaign_name`.

| coluna | tipo | observação |
|---|---|---|
| `event_date` | date | |
| `channel` | string | `google` ou `meta` |
| `account_id`, `campaign_id`, `campaign_name` | string | se a campanha for renomeada, ela aparece com dois nomes; agrupe por `campaign_id` |
| `impressions`, `clicks` | int64 | |
| `spend`, `conversions`, `conversion_value` | float | `conversions` pode ser fracionária |
| `cpc`, `ctr`, `cpm`, `cpa`, `roas` | float | razões diárias, NULL quando o denominador é 0; não use para semanas |

**`fct_conversion_reconciliation`**: uma linha por `event_date × channel` (`google`, `meta` ou
`unknown`), com `platform_conversions`, `server_conversions`, `platform_value`, `server_value` e
`server_capture_rate = server_conversions / platform_conversions`. No demo, os eventos
server-side só cobrem os últimos 30 dias (cerca de 78% das conversões da plataforma). Fora dessa
janela, `server_conversions` é 0 e a taxa não tem significado.

**`dim_campaign`**: uma linha por campanha, com o nome mais recente e a janela de atividade.

**Demo do framework** (`ads-demo`): gera 12 meses de dados sintéticos até ontem (`date.today()`),
com seed 42, 4 campanhas Google e 3 Meta, 2 anúncios cada. Carrega `raw_*` num DuckDB, gera os
eventos server-side e roda `dbt build`.
