from datetime import date

import pytest

from ads_weekly_brief.facts import (
    FactRegistry,
    format_date,
    format_delta,
    format_number,
    format_pct,
    format_value,
)


@pytest.mark.parametrize(
    ("metric", "value", "expected"),
    [
        ("spend", 12345.6, "R$ 12.346"),
        ("cpa", 45.1, "R$ 45,10"),
        ("ctr", 0.0123, "1,23%"),
        ("roas", 11.917, "11,92"),
        ("impressions", 1234567, "1.234.567"),
        ("conversions", 44.0, "44,0"),
        ("conversions", 312.4, "312"),
        ("capture_rate", 0.5504, "55,0%"),
        ("spend", -50, "-R$ 50"),
    ],
)
def test_format_value(metric, value, expected):
    assert format_value(metric, value) == expected


@pytest.mark.parametrize(
    ("metric", "delta", "expected"),
    [
        ("spend", 1234.4, "+R$ 1.234"),
        ("spend", -50.0, "-R$ 50"),
        ("ctr", 0.0012, "+0,12 p.p."),
        ("roas", -0.35, "-0,35"),
        ("spend", 0.2, "R$ 0"),  # rounds to zero: no sign
    ],
)
def test_format_delta(metric, delta, expected):
    assert format_delta(metric, delta) == expected


def test_format_pct_and_date():
    assert format_pct(0.123) == "+12,3%"
    assert format_pct(-0.0004) == "0,0%"
    assert format_date(date(2026, 12, 7)) == "07/12/2026"
    assert format_number(1234.5, 1) == "1.234,5"


def test_registry_dedupes_by_key_and_numbers_ids():
    reg = FactRegistry()
    a = reg.add("k1", "a", 1.0, "1", "value", "x.sql")
    b = reg.add("k2", "b", -0.2, "-20,0%", "delta_pct", "x.sql")
    again = reg.add("k1", "outro", 9.0, "9", "value", "y.sql")
    assert (a.id, b.id) == ("F1", "F2")
    assert again is a
    assert len(reg) == 2
    assert b.sign == -1 and a.sign == 0


def test_change_that_rounds_to_zero_has_no_sign():
    reg = FactRegistry()
    fact = reg.add("k", "x", 0.0001, "0,0%", "delta_pct", "x.sql")
    assert fact.sign == 0
