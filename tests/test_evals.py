import json

import pytest

from ads_weekly_brief import evals, pipeline
from ads_weekly_brief.config import Settings
from ads_weekly_brief.evals import run_suite
from ads_weekly_brief.template_writer import TemplateWriter
from fakes import ScriptedClient, message, tool_use


def test_template_baseline(tmp_path):
    run_dir = run_suite("template", seeds=1, scenarios=["default", "none"], out_dir=tmp_path)
    data = json.loads((run_dir / "results.json").read_text())
    summary = data["summary"]
    assert summary["cases"] == 2
    assert summary["detection_rate"] == 1.0
    assert summary["fallback_rate"] == 0.0
    assert summary["spurious_highlights"] == 0
    assert set(summary["per_effect"]) == {
        "cpc_spike",
        "conversion_drop",
        "budget_boost",
        "tracking_gap",
    }
    # Every planted effect reaches the summary or the alerts; the budget boost through the
    # spend_spike alert (before it, no rule flagged a jump in spend).
    assert all(e["highlighted"] == 1 for e in summary["per_effect"].values())
    assert "Avaliação do redator: template" in (run_dir / "resumo.md").read_text()
    assert (run_dir / "cases" / "none-42" / "relatorio.md").exists()
    assert (run_dir / "cases" / "default-42" / "trace.json").exists()
    assert not (run_dir / "comparacao.md").exists()  # compare is for the agent only


def test_seed_start(tmp_path):
    run_dir = run_suite("template", seeds=2, scenarios=["none"], out_dir=tmp_path, seed_start=100)
    data = json.loads((run_dir / "results.json").read_text())
    assert data["seeds"] == [100, 101]
    assert {p.name for p in (run_dir / "cases").iterdir()} == {"none-100", "none-101"}


def test_invalid_arguments(tmp_path):
    with pytest.raises(ValueError):
        run_suite("template", seeds=1, scenarios=["nope"], out_dir=tmp_path)
    with pytest.raises(ValueError):
        run_suite("template", seeds=0, scenarios=["none"], out_dir=tmp_path)


@pytest.fixture
def captured(monkeypatch):
    holder = {}

    class Capturing(pipeline.Toolbox):
        def __post_init__(self):
            super().__post_init__()
            holder["toolbox"] = self

    monkeypatch.setattr(pipeline, "Toolbox", Capturing)
    return holder


def _template_report(holder):
    return TemplateWriter(holder["toolbox"]).write().to_dict()


def test_agent_with_scripted_client_and_comparison(tmp_path, captured):
    def submit(messages):
        return message(tool_use("submit_report", _template_report(captured)))

    def client():
        return ScriptedClient([message(tool_use("check_conversion_reconciliation")), submit])

    run_dir = run_suite(
        "agent",
        seeds=1,
        scenarios=["tracking_gap"],
        out_dir=tmp_path,
        settings=Settings(),
        client_factory=client,
        compare=True,
    )
    case = json.loads((run_dir / "results.json").read_text())["cases"][0]
    assert case["writer"] == "agent"
    assert case["first_try_valid"] is True
    assert case["tool_calls"] == 1
    assert case["input_tokens"] == 200
    assert case["effects"][0]["detected"] and case["effects"][0]["diagnosed"]

    comparison = (run_dir / "comparacao.md").read_text()
    assert "| métrica | agente | template |" in comparison
    assert "| efeitos detectados | 100% | 100% |" in comparison
    assert (run_dir / "cases-template" / "tracking_gap-42" / "relatorio.md").exists()
    template = json.loads((run_dir / "results-template.json").read_text())
    assert template["writer"] == "template" and template["summary"]["cases"] == 1


