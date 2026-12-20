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
- precision: campaigns put in the summary or alerts that have neither a planted
  effect nor an SQL alert ("spurious highlights");
- validity: the report passed the validator on the first submission, and did
  not fall back to the template; failures are counted by kind;
- cost: tool calls, tokens and latency.

The template writer runs offline and is the baseline: with `compare=True` it runs
on the same cases and `comparacao.md` puts both side by side. The agent needs an
API key (or an injected client factory, as in the tests). Seeds 42-44 are for
tuning the prompt; confirm a change on unseen seeds (seed_start=100).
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

from ads_weekly_brief.agent.loop import AnthropicMessages
from ads_weekly_brief.config import Settings, load_settings
from ads_weekly_brief.demo.generator import build_demo_database
from ads_weekly_brief.demo.scenarios import SCENARIOS, Effect, get_scenario
from ads_weekly_brief.facts import Fact, format_number
from ads_weekly_brief.pipeline import BriefResult, generate_brief, write_outputs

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
    spurious_highlights: list[str] = field(default_factory=list)  # campaign ids
    first_issue_kinds: dict[str, int] = field(default_factory=dict)  # 1st submit failures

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


# Where the report flags something as a risk: the summary's third sentence (the point of
# attention) and the alerts. Sentences 1 and 2 report the result and what drove it, so
# naming the campaign that drove it there is not a highlight.
RISK_SECTIONS = ("resumo[3]", "alertas")


def spurious_highlights(scenario: str, result: BriefResult) -> list[str]:
    """Campaigns flagged as a risk (summary sentence 3 or alerts) with no planted effect
    and no SQL alert."""
    planted = {e.campaign_id for e in get_scenario(scenario).effects if e.campaign_id}
    alerted = {a["campaign_id"] for a in result.trace.get("alerts", []) if a["campaign_id"]}
    registry = result.context.registry
    flagged = set()
    for section, text in result.report.texts():
        if section == RISK_SECTIONS[0] or _section(section) in RISK_SECTIONS[1:]:
            # A campaign counts whether the sentence cites one of its facts or only names it.
            for fact_id in CITATION.findall(text):
                fact = registry.get(fact_id)
                if fact is not None and fact.campaign_id:
                    flagged.add(fact.campaign_id)
            for campaign_id, entity in registry.entities.items():
                if campaign_id in text or entity["name"] in text:
                    flagged.add(campaign_id)
    return sorted(flagged - planted - alerted)


def _first_issue_kinds(result: BriefResult) -> dict[str, int]:
    agent = result.agent
    if agent is None or not agent.attempt_issues:
        return {}
    counts: dict[str, int] = {}
    for issue in agent.attempt_issues[0]:
        counts[issue.kind] = counts.get(issue.kind, 0) + 1
    return dict(sorted(counts.items()))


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
        spurious_highlights=spurious_highlights(scenario, result),
        first_issue_kinds=_first_issue_kinds(result),
    )


def run_case(
    scenario: str,
    seed: int,
    writer: str,
    settings: Settings,
    workdir: Path,
    client: Any = None,
    artifacts_dir: Path | None = None,
) -> CaseResult:
    """One scenario x seed. With artifacts_dir, keeps the report and trace for reading."""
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
    seconds = time.perf_counter() - start
    if artifacts_dir is not None:
        write_outputs(result, artifacts_dir / f"{scenario}-{seed}")
    return score_case(scenario, seed, result, seconds)


def _mean(values: Iterable[float]) -> float | None:
    values = list(values)
    return round(sum(values) / len(values), 3) if values else None


