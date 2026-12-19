"""Facts: numbers computed by SQL, with an id the writer must cite.

Python only *formats* values here (rounding and pt-BR notation). It never derives
a new number: every Fact.value is a value returned by a .sql query.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

# metric -> (label in Portuguese, unit, decimals). decimals=None means adaptive.
METRICS: dict[str, tuple[str, str, int | None]] = {
    "impressions": ("impressões", "count", 0),
    "clicks": ("cliques", "count", 0),
    "spend": ("gasto", "currency", 0),
    "conversions": ("conversões", "count", None),
    "conversion_value": ("receita", "currency", 0),
    "ctr": ("CTR", "ratio", 2),
    "cpc": ("CPC", "currency", 2),
    "cpm": ("CPM", "currency", 2),
    "cpa": ("CPA", "currency", 2),
    "roas": ("ROAS", "multiple", 2),
    "cvr": ("taxa de conversão", "ratio", 2),
    "aov": ("ticket médio", "currency", 2),
    "capture_rate": ("captura server-side", "ratio", 1),
    "server_conversions": ("conversões server-side", "count", 0),
    "platform_conversions": ("conversões da plataforma", "count", None),
    "days_with_data": ("dias com dados", "count", 0),
}

CHANNEL_LABELS = {"google": "Google Ads", "meta": "Meta Ads", "unknown": "canal desconhecido"}


def metric_label(metric: str) -> str:
    return METRICS[metric][0]


def _decimals(metric: str, value: float) -> int:
    decimals = METRICS[metric][2]
    if decimals is None:  # e.g. conversions can be fractional
        return 0 if abs(value) >= 100 else 1
    return decimals


def format_number(value: float, decimals: int) -> str:
    """pt-BR notation: 12.345,67.

    The value is first rounded to 9 decimals, so float noise from summation order
    (1825.4999999998 vs 1825.5000000001) never changes the displayed digits.
    """
    text = f"{round(abs(value), 9):,.{decimals}f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def _is_zero(text: str) -> bool:
    return all(ch in "0.,R$ %p" for ch in text)


def format_value(metric: str, value: float) -> str:
    unit = METRICS[metric][1]
    decimals = _decimals(metric, value)
    sign = "-" if value < 0 else ""
    if unit == "currency":
        return f"{sign}R$ {format_number(value, decimals)}"
    if unit == "ratio":
        return f"{sign}{format_number(value * 100, decimals)}%"
    return f"{sign}{format_number(value, decimals)}"


def format_delta(metric: str, delta: float) -> str:
    """Absolute change: +R$ 1.234 | +0,12 p.p. | +312 | +0,35."""
    unit = METRICS[metric][1]
    decimals = _decimals(metric, delta)
    if unit == "currency":
        body = f"R$ {format_number(delta, decimals)}"
    elif unit == "ratio":
        body = f"{format_number(delta * 100, decimals)} p.p."
    else:
        body = format_number(delta, decimals)
    if _is_zero(body):
        return body
    return ("+" if delta > 0 else "-") + body


def format_pct(delta_pct: float) -> str:
    """Relative change: +12,3%."""
    body = f"{format_number(delta_pct * 100, 1)}%"
    if _is_zero(body):
        return body
    return ("+" if delta_pct > 0 else "-") + body


def format_date(value: date) -> str:
    return value.strftime("%d/%m/%Y")


def scope_label(channel: str | None, campaign_name: str | None) -> str:
    if campaign_name:
        return campaign_name
    if channel:
        return CHANNEL_LABELS.get(channel, channel)
    return "total"


@dataclass(frozen=True)
class Fact:
    id: str
    key: str
    label: str
    value: Any
    display: str
    kind: str  # value | delta_abs | delta_pct | date | threshold
    source: str  # .sql file that produced the value
    sign: int = 0  # direction of a change (+1 up, -1 down, 0 none/flat)
    channel: str | None = None
    campaign_id: str | None = None
    metric: str | None = None
    period: str | None = None  # current | previous | None


@dataclass
class FactRegistry:
    """All facts produced during one run. Same key -> same fact (and same id)."""

    _by_key: dict[str, Fact] = field(default_factory=dict)
    _by_id: dict[str, Fact] = field(default_factory=dict)
    # Names that are text, not numbers (campaign names/ids may contain digits).
    entities: dict[str, dict[str, str]] = field(default_factory=dict)

    def add(
        self,
        key: str,
        label: str,
        value: Any,
        display: str,
        kind: str,
        source: str,
        **scope: Any,
    ) -> Fact:
        if key in self._by_key:
            return self._by_key[key]
        sign = 0
        if (
            kind in ("delta_abs", "delta_pct")
            and isinstance(value, int | float)
            and not math.isnan(value)
            and not _is_zero(display.lstrip("+-"))
        ):
            sign = 1 if value > 0 else -1
        fact = Fact(
            id=f"F{len(self._by_id) + 1}",
            key=key,
            label=label,
            value=value,
            display=display,
            kind=kind,
            source=source,
            sign=sign,
            **scope,
        )
        self._by_key[key] = fact
        self._by_id[fact.id] = fact
        return fact

    def add_entity(self, campaign_id: str, campaign_name: str | None, channel: str | None) -> None:
        self.entities[campaign_id] = {
            "name": campaign_name or campaign_id,
            "channel": channel or "",
        }

    def get(self, fact_id: str) -> Fact | None:
        return self._by_id.get(fact_id)

    def by_key(self, key: str) -> Fact | None:
        return self._by_key.get(key)

    def all(self) -> list[Fact]:
        return list(self._by_id.values())

    def __len__(self) -> int:
        return len(self._by_id)

    def to_json(self) -> list[dict[str, Any]]:
        out = []
        for fact in self.all():
            item = asdict(fact)
            if isinstance(item["value"], date):
                item["value"] = item["value"].isoformat()
            elif isinstance(item["value"], float):
                # Parallel float sums can differ in the last bits between runs; keep the
                # audit file reproducible without touching the displayed value.
                item["value"] = round(item["value"], 9)
            out.append(item)
        return out


def cell(fact: Fact | None) -> dict[str, str] | None:
    """How a fact is shown to the agent inside a tool result."""
    return None if fact is None else {"id": fact.id, "value": fact.display}