def test_real_client_is_shared_across_cases(tmp_path, captured, monkeypatch):
    # With federation, a second client would exchange the same identity token again
    # and be refused, so the run builds one real client for all cases.
    def submit(messages):
        return message(tool_use("submit_report", _template_report(captured)))

    built = []

    def fake_real_client(settings):
        built.append(settings)
        return ScriptedClient([submit, submit])

    monkeypatch.setattr(evals, "AnthropicMessages", fake_real_client)
    run_dir = run_suite("agent", seeds=2, scenarios=["none"], out_dir=tmp_path, settings=Settings())
    cases = json.loads((run_dir / "results.json").read_text())["cases"]
    assert len(built) == 1
    assert [c["writer"] for c in cases] == ["agent", "agent"]


def test_spurious_highlights_and_first_try_errors(tmp_path, captured):
    """In scenario 'none', a summary sentence about a campaign with no effect or alert is spurious."""

    def bad(messages):
        report = _template_report(captured)
        report["summary"][0] = "O gasto total foi de R$ 999.999."
        return message(tool_use("submit_report", report))

    def spurious(messages):
        tb = captured["toolbox"]
        report = _template_report(captured)
        alerted = {a.campaign_id for a in tb.triggered_alerts()}
        campaign = next(c for c in sorted(tb.registry.entities) if c not in alerted)
        tb.get_funnel_breakdown(campaign_id=campaign)
        fact = tb.registry.by_key(f"campaign:{campaign}|spend|current_value")
        report["summary"][2] = f"A campanha {campaign} gastou {fact.display} [{fact.id}]."
        return message(tool_use("submit_report", report))

    run_dir = run_suite(
        "agent",
        seeds=1,
        scenarios=["none"],
        out_dir=tmp_path,
        client_factory=lambda: ScriptedClient([bad, spurious]),
    )
    data = json.loads((run_dir / "results.json").read_text())
    case = data["cases"][0]
    assert case["writer"] == "agent" and case["submit_attempts"] == 2
    assert case["first_try_valid"] is False
    assert case["first_issue_kinds"] == {"invented_number": 1}
    assert len(case["spurious_highlights"]) == 1
    assert data["summary"]["spurious_highlights"] == 1
    resumo = (run_dir / "resumo.md").read_text()
    assert "número que não existe nos fatos | 1" in resumo


def test_campaign_driving_the_result_is_not_spurious(tmp_path, captured):
    """Sentence 2 explains the result: naming a campaign there is not a risk highlight."""

    def cites_top_mover(messages):
        tb = captured["toolbox"]
        report = _template_report(captured)
        top = tb.rank_campaigns("conversion_value", "up", limit=1)["campaigns"][0]
        campaign = top["campaign_id"]
        tb.get_funnel_breakdown(campaign_id=campaign)
        fact = tb.registry.by_key(f"campaign:{campaign}|spend|current_value")
        report["summary"][1] = f"A campanha {campaign} gastou {fact.display} [{fact.id}]."
        return message(tool_use("submit_report", report))

    run_dir = run_suite(
        "agent",
        seeds=1,
        scenarios=["none"],
        out_dir=tmp_path,
        client_factory=lambda: ScriptedClient([cites_top_mover]),
    )
    case = json.loads((run_dir / "results.json").read_text())["cases"][0]
    assert case["writer"] == "agent" and case["first_try_valid"] is True
    assert case["spurious_highlights"] == []


def test_campaign_named_without_citation_is_spurious(tmp_path, captured):
    """Naming a campaign as the point of attention counts even with no fact of it cited."""

    def names_campaign(messages):
        tb = captured["toolbox"]
        report = _template_report(captured)
        alerted = {a.campaign_id for a in tb.triggered_alerts()}
        campaign = next(c for c in sorted(tb.registry.entities) if c not in alerted)
        report["summary"][2] = f"O ponto de atenção é a campanha {campaign}."
        return message(tool_use("submit_report", report))

    run_dir = run_suite(
        "agent",
        seeds=1,
        scenarios=["none"],
        out_dir=tmp_path,
        client_factory=lambda: ScriptedClient([names_campaign]),
    )
    case = json.loads((run_dir / "results.json").read_text())["cases"][0]
    assert case["writer"] == "agent"
    assert len(case["spurious_highlights"]) == 1
