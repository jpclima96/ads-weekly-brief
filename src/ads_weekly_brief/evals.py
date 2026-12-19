"""Evals: does the writer find what was planted in the demo data?

Each demo scenario injects known effects into the last week (see
`demo/scenarios.py`). A case is one scenario × one seed. For each case we
generate the brief and score:

- detection: for every planted effect, the report cites a fact about the
  affected campaign (or channel) in one of the effect's signal metrics
  (tracking problems only count in "Alertas");
- highlight: the same, but in the summary or in the alerts, where a reader
  who skims the report would see it;
- diagnosis: the writer looked deeper at the affected entity (funnel or daily
  series of the campaign, or the reconciliation check for tracking);
- validity: the report passed the validator on the first submission, and did
  not fall back to the template;
- cost: tool calls, tokens and latency.

The template writer runs offline and is the baseline. The agent needs an API
key (or an injected client factory, as in the tests).
"""

from __future__ import annotations

import json
import re
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ads_weekly_brief.config import Settings, load_settings
from ads_weekly_brief.demo.generator import build_demo_database
from ads_weekly_brief.demo.scenarios import SCENARIOS, Effect, get_scenario
from ads_weekly_brief.facts import Fact, format_number
from ads_weekly_brief.pipeline import BriefResult, generate_brief

EVAL_END_DATE = date(2026, 12, 13)
EVAL_GENERATED_AT = datetime(2026, 12, 14, 8, 0)
CITATION = re.compile(r"\[(F\d+)\]")
DIAGNOSIS_TOOLS = {"get_funnel_breakdown", "get_daily_series"}
HIGHLIGHT_SECTIONS = ("resumo", "alertas")


@dataclass
class EffectScore:
    effect: str
    detected: bool
    highlighted: bool
    diagnosed: bool
    evidence: list[str] = field(default_factory=list)  # fact ids that matched


@dataclass
class CaseResult:
    scenario: str
    seed: int
    writer: str
    effects: list[EffectScore]
    first_try_valid: bool
    fallback: bool
    submit_attempts: int
    tool_calls: int
    facts_cited: int
    input_tokens: int
    output_tokens: int
    seconds: float
    stop: str | None = None

    @property
    def detection_rate(self) -> float | None:
        if not self.effects:
            return None
        return sum(e.detected for e in self.effects) / len(self.effects)


def _section(name: str) -> str:
    return name.split("[", 1)[0]


def cited_by_section(result: BriefResult) -> dict[str, list[Fact]]:
    """Facts cited in the report, grouped by section name (resumo, canal, alertas...)."""
    registry = result.context.registry
    out: dict[str, list[Fact]] = {}
    for section, text in result.report.texts():
        for fact_id in CITATION.findall(text):
            fact = registry.get(fact_id)
            if fact is not None:
                out.setdefault(_section(section), []).append(fact)
    return out


def _matches(effect: Effect, fact: Fact) -> bool:
    if fact.metric not in effect.signal_metrics:
        return False
    if effect.campaign_id is not None:
        return fact.campaign_id == effect.campaign_id
    return fact.channel == effect.channel and fact.campaign_id is None


def score_effect(effect: Effect, result: BriefResult) -> EffectScore:
    cited = cited_by_section(result)
    sections = ["alertas"] if effect.signal_section == "alerts" else list(cited)

    def hits(names: Iterable[str]) -> list[str]:
        ids = {f.id for s in names for f in cited.get(s, []) if _matches(effect, f)}
        return sorted(ids, key=lambda i: int(i[1:]))

    evidence = hits(sections)
    highlighted = bool(hits(s for s in HIGHLIGHT_SECTIONS if s in sections))
    calls = result.context.calls
    if effect.campaign_id is not None:
        diagnosed = any(
            c.name in DIAGNOSIS_TOOLS
            and c.error is None
            and c.arguments.get("campaign_id") == effect.campaign_id
            for c in calls
        )
    else:
        diagnosed = any(
            c.name == "check_conversion_reconciliation" and c.error is None for c in calls
        )
    return EffectScore(effect.name, bool(evidence), highlighted, diagnosed, evidence)


