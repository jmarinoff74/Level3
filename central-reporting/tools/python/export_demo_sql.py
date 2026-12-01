"""Emit the demo domains' data as Postgres DDL + INSERTs.

The repo stores a seeded generator, not rows, so there is no SQLite file to
hand over. This renders the same deterministic output as SQL so the demo data
can be deployed to Postgres and read back through the normal connectors.

    uv run --all-packages python tools/python/export_demo_sql.py [outdir]

One schema per domain, one table per dataset. Column names are quoted because
they are the real business names and contain spaces, percent signs and
parentheses ("Value Creation Actual Value (OY)", "Attainment %").
"""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path
from typing import Any, Iterable

from central_reporting_domain_gsq_leadership import mock_data as leadership
from central_reporting_domain_gsq_leadership.datasets import DATASETS as LEADERSHIP_DATASETS
from central_reporting_domain_gsq_quality import mock_data as quality
from central_reporting_domain_gsq_quality.datasets import DATASETS as QUALITY_DATASETS

DOMAINS = (
    ("gsq_leadership", leadership, LEADERSHIP_DATASETS),
    ("gsq_quality", quality, QUALITY_DATASETS),
)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
_BATCH = 200


def ident(name: str) -> str:
    """Quote an identifier, keeping the real business column name intact."""
    return '"' + name.replace('"', '""') + '"'


def column_type(rows: list[dict[str, Any]], key: str) -> str:
    seen: set[str] = set()
    for row in rows:
        value = row.get(key)
        if value is None:
            continue
        if isinstance(value, bool):
            seen.add("boolean")
        elif isinstance(value, int):
            seen.add("bigint")
        elif isinstance(value, float):
            seen.add("numeric")
        elif isinstance(value, str):
            if _ISO_TS.match(value):
                seen.add("timestamp")
            elif _ISO_DATE.match(value):
                seen.add("date")
            else:
                seen.add("text")
        else:
            seen.add("text")
    if not seen:
        return "text"
    if seen == {"bigint"}:
        return "bigint"
    if seen <= {"bigint", "numeric"}:
        return "numeric"
    if len(seen) == 1:
        return seen.pop()
    return "text"  # mixed — keep it lossless rather than guess


def literal(value: Any, pg_type: str) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)) and pg_type in {"bigint", "numeric"}:
        return str(value)
    if isinstance(value, (dt.date, dt.datetime)):
        value = value.isoformat()
    text = str(value).replace("'", "''")
    if pg_type in {"date", "timestamp"}:
        return f"'{text}'::{pg_type}"
    return f"'{text}'"


def table_sql(schema: str, table: str, rows: list[dict[str, Any]], comment: str) -> Iterable[str]:
    columns = list(rows[0].keys())
    types = {key: column_type(rows, key) for key in columns}

    yield f"-- {schema}.{table} — {len(rows)} rows"
    yield f"DROP TABLE IF EXISTS {ident(schema)}.{ident(table)};"
    cols = ",\n".join(f"  {ident(key)} {types[key]}" for key in columns)
    yield f"CREATE TABLE {ident(schema)}.{ident(table)} (\n{cols}\n);"
    safe_comment = comment.replace("'", "''")
    yield f"COMMENT ON TABLE {ident(schema)}.{ident(table)} IS '{safe_comment}';"

    col_list = ", ".join(ident(key) for key in columns)
    for start in range(0, len(rows), _BATCH):
        chunk = rows[start : start + _BATCH]
        values = ",\n".join(
            "  (" + ", ".join(literal(row.get(key), types[key]) for key in columns) + ")" for row in chunk
        )
        yield f"INSERT INTO {ident(schema)}.{ident(table)} ({col_list}) VALUES\n{values};"
    yield ""


def main() -> None:
    outdir = Path(sys.argv[1] if len(sys.argv) > 1 else "build/demo-sql")
    outdir.mkdir(parents=True, exist_ok=True)
    combined: list[str] = [
        "-- GSQ demo data for Postgres.",
        "-- Generated from the seeded in-repo generators; re-run the exporter to reproduce byte-for-byte.",
        "-- SYNTHETIC DATA ONLY. Nothing here is read from a Takeda system.",
        "",
    ]
    for schema, module, datasets in DOMAINS:
        lines = [f"CREATE SCHEMA IF NOT EXISTS {ident(schema)};", ""]
        for table, description in datasets.items():
            rows = [dict(r) for r in module.table(table)]
            if not rows:
                continue
            lines.extend(table_sql(schema, table, rows, description))
            print(f"  {schema}.{table:<24}{len(rows):>5} rows")
        path = outdir / f"{schema}.sql"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        combined.extend(lines)

    (outdir / "all-demo-data.sql").write_text("\n".join(combined) + "\n", encoding="utf-8")
    print(f"\nwritten to {outdir.resolve()}")


if __name__ == "__main__":
    main()
