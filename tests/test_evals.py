import json

from ads_weekly_brief import pipeline
from ads_weekly_brief.config import Settings
from ads_weekly_brief.evals import run_suite
from fakes import ScriptedClient, message, tool_use


def test_template_baseline(tmp_path):
    run_dir = run_suite("template", seeds=1, scenarios=["default", "none"], out_dir=tmp_path)
    data = json.loads((run_dir / "results.json").read_text())
    summary = data["summary"]
    assert summary["cases"] == 2
    assert summary["detection_rate"] == 1.0
    assert summary["fallback_rate"] == 0.0
    assert set(summary["per_effect"]) == {
        "cpc_spike",
        "conversion_drop",
        "budget_boost",
        "tracking_gap",
    }
    # The template never puts the budget boost in the summary or alerts: room for the agent.
    assert summary["per_effect"]["budget_boost"]["highlighted"] == 0
    assert "Avaliação do redator: template" in (run_dir / "resumo.md").read_text()


def test_agent_with_scripted_client(tmp_path, monkeypatch):
    holder = {}

    class Capturing(pipeline.Toolbox):
        def __post_init__(self):
            super().__post_init__()
            holder["toolbox"] = self

    monkeypatch.setattr(pipeline, "Toolbox", Capturing)

    def submit_alerts_only(messages):
        from ads_weekly_brief.template_writer import TemplateWriter

        return message(
            tool_use("submit_report", TemplateWriter(holder["toolbox"]).write().to_dict())
        )

    def client():
        return ScriptedClient(
            [message(tool_use("check_conversion_reconciliation")), submit_alerts_only]
        )

    run_dir = run_suite(
        "agent",
        seeds=1,
        scenarios=["tracking_gap"],
        out_dir=tmp_path,
        settings=Settings(),
        client_factory=client,
    )
    case = json.loads((run_dir / "results.json").read_text())["cases"][0]
    assert case["writer"] == "agent"
    assert case["first_try_valid"] is True
    assert case["tool_calls"] == 1
    assert case["input_tokens"] == 200
    assert case["effects"][0]["detected"] and case["effects"][0]["diagnosed"]
