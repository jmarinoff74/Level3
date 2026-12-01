"""Static ``.pbix`` extraction via ``pbixray`` — no PowerBI tenant credentials
needed, works entirely from the uploaded file.

Verified against the two real sample reports at
``takgen/powerbi_data/*.pbix`` (both Databricks-sourced): ``PBIXRay.tables``
is a plain list of table names; ``PBIXRay.schema`` is a
``TableName/ColumnName/PandasDataType`` DataFrame covering every table
(including PowerBI's own auto-generated date tables); ``PBIXRay.power_query``
is a ``TableName/Expression`` DataFrame of each table's Power Query M source
(present for imported tables, absent for calculated/DAX-only tables);
``PBIXRay.dax_measures`` is a
``TableName/Name/Expression/DisplayFolder/Description`` DataFrame. This
module's structures mirror those four things directly rather than inventing
a different shape.

``PBIXRay.get_table``/``iter_table`` additionally expose the model's own
*cached row data* — not just schema. Verified against a real uploaded
report: a table named "On Time" actually contains 14,110 real rows (PO
numbers, batch numbers, brand strings, computed Days-Late values) baked
into the PBIX itself. ``ParsedTable.sample_rows`` pulls a handful of these
via ``_sample_real_rows`` — bounded to a few VertiPaq segments, not the
whole table — so the tracing prompt can search the database for concrete,
known values (a real PO number, a real batch number) instead of guessing
from table/column names alone. This is deliberately the *primary* signal in
``orchestrator.py``'s tracing prompt; name/DAX/M-code-based reasoning is the
fallback for when no real data survived (calculated/DAX-only tables) or
sample values alone don't resolve an ambiguity.

``PBIXRay(path)`` does blocking file I/O (it's not an async API) — callers
must invoke :func:`parse_pbix` via ``asyncio.to_thread``, not directly from
an async handler.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ParsedColumn:
    name: str
    data_type: str


@dataclass(frozen=True)
class ParsedTable:
    name: str
    columns: tuple[ParsedColumn, ...]
    m_expression: str | None
    # A handful of REAL cached rows from the PBIX's own VertiPaq data model —
    # e.g. an actual PO number, batch number, brand string the report
    # displays — not just column names/types. Empty when the table has no
    # cached data (a calculated/DAX-only table) or sampling failed; never
    # required for tracing to proceed. See module docstring for why this
    # takes priority over name-based guessing in the tracing prompt.
    sample_rows: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True)
class ParsedMeasure:
    table: str
    name: str
    expression: str
    display_folder: str | None


@dataclass(frozen=True)
class ParsedReport:
    tables: tuple[ParsedTable, ...]
    measures: tuple[ParsedMeasure, ...]

    def table(self, name: str) -> ParsedTable | None:
        return next((t for t in self.tables if t.name == name), None)


class PbixParseError(Exception):
    pass


_SAMPLE_MAX_ROWS = 3
_SAMPLE_MAX_VALUE_CHARS = 60
# Defensive cap only — real reports in this workspace decode in low single-
# digit seconds even with every table's full data included (verified: 3.6s
# total for a 14-table, 14k-row report). This just guards against a
# pathologically huge outlier table blowing up parse time.
_SAMPLE_SKIP_ABOVE_ROWS = 2_000_000


def _cell_to_str(value: object) -> str | None:
    import pandas as pd

    if value is None or bool(pd.isna(value)):
        return None
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    stripped = text.strip()
    # Padding/placeholder rows in real PBIX exports aren't always true NaN —
    # a concatenated-key column can hold e.g. " |  | " (separators around
    # blank parts) even when every real column on that row is null. Treat a
    # value with no non-separator characters as blank too, not just "".
    if not stripped or not stripped.strip(" |,;/-_"):
        return None
    if len(text) > _SAMPLE_MAX_VALUE_CHARS:
        text = text[:_SAMPLE_MAX_VALUE_CHARS] + "…"
    return text


def _sample_real_rows(model: object, table_name: str) -> tuple[dict[str, str], ...]:
    """A few of the richest (most-populated) real rows from this table's
    actual cached data.

    Decodes the whole table (``get_table``) and ranks rows by how many
    non-blank cells they have, rather than trusting row order or
    ``dropna``: PBIX exports commonly pad the start of a table with rows
    that are blank in every meaningful column (verified against a real
    report — the first ~6500 of 14110 rows in one "On Time"-named table were
    all blank, some with placeholder separator characters like ``" |  | "``
    rather than true nulls, before real data began). Never raises — a table
    with no real rows (calculated/DAX-only) or that fails to decode just
    yields ``()``. Richness is scored column-by-column (vectorized pandas
    ops), not via a Python-level loop over every row — a real table here can
    have tens of thousands of rows, and this parse already runs once, live,
    in the request path (see the earlier ``_pending_charted_measures`` fix
    for why redundant per-row Python work in this path is worth avoiding)."""
    import pandas as pd

    try:
        df = model.get_table(table_name)
        if df.shape[0] > _SAMPLE_SKIP_ABOVE_ROWS or df.shape[0] == 0:
            return ()
    except Exception:  # noqa: BLE001 - best-effort; must never break the load-bearing schema parse
        return ()

    try:
        richness = pd.Series(0, index=df.index)
        for col in df.columns:
            series = df[col]
            informative = series.notna()
            if series.dtype == object or isinstance(series.dtype, pd.StringDtype):
                stripped = series.astype(str).str.strip().str.strip(" |,;/-_")
                informative &= stripped != ""
            richness = richness + informative.astype(int)

        top_n = richness.nlargest(_SAMPLE_MAX_ROWS)
        if top_n.empty or top_n.iloc[0] == 0:
            return ()
        top_rows = df.loc[top_n.index]
    except Exception:  # noqa: BLE001 - a scoring hiccup must not lose the sample entirely
        top_rows = df.head(_SAMPLE_MAX_ROWS)

    collected: list[dict[str, str]] = []
    for _, row in top_rows.iterrows():
        row_dict: dict[str, str] = {}
        for col, value in row.items():
            text = _cell_to_str(value)
            if text is not None:
                row_dict[str(col)] = text
        if row_dict:
            collected.append(row_dict)
    return tuple(collected)


def parse_pbix(path: str | Path) -> ParsedReport:
    """Blocking. Run via ``asyncio.to_thread(parse_pbix, path)``."""
    try:
        from pbixray import PBIXRay
    except ImportError as error:  # pragma: no cover - dependency is declared in pyproject.toml
        raise PbixParseError("pbixray is not installed") from error

    try:
        model = PBIXRay(str(path))
    except Exception as error:
        raise PbixParseError(f"could not open {path!r} as a .pbix file: {error}") from error

    try:
        m_source_by_table: dict[str, str] = {}
        power_query = model.power_query
        if power_query is not None and not power_query.empty:
            for _, row in power_query.iterrows():
                m_source_by_table[str(row["TableName"])] = str(row["Expression"])

        columns_by_table: dict[str, list[ParsedColumn]] = {}
        schema = model.schema
        if schema is not None and not schema.empty:
            for _, row in schema.iterrows():
                table_name = str(row["TableName"])
                columns_by_table.setdefault(table_name, []).append(
                    ParsedColumn(name=str(row["ColumnName"]), data_type=str(row["PandasDataType"]))
                )

        table_names = list(model.tables) if model.tables is not None else list(columns_by_table.keys())
        tables = tuple(
            ParsedTable(
                name=name,
                columns=tuple(columns_by_table.get(name, [])),
                m_expression=m_source_by_table.get(name),
                sample_rows=_sample_real_rows(model, name),
            )
            for name in table_names
        )

        measures: list[ParsedMeasure] = []
        dax_measures = model.dax_measures
        if dax_measures is not None and not dax_measures.empty:
            for _, row in dax_measures.iterrows():
                display_folder = row.get("DisplayFolder")
                measures.append(
                    ParsedMeasure(
                        table=str(row["TableName"]),
                        name=str(row["Name"]),
                        expression=str(row["Expression"]),
                        display_folder=str(display_folder) if display_folder else None,
                    )
                )

        return ParsedReport(tables=tables, measures=tuple(measures))
    finally:
        model.close()
