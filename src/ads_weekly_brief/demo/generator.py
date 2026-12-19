"""Synthetic Google Ads + Meta Ads data with the same schema as Framework-Meta-Ads.

Port of `ads_framework.mock.generator` (same campaigns, same funnel logic:
impressions -> CTR -> clicks -> CPC -> spend -> CVR -> conversions -> AOV -> revenue),
with three differences:

- deterministic: the end date is a parameter (no `date.today()` inside) and there are no
  random ids, so the same seed and end date always produce the same database;
- pure Python `random` instead of numpy (one dependency less);
- it builds the two marts this project reads (`fct_campaign_daily` and
  `fct_conversion_reconciliation`) with `build.sql`, the same KPI formulas as the dbt models.

Scenario effects (see `scenarios.py`) are applied to the last 7 days.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date, timedelta
from importlib import resources
from pathlib import Path

import duckdb

from ads_weekly_brief.demo.scenarios import Scenario, get_scenario


@dataclass(frozen=True)
class CampaignSpec:
    campaign_id: str
    campaign_name: str
    base_impressions: float  # impressions/day per ad before factors
    ctr: float
    cpc: float
    cvr: float
    aov: float
    n_ads: int = 2


GOOGLE_CAMPAIGNS = [
    CampaignSpec("g-0001", "google_search_branded_institucional", 1800, 0.085, 1.10, 0.12, 320),
    CampaignSpec("g-0002", "google_search_generica_aquisicao", 4200, 0.045, 2.40, 0.045, 280),
    CampaignSpec("g-0003", "google_pmax_catalogo_full", 9000, 0.012, 0.95, 0.030, 300),
    CampaignSpec("g-0004", "google_shopping_topsellers", 5200, 0.020, 1.30, 0.038, 260),
]

META_CAMPAIGNS = [
    CampaignSpec("m-0001", "meta_conv_prospecting_interesses", 12000, 0.011, 0.70, 0.018, 290),
    CampaignSpec("m-0002", "meta_conv_retargeting_7d", 3000, 0.028, 0.55, 0.075, 310),
    CampaignSpec("m-0003", "meta_conv_lookalike_compradores", 8000, 0.015, 0.80, 0.030, 300),
]

CHANNELS = {
    "google": ("1234567890", GOOGLE_CAMPAIGNS, 0),
    "meta": ("act_998877", META_CAMPAIGNS, 1000),
}

# Monday..Sunday: e-commerce is a bit weaker on weekends.
WEEKDAY_FACTORS = [1.05, 1.08, 1.07, 1.06, 1.02, 0.85, 0.80]
DAILY_GROWTH = 0.25 / 360  # same ~25%/year growth as the framework
BASE_CAPTURE_RATE = 0.78  # server-side events / platform conversions
SERVER_DAYS = 30  # the framework only logs server-side events for the last 30 days


def last_sunday(reference: date) -> date:
    """Most recent Sunday strictly before `reference` (the last complete Mon–Sun week)."""
    return reference - timedelta(days=reference.isoweekday() % 7 or 7)


def _binomial(rng: random.Random, n: int, p: float) -> int:
    """Normal approximation of Binomial(n, p); n is large here (impressions)."""
    mean = n * p
    sd = math.sqrt(max(mean * (1 - p), 0.0))
    return max(0, min(n, round(rng.gauss(mean, sd))))


def _effect_for(scenario: Scenario, campaign_id: str):
    return [e for e in scenario.effects if e.campaign_id == campaign_id]


def generate_ad_rows(end: date, weeks: int, seed: int, scenario: Scenario) -> list[tuple]:
    """Daily rows per ad: (date, channel, account_id, campaign_id, campaign_name, ad_id,
    impressions, clicks, spend, conversions, conversion_value)."""
    start = end - timedelta(days=weeks * 7 - 1)
    effect_start = end - timedelta(days=6)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    rows: list[tuple] = []

    for channel, (account_id, specs, seed_offset) in CHANNELS.items():
        rng = random.Random(seed + seed_offset)
        for spec in specs:
            effects = _effect_for(scenario, spec.campaign_id)
            for ad_n in range(1, spec.n_ads + 1):
                ad_id = f"{spec.campaign_id}-ad{ad_n}"
                ad_share = rng.uniform(0.6, 1.0)
                for i, d in enumerate(days):
                    mult = {"impressions": 1.0, "ctr": 1.0, "cpc": 1.0, "cvr": 1.0, "aov": 1.0}
                    if d >= effect_start:
                        for e in effects:
                            for k in mult:
                                mult[k] *= getattr(e, k)
                    factor = (
                        WEEKDAY_FACTORS[d.weekday()]
                        * (1.0 + DAILY_GROWTH * i)
                        * rng.lognormvariate(0.0, 0.18)
                    )
                    base = spec.base_impressions * ad_share * factor
                    impressions = int(base * mult["impressions"])
                    if impressions <= 0:
                        continue
                    ctr = min(1.0, spec.ctr * rng.lognormvariate(0, 0.12) * mult["ctr"])
                    clicks = _binomial(rng, impressions, ctr)
                    cpc = max(0.05, spec.cpc * rng.lognormvariate(0, 0.10) * mult["cpc"])
                    spend = round(clicks * cpc, 2)
                    cvr = min(1.0, spec.cvr * rng.lognormvariate(0, 0.15) * mult["cvr"])
                    conversions = round(clicks * cvr, 4)
                    aov = spec.aov * rng.lognormvariate(0, 0.08) * mult["aov"]
                    conversion_value = round(conversions * aov, 2)
                    rows.append(
                        (
                            d,
                            channel,
                            account_id,
                            spec.campaign_id,
                            spec.campaign_name,
                            ad_id,
                            impressions,
                            clicks,
                            spend,
                            conversions,
                            conversion_value,
                        )
                    )
    return rows


def generate_server_rows(
    ad_rows: list[tuple], end: date, seed: int, scenario: Scenario
) -> list[tuple]:
    """Daily server-side conversion counts per channel for the last SERVER_DAYS days.

    The framework logs one event per conversion (~78% of what the platform reports, value
    ~R$ 270 each); here we keep only the daily counts and values the reconciliation needs.
    """
    rng = random.Random(seed + 7)
    first = end - timedelta(days=SERVER_DAYS - 1)
    effect_start = end - timedelta(days=6)
    platform: dict[tuple[date, str], float] = {}
    for row in ad_rows:
        d, channel, conversions = row[0], row[1], row[9]
        if d >= first:
            platform[(d, channel)] = platform.get((d, channel), 0.0) + conversions

    capture_by_channel = {c: BASE_CAPTURE_RATE * rng.uniform(0.95, 1.05) for c in CHANNELS}
    out: list[tuple] = []
    for (d, channel), conv in sorted(platform.items()):
        capture = capture_by_channel[channel]
        if d >= effect_start:
            for e in scenario.effects:
                if e.channel == channel and e.capture_rate is not None:
                    capture = e.capture_rate
        count = max(0, round(conv * capture * rng.lognormvariate(0, 0.08)))
        value = round(sum(rng.lognormvariate(5.6, 0.4) for _ in range(count)), 2)
        out.append((d, channel, count, value))
    return out


def build_demo_database(
    path: str | Path,
    end: date | None = None,
    seed: int = 42,
    scenario: str = "default",
    weeks: int = 13,
) -> Path:
    """Create (or overwrite) a DuckDB file with the two marts used by the report."""
    end = end or last_sunday(date.today())
    if end.isoweekday() != 7:
        raise ValueError(f"A data final do demo precisa ser um domingo (recebido {end}).")
    if weeks < 2:
        raise ValueError("O demo precisa de pelo menos 2 semanas de dados.")
    scen = get_scenario(scenario)

    ad_rows = generate_ad_rows(end, weeks, seed, scen)
    server_rows = generate_server_rows(ad_rows, end, seed, scen)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    # One thread: the marts are stored in the same row order on every build.
    con = duckdb.connect(str(path), config={"threads": 1})
    try:
        con.execute(
            """
            create table demo_raw_ads (
                date date, channel varchar, account_id varchar, campaign_id varchar,
                campaign_name varchar, ad_id varchar, impressions bigint, clicks bigint,
                spend double, conversions double, conversion_value double
            )
            """
        )
        con.executemany("insert into demo_raw_ads values (?,?,?,?,?,?,?,?,?,?,?)", ad_rows)
        con.execute(
            """
            create table demo_raw_server_daily (
                date date, channel varchar, server_conversions bigint, server_value double
            )
            """
        )
        con.executemany("insert into demo_raw_server_daily values (?,?,?,?)", server_rows)
        build_sql = resources.files("ads_weekly_brief.demo").joinpath("build.sql").read_text()
        con.execute(build_sql)
    finally:
        con.close()
    return path
