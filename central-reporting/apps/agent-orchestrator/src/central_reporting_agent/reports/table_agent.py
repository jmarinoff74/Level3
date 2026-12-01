"""Work out the L3 table, columns and row filter for what ``match_report_to_l3`` left open.

The matcher compares names and columns. A Power BI table is often a reshaped copy
of a view (renamed columns, a row filter, duplicates removed) and an L3 table
often holds a wider or longer shape of the same data, so the matcher misses it.
This does what a person would: for each open table it gives the model

- the table's Power Query (the Databricks view it reads, its renames and filters),
  with the queries it starts from,
- the columns the report's visuals use, and the DAX of those Power BI calculates,
- L3 candidates from the Databricks MCP's ``discover`` search and the matcher,
  each with its columns from ``describe_table``,

and asks for the L3 table, the L3 column behind each used column, and a row
filter when the L3 table holds more rows than the Power BI table (one product's
rows, only rows with a parent batch). Every answer is checked against those L3
columns; an answer the model is not sure of becomes the suggestion of a BYOP
follow-up instead of a mapping.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping, Sequence
from typing import Any, Literal, cast

from pydantic import BaseModel

from central_reporting_agent.reports import measure_agent
from central_reporting_agent.reports.pbir.sources import SourceResolver

LOGGER = logging.getLogger(__name__)

_MAX_COLUMNS_PER_TABLE = 160
_MAX_LINEAGE_CHARS = 6000
_TIMEOUT_SECONDS = 180

INSTRUCTIONS = """You map Power BI model tables onto L3 tables in Databricks.

For each entry in `tables` (a Power BI table the name matcher could not place, or whose columns it could not
all map), answer:
- `l3_table`: the L3 table, from that entry's `candidates` only, that holds the same data; null when none does.
- `columns`: for every name in `used_columns`, the L3 column of that table holding the same values. L3 often
  names it differently (`order_no` as `order_id`, `state_name` as `order_status`): give the column with the
  same meaning. Null only when no column of that table has that meaning. Read the Power Query: it renames
  source columns and shows the Databricks view the table reads. When it starts from another query, that query
  follows it under a `// query <name>` line: follow the chain to the view. A column the Power Query computes may still exist in L3
  under its meaning. `calculated_columns` gives the DAX of used columns Power BI computes: map one only when an
  L3 column holds the same value, else null.
- `filters`: row conditions (AND-ed) that make the L3 table hold the same rows as the Power BI table, e.g. when
  the Power Query keeps only rows where a column is not null, or the L3 table also holds other products or
  relationship sources. Use op not_null / is_null without a value, eq / ne / in / gt / gte / lt / lte with one.
  Leave empty when no filter is needed.
- `confident`: about the table and the filters only (columns you are unsure of are already null): true when
  `l3_table` holds the same rows once the filters are applied.
- `explanation`: one short sentence a report owner can check, naming the L3 table and any filter.
Use only listed tables and their listed columns, spelled exactly. Never invent one.
"""


class Pair(BaseModel):
    pbix: str
    l3: str | None


class RowFilter(BaseModel):
    column: str
    op: Literal["eq", "ne", "in", "gt", "gte", "lt", "lte", "not_null", "is_null"]
    value: str | None
    values: list[str] | None


class TableAnswer(BaseModel):
    pbix_table: str
    l3_table: str | None
    columns: list[Pair]
    filters: list[RowFilter]
    confident: bool
    explanation: str


class TableAnswers(BaseModel):
    tables: list[TableAnswer]


def lineage(table: str, queries: Mapping[str, str]) -> str | None:
    """The table's Power Query, followed by the queries it starts from (``Source = other_query``)."""
    resolver = SourceResolver(queries)
    parts: list[str] = []
    seen = {table}
    pending = [table]
    while pending and sum(len(p) for p in parts) < _MAX_LINEAGE_CHARS:
        name = pending.pop(0)
        text = str(queries.get(name) or "")
        if not text:
            continue
        parts.append(text if name == table else f"// query {name}\n{text}")
        for other in resolver.references(name):
            if other not in seen:
                seen.add(other)
                pending.append(other)
    return "\n\n".join(parts)[:_MAX_LINEAGE_CHARS] or None


def request_entry(
    table: str,
    used_columns: Sequence[str],
    query: str | None,
    current: str | None,
    candidates: Mapping[str, Mapping[str, str]],
    calculated: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "pbix_table": table,
        "used_columns": list(used_columns),
        "calculated_columns": {c: (calculated or {})[c] for c in used_columns if c in (calculated or {})} or None,
        "power_query": (query or "")[:_MAX_LINEAGE_CHARS] or None,
        "current_l3_table": current,
        "candidates": {
            name: [
                {"column": c, "type": t}
                for c, t in list(sorted(columns.items()))[:_MAX_COLUMNS_PER_TABLE]
                if not c.upper().startswith("AUD_")
            ]
            for name, columns in candidates.items()
        },
    }


async def read_tables(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One model call for every open table; [] when the step is off or fails."""
    if not measure_agent.enabled() or not entries:
        return []
    from openai import AsyncOpenAI

    model = os.getenv("BYOP_MEASURE_MODEL") or os.getenv("OPENAI_MODEL")
    if not model:
        return []
    effort = (os.getenv("BYOP_MEASURE_REASONING_EFFORT") or os.getenv("OPENAI_REASONING_EFFORT") or "low").strip()
    try:
        response = await AsyncOpenAI(timeout=_TIMEOUT_SECONDS).responses.parse(
            model=model,
            instructions=INSTRUCTIONS,
            input=json.dumps({"tables": list(entries)}, default=str),
            reasoning=cast(Any, {"effort": effort}),
            text_format=TableAnswers,
        )
    except Exception as error:  # the tables stay follow-ups for the user
        LOGGER.warning("BYOP table step failed: %s", error)
        return []
    parsed = response.output_parsed
    return [answer.model_dump() for answer in parsed.tables] if parsed else []


def validate(answer: Mapping[str, Any], candidates: Mapping[str, Mapping[str, str]]) -> dict[str, Any] | None:
    """An answer as a mapping the binding applies, or None when its table or columns are not in L3."""
    dataset = answer.get("l3_table")
    columns = candidates.get(dataset or "")
    if not columns:
        return None
    pairs = {str(p["pbix"]): p["l3"] for p in answer.get("columns") or [] if p.get("l3") in columns}
    filters = []
    for condition in answer.get("filters") or []:
        column, op = condition.get("column"), condition.get("op")
        if column not in columns:
            return None
        if op in ("not_null", "is_null"):
            filters.append({"column": column, "op": "notnull" if op == "not_null" else "isnull", "value": None})
            continue
        kind = columns[column]
        if op == "in":
            values = [measure_agent.typed(v, kind) for v in condition.get("values") or []]
            filters.append({"column": column, "op": "in", "value": values})
        else:
            filters.append({"column": column, "op": op, "value": measure_agent.typed(condition.get("value"), kind)})
    return {
        "dataset": dataset,
        "columns": pairs,
        "filters": filters,
        "confident": bool(answer.get("confident")),
        "note": str(answer.get("explanation") or "").strip()[:300],
    }