def _sum_kinds(items: Iterable[dict[str, int]]) -> dict[str, int]:
    total: dict[str, int] = {}
    for item in items:
        for kind, n in item.items():
            total[kind] = total.get(kind, 0) + n
    return dict(sorted(total.items()))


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
        "spurious_highlights": sum(len(c.spurious_highlights) for c in cases),
        "first_issue_kinds": _sum_kinds(c.first_issue_kinds for c in cases),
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
        f"| destaques indevidos (total) | {summary['spurious_highlights']} |",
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
        "| cenário | seed | redator | detectados | em destaque | indevidos | tentativas "
        "| ferramentas |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        found = sum(e.detected for e in c.effects)
        top = sum(e.highlighted for e in c.effects)
        n = len(c.effects)
        lines.append(
            f"| {c.scenario} | {c.seed} | {c.writer} | {found}/{n} | {top}/{n} "
            f"| {_ids(c.spurious_highlights)} | {c.submit_attempts} | {c.tool_calls} |"
        )
    lines += _issue_kinds_lines(summary["first_issue_kinds"])
    return "\n".join(lines) + "\n"


ISSUE_KIND_LABELS = {
    "invented_number": "número que não existe nos fatos",
    "uncited_number": "número de um fato não citado na frase",
    "unknown_fact": "id de fato inexistente",
    "number_words": "número por extenso ou conta implícita",
    "direction": "verbo contra o sinal da variação",
    "missing_alert": "alerta obrigatório faltando",
    "structure": "estrutura (resumo, canais, campanhas, sugestões)",
    "format": "formato do envio",
}


def _ids(values: list[str]) -> str:
    return ", ".join(values) if values else "—"


def _issue_kinds_lines(kinds: dict[str, int]) -> list[str]:
    if not kinds:
        return []
    lines = ["", "## Erros na 1ª tentativa", "", "| tipo | ocorrências |", "|---|---|"]
    for kind, n in sorted(kinds.items(), key=lambda kv: -kv[1]):
        lines.append(f"| {ISSUE_KIND_LABELS.get(kind, kind)} | {n} |")
    return lines


COMPARE_ROWS = (
    ("efeitos detectados", "detection_rate", _pct),
    ("efeitos no resumo ou nos alertas", "highlight_rate", _pct),
    ("efeitos investigados", "diagnosis_rate", _pct),
    ("válido na 1ª tentativa", "first_try_valid_rate", _pct),
    ("caiu no template", "fallback_rate", _pct),
    ("destaques indevidos (total)", "spurious_highlights", str),
    ("chamadas de ferramenta (média)", "mean_tool_calls", _num),
    ("fatos citados (média)", "mean_facts_cited", _num),
    ("tokens de entrada (média)", "mean_input_tokens", _num),
    ("tokens de saída (média)", "mean_output_tokens", _num),
    ("segundos (média)", "mean_seconds", _num),
)


def comparison_markdown(
    meta: dict[str, Any],
    agent: tuple[dict[str, Any], list[CaseResult]],
    template: tuple[dict[str, Any], list[CaseResult]],
) -> str:
    (a_sum, a_cases), (t_sum, t_cases) = agent, template
    lines = [
        "# Agente × template",
        "",
        f"Modelo: {meta['model']}, esforço: {meta['effort']}. Data final do demo: "
        f"{EVAL_END_DATE:%d/%m/%Y}. Casos: {a_sum['cases']} (seeds {meta['seeds']}).",
        "",
        "| métrica | agente | template |",
        "|---|---|---|",
    ]
    for label, key, fmt in COMPARE_ROWS:
        lines.append(f"| {label} | {fmt(a_sum[key])} | {fmt(t_sum[key])} |")
    lines += [
        "",
        "## Por efeito (detectado / em destaque / investigado)",
        "",
        "| efeito | casos | agente | template |",
        "|---|---|---|---|",
    ]
    for name in sorted(set(a_sum["per_effect"]) | set(t_sum["per_effect"])):
        a = a_sum["per_effect"].get(name, {})
        t = t_sum["per_effect"].get(name, {})

        def cell(e: dict[str, Any]) -> str:
            if not e:
                return "—"
            return f"{e['detected']} / {e['highlighted']} / {e['diagnosed']}"

        lines.append(f"| {name} | {a.get('cases', t.get('cases', 0))} | {cell(a)} | {cell(t)} |")
    lines += [
        "",
        "## Casos",
        "",
        "| cenário | seed | redator do agente | em destaque (agente / template) "
        "| indevidos do agente | tentativas | ferramentas |",
        "|---|---|---|---|---|---|---|",
    ]
    baseline = {(c.scenario, c.seed): c for c in t_cases}
    for c in a_cases:
        t = baseline.get((c.scenario, c.seed))
        n = len(c.effects)
        top_a = sum(e.highlighted for e in c.effects)
        top_t = sum(e.highlighted for e in t.effects) if t else 0
        lines.append(
            f"| {c.scenario} | {c.seed} | {c.writer} | {top_a}/{n} / {top_t}/{n} "
            f"| {_ids(c.spurious_highlights)} | {c.submit_attempts} | {c.tool_calls} |"
        )
    lines += _issue_kinds_lines(a_sum["first_issue_kinds"])
    lines += [
        "",
        "Leia os relatórios de cada caso em `cases/` (agente) e `cases-template/` (template).",
    ]
    return "\n".join(lines) + "\n"


