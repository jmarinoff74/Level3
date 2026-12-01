"""GSQ Leadership demo data as a queryable dataset.

Answers the platform's ``QuerySpec`` from deterministic mock rows, so the generic
canvas kinds (kpi/chart/table/trend) and the chat tools work against this
domain exactly as they do against a warehouse — no second code path, and no
external database to stand up for a demo. ``DEMO_DATA_STORAGE=sqlite`` persists
the same fixture under the ignored data directory; memory is the default.

``ResultSet.meta`` carries ``demo: True`` and a source label that says the data
is synthetic, so provenance stays honest on every widget it feeds.
"""

from __future__ import annotations

import asyncio
from typing import Any, Sequence

from central_reporting_core.demo_fixture import DemoFixture

from central_reporting_agent.framework.datasets import (
    Column,
    DatasetInfo,
    Filter,
    QuerySpec,
    ResultSet,
)

from central_reporting_domain_gsq_leadership import mock_data

SOURCE = "gsq_leadership_demo (synthetic)"

DATASETS: dict[str, str] = {
    "projects": "Portfolio projects with overall and sub-indicator RAG status, owner, sponsor, site and product.",
    "value_creation": "Value-creation metrics per project: baseline, plan, target and actual for the operating year.",
    "risks_issues": "Risk and issue log with probability, impact, mitigation, owning function and due date.",
    "milestones": "Milestones with baseline versus current forecast date, and slippage in days.",
    "value_creation_history": "Target vs actual per site for FY2023-FY2026 (FY2026 is current) — use for 'previous years', 'last year', 'have we always missed', multi-year comparisons.",
    "attainment_trend": "Twelve months of value attainment per site, ending at today's number — use this for any 'better or worse', 'trend' or 'since when' question.",
    "site_scorecard": "One row per site: project health, value attainment, open risks and a quotable status driver.",
    "reporting_estate": "Reports, active usage and estimated annual cost per site.",
}

_NUMERIC_OPS = {"gt", "gte", "lt", "lte"}


class GsqLeadershipDatasets:
    """``DatasetProvider`` over the deterministic demo portfolio."""

    def __init__(self) -> None:
        # Bump when the generator's data or schema changes.
        self.fixture = DemoFixture("gsq_leadership", "1", tuple(DATASETS), mock_data.table)

    def initialize(self) -> None:
        self.fixture.initialize()

    async def list_datasets(self) -> list[DatasetInfo]:
        out: list[DatasetInfo] = []
        for name, description in DATASETS.items():
            rows = await asyncio.to_thread(self.fixture.table, name)
            columns = tuple(Column(name=key, type=_infer(rows, key)) for key in (rows[0].keys() if rows else ()))
            out.append(
                DatasetInfo(name=name, label=name.replace("_", " ").title(), description=description, columns=columns)
            )
        return out

    async def query(self, spec: QuerySpec) -> ResultSet:
        rows = list(await asyncio.to_thread(self.fixture.table, spec.dataset))
        if not rows and spec.dataset not in DATASETS:
            raise ValueError(f"unknown dataset {spec.dataset!r}; available: {', '.join(sorted(DATASETS))}")

        rows = [row for row in rows if all(_matches(row, f) for f in spec.filters)]
        rows = (
            _aggregate(rows, spec)
            if spec.measures and any(m.agg != "none" for m in spec.measures)
            else _project(rows, spec)
        )
        rows = _order(rows, spec.order)
        rows = rows[: spec.limit]
        return ResultSet.from_rows(
            rows,
            meta={
                "domain": "gsq_leadership",
                "dataset": spec.dataset,
                "source": SOURCE,
                "demo": True,
                "note": "Synthetic demo data. Shape mirrors the SPOT-AGORA Portfolio Dashboard model; values are invented.",
            },
        )

    def cache_tables(self, spec: QuerySpec) -> tuple[str, ...]:
        # Deterministic in-process fixture: nothing to invalidate.
        return ()


def _infer(rows: Sequence[dict[str, Any]], key: str) -> str:
    for row in rows:
        value = row.get(key)
        if value is None:
            continue
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, (int, float)):
            return "number"
        return "string"
    return "string"


def _matches(row: dict[str, Any], flt: Filter) -> bool:
    actual = row.get(flt.column)
    op, expected = flt.op, flt.value
    if op == "isnull":
        return actual is None
    if op == "notnull":
        return actual is not None
    if actual is None:
        return False
    if op == "in":
        values = expected if isinstance(expected, (list, tuple, set)) else [expected]
        return any(_eq(actual, v) for v in values)
    if op == "like":
        return str(expected).strip("%").lower() in str(actual).lower()
    if op == "eq":
        return _eq(actual, expected)
    if op == "ne":
        return not _eq(actual, expected)
    if op in _NUMERIC_OPS:
        left, right = _number(actual), _number(expected)
        if left is None or right is None:
            # Dates are ISO strings, so lexical comparison is chronological.
            left, right = str(actual), str(expected)
        return {"gt": left > right, "gte": left >= right, "lt": left < right, "lte": left <= right}[op]
    return True


def _eq(actual: Any, expected: Any) -> bool:
    if isinstance(actual, str) and isinstance(expected, str):
        return actual.strip().lower() == expected.strip().lower()
    return actual == expected


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _project(rows: list[dict[str, Any]], spec: QuerySpec) -> list[dict[str, Any]]:
    columns = [*spec.dimensions, *[m.column for m in spec.measures if m.agg == "none"]]
    if not columns:
        return rows
    return [{key: row.get(key) for key in columns} for row in rows]


def _aggregate(rows: list[dict[str, Any]], spec: QuerySpec) -> list[dict[str, Any]]:
    measures = [m for m in spec.measures if m.agg != "none"]
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for row in rows:
        key = tuple(row.get(dim) for dim in spec.dimensions)
        groups.setdefault(key, []).append(row)

    out: list[dict[str, Any]] = []
    for key, bucket in groups.items():
        entry: dict[str, Any] = dict(zip(spec.dimensions, key))
        for measure in measures:
            label = measure.label or (
                f"{measure.agg}_{measure.column}" if spec.dimensions or len(measures) > 1 else measure.column
            )
            entry[label] = _apply(measure.agg, [r.get(measure.column) for r in bucket])
        out.append(entry)
    return out


def _apply(agg: str, values: list[Any]) -> Any:
    if agg == "count":
        return sum(1 for v in values if v is not None)
    if agg == "count_distinct":
        return len({v for v in values if v is not None})
    if agg == "latest":
        return next((v for v in reversed(values) if v is not None), None)
    numbers = [n for n in (_number(v) for v in values) if n is not None]
    if not numbers:
        return None
    if agg == "sum":
        return round(sum(numbers), 2)
    if agg == "avg":
        return round(sum(numbers) / len(numbers), 2)
    if agg == "min":
        return min(numbers)
    if agg == "max":
        return max(numbers)
    return None


def _order(rows: list[dict[str, Any]], order: tuple[str, ...]) -> list[dict[str, Any]]:
    for term in reversed(order):
        column = term.strip()
        descending = column.startswith("-")
        if descending:
            column = column[1:]
        column = column.removesuffix(" desc").removesuffix(" asc").strip()
        rows = sorted(rows, key=lambda r: _sort_key(r.get(column)), reverse=descending)
    return rows


def _sort_key(value: Any) -> tuple[int, float, str]:
    if value is None:
        return (1, 0.0, "")
    number = _number(value)
    return (0, number, "") if number is not None else (0, 0.0, str(value).lower())
