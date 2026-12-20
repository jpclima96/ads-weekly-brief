"""SQL results on a tiny hand-built database: every expected number is checked by hand."""

from datetime import date

import duckdb
import pytest

from ads_weekly_brief.config import Thresholds
from ads_weekly_brief.tools import Toolbox
from ads_weekly_brief.warehouse import DataContractError, Warehouse, _bind


@pytest.fixture
def toolbox(tiny_db):
    with Warehouse(tiny_db) as wh:
        yield Toolbox(wh, Thresholds())


def _overview(toolbox):
    return {(r["scope"], r["metric"]): r for r in toolbox.warehouse.query("overview")}


def test_period_is_last_complete_week(toolbox):
    assert toolbox.period == {
        "current_start": date(2026, 12, 7),
        "current_end": date(2026, 12, 13),
        "previous_start": date(2026, 11, 30),
        "previous_end": date(2026, 12, 6),
        "data_min_date": date(2026, 11, 30),
        "data_max_date": date(2026, 12, 13),
    }


def test_week_ending_parameter(tiny_db):
    with Warehouse(tiny_db) as wh:
        tb = Toolbox(wh, Thresholds(), week_ending=date(2026, 12, 6))
        assert tb.period["current_start"] == date(2026, 11, 30)
        assert tb.period["previous_start"] == date(2026, 11, 23)


def test_totals_and_channels(toolbox):
    o = _overview(toolbox)
    assert o["total", "spend"]["current_value"] == 1350.0
    assert o["total", "spend"]["previous_value"] == 1050.0
    assert o["total", "spend"]["delta_abs"] == 300.0
    assert o["google", "spend"]["delta_pct"] == pytest.approx(0.5)
    assert o["meta", "conversions"]["current_value"] == 30.0  # 6 days x 5


def test_period_kpis_come_from_sums_not_daily_averages(toolbox):
    o = _overview(toolbox)
    # 1350 / 44, not the mean of daily CPAs
    assert o["total", "cpa"]["current_value"] == pytest.approx(1350 / 44)
    assert o["total", "roas"]["current_value"] == pytest.approx((7 * 450 + 6 * 250) / 1350)
    assert o["google", "cpa"]["current_value"] == pytest.approx(75.0)
    assert o["google", "ctr"]["current_value"] == pytest.approx(0.05)


def test_rank_returns_only_moves_in_the_asked_direction(toolbox):
    up = toolbox.rank_campaigns("spend", "up")["campaigns"]
    down = toolbox.rank_campaigns("spend", "down")["campaigns"]
    assert [c["campaign_id"] for c in up] == ["g-1"]
    assert [c["campaign_id"] for c in down] == ["m-1"]
    assert up[0]["change"]["value"] == "+R$ 350"
    assert down[0]["change_pct"]["value"] == "-14,3%"


def test_reconciliation(toolbox):
    meta = toolbox.check_conversion_reconciliation()["channels"][0]
    assert meta["channel"] == "meta"
    assert meta["capture_rate"]["current"]["value"] == "50,0%"
    assert meta["capture_rate"]["previous"]["value"] == "80,0%"
    assert meta["server_conversions"]["current"]["value"] == "15"
    assert meta["below_threshold"] is True


def test_coverage_finds_missing_day(toolbox):
    cov = {c["channel"]: c for c in toolbox.check_data_quality()["coverage"]}
    assert cov["meta"]["days_current"]["value"] == "6"
    assert cov["meta"]["incomplete"] is True
    assert cov["google"]["incomplete"] is False


def test_alert_rules_are_applied_in_sql(toolbox):
    alerts = {(a.alert_type, a.campaign_id or a.channel) for a in toolbox.triggered_alerts()}
    assert alerts == {
        ("incomplete_data", "meta"),
        ("reconciliation_gap", "meta"),
        ("cpa_spike", "g-1"),
        ("spend_spike", "g-1"),  # +50% spend
    }


def test_thresholds_change_alerts(tiny_db):
    with Warehouse(tiny_db) as wh:
        tb = Toolbox(
            wh,
            Thresholds(
                cpa_increase_pct=0.6,
                spend_increase_pct=0.6,
                min_capture_rate=0.4,
                capture_drop_pp=0.5,
            ),
        )
        types = {a.alert_type for a in tb.triggered_alerts()}
    assert types == {"incomplete_data"}


def test_funnel_main_driver(toolbox):
    funnel = toolbox.get_funnel_breakdown(campaign_id="g-1")
    assert funnel["main_driver"] == "cpc"  # same clicks, 50% more spend


def test_daily_series(toolbox):
    series = toolbox.get_daily_series("spend", campaign_id="m-1")
    weeks = [d["week"] for d in series["days"]]
    assert weeks.count("previous") == 7 and weeks.count("current") == 6


def test_bind_keeps_only_referenced_params():
    assert _bind("select $a + $b", {"a": 1, "b": 2, "c": 3}) == {"a": 1, "b": 2}
    with pytest.raises(KeyError):
        _bind("select $a", {})


def test_contract_violation_is_reported(tmp_path):
    path = tmp_path / "bad.duckdb"
    con = duckdb.connect(str(path))
    con.execute("create table fct_campaign_daily (event_date date, channel varchar)")
    con.close()
    with pytest.raises(DataContractError):
        Warehouse(path)
