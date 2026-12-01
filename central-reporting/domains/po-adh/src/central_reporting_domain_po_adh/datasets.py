"""PO Adherence as a queryable dataset — the domain's answer to ``QuerySpec``.

Translates the domain-neutral spec into the governed fixed-shape read that
already backs both the dashboard widget refresh and the ``query_bridge_dataset``
chat tool (``bridge.chat_surface.run_dataset_fetch``), so the generic canvas
kinds inherit the same validation, allow-list, audit trail and cache as every
other read of this data — no second SQL path.
"""

from __future__ import annotations

from typing import Any

from central_reporting_agent.bridge import chat_surface
from central_reporting_agent.framework.datasets import (
    Column,
    DatasetInfo,
    Filter,
    Measure,
    QuerySpec,
    ResultSet,
)

SCHEMA = "po_adh"

_AGGREGATE_SQL = {
    "count": "COUNT({column})",
    "count_distinct": "COUNT(DISTINCT {column})",
    "sum": "SUM({column})",
    "avg": "AVG({column})",
    "min": "MIN({column})",
    "max": "MAX({column})",
}


class PoAdherenceDatasets:
    """``DatasetProvider`` over the ``po_adh`` schema."""

    async def list_datasets(self) -> list[DatasetInfo]:
        datasets = await chat_surface.list_bridge_datasets()
        return [
            DatasetInfo(
                name=entry["table"],
                label=entry["table"],
                description=f"used by {', '.join(entry.get('dashboards', [])) or 'no dashboard yet'}",
            )
            for entry in datasets
            if entry.get("schema_name") == SCHEMA
        ]

    async def query(self, spec: QuerySpec) -> ResultSet:
        schema_name, table = _split_dataset(spec.dataset)
        kwargs = _fetch_kwargs(spec, schema_name=schema_name, table=table)
        result = await chat_surface.run_dataset_fetch_cached(**kwargs)
        return ResultSet.from_rows(
            result.rows,
            columns=[Column(name=name) for name in result.columns],
            meta={"domain": "po_adh", "dataset": f"{schema_name}.{table}", "source": f"{schema_name}.{table}"},
        )

    def cache_tables(self, spec: QuerySpec) -> tuple[str, ...]:
        schema_name, table = _split_dataset(spec.dataset)
        return (f"{schema_name}.{table}",)


def _split_dataset(dataset: str) -> tuple[str, str]:
    schema_name, _, table = dataset.rpartition(".")
    return (schema_name or SCHEMA), table


def _fetch_kwargs(spec: QuerySpec, *, schema_name: str, table: str) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"schema_name": schema_name, "table": table, "limit": spec.limit}

    measures = [measure for measure in spec.measures if measure.agg != "none"]
    plain_columns = [measure.column for measure in spec.measures if measure.agg == "none"]
    if measures:
        kwargs["group_by_columns"] = list(spec.dimensions)
        kwargs["value_exprs"] = [_value_expr(measure) for measure in measures]
    else:
        columns = [*spec.dimensions, *plain_columns]
        if not columns:
            raise chat_surface.BridgeChatSurfaceError("a po_adh query needs at least one dimension or measure")
        kwargs["columns"] = columns

    if spec.filters:
        kwargs["equals"] = [_equals(item) for item in spec.filters]
    if spec.time and spec.time.column:
        if spec.time.grain:
            raise chat_surface.BridgeChatSurfaceError(
                "time.grain is not supported here — group by a date column instead"
            )
        kwargs["date_column"] = spec.time.column
        kwargs["date_start"] = spec.time.start
        kwargs["date_end"] = spec.time.end
    if spec.order:
        kwargs["order"] = spec.order[0]
    return kwargs


def _value_expr(measure: Measure) -> dict[str, str]:
    template = _AGGREGATE_SQL.get(measure.agg)
    if template is None:
        raise chat_surface.BridgeChatSurfaceError(f"aggregate {measure.agg!r} is not supported on po_adh")
    alias = measure.label or f"{measure.agg}_{measure.column}"
    return {"alias": alias, "expr": template.format(column=measure.column)}


def _equals(item: Filter) -> dict[str, Any]:
    if item.op == "eq":
        return {"column": item.column, "value": item.value}
    if item.op in ("isnull", "notnull"):
        return {"column": item.column, "op": "null" if item.op == "isnull" else "notnull"}
    raise chat_surface.BridgeChatSurfaceError(
        f"filter op {item.op!r} is not supported on po_adh — use eq, isnull or notnull"
    )