def _run_cases(
    writer: str,
    names: list[str],
    seeds: list[int],
    settings: Settings,
    artifacts_dir: Path,
    client_factory: Callable[[], Any] | None,
) -> list[CaseResult]:
    cases: list[CaseResult] = []
    shared_client = None
    if writer == "agent" and client_factory is None:
        # One real client for the whole run. With workload identity federation each new
        # client exchanges the identity token again, and a token already exchanged is
        # refused; a shared client keeps its access token and refreshes it when it expires.
        shared_client = AnthropicMessages(settings)
    with tempfile.TemporaryDirectory(prefix="ads-brief-eval-") as tmp:
        for name in names:
            for seed in seeds:
                use_factory = client_factory is not None and writer == "agent"
                client = client_factory() if use_factory else shared_client
                cases.append(
                    run_case(name, seed, writer, settings, Path(tmp), client, artifacts_dir)
                )
    return cases


def _write_results(
    path: Path, writer: str, settings: Settings, summary: dict[str, Any], cases: list[CaseResult]
) -> None:
    payload = {
        "writer": writer,
        "model": settings.model if writer == "agent" else None,
        "effort": settings.effort if writer == "agent" else None,
        "end_date": EVAL_END_DATE.isoformat(),
        "seeds": sorted({c.seed for c in cases}),
        "summary": summary,
        "cases": [asdict(c) | {"detection_rate": c.detection_rate} for c in cases],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def run_suite(
    writer: str,
    seeds: int,
    scenarios: list[str] | None,
    out_dir: Path,
    settings: Settings | None = None,
    client_factory: Callable[[], Any] | None = None,
    seed_start: int = 42,
    compare: bool = False,
) -> Path:
    """Run scenarios x seeds; write results.json, resumo.md and the reports of each case.

    With compare=True (agent only), the template runs on the same cases too, and
    comparacao.md puts both side by side. Returns the run folder.
    """
    settings = settings or load_settings()
    names = scenarios or sorted(SCENARIOS)
    for name in names:
        get_scenario(name)  # fail fast on typos
    if seeds < 1:
        raise ValueError("seeds precisa ser pelo menos 1.")
    seed_list = list(range(seed_start, seed_start + seeds))

    run_dir = out_dir / f"{writer}-{datetime.now():%Y%m%d-%H%M%S}"
    run_dir.mkdir(parents=True, exist_ok=True)
    cases = _run_cases(writer, names, seed_list, settings, run_dir / "cases", client_factory)
    summary = summarize(cases)
    _write_results(run_dir / "results.json", writer, settings, summary, cases)
    (run_dir / "resumo.md").write_text(summary_markdown(writer, summary, cases), encoding="utf-8")

    if compare and writer != "template":
        t_cases = _run_cases(
            "template", names, seed_list, settings, run_dir / "cases-template", None
        )
        t_summary = summarize(t_cases)
        _write_results(run_dir / "results-template.json", "template", settings, t_summary, t_cases)
        meta = {
            "model": settings.model,
            "effort": settings.effort,
            "seeds": f"{seed_list[0]}–{seed_list[-1]}",
        }
        (run_dir / "comparacao.md").write_text(
            comparison_markdown(meta, (summary, cases), (t_summary, t_cases)), encoding="utf-8"
        )
    return run_dir
