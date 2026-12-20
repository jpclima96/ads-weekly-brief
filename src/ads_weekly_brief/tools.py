"""The agent's tools. Each one runs .sql files and returns facts with ids.

The same Toolbox is used by the AI agent (through tool calls) and by the
deterministic template writer (through direct method calls), so both write
from exactly the same facts.
"""

from __future__ import annotations

import functools
import inspect
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from ads_weekly_brief.config import Thresholds
from ads_weekly_brief.facts import (
    CHANNEL_LABELS,
    Fact,
    FactRegistry,
    cell,
    format_date,
    format_delta,
    format_pct,
    format_value,
    metric_label,
    scope_label,
)
from ads_weekly_brief.warehouse import Warehouse, as_date

RANKABLE_METRICS = [
    "conversion_value",
    "conversions",
    "spend",
    "cpa",
    "roas",
    "ctr",
    "cpc",
    "cpm",
    "clicks",
    "impressions",
]
SERIES_METRICS = [*RANKABLE_METRICS, "cvr", "aov"]
CHANNELS = ["google", "meta"]


class ToolInputError(ValueError):
    """Invalid tool arguments; the message is returned to the agent so it can retry."""


@dataclass
class Alert:
    alert_type: str
    channel: str | None
    campaign_id: str | None
    campaign_name: str | None
    facts: dict[str, Fact]  # role -> fact (current, previous, delta, threshold...)
    flags: dict[str, bool] = field(default_factory=dict)  # rule results computed in SQL

    @property
    def fact_ids(self) -> list[str]:
        return [f.id for f in self.facts.values()]


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]
    fact_ids: list[str]
    error: str | None = None


