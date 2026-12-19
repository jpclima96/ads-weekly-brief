"""Read-only access to the marts and execution of the named .sql files.

The source DuckDB file is attached READ_ONLY to an in-memory database, so the
session can create temporary working tables (see sql/prepare_*.sql) without ever
writing to the source. Values always go in as named parameters ($name).
"""

from __future__ import annotations

import re
from datetime import date
from importlib import resources
from pathlib import Path
from typing import Any

import duckdb

from ads_weekly_brief.contract import CONTRACT, check_contract

_PARAM = re.compile(r"\$([a-z_][a-z0-9_]*)")


def _bind(sql: str, params: dict[str, Any] | None) -> dict[str, Any]:
    """Keep only the parameters the SQL references (DuckDB rejects extra ones)."""
    wanted = set(_PARAM.findall(sql))
    params = params or {}
    missing = wanted - params.keys()
    if missing:
        raise KeyError(f"Parâmetros ausentes para a consulta: {sorted(missing)}")
    return {k: v for k, v in params.items() if k in wanted}


class DataContractError(RuntimeError):
    """The database does not have the tables/columns this project expects."""


def load_sql(name: str) -> str:
    """Load `src/ads_weekly_brief/sql/<name>.sql`."""
    return resources.files("ads_weekly_brief.sql").joinpath(f"{name}.sql").read_text()


class Warehouse:
    def __init__(self, path: str | Path):
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Banco DuckDB não encontrado: {path}")
        self.path = path
        # One thread: float sums always add rows in the same order, so a value that sits on a
        # rounding boundary (e.g. 1.825,50) is displayed the same way in every run.
        self.con = duckdb.connect(":memory:", config={"threads": 1})
        escaped = str(path).replace("'", "''")
        self.con.execute(f"attach '{escaped}' as src (read_only)")
        problems = check_contract(self.con, catalog="src")
        if problems:
            self.con.close()
            raise DataContractError("; ".join(problems))
        for table in CONTRACT:
            self.con.execute(f"create view {table} as select * from src.{table}")

    def query(self, sql_name: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Run a named .sql file and return rows as dicts."""
        sql = load_sql(sql_name)
        cursor = self.con.execute(sql, _bind(sql, params))
        if cursor.description is None:
            return []
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]

    def execute(self, sql_name: str, params: dict[str, Any] | None = None) -> None:
        """Run a named .sql file that creates working tables (no result)."""
        sql = load_sql(sql_name)
        self.con.execute(sql, _bind(sql, params))

    def close(self) -> None:
        self.con.close()

    def __enter__(self) -> Warehouse:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))
