"""Deterministic events injected into the last week of the demo data.

They give the weekly report something real to find, and serve as ground truth
for the evals: each effect declares the signal a good report should surface.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Effect:
    """Multipliers applied to one campaign (or a channel's server-side capture) in the last week."""

    name: str
    description: str
    campaign_id: str | None = None
    channel: str | None = None
    impressions: float = 1.0
    ctr: float = 1.0
    cpc: float = 1.0
    cvr: float = 1.0
    aov: float = 1.0
    capture_rate: float | None = None  # replaces the server-side capture rate
    # Ground truth for evals: metrics whose facts count as "the report noticed it".
    signal_metrics: tuple[str, ...] = ()
    signal_section: str = "any"  # "any" or "alerts"


EFFECTS: dict[str, Effect] = {
    "cpc_spike": Effect(
        name="cpc_spike",
        description="CPC da busca genérica do Google sobe 35% (concorrência no leilão).",
        campaign_id="g-0002",
        cpc=1.35,
        signal_metrics=("cpc", "cpa", "spend", "roas"),
    ),
    "conversion_drop": Effect(
        name="conversion_drop",
        description="Taxa de conversão do prospecting da Meta cai 40% (problema na oferta/página).",
        campaign_id="m-0001",
        cvr=0.60,
        signal_metrics=("conversions", "cvr", "cpa", "conversion_value", "roas"),
    ),
    "budget_boost": Effect(
        name="budget_boost",
        description="Retargeting da Meta recebe 40% mais entrega (aumento de orçamento).",
        campaign_id="m-0002",
        impressions=1.40,
        signal_metrics=("impressions", "spend", "conversions", "conversion_value"),
    ),
    "tracking_gap": Effect(
        name="tracking_gap",
        description="Captura server-side da Meta cai para cerca de 55% (falha no CAPI).",
        channel="meta",
        capture_rate=0.55,
        signal_metrics=("capture_rate", "server_conversions"),
        signal_section="alerts",
    ),
}


@dataclass(frozen=True)
class Scenario:
    name: str
    effects: tuple[Effect, ...] = field(default_factory=tuple)


SCENARIOS: dict[str, Scenario] = {
    "none": Scenario("none"),
    "default": Scenario("default", tuple(EFFECTS.values())),
    **{name: Scenario(name, (effect,)) for name, effect in EFFECTS.items()},
}


def get_scenario(name: str) -> Scenario:
    try:
        return SCENARIOS[name]
    except KeyError:
        valid = ", ".join(SCENARIOS)
        raise ValueError(f"Cenário desconhecido: {name!r}. Use um de: {valid}") from None
