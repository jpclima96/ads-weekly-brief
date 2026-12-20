"""The agent: Claude investigates the week with SQL-backed tools and submits the report.

Manual tool-use loop (Messages API) because the loop itself enforces the project's
guardrails: a query budget, validation inside `submit_report` with exactly one
retry, a nudge when the model stops without submitting, and a full trace.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, Protocol

from ads_weekly_brief.config import Settings
from ads_weekly_brief.facts import format_date
from ads_weekly_brief.report import SUBMIT_REPORT_TOOL, Report, ReportFormatError, parse_report
from ads_weekly_brief.tools import TOOL_DEFINITIONS, Toolbox, ToolInputError, to_json
from ads_weekly_brief.validator import Issue, format_issues, validate_report

MAX_SUBMIT_ATTEMPTS = 2  # first submission + one regeneration, then template
REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"


def system_prompt() -> str:
    return resources.files("ads_weekly_brief.agent").joinpath("prompts/system.md").read_text()


def tool_definitions() -> list[dict[str, Any]]:
    return [{**tool, "strict": True} for tool in [*TOOL_DEFINITIONS, SUBMIT_REPORT_TOOL]]


class MessagesClient(Protocol):
    """What the loop needs from the API: one call that returns a Message."""

    def create(
        self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> Any: ...


class AnthropicMessages:
    """Real client: Anthropic SDK, model and effort from Settings."""

    def __init__(self, settings: Settings, client: Any = None):
        import anthropic

        self.settings = settings
        self.client = client or anthropic.Anthropic()

    def create(
        self, *, system: str, tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": self.settings.model,
            "max_tokens": self.settings.max_tokens,
            "system": system,
            "tools": tools,
            "messages": messages,
            "output_config": {"effort": self.settings.effort},
            # Caches the growing prefix (system + tools + history) across loop turns.
            "cache_control": {"type": "ephemeral"},
        }
        if self.settings.refusal_fallback:
            # On a policy refusal, the API retries the same request on a fallback model.
            kwargs["betas"] = [REFUSAL_FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        # Streaming: long thinking at high effort must not hit the HTTP timeout of a single
        # non-streaming request. get_final_message() returns the same message object.
        with self.client.beta.messages.stream(**kwargs) as stream:
            return stream.get_final_message()


@dataclass
class AgentResult:
    report: Report | None
    # submitted | validation_failed | refusal | max_tokens | no_submit | max_turns | api_error
    stop: str
    submit_attempts: int = 0
    tool_calls: int = 0
    turns: int = 0
    issues: list[Issue] = field(default_factory=list)
    attempt_issues: list[list[Issue]] = field(default_factory=list)  # one list per submit
    usage: dict[str, int] = field(default_factory=dict)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    # Model that answered the last turn; the server-side refusal fallback can switch it.
    served_model: str | None = None

    @property
    def ok(self) -> bool:
        return self.report is not None


def _dump(content: Any) -> Any:
    if isinstance(content, list):
        return [_dump(c) for c in content]
    if hasattr(content, "model_dump"):
        return content.model_dump(mode="json", exclude_none=True)
    return content


def _add_usage(total: dict[str, int], usage: Any) -> None:
    if usage is None:
        return
    for name in (
        "input_tokens",
        "output_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
    ):
        value = getattr(usage, name, None)
        if isinstance(value, int):
            total[name] = total.get(name, 0) + value


class BriefAgent:
    def __init__(self, client: MessagesClient, toolbox: Toolbox, settings: Settings):
        self.client = client
        self.toolbox = toolbox
        self.settings = settings

    def _kickoff(self) -> str:
        p = {k: f"{format_date(f.value)} [{f.id}]" for k, f in self.toolbox.period_facts.items()}
        channels = ", ".join(self.toolbox.channels())
        return (
            f"Investigue a semana de {p['current_start']} a {p['current_end']}, comparada com "
            f"{p['previous_start']} a {p['previous_end']}, e envie o relatório com submit_report. "
            f"Canais com dados: {channels}. Limite de consultas: {self.settings.max_tool_calls}."
        )

    def _validate(self, tool_input: dict[str, Any]) -> tuple[Report | None, list[Issue]]:
        try:
            report = parse_report(tool_input)
        except ReportFormatError as exc:
            return None, [Issue("formato", str(exc), "format")]
        issues = validate_report(
            report,
            self.toolbox.registry,
            self.toolbox.triggered_alerts(),
            self.toolbox.channels(),
        )
        return report, issues

    def run(self) -> AgentResult:
        import anthropic

        messages: list[dict[str, Any]] = [{"role": "user", "content": self._kickoff()}]
        result = AgentResult(report=None, stop="max_turns")
        tools = tool_definitions()
        system = system_prompt()
        nudged = False

        def finish(stop: str, report: Report | None = None) -> AgentResult:
            result.stop = stop
            result.report = report
            result.transcript = [
                {"role": m["role"], "content": _dump(m["content"])} for m in messages
            ]
            return result

        for _ in range(self.settings.max_turns):
            result.turns += 1
            try:
                response = self.client.create(system=system, tools=tools, messages=messages)
            except anthropic.APIError as exc:
                result.error = f"{type(exc).__name__}: {exc}"
                return finish("api_error")
            _add_usage(result.usage, getattr(response, "usage", None))
            served = getattr(response, "model", None)
            if isinstance(served, str) and served:
                result.served_model = served
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                return finish("refusal")
            if response.stop_reason == "max_tokens":
                return finish("max_tokens")

            tool_uses = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
            if not tool_uses:
                if nudged:
                    return finish("no_submit")
                nudged = True
                messages.append(
                    {
                        "role": "user",
                        "content": "Você ainda não enviou o relatório. Termine a investigação e "
                        "chame submit_report.",
                    }
                )
                continue

            tool_results: list[dict[str, Any]] = []
            for block in tool_uses:
                if block.name == "submit_report":
                    result.submit_attempts += 1
                    report, issues = self._validate(block.input)
                    result.issues = issues
                    result.attempt_issues.append(list(issues))
                    if report is not None and not issues:
                        return finish("submitted", report)
                    if result.submit_attempts >= MAX_SUBMIT_ATTEMPTS:
                        return finish("validation_failed")
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": format_issues(issues),
                            "is_error": True,
                        }
                    )
                    continue

                if result.tool_calls >= self.settings.max_tool_calls:
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": "Limite de consultas atingido. Envie o relatório com "
                            "submit_report usando os fatos que você já tem.",
                            "is_error": True,
                        }
                    )
                    continue

                result.tool_calls += 1
                try:
                    payload = self.toolbox.call(block.name, dict(block.input or {}))
                    content, is_error = to_json(payload), False
                except ToolInputError as exc:
                    content, is_error = f"Erro de entrada: {exc}", True
                item: dict[str, Any] = {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": content,
                }
                if is_error:
                    item["is_error"] = True
                tool_results.append(item)

            messages.append({"role": "user", "content": tool_results})

        return finish("max_turns")


def describe_stop(result: AgentResult) -> str:
    """Portuguese reason shown in the report when the template replaces the agent."""
    reasons = {
        "validation_failed": "o texto do agente falhou na validação duas vezes",
        "refusal": "o modelo recusou a tarefa",
        "max_tokens": "a resposta do modelo foi cortada pelo limite de tokens",
        "no_submit": "o agente encerrou sem enviar o relatório",
        "max_turns": "o agente atingiu o limite de turnos",
        "api_error": "erro ao chamar a API",
    }
    return reasons.get(result.stop, result.stop)


def transcript_json(result: AgentResult) -> str:
    return json.dumps(result.transcript, ensure_ascii=False, indent=2, default=str)
