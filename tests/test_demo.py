from datetime import date

import duckdb
import pytest

from ads_weekly_brief.contract import check_contract
from ads_weekly_brief.demo.generator import build_demo_database, last_sunday


def _rows(path):
    con = duckdb.connect(str(path), read_only=True)
    try:
        return con.execute(
            "select * from fct_campaign_daily order by event_date, campaign_id"
        ).fetchall()
    finally:
        con.close()


def test_last_sunday():
    assert last_sunday(date(2026, 12, 19)) == date(2026, 12, 13)
    assert last_sunday(date(2026, 12, 13)) == date(2026, 12, 6)  # strictly before


def test_same_seed_same_data(tmp_path, demo_db):
    again = build_demo_database(tmp_path / "again.duckdb", end=date(2026, 12, 13), seed=42)
    assert _rows(again) == _rows(demo_db)


def test_other_seed_other_data(demo_db_factory, demo_db):
    assert _rows(demo_db_factory("default", 7)) != _rows(demo_db)


def test_demo_matches_framework_contract(demo_db):
    con = duckdb.connect(str(demo_db), read_only=True)
    try:
        assert check_contract(con) == []
        n, start, end, campaigns = con.execute(
            "select count(*), min(event_date), max(event_date), count(distinct campaign_id) "
            "from fct_campaign_daily"
        ).fetchone()
    finally:
        con.close()
    assert (start, end) == (date(2026, 9, 14), date(2026, 12, 13))
    assert campaigns == 7
    assert n == 7 * 91


def test_end_date_must_be_sunday(tmp_path):
    with pytest.raises(ValueError, match="domingo"):
        build_demo_database(tmp_path / "x.duckdb", end=date(2026, 12, 12))


def test_unknown_scenario(tmp_path):
    with pytest.raises(ValueError, match="Cenário"):
        build_demo_database(tmp_path / "x.duckdb", end=date(2026, 12, 13), scenario="nope")


def _weekly_cpc(path, campaign_id):
    con = duckdb.connect(str(path), read_only=True)
    try:
        return con.execute(
            """
            select sum(spend) filter (where event_date >= date '2026-12-07')
                     / sum(clicks) filter (where event_date >= date '2026-12-07'),
                   sum(spend) filter (where event_date < date '2026-12-07')
                     / sum(clicks) filter (where event_date < date '2026-12-07')
            from fct_campaign_daily
            where campaign_id = $c and event_date >= date '2026-11-30'
            """,
            {"c": campaign_id},
        ).fetchone()
    finally:
        con.close()


def test_cpc_spike_is_planted_only_in_its_scenario(demo_db_factory):
    cur, prev = _weekly_cpc(demo_db_factory("cpc_spike"), "g-0002")
    assert cur / prev > 1.2
    cur, prev = _weekly_cpc(demo_db_factory("none"), "g-0002")
    assert 0.85 < cur / prev < 1.15