def score_case(scenario: str, seed: int, result: BriefResult, seconds: float) -> CaseResult:
    agent = result.agent
    usage = agent.usage if agent else {}
    cited = {f.id for facts in cited_by_section(result).values() for f in facts}
    if agent is None:  # template: deterministic, valid by construction
        first_try, attempts, tool_calls = True, 0, len(result.context.calls)
    else:
        first_try = result.writer == "agent" and agent.submit_attempts == 1
        attempts, tool_calls = agent.submit_attempts, agent.tool_calls
    return CaseResult(
        scenario=scenario,
        seed=seed,
        writer=result.writer,
        effects=[score_effect(e, result) for e in get_scenario(scenario).effects],
        first_try_valid=first_try,
        fallback=result.writer == "template_fallback",
        submit_attempts=attempts,
        tool_calls=tool_calls,
        facts_cited=len(cited),
        input_tokens=usage.get("input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0)
        + usage.get("cache_creation_input_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
        seconds=round(seconds, 2),
        stop=agent.stop if agent else None,
    )


def run_case(
    scenario: str,
    seed: int,
    writer: str,
    settings: Settings,
    workdir: Path,
    client: Any = None,
) -> CaseResult:
    db = workdir / f"{scenario}-{seed}.duckdb"
    build_demo_database(db, end=EVAL_END_DATE, seed=seed, scenario=scenario)
    start = time.perf_counter()
    result = generate_brief(
        db,
        settings=settings,
        writer=writer,
        client=client,
        generated_at=EVAL_GENERATED_AT,
    )
    return score_case(scenario, seed, result, time.perf_counter() - start)


def _mean(values: Iterable[float]) -> float | None:
    values = list(values)
    return round(sum(values) / len(values), 3) if values else None


def summarize(cases: list[CaseResult]) -> dict[str, Any]:
    effects = [e for c in cases for e in c.effects]
    per_effect: dict[str, dict[str, Any]] = {}
    for e in effects:
        entry = per_effect.setdefault(
            e.effect, {"cases": 0, "detected": 0, "highlighted": 0, "diagnosed": 0}
        )
        entry["cases"] += 1
        entry["detected"] += e.detected
        entry["highlighted"] += e.highlighted
        entry["diagnosed"] += e.diagnosed
    return {
        "cases": len(cases),
        "detection_rate": _mean(float(e.detected) for e in effects),
        "highlight_rate": _mean(float(e.highlighted) for e in effects),
        "diagnosis_rate": _mean(float(e.diagnosed) for e in effects),
        "first_try_valid_rate": _mean(float(c.first_try_valid) for c in cases),
        "fallback_rate": _mean(float(c.fallback) for c in cases),
        "mean_tool_calls": _mean(c.tool_calls for c in cases),
        "mean_facts_cited": _mean(c.facts_cited for c in cases),
        "mean_input_tokens": _mean(c.input_tokens for c in cases),
        "mean_output_tokens": _mean(c.output_tokens for c in cases),
        "mean_seconds": _mean(c.seconds for c in cases),
        "per_effect": per_effect,
    }


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{format_number(value * 100, 0)}%"


def _num(value: float | None) -> str:
    return "—" if value is None else format_number(value, 1)


def summary_markdown(writer: str, summary: dict[str, Any], cases: list[CaseResult]) -> str:
    lines = [
        f"# Avaliação do redator: {writer}",
        "",
        f"Data final do demo: {EVAL_END_DATE:%d/%m/%Y}. Casos: {summary['cases']}.",
        "",
        "| métrica | valor |",
        "|---|---|",
        f"| efeitos detectados | {_pct(summary['detection_rate'])} |",
        f"| efeitos no resumo ou nos alertas | {_pct(summary['highlight_rate'])} |",
        f"| efeitos investigados | {_pct(summary['diagnosis_rate'])} |",
        f"| válido na 1ª tentativa | {_pct(summary['first_try_valid_rate'])} |",
        f"| caiu no template | {_pct(summary['fallback_rate'])} |",
        f"| chamadas de ferramenta (média) | {_num(summary['mean_tool_calls'])} |",
        f"| fatos citados (média) | {_num(summary['mean_facts_cited'])} |",
        f"| tokens de entrada (média) | {_num(summary['mean_input_tokens'])} |",
        f"| tokens de saída (média) | {_num(summary['mean_output_tokens'])} |",
        f"| segundos (média) | {_num(summary['mean_seconds'])} |",
        "",
        "## Por efeito",
        "",
        "| efeito | casos | detectado | em destaque | investigado |",
        "|---|---|---|---|---|",
    ]
    for name, e in sorted(summary["per_effect"].items()):
        lines.append(
            f"| {name} | {e['cases']} | {e['detected']} | {e['highlighted']} | {e['diagnosed']} |"
        )
    lines += [
        "",
        "## Casos",
        "",
        "| cenário | seed | redator | detectados | em destaque | tentativas | ferramentas |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        found = sum(e.detected for e in c.effects)
        top = sum(e.highlighted for e in c.effects)
        n = len(c.effects)
        lines.append(
            f"| {c.scenario} | {c.seed} | {c.writer} | {found}/{n} | {top}/{n} "
            f"| {c.submit_attempts} | {c.tool_calls} |"
        )
    return "\n".join(lines) + "\n"


def run_suite(
    writer: str,
    seeds: int,
    scenarios: list[str] | None,
    out_dir: Path,
    settings: Settings | None = None,
    client_factory: Callable[[], Any] | None = None,
) -> Path:
    """Run scenarios × seeds and write results.json and resumo.md. Returns the run folder."""
    settings = settings or load_settings()
    names = scenarios or sorted(SCENARIOS)
    for name in names:
        get_scenario(name)  # fail fast on typos
    cases: list[CaseResult] = []
    with tempfile.TemporaryDirectory(prefix="ads-brief-eval-") as tmp:
        for name in names:
            for seed in range(42, 42 + seeds):
                client = client_factory() if client_factory else None
                cases.append(run_case(name, seed, writer, settings, Path(tmp), client))

    summary = summarize(cases)
    run_dir = out_dir / f"{writer}-{datetime.now():%Y%m%d-%H%M%S}"
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "writer": writer,
        "model": settings.model if writer == "agent" else None,
        "effort": settings.effort if writer == "agent" else None,
        "end_date": EVAL_END_DATE.isoformat(),
        "summary": summary,
        "cases": [asdict(c) | {"detection_rate": c.detection_rate} for c in cases],
    }
    (run_dir / "results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (run_dir / "resumo.md").write_text(summary_markdown(writer, summary, cases), encoding="utf-8")
    return run_dir
