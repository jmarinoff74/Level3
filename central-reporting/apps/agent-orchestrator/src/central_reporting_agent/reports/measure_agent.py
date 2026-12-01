"""Read the DAX the rule-based reader cannot, with a model, into L3 queries.

``reports.measures`` reads simple DAX (aggregates, DIVIDE, CALCULATE with plain
filters). Report measures are often more: variables, MEDIANX over a filtered
table, SWITCH on a selection, or text for labels and tooltips. This sends those
measures, the DAX of the measures they call, the L3 columns of the tables the
report maps to and the Power BI to L3 column pairs, to the model once per upload,
and asks for each measure one of:

- ``simple``: one aggregate (count, sum, avg, min, max) of an L3 column, or a row
  count, with optional equality / IN / comparison filters;
- ``ratio``: one such aggregate over another, on the same L3 table;
- ``text``: the measure only produces text (labels, messages, tooltips);
- ``unsupported``: no faithful single query exists (say why).

The answer is never trusted as is: ``validate`` keeps only tables, columns,
aggregates and filters that exist in L3, and every kept reading is marked
approximate. Unsupported or rejected ones stay a BYOP follow-up for the user.

Settings: ``BYOP_MEASURE_MODEL`` (default ``OPENAI_MODEL``),
``BYOP_MEASURE_REASONING_EFFORT`` (default ``OPENAI_REASONING_EFFORT``, then low),
``BYOP_MEASURE_AGENT=off`` to turn the step off.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal, cast

from pydantic import BaseModel

LOGGER = logging.getLogger(__name__)

_MAX_EXPRESSION_CHARS = 3000
_MAX_MEASURES = 80
_TIMEOUT_SECONDS = 180
_AGGS = frozenset({"count", "sum", "avg", "median", "min", "max"})
_OPS = frozenset({"eq", "ne", "in", "gt", "gte", "lt", "lte"})

INSTRUCTIONS = """You translate Power BI DAX measures into queries over L3 tables.

For each measure in `measures`, return exactly one reading:
- kind "simple": `value` is one aggregate over ONE L3 table: agg count|sum|avg|min|max of a column, or
  column "*" with agg "count" to count rows; `filters` are AND-ed conditions on columns of the same table
  (op eq|ne|in|gt|gte|lt|lte; `value` for one value, `values` for in).
- kind "ratio": `numerator` and `denominator` are two such aggregates on the SAME L3 table; set `percent`
  true when the measure is a share or rate shown as a percentage.
- kind "text": the measure only returns text (labels, titles, messages, tooltips, icons, colours).
- kind "unsupported": no single query of the shapes above gives the same number; say why in `explanation`.

Rules:
- A chart reads ONE L3 table, so prefer a table from the measure's `charted_with` (the L3 tables the other
  fields of its visuals come from): read the figure there when that table has the columns it needs, and pick
  another table only when it does not.
- `l3_candidates` lists the permitted datasets for a measure when present. A candidate may already serve its
  KPI as a column. Use it when its meaning and grain match the DAX, including its exact step and row filters.
  A similar name alone does not establish equivalence.
- Use only tables in `l3_tables` and only their listed columns, spelled exactly. `column_map` gives the L3
  column behind a Power BI column (key "Table.Column").
- A measure that calls another measure reads through it: its DAX is in `called_measures`.
- An empty `dax` means the file had no data model: read the measure from its name only when the name
  says plainly what it counts (e.g. "Batch Count"), otherwise answer "unsupported".
- Selection logic (SELECTEDVALUE, ISFILTERED, HASONEVALUE, SWITCH on a slicer) is applied by the report's
  filters; read the branch the report shows when nothing is selected (the default or first branch), and name
  that branch in `explanation`.
- Time since a timestamp (NOW() - MAX(x), "last refresh", "hours ago"): read max of that timestamp column;
  the report then shows when it happened instead of how long ago, so say so in `explanation`.
- Preserve the DAX aggregation, row grain and filters. If the available query shapes cannot express the
  measure faithfully, return "unsupported" with the missing capability. Do not substitute an average for
  a median, a row count for a distinct count, or drop a filter to produce an answer.
- `explanation`: one short sentence a report owner can check, e.g. "Average of lead_time_days over released
  batches; the Power BI measure is a median."
