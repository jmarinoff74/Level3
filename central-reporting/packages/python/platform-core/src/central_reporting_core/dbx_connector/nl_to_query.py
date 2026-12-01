"""Natural language -> validated query spec -> rows.

Deliberately narrow in scope: the LLM only ever proposes a single-table,
PostgREST-shaped filter request (the ``query_spec.QuerySpec`` shape). It never
sees or emits SQL text, and it's never asked to invent joins or aggregations —
those are handled by dedicated, hand-written functions in ``analytics.py``
instead, exactly the "homepage uses curated queries, chat uses NL for
exploratory single-table browsing" split described in the connector design.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from central_reporting_core.dbx_connector import catalog, connection, query_spec
from central_reporting_core.dbx_connector.query_spec import QuerySpec

_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.5")
_MAX_REPAIR_ATTEMPTS = 1


class GeneratedFilter(BaseModel):
    column: str
    operator: str
    value: str = Field(
        description="Always a plain string. For the 'in' operator, use a comma-separated list of values."
    )


class GeneratedQuerySpec(BaseModel):
    table: str = Field(description="One of the approved table names, unqualified (no schema prefix).")
    columns: list[str] | None = Field(None, description="Columns to return; omit to return all approved columns.")
    filters: list[GeneratedFilter] = Field(default_factory=list)
    order: str | None = Field(None, description="'<column>' or '<column>.desc'.")
    limit: int | None = Field(None, description="Row cap; omit for the default.")


@dataclass(frozen=True)
class QueryResult:
    ok: bool
    rows: list[dict[str, Any]]
    spec: QuerySpec | None
    reason: str | None = None


def _system_prompt() -> str:
    return (
        "You translate one natural-language question into a single structured, "
        "read-only query request against an approved Databricks table. You never "
        "write SQL — only the fields below.\n\n"
        f"{catalog.prompt_context()}\n\n"
        "Rules:\n"
        "- Pick exactly one table from the list above; use its unqualified name.\n"
        "- Only reference columns that are listed for that table.\n"
        "- Allowed filter operators: eq, neq, gt, gte, lt, lte, like, ilike, in, is.\n"
        "- Filter values are always plain strings; for 'in', use a comma-separated string.\n"
        "- For 'like'/'ilike', use '*' as the wildcard character (PostgREST syntax), "
        "e.g. '*Rieti*' — never SQL-style '%'.\n"
        "- If the question spans multiple tables or needs counting/averaging/grouping, "
        "pick the single most relevant table and filter it as precisely as you can — "
        "aggregation across tables is handled separately, not by you.\n"
        "- Always propose a sensible row limit (default 200, never above 5000)."
    )


def _to_raw_dict(parsed: GeneratedQuerySpec) -> dict[str, Any]:
    raw: dict[str, Any] = {"table": parsed.table}
    if parsed.columns:
        raw["columns"] = parsed.columns
    if parsed.filters:
        raw_filters = []
        for f in parsed.filters:
            value: Any = f.value
            if f.operator == "in":
                value = [v.strip() for v in f.value.split(",") if v.strip()]
            raw_filters.append({"column": f.column, "operator": f.operator, "value": value})
        raw["filters"] = raw_filters
    if parsed.order:
        raw["order"] = parsed.order
    if parsed.limit is not None:
        raw["limit"] = parsed.limit
    return raw


async def _generate(client: AsyncOpenAI, question: str, *, repair_hint: str | None = None) -> GeneratedQuerySpec | None:
    input_text = (
        question if repair_hint is None else f"{question}\n\nYour previous attempt was rejected: {repair_hint}. Fix it."
    )
    response = await client.responses.parse(
        model=_MODEL,
        instructions=_system_prompt(),
        input=input_text,
        text_format=GeneratedQuerySpec,
    )
    return response.output_parsed


async def ask(question: str) -> QueryResult:
    """Generate, validate, and execute a query for a natural-language question."""
    client = AsyncOpenAI()
    parsed = await _generate(client, question)
    if parsed is None:
        return QueryResult(ok=False, rows=[], spec=None, reason="Could not turn that question into a query.")

    result = query_spec.validate(_to_raw_dict(parsed))
    attempts = 0
    while not result.ok and attempts < _MAX_REPAIR_ATTEMPTS:
        attempts += 1
        parsed = await _generate(client, question, repair_hint=result.reason)
        if parsed is None:
            break
        result = query_spec.validate(_to_raw_dict(parsed))

    if not result.ok or result.spec is None:
        return QueryResult(ok=False, rows=[], spec=None, reason=result.reason)

    rows = await connection.fetch(result.spec)
    return QueryResult(ok=True, rows=rows, spec=result.spec)


async def run(spec: QuerySpec) -> QueryResult:
    """Execute an already-validated spec (e.g. replaying a stored canvas section)."""
    rows = await connection.fetch(spec)
    return QueryResult(ok=True, rows=rows, spec=spec)