def recorded(method: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Record every tool use (by the agent or the template) with the facts it produced."""
    signature = inspect.signature(method)

    @functools.wraps(method)
    def wrapper(self: Toolbox, *args: Any, **kwargs: Any) -> dict[str, Any]:
        bound = signature.bind(self, *args, **kwargs)
        bound.apply_defaults()
        arguments = {k: v for k, v in bound.arguments.items() if k != "self"}
        before = len(self.registry)
        try:
            result = method(self, *args, **kwargs)
        except ToolInputError as exc:
            self.calls.append(ToolCall(method.__name__, arguments, [], error=str(exc)))
            raise
        new_ids = [f.id for f in self.registry.all()[before:]]
        self.calls.append(ToolCall(method.__name__, arguments, new_ids))
        return result

    return wrapper


def _nullable(schema: dict[str, Any], description: str) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}], "description": description}


def _schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "get_week_overview",
        "description": (
            "Visão geral da semana: totais e por canal (Google Ads e Meta Ads), semana atual vs "
            "anterior, com gasto, conversões, receita, CPA, ROAS, CTR, CPC, CPM, cliques e "
            "impressões, e as variações absoluta e percentual. Chame primeiro, para saber onde "
            "estão as maiores mudanças antes de aprofundar."
        ),
        "input_schema": _schema({}),
    },
    {
        "name": "rank_campaigns",
        "description": (
            "Ranking de campanhas pela variação absoluta de uma métrica entre as duas semanas. "
            "direction='up' traz só as que subiram (maiores altas primeiro); 'down' só as que "
            "caíram. Use para descobrir quais campanhas explicam a mudança de um canal ou do "
            "total, e para montar as seções de campanhas que puxaram para cima e para baixo."
        ),
        "input_schema": _schema(
            {
                "metric": {"type": "string", "enum": RANKABLE_METRICS, "description": "Métrica."},
                "direction": {"type": "string", "enum": ["up", "down"]},
                "channel": _nullable(
                    {"type": "string", "enum": CHANNELS}, "Filtra por canal; null = todos."
                ),
                "limit": {"type": "integer", "description": "Quantas campanhas (1 a 10)."},
            }
        ),
    },
    {
        "name": "get_funnel_breakdown",
        "description": (
            "Decomposição do funil de um escopo (total, um canal ou uma campanha): impressões, "
            "CTR, cliques, CPC, gasto, taxa de conversão, conversões, ticket médio, receita, CPA "
            "e ROAS, com variações. Marca como is_main_driver o componente (impressões, CTR, CPC, "
            "taxa de conversão ou ticket médio) que mais mudou. Use para explicar POR QUE uma "
            "campanha ou canal mudou, antes de afirmar uma causa."
        ),
        "input_schema": _schema(
            {
                "channel": _nullable({"type": "string", "enum": CHANNELS}, "Canal ou null."),
                "campaign_id": _nullable(
                    {"type": "string"}, "Id da campanha (ex.: g-0002) ou null."
                ),
            }
        ),
    },
    {
        "name": "get_daily_series",
        "description": (
            "Valores diários de uma métrica nos 14 dias (semana anterior e atual), para o total, "
            "um canal ou uma campanha. Use para ver se uma mudança foi pontual ou começou num dia "
            "específico."
        ),
        "input_schema": _schema(
            {
                "metric": {"type": "string", "enum": SERIES_METRICS},
                "channel": _nullable({"type": "string", "enum": CHANNELS}, "Canal ou null."),
                "campaign_id": _nullable({"type": "string"}, "Id da campanha ou null."),
            }
        ),
    },
    {
        "name": "check_conversion_reconciliation",
        "description": (
            "Reconciliação de conversões por canal: conversões registradas pelo servidor "
            "(tracking server-side) vs reportadas pela plataforma, taxa de captura nas duas "
            "semanas e se ficou abaixo do limiar ou caiu demais. Use sempre: divergência aqui "
            "significa que os números da plataforma podem não ser confiáveis."
        ),
        "input_schema": _schema({}),
    },
    {
        "name": "check_data_quality",
        "description": (
            "Qualidade dos dados: dias com dados por canal em cada semana e campanhas que "
            "começaram, pararam ou gastaram sem converter. Use antes de concluir algo sobre "
            "quedas bruscas, que podem ser falta de dados."
        ),
        "input_schema": _schema({}),
    },
    {
        "name": "get_alerts",
        "description": (
            "Alertas disparados pelas regras em SQL (reconciliação, dados incompletos, CPA "
            "disparando, gasto em alta, gasto sem conversão). Todo alerta retornado aqui é "
            "obrigatório na seção de alertas do relatório, citando os seus fatos."
        ),
        "input_schema": _schema({}),
    },
]


@dataclass
class Toolbox:
    warehouse: Warehouse
    thresholds: Thresholds = field(default_factory=Thresholds)
    week_ending: date | None = None
    registry: FactRegistry = field(default_factory=FactRegistry)
    calls: list[ToolCall] = field(default_factory=list)

    def __post_init__(self) -> None:
        row = self.warehouse.query("periods", {"week_ending": self.week_ending})[0]
        self.period = {k: as_date(v) for k, v in row.items() if v is not None}
        if "current_end" not in self.period:
            raise ValueError("A tabela fct_campaign_daily está vazia.")
        self.params: dict[str, Any] = {
            "cur_start": self.period["current_start"],
            "cur_end": self.period["current_end"],
            "prev_start": self.period["previous_start"],
            "prev_end": self.period["previous_end"],
            "min_capture_rate": self.thresholds.min_capture_rate,
            "capture_drop": self.thresholds.capture_drop_pp,
            "cpa_increase": self.thresholds.cpa_increase_pct,
            "spend_increase": self.thresholds.spend_increase_pct,
            "min_spend": self.thresholds.min_spend_for_alert,
        }
        for name in ("prepare_metrics", "prepare_reconciliation", "prepare_coverage"):
            self.warehouse.execute(name, self.params)
        self.period_facts = {
            name: self.registry.add(
                key=f"period|{name}",
                label=label,
                value=self.period[name],
                display=format_date(self.period[name]),
                kind="date",
                source="periods.sql",
            )
            for name, label in (
                ("current_start", "início da semana atual"),
                ("current_end", "fim da semana atual"),
                ("previous_start", "início da semana anterior"),
                ("previous_end", "fim da semana anterior"),
            )
        }
        # Every campaign active in either week is a known entity (its name is text, not data).
        for r in self.warehouse.query("campaigns"):
            self.registry.add_entity(r["campaign_id"], r["campaign_name"], r["channel"])

    # ------------------------------------------------------------------ helpers

    def period_payload(self) -> dict[str, Any]:
        f = self.period_facts
        return {
            "current_week": {"start": cell(f["current_start"]), "end": cell(f["current_end"])},
            "previous_week": {"start": cell(f["previous_start"]), "end": cell(f["previous_end"])},
        }

    def _scope_key(self, channel: str | None, campaign_id: str | None) -> str:
        if campaign_id:
            return f"campaign:{campaign_id}"
        if channel:
            return f"channel:{channel}"
        return "total"

    def _metric_facts(self, row: dict[str, Any], source: str) -> dict[str, Fact | None]:
        """Register current, previous, delta and delta % of one metric row."""
        channel = row.get("channel")
        campaign_id = row.get("campaign_id")
        metric = row["metric"]
        if campaign_id:
            self.registry.add_entity(campaign_id, row.get("campaign_name"), channel)
        scope = scope_label(channel, row.get("campaign_name"))
        key = f"{self._scope_key(channel, campaign_id)}|{metric}"
        label = f"{metric_label(metric)} — {scope}"
        common = {"channel": channel, "campaign_id": campaign_id, "metric": metric}
        out: dict[str, Fact | None] = {}
        for field_name, kind, period, formatter, suffix in (
            ("current_value", "value", "current", format_value, "semana atual"),
            ("previous_value", "value", "previous", format_value, "semana anterior"),
            ("delta_abs", "delta_abs", None, format_delta, "variação absoluta"),
        ):
            value = row.get(field_name)
            out[field_name] = (
                None
                if value is None
                else self.registry.add(
                    key=f"{key}|{field_name}",
                    label=f"{label} — {suffix}",
                    value=value,
                    display=formatter(metric, value),
                    kind=kind,
                    source=source,
                    period=period,
                    **common,
                )
            )
        pct = row.get("delta_pct")
        out["delta_pct"] = (
            None
            if pct is None
            else self.registry.add(
                key=f"{key}|delta_pct",
                label=f"{label} — variação percentual",
                value=pct,
                display=format_pct(pct),
                kind="delta_pct",
                source=source,
                **common,
            )
        )
        return out

    def _metric_cells(self, row: dict[str, Any], source: str) -> dict[str, Any]:
        facts = self._metric_facts(row, source)
        return {
            "metric": row["metric"],
            "metric_label": metric_label(row["metric"]),
            "current": cell(facts["current_value"]),
            "previous": cell(facts["previous_value"]),
            "change": cell(facts["delta_abs"]),
            "change_pct": cell(facts["delta_pct"]),
        }

    def _threshold(self, name: str, metric: str, value: float, label: str, pct: bool) -> Fact:
        return self.registry.add(
            key=f"threshold|{name}",
            label=label,
            value=value,
            display=format_pct(value).lstrip("+") if pct else format_value(metric, value),
            kind="threshold",
            source="config (parâmetro do SQL)",
            metric=metric,
        )

    def _check_channel(self, channel: Any) -> str | None:
        if channel is None:
            return None
        if channel not in CHANNELS:
            raise ToolInputError(f"Canal inválido: {channel!r}. Use 'google', 'meta' ou null.")
        return channel

    def _check_campaign(self, campaign_id: Any) -> str | None:
        if campaign_id is None:
            return None
        if campaign_id not in self.registry.entities:
            known = ", ".join(sorted(self.registry.entities))
            raise ToolInputError(f"Campanha desconhecida: {campaign_id!r}. Ids válidos: {known}.")
        return campaign_id

    def _check_metric(self, metric: Any, allowed: list[str]) -> str:
        if metric not in allowed:
            raise ToolInputError(f"Métrica inválida: {metric!r}. Use uma de: {', '.join(allowed)}.")
        return metric

    # -------------------------------------------------------------------- tools

    @recorded
    def get_week_overview(self) -> dict[str, Any]:
        rows = self.warehouse.query("overview")
        scopes: dict[str, dict[str, Any]] = {}
        for row in rows:
            channel = None if row["scope"] == "total" else row["scope"]
            item = scopes.setdefault(
                row["scope"],
                {"scope": row["scope"], "label": scope_label(channel, None), "metrics": []},
            )
            item["metrics"].append(
                self._metric_cells({**row, "channel": channel, "campaign_id": None}, "overview.sql")
            )
        return {"period": self.period_payload(), "scopes": list(scopes.values())}

    @recorded
    def rank_campaigns(
        self, metric: str, direction: str, channel: str | None = None, limit: int = 3
    ) -> dict[str, Any]:
        metric = self._check_metric(metric, RANKABLE_METRICS)
        if direction not in ("up", "down"):
            raise ToolInputError("direction deve ser 'up' ou 'down'.")
        channel = self._check_channel(channel)
        if not isinstance(limit, int) or not 1 <= limit <= 10:
            raise ToolInputError("limit deve ser um inteiro de 1 a 10.")
        rows = self.warehouse.query(
            "rank_campaigns",
            {"metric": metric, "direction": direction, "channel": channel, "limit": limit},
        )
        return {
            "metric": metric,
            "direction": direction,
            "campaigns": [
                {
                    "campaign_id": r["campaign_id"],
                    "campaign_name": r["campaign_name"],
                    "channel": r["channel"],
                    **self._metric_cells(r, "rank_campaigns.sql"),
                }
                for r in rows
            ],
        }

    @recorded
    def get_funnel_breakdown(
        self, channel: str | None = None, campaign_id: str | None = None
    ) -> dict[str, Any]:
        channel = self._check_channel(channel)
        campaign_id = self._check_campaign(campaign_id)
        scope_type = "campaign" if campaign_id else ("channel" if channel else "total")
        rows = self.warehouse.query(
            "funnel", {"scope_type": scope_type, "channel": channel, "campaign_id": campaign_id}
        )
        if not rows:
            raise ToolInputError("Nenhum dado para esse escopo nas duas semanas.")
        first = rows[0]
        main = next((r["metric"] for r in rows if r["is_main_driver"]), None)
        return {
            "scope": scope_label(first.get("channel"), first.get("campaign_name")),
            "campaign_id": campaign_id,
            "channel": first.get("channel"),
            "main_driver": main,
            "main_driver_label": metric_label(main) if main else None,
            "metrics": [self._metric_cells(r, "funnel.sql") for r in rows],
        }

    @recorded
    def get_daily_series(
        self, metric: str, channel: str | None = None, campaign_id: str | None = None
    ) -> dict[str, Any]:
        metric = self._check_metric(metric, SERIES_METRICS)
        channel = self._check_channel(channel)
        campaign_id = self._check_campaign(campaign_id)
        rows = self.warehouse.query(
            "daily_series",
            {**self.params, "metric": metric, "channel": channel, "campaign_id": campaign_id},
        )
        name = self.registry.entities.get(campaign_id or "", {}).get("name")
        scope = scope_label(channel, name)
        key = self._scope_key(channel, campaign_id)
        days = []
        for r in rows:
            day = as_date(r["event_date"])
            day_fact = self.registry.add(
                key=f"day|{day.isoformat()}",
                label="data",
                value=day,
                display=format_date(day),
                kind="date",
                source="daily_series.sql",
            )
            value_fact = None
            if r["value"] is not None:
                value_fact = self.registry.add(
                    key=f"{key}|{metric}|day:{day.isoformat()}",
                    label=f"{metric_label(metric)} — {scope} — {format_date(day)}",
                    value=r["value"],
                    display=format_value(metric, r["value"]),
                    kind="value",
                    source="daily_series.sql",
                    channel=channel,
                    campaign_id=campaign_id,
                    metric=metric,
                    period=r["period"],
                )
            days.append({"date": cell(day_fact), "week": r["period"], "value": cell(value_fact)})
        return {
            "scope": scope,
            "metric": metric,
            "metric_label": metric_label(metric),
            "days": days,
        }

    def _reconciliation_facts(self, r: dict[str, Any]) -> dict[str, Fact | None]:
        channel = r["channel"]
        label = CHANNEL_LABELS.get(channel, channel)
        key = f"channel:{channel}"
        out: dict[str, Fact | None] = {}
        spec = (
            ("capture_current", "capture_rate", "value", "current", "semana atual"),
            ("capture_previous", "capture_rate", "value", "previous", "semana anterior"),
            ("capture_delta", "capture_rate", "delta_abs", None, "variação"),
            ("server_current", "server_conversions", "value", "current", "semana atual"),
            ("server_previous", "server_conversions", "value", "previous", "semana anterior"),
            ("platform_current", "platform_conversions", "value", "current", "semana atual"),
            ("platform_previous", "platform_conversions", "value", "previous", "semana anterior"),
        )
        for column, metric, kind, period, suffix in spec:
            value = r.get(column)
            if value is None:
                out[column] = None
                continue
            formatter = format_delta if kind == "delta_abs" else format_value
            out[column] = self.registry.add(
                key=f"{key}|{metric}|{column}",
                label=f"{metric_label(metric)} — {label} — {suffix}",
                value=value,
                display=formatter(metric, value),
                kind=kind,
                source="reconciliation.sql",
                channel=channel,
                metric=metric,
                period=period,
            )
        return out

    @recorded
    def check_conversion_reconciliation(self) -> dict[str, Any]:
        threshold = self._threshold(
            "min_capture_rate",
            "capture_rate",
            self.thresholds.min_capture_rate,
            "limiar mínimo de captura server-side",
            pct=False,
        )
        channels = []
        for r in self.warehouse.query("reconciliation"):
            f = self._reconciliation_facts(r)
            channels.append(
                {
                    "channel": r["channel"],
                    "capture_rate": {
                        "current": cell(f["capture_current"]),
                        "previous": cell(f["capture_previous"]),
                        "change": cell(f["capture_delta"]),
                    },
                    "server_conversions": {
                        "current": cell(f["server_current"]),
                        "previous": cell(f["server_previous"]),
                    },
                    "platform_conversions": {
                        "current": cell(f["platform_current"]),
                        "previous": cell(f["platform_previous"]),
                    },
                    "has_server_data_current_week": r["server_days_current"] > 0,
                    "below_threshold": r["is_low_capture"],
                    "dropped_more_than_allowed": r["is_capture_drop"],
                }
            )
        return {"min_capture_rate": cell(threshold), "channels": channels}

    def _count_fact(self, key: str, label: str, value: int, source: str, **scope: Any) -> Fact:
        return self.registry.add(
            key=key,
            label=label,
            value=value,
            display=format_value("days_with_data", value),
            kind="value",
            source=source,
            metric="days_with_data",
            **scope,
        )

    @recorded
    def check_data_quality(self) -> dict[str, Any]:
        coverage = []
        for r in self.warehouse.query("coverage"):
            ch = r["channel"]
            label = CHANNEL_LABELS.get(ch, ch)
            coverage.append(
                {
                    "channel": ch,
                    "days_current": cell(
                        self._count_fact(
                            f"channel:{ch}|days|current",
                            f"dias com dados — {label} — semana atual",
                            r["days_current"],
                            "coverage.sql",
                            channel=ch,
                            period="current",
                        )
                    ),
                    "days_previous": cell(
                        self._count_fact(
                            f"channel:{ch}|days|previous",
                            f"dias com dados — {label} — semana anterior",
                            r["days_previous"],
                            "coverage.sql",
                            channel=ch,
                            period="previous",
                        )
                    ),
                    "days_expected": cell(
                        self._count_fact(
                            "days|expected", "dias esperados por semana", 7, "coverage.sql"
                        )
                    ),
                    "incomplete": r["is_incomplete"],
                }
            )
        campaigns = []
        for r in self.warehouse.query("campaign_status", self.params):
            row = {**r, "metric": "spend", "current_value": r["spend_current"]}
            row["previous_value"] = r["spend_previous"]
            row["delta_abs"] = None
            row["delta_pct"] = None
            facts = self._metric_facts(row, "campaign_status.sql")
            campaigns.append(
                {
                    "campaign_id": r["campaign_id"],
                    "campaign_name": r["campaign_name"],
                    "channel": r["channel"],
                    "status": r["status"],
                    "spend_current": cell(facts["current_value"]),
                    "spend_previous": cell(facts["previous_value"]),
                }
            )
        return {"coverage": coverage, "campaign_status": campaigns}

    def triggered_alerts(self) -> list[Alert]:
        """Run alerts.sql and register the facts of each alert."""
        alerts: list[Alert] = []
        for r in self.warehouse.query("alerts", self.params):
            kind = r["alert_type"]
            facts: dict[str, Fact] = {}
            flags: dict[str, bool] = {}
            if kind == "reconciliation_gap":
                rec = next(
                    x
                    for x in self.warehouse.query("reconciliation")
                    if x["channel"] == r["channel"]
                )
                f = self._reconciliation_facts(rec)
                flags = {
                    "below_threshold": rec["is_low_capture"],
                    "dropped": rec["is_capture_drop"],
                }
                for role, column in (
                    ("current", "capture_current"),
                    ("previous", "capture_previous"),
                    ("change", "capture_delta"),
                ):
                    if f[column] is not None:
                        facts[role] = f[column]
                facts["threshold"] = self._threshold(
                    "min_capture_rate",
                    "capture_rate",
                    self.thresholds.min_capture_rate,
                    "limiar mínimo de captura server-side",
                    pct=False,
                )
            elif kind == "incomplete_data":
                ch = r["channel"]
                label = CHANNEL_LABELS.get(ch, ch)
                facts["current"] = self._count_fact(
                    f"channel:{ch}|days|current",
                    f"dias com dados — {label} — semana atual",
                    int(r["current_value"]),
                    "coverage.sql",
                    channel=ch,
                    period="current",
                )
                facts["previous"] = self._count_fact(
                    f"channel:{ch}|days|previous",
                    f"dias com dados — {label} — semana anterior",
                    int(r["previous_value"]),
                    "coverage.sql",
                    channel=ch,
                    period="previous",
                )
                facts["threshold"] = self._count_fact(
                    "days|expected", "dias esperados por semana", 7, "coverage.sql"
                )
            elif kind in ("cpa_spike", "spend_spike", "spend_without_conversions"):
                mf = self._metric_facts(r, "alerts.sql")
                for role, column in (
                    ("current", "current_value"),
                    ("previous", "previous_value"),
                    ("change", "delta_abs"),
                    ("change_pct", "delta_pct"),
                ):
                    if mf[column] is not None:
                        facts[role] = mf[column]
                if kind == "cpa_spike":
                    facts["threshold"] = self._threshold(
                        "cpa_increase_pct",
                        "cpa",
                        self.thresholds.cpa_increase_pct,
                        "limiar de alta do CPA",
                        pct=True,
                    )
                elif kind == "spend_spike":
                    facts["threshold"] = self._threshold(
                        "spend_increase_pct",
                        "spend",
                        self.thresholds.spend_increase_pct,
                        "limiar de alta do gasto",
                        pct=True,
                    )
                else:
                    facts["threshold"] = self._threshold(
                        "min_spend_for_alert",
                        "spend",
                        self.thresholds.min_spend_for_alert,
                        "gasto mínimo para alertas de campanha",
                        pct=False,
                    )
            alerts.append(
                Alert(kind, r["channel"], r["campaign_id"], r["campaign_name"], facts, flags)
            )
        return alerts

    def channels(self) -> list[str]:
        """Channels with data in the two weeks (each needs a section in the report)."""
        return [r["channel"] for r in self.warehouse.query("coverage")]

    @recorded
    def get_alerts(self) -> dict[str, Any]:
        return {
            "alerts": [
                {
                    "type": a.alert_type,
                    "channel": a.channel,
                    "campaign_id": a.campaign_id,
                    "campaign_name": a.campaign_name,
                    "facts": {role: cell(f) for role, f in a.facts.items()},
                }
                for a in self.triggered_alerts()
            ]
        }

    # ------------------------------------------------------------ dispatching

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Run a tool by name (used by the agent loop). Records the call for the trace."""
        handlers = {
            "get_week_overview": lambda a: self.get_week_overview(),
            "rank_campaigns": lambda a: self.rank_campaigns(
                a.get("metric"), a.get("direction"), a.get("channel"), a.get("limit", 3)
            ),
            "get_funnel_breakdown": lambda a: self.get_funnel_breakdown(
                a.get("channel"), a.get("campaign_id")
            ),
            "get_daily_series": lambda a: self.get_daily_series(
                a.get("metric"), a.get("channel"), a.get("campaign_id")
            ),
            "check_conversion_reconciliation": lambda a: self.check_conversion_reconciliation(),
            "check_data_quality": lambda a: self.check_data_quality(),
            "get_alerts": lambda a: self.get_alerts(),
        }
        if name not in handlers:
            error = f"Ferramenta desconhecida: {name!r}."
            self.calls.append(ToolCall(name, dict(arguments or {}), [], error=error))
            raise ToolInputError(error)
        return handlers[name](arguments or {})


def to_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)
