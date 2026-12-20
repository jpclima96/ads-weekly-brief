from pathlib import Path

import pytest

from ads_weekly_brief.cli import main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "2026-12-07_a_2026-12-13"
EXAMPLE_ARGS = ["--end-date", "2026-12-13", "--generated-at", "2026-12-14T08:00"]


def test_demo_command_end_to_end(tmp_path, capsys):
    code = main(
        ["demo", "--db", str(tmp_path / "d.duckdb"), "--out", str(tmp_path / "out"), *EXAMPLE_ARGS]
    )
    assert code == 0
    folder = tmp_path / "out" / "2026-12-07_a_2026-12-13"
    assert (folder / "relatorio.md").exists() and (folder / "relatorio.html").exists()
    err = capsys.readouterr().err
    assert "template (sem ANTHROPIC_API_KEY)" in err


def test_committed_example_is_up_to_date(tmp_path):
    """README's example must be exactly what the code produces today."""
    out = tmp_path / "out"
    main(
        [
            "demo",
            "--db",
            str(tmp_path / "d.duckdb"),
            "--out",
            str(out),
            "--writer",
            "template",
            *EXAMPLE_ARGS,
        ]
    )
    fresh = out / "2026-12-07_a_2026-12-13"
    for name in ("relatorio.md", "relatorio.html", "facts.json", "trace.json"):
        assert (fresh / name).read_text() == (EXAMPLE / name).read_text(), (
            f"examples/ desatualizado ({name}): regenere com "
            "`ads-brief demo --end-date 2026-12-13 --generated-at 2026-12-14T08:00 "
            "--writer template --out examples`"
        )


def test_report_and_check_contract(tmp_path, demo_db, tiny_db, capsys):
    assert main(["check-contract", "--duckdb", str(demo_db)]) == 0
    assert (
        main(
            [
                "report",
                "--duckdb",
                str(tiny_db),
                "--out",
                str(tmp_path),
                "--week-ending",
                "2026-12-13",
            ]
        )
        == 0
    )
    assert (tmp_path / "2026-12-07_a_2026-12-13" / "relatorio.md").exists()


def test_check_contract_fails_on_wrong_schema(tmp_path, capsys):
    import duckdb

    path = tmp_path / "bad.duckdb"
    con = duckdb.connect(str(path))
    con.execute("create table fct_campaign_daily (event_date varchar)")
    con.close()
    assert main(["check-contract", "--duckdb", str(path)]) == 1
    assert "NÃO atendido" in capsys.readouterr().err


def test_eval_agent_needs_a_key(capsys):
    assert main(["eval", "--writer", "agent"]) == 2


def test_bad_arguments():
    with pytest.raises(SystemExit):
        main(["demo", "--scenario", "nope"])
