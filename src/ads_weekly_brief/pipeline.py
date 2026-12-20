"""End-to-end: database -> toolbox -> agent (or template) -> validator -> Markdown/HTML."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ads_weekly_brief.agent.loop import AgentResult, AnthropicMessages, BriefAgent, describe_stop
from ads_weekly_brief.config import Settings, load_settings
from ads_weekly_brief.render import BriefContext, render_html, render_markdown
from ads_weekly_brief.report import Report
from ads_weekly_brief.template_writer import TemplateWriter
from ads_weekly_brief.tools import Toolbox
from ads_weekly_brief.validator import format_issues, validate_report
from ads_weekly_brief.warehouse import Warehouse

WRITERS = ("auto", "agent", "template")


@dataclass
class BriefResult:
    report: Report
    writer: str  # agent | template | template_fallback
    context: BriefContext
    markdown: str
    html: str
    facts: list[dict[str, Any]]
    trace: dict[str, Any]
    agent: AgentResult | None = None
    out_dir: Path | None = None


def resolve_writer(writer: str, settings: Settings, client: Any) -> str:
    if writer not in WRITERS:
        raise ValueError(f"writer inválido: {writer!r} (use {', '.join(WRITERS)})")
    if writer == "auto":
        return "agent" if (settings.has_credentials or client is not None) else "template"
    return writer


def _model_used(
    mode: str, final_writer: str, settings: Settings, agent_result: AgentResult | None
) -> str | None:
    if mode != "agent":
        return None
    if final_writer == "agent" and agent_result is not None and agent_result.served_model:
        return agent_result.served_model
    return settings.model


def generate_brief(
    db_path: str | Path,
    out_dir: str | Path | None = None,
    settings: Settings | None = None,
    writer: str = "auto",
    week_ending: date | None = None,
    client: Any = None,
    generated_at: datetime | None = None,
) -> BriefResult:
    """Generate the weekly brief. `client` (a MessagesClient) is injectable for tests."""
    settings = settings or load_settings()
    mode = resolve_writer(writer, settings, client)
    generated_at = generated_at or datetime.now().replace(microsecond=0)

    with Warehouse(db_path) as warehouse:
        toolbox = Toolbox(warehouse, settings.thresholds, week_ending)
        agent_result: AgentResult | None = None
        report: Report | None = None
        final_writer = "template"
        fallback_reason: str | None = None

        if mode == "agent":
            try:
                messages_client = client or AnthropicMessages(settings)
                agent_result = BriefAgent(messages_client, toolbox, settings).run()
            except Exception as exc:  # the report must come out even if the API setup fails
                agent_result = AgentResult(report=None, stop="api_error", error=repr(exc))
            if agent_result.ok:
                report, final_writer = agent_result.report, "agent"
            else:
                final_writer = "template_fallback"
                fallback_reason = describe_stop(agent_result)

        if report is None:
            report = TemplateWriter(toolbox).write()
            issues = validate_report(
                report, toolbox.registry, toolbox.triggered_alerts(), toolbox.channels()
            )
            if issues:  # a template that fails validation is a bug, never shipped
                raise RuntimeError("Template inválido:\n" + format_issues(issues))

        context = BriefContext(
            report=report,
            registry=toolbox.registry,
            period=toolbox.period,
            writer=final_writer,
            generated_at=generated_at,
            # The footer names the model that wrote: with the refusal fallback it may differ
            # from the one requested.
            model=_model_used(mode, final_writer, settings, agent_result),
            submit_attempts=agent_result.submit_attempts if agent_result else 0,
            fallback_reason=fallback_reason,
            calls=list(toolbox.calls),
        )
        facts = toolbox.registry.to_json()
        trace = {
            "writer": final_writer,
            "requested_writer": writer,
            "model": context.model,
            "requested_model": settings.model if mode == "agent" else None,
            "effort": settings.effort if mode == "agent" else None,
            "generated_at": generated_at.isoformat(),
            "period": {k: v.isoformat() for k, v in toolbox.period.items()},
            "tool_calls": [
                {"name": c.name, "arguments": c.arguments, "facts": c.fact_ids, "error": c.error}
                for c in toolbox.calls
            ],
            "alerts": [
                {"type": a.alert_type, "channel": a.channel, "campaign_id": a.campaign_id}
                for a in toolbox.triggered_alerts()
            ],
            "agent": None
            if agent_result is None
            else {
                "stop": agent_result.stop,
                "submit_attempts": agent_result.submit_attempts,
                "tool_calls": agent_result.tool_calls,
                "turns": agent_result.turns,
                "usage": agent_result.usage,
                "issues": [str(i) for i in agent_result.issues],
                "attempt_issues": [
                    [{"kind": i.kind, "section": i.section, "message": i.message} for i in attempt]
                    for attempt in agent_result.attempt_issues
                ],
                "error": agent_result.error,
                "transcript": agent_result.transcript,
            },
            "report": report.to_dict(),
        }
        result = BriefResult(
            report=report,
            writer=final_writer,
            context=context,
            markdown=render_markdown(context),
            html=render_html(context),
            facts=facts,
            trace=trace,
            agent=agent_result,
        )

    if out_dir is not None:
        result.out_dir = write_outputs(result, Path(out_dir))
    return result


def write_outputs(result: BriefResult, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "relatorio.md").write_text(result.markdown, encoding="utf-8")
    (out_dir / "relatorio.html").write_text(result.html, encoding="utf-8")
    dump = {"ensure_ascii": False, "indent": 2, "default": str}
    (out_dir / "facts.json").write_text(json.dumps(result.facts, **dump), encoding="utf-8")
    (out_dir / "trace.json").write_text(json.dumps(result.trace, **dump), encoding="utf-8")
    return out_dir


def week_folder(period: dict[str, date]) -> str:
    return f"{period['current_start'].isoformat()}_a_{period['current_end'].isoformat()}"
