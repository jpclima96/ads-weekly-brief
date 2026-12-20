"""Shared fixtures. Tests never touch the network and never see a real API key."""

from __future__ import annotations

import socket
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from ads_weekly_brief.config import Settings
from ads_weekly_brief.demo.generator import build_demo_database

DEMO_END = date(2026, 12, 13)


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_PROFILE",
        "ANTHROPIC_FEDERATION_RULE_ID",
        "ANTHROPIC_ORGANIZATION_ID",
        "ANTHROPIC_IDENTITY_TOKEN_FILE",
        "ANTHROPIC_IDENTITY_TOKEN",
        "ADS_BRIEF_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    # A developer's `ant auth login` profile must not switch tests to the real agent.
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path_factory.mktemp("anthropic-config")))

    def blocked(*args, **kwargs):
        raise RuntimeError("Os testes não podem acessar a rede.")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture(scope="session")
def demo_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Default demo scenario, seed 42, last week 07/12/2026 to 13/12/2026."""
    path = tmp_path_factory.mktemp("demo") / "demo.duckdb"
    return build_demo_database(path, end=DEMO_END, seed=42, scenario="default")


@pytest.fixture(scope="session")
def demo_db_factory(tmp_path_factory: pytest.TempPathFactory):
    cache: dict[tuple[str, int], Path] = {}

    def make(scenario: str = "default", seed: int = 42) -> Path:
        key = (scenario, seed)
        if key not in cache:
            path = tmp_path_factory.mktemp("demo") / f"{scenario}-{seed}.duckdb"
            cache[key] = build_demo_database(path, end=DEMO_END, seed=seed, scenario=scenario)
        return cache[key]

    return make


# --------------------------------------------------------------------------- tiny fixture
#
# Two weeks, two campaigns, values chosen so every expected number is easy to check by hand.
#   previous week: 30/11/2026 to 06/12/2026; current week: 07/12/2026 to 13/12/2026
#   g-1 (google): 100 of spend and 2 conversions a day before; 150 and 2 a day now.
#                 1000 impressions and 50 clicks a day in both weeks; value 400 then 450.
#   m-1 (meta):   50 of spend, 5 conversions and 250 of value a day in both weeks,
#                 but no row on 13/12/2026 (one missing day in the current week).
#   reconciliation (meta): 35 platform / 28 server conversions before, 30 / 15 now.

PREV_START = date(2026, 11, 30)
CUR_START = date(2026, 12, 7)


def _days(start: date, n: int = 7) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


def build_tiny_db(path: Path) -> Path:
    con = duckdb.connect(str(path))
    con.execute(
        """
        create table fct_campaign_daily (
            event_date date, channel varchar, account_id varchar, campaign_id varchar,
            campaign_name varchar, impressions hugeint, clicks hugeint, spend double,
            conversions double, conversion_value double, cpc double, ctr double,
            cpm double, cpa double, roas double
        )
        """
    )
    rows = []
    for d in _days(PREV_START):
        rows.append((d, "google", "a-g", "g-1", "Busca Marca", 1000, 50, 100.0, 2.0, 400.0))
        rows.append((d, "meta", "a-m", "m-1", "Prospecting", 2000, 40, 50.0, 5.0, 250.0))
    for d in _days(CUR_START):
        rows.append((d, "google", "a-g", "g-1", "Busca Marca", 1000, 50, 150.0, 2.0, 450.0))
        if d != date(2026, 12, 13):
            rows.append((d, "meta", "a-m", "m-1", "Prospecting", 2000, 40, 50.0, 5.0, 250.0))
    con.executemany(
        "insert into fct_campaign_daily values "
        "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, null, null, null, null, null)",
        rows,
    )
    con.execute(
        """
        create table fct_conversion_reconciliation (
            event_date date, channel varchar, platform_conversions double,
            server_conversions bigint, platform_value double, server_value double,
            server_capture_rate double
        )
        """
    )
    rec = []
    for d in _days(PREV_START):
        rec.append((d, "meta", 5.0, 4, 250.0, 200.0, 0.8))
    for d in _days(CUR_START, 6):
        rec.append((d, "meta", 5.0, 2 if d.day % 2 else 3, 250.0, 125.0, 0.5))
    con.executemany("insert into fct_conversion_reconciliation values (?,?,?,?,?,?,?)", rec)
    con.close()
    return path


@pytest.fixture
def tiny_db(tmp_path: Path) -> Path:
    return build_tiny_db(tmp_path / "tiny.duckdb")
