"""Dynamic note bindings — let a canvas ``note`` section embed a live,
allow-listed value in its prose instead of a static number, so notes stay
accurate on every reopen exactly like ``dbxChart``/``dbxTable`` sections do.

Same security boundary as ``query_spec.py``: every binding is validated
through the same table/column/operator allow-list before any fetch happens.
There is no free-form formula language here — just a small fixed vocabulary
of aggregate functions (``count``, ``sum``, ``avg``, ``min``, ``max``,
``latest``) applied to an already-validated, already-fetched set of rows.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from central_reporting_core.dbx_connector import connection, query_spec

AGGREGATES: frozenset[str] = frozenset({"count", "sum", "avg", "min", "max", "latest"})


@dataclass(frozen=True)
class BindingResult:
    ok: bool
    value: Any = None
    reason: str | None = None


async def resolve_binding(raw: dict[str, Any]) -> BindingResult:
    """Validate and compute one binding: ``{table, filters?, aggregate, column?, order?, limit?}``."""
    if not isinstance(raw, dict):
        return BindingResult(ok=False, reason="binding must be an object")

    aggregate = raw.get("aggregate")
    if aggregate not in AGGREGATES:
        return BindingResult(ok=False, reason=f"'aggregate' must be one of {sorted(AGGREGATES)}")

    column = raw.get("column")
    if aggregate != "count" and not (isinstance(column, str) and column):
        return BindingResult(ok=False, reason="'column' is required for non-count aggregates")

    order = raw.get("order")
    limit = raw.get("limit")
    if aggregate == "latest":
        order = order or (f"{column}.desc" if isinstance(column, str) else None)
        limit = limit or 1

    fetch_spec: dict[str, Any] = {
        "table": raw.get("table"),
        "filters": raw.get("filters"),
        "columns": [column] if isinstance(column, str) else None,
        "order": order,
        "limit": limit if limit is not None else query_spec.MAX_LIMIT,
    }
    result = query_spec.validate({k: v for k, v in fetch_spec.items() if v is not None})
    if not result.ok or result.spec is None:
        return BindingResult(ok=False, reason=result.reason)

    rows = await connection.fetch(result.spec)
    return BindingResult(ok=True, value=_aggregate(aggregate, column, rows))


def _aggregate(aggregate: str, column: str | None, rows: list[dict[str, Any]]) -> Any:
    if aggregate == "count":
        return len(rows)
    values = [r.get(column) for r in rows if column and r.get(column) is not None]
    if aggregate == "latest":
        return values[0] if values else None
    numeric = [float(v) for v in values if isinstance(v, (int, float))]
    if not numeric:
        return None
    if aggregate == "sum":
        return sum(numeric)
    if aggregate == "avg":
        return sum(numeric) / len(numeric)
    if aggregate == "min":
        return min(numeric)
    if aggregate == "max":
        return max(numeric)
    return None
