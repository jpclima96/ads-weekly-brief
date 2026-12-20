"""Configuration loaded from environment variables (never hardcoded secrets)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_MODEL = "claude-opus-5-5"
VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class Thresholds:
    """Alert rules. They are passed as parameters to the SQL; the comparison happens in SQL."""

    min_capture_rate: float = 0.70  # server-side / platform conversions below this -> alert
    capture_drop_pp: float = 0.05  # capture rate fell by more than 5 p.p. week over week
    cpa_increase_pct: float = 0.30  # campaign CPA up 30% or more -> alert
    # Campaign spend up 30% or more -> alert (budget raised or pacing off). In the demo the
    # largest natural week-over-week rise across 120 scenario x seed cases is about 28%.
    spend_increase_pct: float = 0.30
    min_spend_for_alert: float = 500.0  # campaign alerts only above this weekly spend
    top_n: int = 3  # campaigns listed as top movers by default


@dataclass(frozen=True)
class Settings:
    model: str = DEFAULT_MODEL
    effort: str = "high"
    max_tokens: int = 16000
    max_tool_calls: int = 20
    max_turns: int = 30
    refusal_fallback: bool = True
    has_credentials: bool = False  # API key, auth token, profile or federation
    thresholds: Thresholds = field(default_factory=Thresholds)


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    return int(raw) if raw else default


def _config_dir(env: Mapping[str, str]) -> Path | None:
    """Where `ant auth login` keeps profiles, resolved like the SDK does."""
    if env.get("ANTHROPIC_CONFIG_DIR", "").strip():
        return Path(env["ANTHROPIC_CONFIG_DIR"].strip())
    if env.get("APPDATA", "").strip() and os.name == "nt":
        return Path(env["APPDATA"].strip()) / "Anthropic"
    if env.get("HOME", "").strip():
        return Path(env["HOME"].strip()) / ".config" / "anthropic"
    return None


def has_credentials(env: Mapping[str, str]) -> bool:
    """True when the SDK has a way to authenticate: the same sources it reads, in its order.

    Only presence is checked; the SDK reads the values. An empty ANTHROPIC_API_KEY does not
    count here, but the SDK still prefers it, so leave it unset rather than empty.
    """

    def present(name: str) -> bool:
        return bool(env.get(name, "").strip())

    if any(present(n) for n in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE")):
        return True
    federation = present("ANTHROPIC_FEDERATION_RULE_ID") and present("ANTHROPIC_ORGANIZATION_ID")
    token = present("ANTHROPIC_IDENTITY_TOKEN_FILE") or present("ANTHROPIC_IDENTITY_TOKEN")
    if federation and token:
        return True
    # Profile saved by `ant auth login`: an active_config pointer or the default profile.
    config_dir = _config_dir(env)
    if config_dir is None:
        return False
    return (config_dir / "active_config").is_file() or (
        config_dir / "configs" / "default.json"
    ).is_file()


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build Settings from environment variables.

    ADS_BRIEF_MODEL            model id (default claude-opus-5-5)
    ADS_BRIEF_EFFORT           low | medium | high | xhigh | max (default high)
    ADS_BRIEF_MAX_TOOL_CALLS   agent query budget (default 20)
    ADS_BRIEF_REFUSAL_FALLBACK "0" disables the server-side refusal fallback
    Credentials: only their presence is read here; the SDK reads the values.
    ANTHROPIC_API_KEY | ANTHROPIC_AUTH_TOKEN | ANTHROPIC_PROFILE, workload identity
    federation (ANTHROPIC_FEDERATION_RULE_ID + ANTHROPIC_ORGANIZATION_ID + an identity
    token in ANTHROPIC_IDENTITY_TOKEN_FILE or ANTHROPIC_IDENTITY_TOKEN), as in GitHub Actions,
    or a profile saved by `ant auth login` (ANTHROPIC_CONFIG_DIR or ~/.config/anthropic).
    """
    env = os.environ if env is None else env
    effort = env.get("ADS_BRIEF_EFFORT", "high").strip() or "high"
    if effort not in VALID_EFFORTS:
        raise ValueError(f"ADS_BRIEF_EFFORT inválido: {effort!r} (use {', '.join(VALID_EFFORTS)})")
    return Settings(
        model=env.get("ADS_BRIEF_MODEL", "").strip() or DEFAULT_MODEL,
        effort=effort,
        max_tool_calls=_int(env, "ADS_BRIEF_MAX_TOOL_CALLS", 20),
        refusal_fallback=env.get("ADS_BRIEF_REFUSAL_FALLBACK", "1").strip() != "0",
        has_credentials=has_credentials(env),
    )
