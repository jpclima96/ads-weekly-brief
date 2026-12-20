import pytest

from ads_weekly_brief.config import Thresholds
from ads_weekly_brief.demo.scenarios import SCENARIOS
from ads_weekly_brief.template_writer import TemplateWriter
from ads_weekly_brief.tools import Toolbox
from ads_weekly_brief.validator import validate_report
from ads_weekly_brief.warehouse import Warehouse


def _write(db):
    with Warehouse(db) as wh:
        tb = Toolbox(wh, Thresholds())
        report = TemplateWriter(tb).write()
        issues = validate_report(report, tb.registry, tb.triggered_alerts(), tb.channels())
        return report, issues, len(tb.triggered_alerts())


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
@pytest.mark.parametrize("seed", [42, 43])
def test_template_always_passes_the_validator(demo_db_factory, scenario, seed):
    report, issues, _ = _write(demo_db_factory(scenario, seed))
    assert issues == []
    assert len(report.summary) == 3
    assert all(step.startswith("Sugestão:") for step in report.next_steps)


def test_template_is_deterministic(demo_db):
    first, _, _ = _write(demo_db)
    second, _, _ = _write(demo_db)
    assert first == second


def test_template_covers_the_planted_problems(demo_db):
    report, _, n_alerts = _write(demo_db)
    alerts = " ".join(report.alerts)
    assert "Meta" in alerts and "server-side" in alerts
    down = {n.campaign_id for n in report.movers_down}
    assert "m-0001" in down  # the conversion drop
    assert len(report.alerts) == n_alerts


def test_tiny_database(tiny_db):
    report, issues, _ = _write(tiny_db)
    assert issues == []
    assert {n.channel for n in report.channels} == {"google", "meta"}


def _alerts(db):
    with Warehouse(db) as wh:
        return {(a.alert_type, a.campaign_id) for a in Toolbox(wh).triggered_alerts()}


@pytest.mark.parametrize("seed", [42, 43])
def test_budget_boost_triggers_spend_alert(demo_db_factory, seed):
    db = demo_db_factory("budget_boost", seed)
    assert _alerts(db) == {("spend_spike", "m-0002")}
    report, _, _ = _write(db)
    assert "meta_conv_retargeting_7d" in report.summary[2]
    # No "grow the budget" advice for the campaign whose spend jump is still to be confirmed.
    assert not any("ampliar" in s and "meta_conv_retargeting_7d" in s for s in report.next_steps)


@pytest.mark.parametrize("seed", [42, 43])
def test_no_alert_without_planted_effects(demo_db_factory, seed):
    assert _alerts(demo_db_factory("none", seed)) == set()


def test_spend_alert_does_not_repeat_the_cpa_suggestion(demo_db):
    report, _, _ = _write(demo_db)
    generic = [s for s in report.next_steps if "google_search_generica_aquisicao" in s]
    assert len(generic) == 1  # CPA and spend alerts, one suggestion
