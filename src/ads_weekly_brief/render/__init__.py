"""Render a validated Report to Markdown and HTML (same content, two formats)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from jinja2 import Environment, PackageLoader
from markupsafe import Markup, escape

from ads_weekly_brief.facts import CHANNEL_LABELS, Fact, FactRegistry, format_date
from ads_weekly_brief.report import Report
from ads_weekly_brief.tools import ToolCall
from ads_weekly_brief.validator import CITATION

TOOL_LABELS = {
    "get_week_overview": "visão geral da semana",
    "rank_campaigns": "ranking de campanhas",
    "get_funnel_breakdown": "decomposição do funil",
    "get_daily_series": "série diária",
    "check_conversion_reconciliation": "reconciliação de conversões",
    "check_data_quality": "qualidade dos dados",
    "get_alerts": "alertas",
}

WRITER_LABELS = {
    "agent": "agente de IA (texto validado)",
    "template": "template determinístico",
    "template_fallback": "template determinístico (o texto do agente não passou na validação)",
}


@dataclass
class BriefContext:
    report: Report
    registry: FactRegistry
    period: dict[str, Any]
    writer: str  # agent | template | template_fallback
    generated_at: datetime
    model: str | None = None
    submit_attempts: int = 0
    fallback_reason: str | None = None
    calls: list[ToolCall] = field(default_factory=list)

    def cited_facts(self) -> list[Fact]:
        seen: dict[str, Fact] = {}
        for _, text in self.report.texts():
            for fact_id in CITATION.findall(text):
                fact = self.registry.get(fact_id)
                if fact and fact_id not in seen:
                    seen[fact_id] = fact
        return list(seen.values())

    def steps(self) -> list[str]:
        out = []
        for call in self.calls:
            args = ", ".join(f"{k}={v}" for k, v in call.arguments.items() if v is not None)
            label = TOOL_LABELS.get(call.name, call.name)
            text = f"{label}" + (f" ({args})" if args else "")
            if call.error:
                text += " — erro de entrada, corrigido pelo agente"
            out.append(text)
        return out


def _campaign(registry: FactRegistry, campaign_id: str) -> str:
    entity = registry.entities.get(campaign_id, {})
    channel = CHANNEL_LABELS.get(entity.get("channel", ""), entity.get("channel", ""))
    return f"{entity.get('name', campaign_id)} ({channel})" if channel else campaign_id


def _md_escape(text: str) -> str:
    # "$" could open LaTeX math on GitHub; "\$" renders as "$" in CommonMark.
    return text.replace("$", r"\$")


def _md_cite(text: str) -> str:
    return CITATION.sub(lambda m: f"[^{m.group(1)}]", _md_escape(text))


def _html_cite(registry: FactRegistry):
    def cite(text: str) -> Markup:
        out = []
        last = 0
        for m in CITATION.finditer(text):
            out.append(escape(text[last : m.start()]))
            fact = registry.get(m.group(1))
            title = f"{fact.label}: {fact.display}" if fact else m.group(1)
            out.append(
                Markup('<sup class="cite"><a href="#{0}" title="{1}">{0}</a></sup>').format(
                    m.group(1), title
                )
            )
            last = m.end()
        out.append(escape(text[last:]))
        return Markup("").join(out)

    return cite


def _env(registry: FactRegistry) -> Environment:
    env = Environment(
        loader=PackageLoader("ads_weekly_brief", "render"),
        autoescape=lambda name: bool(name) and name.endswith(".html.j2"),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["md"] = _md_cite
    env.filters["md_escape"] = _md_escape
    env.filters["cite"] = _html_cite(registry)
    env.filters["campaign"] = lambda cid: _campaign(registry, cid)
    env.filters["channel"] = lambda ch: CHANNEL_LABELS.get(ch, ch)
    env.filters["date"] = format_date
    return env


def _vars(ctx: BriefContext) -> dict[str, Any]:
    return {
        "r": ctx.report,
        "ctx": ctx,
        "period": ctx.period,
        "facts": ctx.cited_facts(),
        "steps": ctx.steps(),
        "writer_label": WRITER_LABELS.get(ctx.writer, ctx.writer),
        "generated": ctx.generated_at.strftime("%d/%m/%Y %H:%M"),
    }


def render_markdown(ctx: BriefContext) -> str:
    text = _env(ctx.registry).get_template("report.md.j2").render(**_vars(ctx))
    return re.sub(r"\n{3,}", "\n\n", text)


def render_html(ctx: BriefContext) -> str:
    return _env(ctx.registry).get_template("report.html.j2").render(**_vars(ctx))
