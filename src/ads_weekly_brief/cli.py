"""Command line: `ads-brief demo | report | eval | check-contract | demo-data`."""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

import duckdb

from ads_weekly_brief.config import load_settings
from ads_weekly_brief.contract import check_contract
from ads_weekly_brief.demo.generator import build_demo_database, last_sunday
from ads_weekly_brief.demo.scenarios import SCENARIOS
from ads_weekly_brief.pipeline import (
    WRITERS,
    BriefResult,
    generate_brief,
    week_folder,
    write_outputs,
)

DEFAULT_DEMO_DB = Path("data/demo.duckdb")
DEFAULT_OUT = Path("out")


def _date(value: str) -> date:
    return date.fromisoformat(value)


def _print_result(result: BriefResult, out_dir: Path) -> None:
    labels = {
        "agent": "agente de IA (validado)",
        "template": "template (sem ANTHROPIC_API_KEY)",
        "template_fallback": f"template, após falha do agente: {result.context.fallback_reason}",
    }
    period = result.context.period
    print(
        f"Relatório da semana {period['current_start']:%d/%m/%Y} a "
        f"{period['current_end']:%d/%m/%Y}\n"
        f"  redação: {labels.get(result.writer, result.writer)}\n"
        f"  fatos registrados: {len(result.facts)} | consultas: {len(result.context.calls)}\n"
        f"  Markdown: {out_dir / 'relatorio.md'}\n"
        f"  HTML:     {out_dir / 'relatorio.html'}\n"
        f"  auditoria: {out_dir / 'facts.json'}, {out_dir / 'trace.json'}",
        file=sys.stderr,
    )


def _run_report(args: argparse.Namespace, db: Path, week_ending: date | None) -> int:
    generated_at = datetime.fromisoformat(args.generated_at) if args.generated_at else None
    result = generate_brief(
        db, writer=args.writer, week_ending=week_ending, generated_at=generated_at
    )
    out_dir = Path(args.out) / week_folder(result.context.period)
    write_outputs(result, out_dir)
    _print_result(result, out_dir)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    end = args.end_date or last_sunday(date.today())
    db = build_demo_database(args.db, end=end, seed=args.seed, scenario=args.scenario)
    print(f"Demo: {db} (seed {args.seed}, cenário '{args.scenario}', até {end})", file=sys.stderr)
    return _run_report(args, db, None)


def cmd_demo_data(args: argparse.Namespace) -> int:
    end = args.end_date or last_sunday(date.today())
    db = build_demo_database(args.db, end=end, seed=args.seed, scenario=args.scenario)
    print(db)
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    return _run_report(args, Path(args.duckdb), args.week_ending)


def cmd_check_contract(args: argparse.Namespace) -> int:
    con = duckdb.connect(str(args.duckdb), read_only=True)
    try:
        problems = check_contract(con)
    finally:
        con.close()
    if problems:
        print("Contrato NÃO atendido:\n- " + "\n- ".join(problems), file=sys.stderr)
        return 1
    print("Contrato atendido: fct_campaign_daily e fct_conversion_reconciliation.", file=sys.stderr)
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    from ads_weekly_brief.evals import run_suite

    settings = load_settings()
    if args.writer == "agent" and not settings.has_credentials:
        print(
            "A avaliação do agente precisa de credenciais da API: `ant auth login`, "
            "ANTHROPIC_API_KEY ou federação de identidade (veja o README).",
            file=sys.stderr,
        )
        return 2
    path = run_suite(
        writer=args.writer,
        seeds=args.seeds,
        scenarios=args.scenarios,
        out_dir=Path(args.out),
        settings=settings,
        seed_start=args.seed_start,
        compare=args.compare,
    )
    print(f"Resultados: {path}", file=sys.stderr)
    return 0


def _writer_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--writer",
        choices=WRITERS,
        default="auto",
        help="auto: agente se houver credenciais da API, senão template",
    )
    p.add_argument("--out", default=str(DEFAULT_OUT), help="pasta de saída (padrão: out/)")
    p.add_argument(
        "--generated-at",
        default=None,
        help="data/hora fixa no rodapé (ISO), para exemplos reprodutíveis",
    )


def _demo_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--db", type=Path, default=DEFAULT_DEMO_DB, help="arquivo DuckDB do demo")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument(
        "--end-date", type=_date, default=None, help="domingo final (padrão: último domingo)"
    )
    p.add_argument("--scenario", choices=sorted(SCENARIOS), default="default")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ads-brief",
        description="Agente que investiga a semana de mídia paga e escreve o relatório.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("demo", help="gera os dados do demo e o relatório da última semana")
    _demo_args(p)
    _writer_args(p)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("report", help="gera o relatório a partir de um DuckDB existente")
    p.add_argument("--duckdb", type=Path, required=True)
    p.add_argument("--week-ending", type=_date, default=None, help="último dia da semana atual")
    _writer_args(p)
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("demo-data", help="só gera o banco do demo")
    _demo_args(p)
    p.set_defaults(func=cmd_demo_data)

    p = sub.add_parser("check-contract", help="confere se um DuckDB tem as tabelas esperadas")
    p.add_argument("--duckdb", type=Path, required=True)
    p.set_defaults(func=cmd_check_contract)

    p = sub.add_parser("eval", help="avalia o redator nos cenários do demo")
    p.add_argument("--writer", choices=["agent", "template"], default="agent")
    p.add_argument("--seeds", type=int, default=3)
    p.add_argument(
        "--seed-start",
        type=int,
        default=42,
        help="primeira seed (42-44 para ajustar o prompt; 100+ para confirmar)",
    )
    p.add_argument(
        "--compare",
        action="store_true",
        help="roda também o template nos mesmos casos e escreve comparacao.md",
    )
    p.add_argument("--scenarios", nargs="*", default=None, help="padrão: todos")
    p.add_argument("--out", default="evals/results")
    p.set_defaults(func=cmd_eval)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