"""


class Condition(BaseModel):
    column: str
    op: Literal["eq", "ne", "in", "gt", "gte", "lt", "lte"]
    value: str | None
    values: list[str] | None


class Part(BaseModel):
    column: str
    agg: Literal["count", "sum", "avg", "median", "min", "max"]
    filters: list[Condition]


class Reading(BaseModel):
    name: str
    kind: Literal["simple", "ratio", "text", "unsupported"]
    dataset: str | None
    value: Part | None
    numerator: Part | None
    denominator: Part | None
    percent: bool
    explanation: str


class Readings(BaseModel):
    measures: list[Reading]


def enabled() -> bool:
    return (os.getenv("BYOP_MEASURE_AGENT") or "on").strip().lower() not in ("off", "0", "false", "no")


def median_enabled() -> bool:
    """Opt in only after the configured MCP has deployed median support."""
    return (os.getenv("BYOP_MCP_MEDIAN_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def instructions() -> str:
    if not median_enabled():
        return INSTRUCTIONS
    return INSTRUCTIONS.replace("agg count|sum|avg|min|max", "agg count|sum|avg|median|min|max") + (
        "\nThe MCP also supports agg median on numeric columns. Use it only when the DAX's row grain, "
        "filters and input expression are equivalent; a median over rows need not equal a MEDIANX over entities. "
        "Prefer that exact median to an average whenever those conditions hold."
    )


def _called(name: str, by_name: Mapping[str, Mapping[str, Any]], seen: set[str], depth: int = 0) -> None:
    expression = str(by_name.get(name, {}).get("expression") or "")
    for ref in re.findall(r"\[([^\]]+)\]", expression):
        if ref in by_name and ref not in seen and depth < 3:
            seen.add(ref)
            _called(ref, by_name, seen, depth + 1)


def _trim(text: Any) -> str:
    return str(text or "")[:_MAX_EXPRESSION_CHARS]


def request_payload(
    names: Sequence[str],
    extraction: Mapping[str, Any],
    tables: Mapping[str, Mapping[str, str]],
    column_map: Mapping[str, str],
    used_with: Mapping[str, Sequence[str]] | None = None,
    candidates: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    by_name = {m["name"]: m for m in extraction.get("measures") or []}
    called: set[str] = set()
    for name in names:
        _called(name, by_name, called)
    return {
        "measures": [
            {
                "name": n,
                "home_table": by_name.get(n, {}).get("table"),
                "dax": _trim(by_name.get(n, {}).get("expression")),
                "charted_with": list((used_with or {}).get(n, [])),
                "l3_candidates": list((candidates or {}).get(n, [])),
            }
            for n in names[:_MAX_MEASURES]
        ],
        "called_measures": {
            n: _trim(by_name[n].get("expression")) for n in sorted(called - set(names)) if n in by_name
        },
        "l3_tables": {t: [{"column": c, "type": k} for c, k in sorted(cols.items())] for t, cols in tables.items()},
        "column_map": dict(column_map),
        "relationships": list(extraction.get("relationships") or [])[:200],
    }


async def read_measures(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One model call for every measure in the payload; [] when the step is off or fails."""
    if not enabled() or not payload.get("measures") or not payload.get("l3_tables"):
        return []
    from openai import AsyncOpenAI

    model = os.getenv("BYOP_MEASURE_MODEL") or os.getenv("OPENAI_MODEL")
    if not model:
        LOGGER.info("no BYOP_MEASURE_MODEL or OPENAI_MODEL; skipping the measure step")
        return []
    effort = (os.getenv("BYOP_MEASURE_REASONING_EFFORT") or os.getenv("OPENAI_REASONING_EFFORT") or "low").strip()
    try:
        response = await AsyncOpenAI(timeout=_TIMEOUT_SECONDS).responses.parse(
            model=model,
            instructions=INSTRUCTIONS,
            input=json.dumps(payload, default=str),
            reasoning=cast(Any, {"effort": effort}),
            text_format=Readings,
        )
    except Exception as error:  # the measures stay follow-ups for the user
        LOGGER.warning("BYOP measure step failed: %s", error)
        return []
    parsed = response.output_parsed
    return [reading.model_dump() for reading in parsed.measures] if parsed else []


def typed(value: str | None, kind: str) -> Any:
    if value is None:
        return None
    if kind == "number":
        try:
            number = float(value)
        except ValueError:
            return value
        return int(number) if number.is_integer() else number
    if kind == "boolean":
        return value.strip().lower() in ("true", "1", "yes")
    return value


def _part(raw: Mapping[str, Any] | None, columns: Mapping[str, str]) -> dict[str, Any] | None:
    if not raw or raw.get("agg") not in _AGGS:
        return None
    if raw.get("agg") == "median" and not median_enabled():
        return None
    column = str(raw.get("column") or "")
    if column != "*" and column not in columns:
        return None
    if column == "*" and raw["agg"] != "count":
        return None
    if raw["agg"] in ("sum", "avg", "median") and columns.get(column) != "number":
        return None
    filters = []
    for condition in raw.get("filters") or []:
        target = condition.get("column")
        if target not in columns or condition.get("op") not in _OPS:
            return None
        kind = columns[target]
        if condition["op"] == "in":
            filters.append(
                {"column": target, "op": "in", "value": [typed(v, kind) for v in condition.get("values") or []]}
            )
        else:
            filters.append({"column": target, "op": condition["op"], "value": typed(condition.get("value"), kind)})
    return {"column": column, "agg": raw["agg"], "filters": filters}


def validate(reading: Mapping[str, Any], tables: Mapping[str, Mapping[str, str]]) -> dict[str, Any] | None:
    """A model reading as a value the report service runs, or None when anything in it is not in L3."""
    kind = reading.get("kind")
    note = str(reading.get("explanation") or "").strip()[:300]
    if kind == "text":
        return {"kind": "text", "note": note}
    if kind not in ("simple", "ratio"):
        return None
    dataset = reading.get("dataset")
    columns = tables.get(dataset or "")
    if not columns:
        return None
    fmt = "percent" if reading.get("percent") else "number"
    if kind == "simple":
        part = _part(reading.get("value"), columns)
        if part is None:
            return None
        if part["agg"] in ("min", "max") and columns.get(part["column"]) == "date":
            fmt = "date"
        return {"kind": "simple", "dataset": dataset, **part, "format": fmt, "approximate": True, "note": note}
    top, bottom = _part(reading.get("numerator"), columns), _part(reading.get("denominator"), columns)
    if top is None or bottom is None:
        return None
    return {
        "kind": "ratio",
        "dataset": dataset,
        "numerator": {**top, "dataset": dataset},
        "denominator": {**bottom, "dataset": dataset},
        "format": fmt,
        "approximate": True,
        "note": note,
    }
