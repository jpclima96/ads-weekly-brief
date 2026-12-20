"""The agent loop against a scripted client: no network, real SDK message types."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import anthropic
import httpx2
import pytest

from ads_weekly_brief.agent.loop import AnthropicMessages, BriefAgent, describe_stop
from ads_weekly_brief.config import Settings, Thresholds, load_settings
from ads_weekly_brief.template_writer import TemplateWriter
from ads_weekly_brief.tools import Toolbox
from ads_weekly_brief.warehouse import Warehouse
from fakes import ScriptedClient, last_tool_results, message, text, tool_use


@pytest.fixture
def toolbox(demo_db):
    with Warehouse(demo_db) as wh:
        yield Toolbox(wh, Thresholds())


def good_report(toolbox: Toolbox) -> dict[str, Any]:
    """A report that passes validation, built from facts the tools registered."""
    return TemplateWriter(toolbox).write().to_dict()


def bad_report(toolbox: Toolbox) -> dict[str, Any]:
    report = good_report(toolbox)
    report["summary"][0] = "O gasto total foi de R$ 999.999 na semana."
    return report


def submit(builder, toolbox):
    return lambda messages: message(tool_use("submit_report", builder(toolbox)))


def run(toolbox, steps, settings: Settings | None = None):
    client = ScriptedClient(steps)
    result = BriefAgent(client, toolbox, settings or Settings()).run()
    return result, client


def test_happy_path(toolbox):
    steps = [
        message(text("Vou olhar a semana."), tool_use("get_week_overview"), tool_use("get_alerts")),
        submit(good_report, toolbox),
    ]
    result, client = run(toolbox, steps)
    assert result.ok and result.stop == "submitted"
    assert (result.submit_attempts, result.tool_calls, result.turns) == (1, 2, 2)
    assert result.usage == {"input_tokens": 200, "output_tokens": 40}

    first = client.requests[0]
    assert "nunca calcula" in first["system"].lower() or "fatos" in first["system"]
    assert "07/12/2026" in first["messages"][0]["content"]
    assert {t["name"] for t in first["tools"]} >= {"submit_report", "get_alerts"}

    results = last_tool_results(client.requests[1]["messages"])
    assert [r["type"] for r in results] == ["tool_result", "tool_result"]
    calls = [b for b in steps[0].content if b.type == "tool_use"]
    assert [r["tool_use_id"] for r in results] == [c.id for c in calls]
    payload = json.loads(results[1]["content"])
    assert payload["alerts"]  # facts as {id, value}
    # The assistant turn is appended unchanged (thinking blocks would be kept as-is).
    assert client.requests[1]["messages"][1]["content"] == steps[0].content


def test_invalid_then_valid(toolbox):
    steps = [submit(bad_report, toolbox), submit(good_report, toolbox)]
    result, client = run(toolbox, steps)
    assert result.ok and result.submit_attempts == 2
    feedback = last_tool_results(client.requests[1]["messages"])[0]
    assert feedback["is_error"] is True
    assert "R$ 999.999" in feedback["content"]
    assert "última tentativa" in feedback["content"]
    assert [len(a) > 0 for a in result.attempt_issues] == [True, False]
    assert {i.kind for i in result.attempt_issues[0]} == {"invented_number"}


def test_two_invalid_submissions_give_up(toolbox):
    result, _ = run(toolbox, [submit(bad_report, toolbox), submit(bad_report, toolbox)])
    assert not result.ok
    assert result.stop == "validation_failed"
    assert result.issues
    assert "duas vezes" in describe_stop(result)


def test_malformed_submission_is_a_validation_error(toolbox):
    steps = [
        message(tool_use("submit_report", {"summary": "não é lista"})),
        submit(good_report, toolbox),
    ]
    result, client = run(toolbox, steps)
    assert result.ok
    assert "lista" in last_tool_results(client.requests[1]["messages"])[0]["content"]
    assert result.attempt_issues[0][0].kind == "format"


def test_api_error_stops_the_loop(toolbox):
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://example.test"))
    result, _ = run(toolbox, [error])
    assert result.stop == "api_error" and not result.ok
    assert "APIConnectionError" in result.error


def test_no_submit_gets_one_nudge(toolbox):
    steps = [message(text("Pronto, terminei.")), message(text("Ainda acho que terminei."))]
    result, client = run(toolbox, steps)
    assert result.stop == "no_submit"
    assert "submit_report" in client.requests[1]["messages"][-1]["content"]


def test_nudge_can_recover(toolbox):
    steps = [message(text("Pronto.")), submit(good_report, toolbox)]
    result, _ = run(toolbox, steps)
    assert result.ok


def test_refusal_and_max_tokens(toolbox):
    result, _ = run(toolbox, [message(text(""), stop_reason="refusal")])
    assert result.stop == "refusal"
    result, _ = run(toolbox, [message(text("..."), stop_reason="max_tokens")])
    assert result.stop == "max_tokens"


def test_tool_budget(toolbox):
    steps = [
        message(tool_use("get_week_overview"), tool_use("get_alerts")),
        submit(good_report, toolbox),
    ]
    result, client = run(toolbox, steps, Settings(max_tool_calls=1))
    assert result.ok and result.tool_calls == 1
    results = last_tool_results(client.requests[1]["messages"])
    assert "is_error" not in results[0]
    assert results[1]["is_error"] is True and "Limite" in results[1]["content"]


def test_bad_tool_input_is_reported_to_the_model(toolbox):
    steps = [
        message(tool_use("rank_campaigns", {"metric": "lucro", "direction": "up"})),
        submit(good_report, toolbox),
    ]
    result, client = run(toolbox, steps)
    assert result.ok
    error = last_tool_results(client.requests[1]["messages"])[0]
    assert error["is_error"] is True and "Métrica inválida" in error["content"]


def test_max_turns(toolbox):
    steps = [message(tool_use("get_alerts")) for _ in range(3)]
    result, _ = run(toolbox, steps, Settings(max_turns=3))
    assert result.stop == "max_turns"


class _RecordingSDK:
    """Imitates client.beta.messages.stream(...) as a context manager."""

    def __init__(self):
        self.kwargs: dict[str, Any] = {}
        self.beta = self
        self.messages = self
        self.closed = False

    def stream(self, **kwargs):
        self.kwargs = kwargs
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False

    def get_final_message(self):
        return message(text("ok"))


def test_real_client_request_shape():
    sdk = _RecordingSDK()
    settings = load_settings({"ADS_BRIEF_MODEL": "modelo-x", "ADS_BRIEF_EFFORT": "medium"})
    response = AnthropicMessages(settings, client=sdk).create(system="s", tools=[], messages=[])
    assert response.content[0].text == "ok" and sdk.closed
    kw = sdk.kwargs
    assert kw["model"] == "modelo-x"
    assert kw["output_config"] == {"effort": "medium"}
    assert kw["cache_control"] == {"type": "ephemeral"}
    assert kw["fallbacks"] == "default" and kw["betas"]
    assert "temperature" not in kw and "tool_choice" not in kw and "thinking" not in kw

    no_fallback = replace(settings, refusal_fallback=False)
    AnthropicMessages(no_fallback, client=sdk).create(system="s", tools=[], messages=[])
    assert "fallbacks" not in sdk.kwargs and "betas" not in sdk.kwargs


def test_settings_from_env():
    s = load_settings({})
    assert s.model == "claude-opus-5-5" and not s.has_credentials
    assert load_settings({"ANTHROPIC_API_KEY": "x"}).has_credentials
    assert not load_settings({"ANTHROPIC_API_KEY": " "}).has_credentials
    federation = {
        "ANTHROPIC_FEDERATION_RULE_ID": "fdrl_x",
        "ANTHROPIC_ORGANIZATION_ID": "org",
        "ANTHROPIC_IDENTITY_TOKEN_FILE": "/tmp/jwt",
    }
    assert load_settings(federation).has_credentials
    assert not load_settings({**federation, "ANTHROPIC_IDENTITY_TOKEN_FILE": ""}).has_credentials


def test_settings_detect_ant_auth_login_profile(tmp_path):
    """`ant auth login` saves a profile on disk; the SDK reads it, so it counts."""
    assert not load_settings({"ANTHROPIC_CONFIG_DIR": str(tmp_path)}).has_credentials
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "default.json").write_text("{}")
    assert load_settings({"ANTHROPIC_CONFIG_DIR": str(tmp_path)}).has_credentials
    home = tmp_path / "home"
    (home / ".config" / "anthropic").mkdir(parents=True)
    assert not load_settings({"HOME": str(home)}).has_credentials
    (home / ".config" / "anthropic" / "active_config").write_text("work")
    assert load_settings({"HOME": str(home)}).has_credentials
    assert not load_settings({"ADS_BRIEF_REFUSAL_FALLBACK": "0"}).refusal_fallback
    with pytest.raises(ValueError):
        load_settings({"ADS_BRIEF_EFFORT": "turbo"})
