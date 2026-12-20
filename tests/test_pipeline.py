"""generate_brief end to end with the agent (fake client) and the fallbacks."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from ads_weekly_brief import pipeline
from ads_weekly_brief.pipeline import generate_brief
from ads_weekly_brief.template_writer import TemplateWriter
from fakes import ScriptedClient, message, tool_use

FIXED = datetime(2026, 12, 14, 8, 0)


@pytest.fixture
def captured(monkeypatch):
    """Expose the Toolbox the pipeline creates, so the fake model can cite real fact ids."""
    holder = {}

    class Capturing(pipeline.Toolbox):
        def __post_init__(self):
            super().__post_init__()
            holder["toolbox"] = self

    monkeypatch.setattr(pipeline, "Toolbox", Capturing)
    return holder


def _report(holder, broken=False):
    def step(messages):
        report = TemplateWriter(holder["toolbox"]).write().to_dict()
        report["summary"][0] = "Semana marcada pelo alerta da Meta [F1]."
        if broken:
            report["summary"][0] = "O gasto foi de R$ 123.456."
        return message(tool_use("submit_report", report))

    return step


def test_agent_writer(demo_db, captured, tmp_path):
    client = ScriptedClient([message(tool_use("get_alerts")), _report(captured)])
    result = generate_brief(demo_db, tmp_path, client=client, generated_at=FIXED)
    assert result.writer == "agent"
    assert result.report.summary[0] == "Semana marcada pelo alerta da Meta [F1]."
    # The footer names the model that answered (the fake's), not only the one requested.
    assert "IA" in result.markdown and "fake-model" in result.markdown
    trace = json.loads((tmp_path / "trace.json").read_text())
    assert trace["model"] == "fake-model" and trace["requested_model"] == "claude-opus-5-5"
    assert trace["agent"]["stop"] == "submitted"
    assert trace["tool_calls"][0]["name"] == "get_alerts"
    assert {p.name for p in tmp_path.iterdir()} == {
        "relatorio.md",
        "relatorio.html",
        "facts.json",
        "trace.json",
    }


def test_agent_fails_twice_template_takes_over(demo_db, captured):
    client = ScriptedClient([_report(captured, broken=True), _report(captured, broken=True)])
    result = generate_brief(demo_db, client=client, generated_at=FIXED)
    assert result.writer == "template_fallback"
    assert "R$ 123.456" not in result.markdown
    assert "falhou na validação duas vezes" in result.markdown
    assert result.trace["agent"]["submit_attempts"] == 2
    kinds = [{i["kind"] for i in a} for a in result.trace["agent"]["attempt_issues"]]
    assert kinds == [{"invented_number"}, {"invented_number"}]


def test_unexpected_client_error_falls_back(demo_db):
    client = ScriptedClient([RuntimeError("boom")])
    result = generate_brief(demo_db, client=client, generated_at=FIXED)
    assert result.writer == "template_fallback"
    assert "boom" in result.trace["agent"]["error"]


def test_auto_without_key_uses_template(demo_db):
    result = generate_brief(demo_db, generated_at=FIXED)
    assert result.writer == "template"
    assert result.agent is None


def test_same_inputs_same_report(demo_db):
    a = generate_brief(demo_db, writer="template", generated_at=FIXED)
    b = generate_brief(demo_db, writer="template", generated_at=FIXED)
    assert a.markdown == b.markdown and a.html == b.html


def test_facts_json_is_the_audit_trail(demo_db):
    result = generate_brief(demo_db, writer="template", generated_at=FIXED)
    by_id = {f["id"]: f for f in result.facts}
    for fact in result.context.cited_facts():
        entry = by_id[fact.id]
        assert entry["display"] == fact.display
        # Every number is a query result, or an alert threshold passed to the query.
        assert entry["source"].endswith(".sql") or entry["source"].startswith("config")


def test_invalid_writer(demo_db):
    with pytest.raises(ValueError):
        generate_brief(demo_db, writer="gpt")
