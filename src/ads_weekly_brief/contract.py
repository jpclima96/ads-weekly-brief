"""Data contract: the tables this project reads, as produced by Framework-Meta-Ads.

Types were checked against a DuckDB built by the framework's own `ads-demo`
(dbt-duckdb). Integers are compared as a family because `sum(bigint)` yields
HUGEINT in DuckDB and INT64 in BigQuery.
"""

from __future__ import annotations

import duckdb

INTEGER = "integer"
FLOAT = "float"
STRING = "string"
DATE = "date"

CONTRACT: dict[str, dict[str, str]] = {
    "fct_campaign_daily": {
        "event_date": DATE,
        "channel": STRING,
        "account_id": STRING,
        "campaign_id": STRING,
        "campaign_name": STRING,
        "impressions": INTEGER,
        "clicks": INTEGER,
        "spend": FLOAT,
        "conversions": FLOAT,
        "conversion_value": FLOAT,
        "cpc": FLOAT,
        "ctr": FLOAT,
        "cpm": FLOAT,
        "cpa": FLOAT,
        "roas": FLOAT,
    },
    "fct_conversion_reconciliation": {
        "event_date": DATE,
        "channel": STRING,
        "platform_conversions": FLOAT,
        "server_conversions": INTEGER,
        "platform_value": FLOAT,
        "server_value": FLOAT,
        "server_capture_rate": FLOAT,
    },
}

_FAMILIES = {
    "DATE": DATE,
    "VARCHAR": STRING,
    "HUGEINT": INTEGER,
    "BIGINT": INTEGER,
    "INTEGER": INTEGER,
    "DOUBLE": FLOAT,
    "FLOAT": FLOAT,
}


def check_contract(con: duckdb.DuckDBPyConnection, catalog: str | None = None) -> list[str]:
    """Return a list of human-readable violations (empty list = contract satisfied)."""
    problems: list[str] = []
    for table, columns in CONTRACT.items():
        name = f"{catalog}.{table}" if catalog else table
        try:
            described = con.execute(f"describe {name}").fetchall()
        except duckdb.Error:
            problems.append(f"tabela ausente: {table}")
            continue
        actual = {row[0]: _FAMILIES.get(str(row[1]).upper(), str(row[1])) for row in described}
        for column, family in columns.items():
            if column not in actual:
                problems.append(f"{table}.{column}: coluna ausente")
            elif actual[column] != family:
                problems.append(f"{table}.{column}: esperado {family}, encontrado {actual[column]}")
    return problems
