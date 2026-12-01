"""L3 consumption tables, read only through the Databricks MCP.

BYOP maps an uploaded PBIX onto these tables and My Reports reads its charts
from them. The provider answers the platform's ``QuerySpec`` with the MCP's
``query_table`` (filters, aggregations, group by, date grains, order, limit),
lists tables with ``list_tables``, describes them with ``describe_table`` and
matches a report with ``match_report_to_l3``. Nothing here opens a SQL
connection; see ``central_reporting_core.lakebase_mcp`` for the connection.

The domain contributes no skill text, assistant or app, so the chat agents do
not see it; it exists for the report service.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any

from central_reporting_agent.framework import DataDomain
from central_reporting_agent.framework.datasets import DatasetInfo, QuerySpec, QuerySpecError, ResultSet
from central_reporting_core import lakebase_mcp
from central_reporting_core.dbx_connector import query_spec

# QuerySpec operators to query_table's. `ne` keeps Power BI's "is not" meaning: nulls stay in.
_OPS = {
    "eq": "eq",
    "ne": "not_in_or_null",
    "gt": "gt",
    "gte": "gte",
    "lt": "lt",
    "lte": "lte",
    "in": "in",
    "like": "ilike",
    "notnull": "not_null",
    "isnull": "is_null",
}
_AGGS = {"count": "count", "count_distinct": "count_distinct", "sum": "sum", "avg": "avg", "median": "median", "min": "min", "max": "max"}
_MAX_GROUPS = 200
_MAX_ROWS = 200
_NUMERIC = ("int", "long", "short", "byte", "float", "double", "decimal", "numeric", "real", "bigint")


def _type(data_type: str) -> str:
    lowered = (data_type or "").lower()
    if lowered.startswith("bool"):
        return "boolean"
    if lowered.startswith(_NUMERIC):
        return "number"
    if lowered.startswith(("date", "timestamp")):
        return "date"
    return "string"


class L3Datasets:
    """QuerySpec over L3. Columns are fetched per table on first use and kept."""

    supports_measure_filters = True

    def __init__(self) -> None:
        self._tables: list[dict[str, Any]] | None = None
        self._columns: dict[str, dict[str, str]] = {}
        self._lock = asyncio.Lock()

    def initialize(self) -> None:
        return None

    def _client(self) -> lakebase_mcp.LakebaseClient:
        client = lakebase_mcp.client()
        if client is None:
            raise QuerySpecError("the Databricks MCP is not configured (LAKEBASE_MCP_URL and its credential)")
        return client

    async def tables(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        if self._tables is None or refresh:
            listed = await self._client().call("list_tables", {})
            rows = listed.get("tables", listed) if isinstance(listed, dict) else listed
            self._tables = [t for t in rows or [] if t.get("kind") != "governance"]
        return self._tables

    async def report_tables(self, *, refresh: bool = False) -> list[str]:
        """Every served table a report may map to, for the BYOP choices."""
        names = {str(t["table_name"]) for t in await self.tables(refresh=refresh)}
        # MCP matching returns logical names; list_tables can expose only the
        # physical synced/API name. The MCP itself accepts these same aliases.
        aliases = {name.removesuffix(suffix) for name in names for suffix in ("_synced", "_api") if name.endswith(suffix)}
        return sorted(names | aliases)

    async def describe(self, table: str) -> dict[str, str]:
        if table not in self._columns:
            async with self._lock:
                if table not in self._columns:
                    described = await self._client().call("describe_table", {"table_name": table})
                    self._columns[table] = {
                        str(c["column_name"]): _type(str(c.get("data_type") or ""))
                        for c in described.get("columns", [])
                        if c.get("queryable", True)
                    }
        return self._columns[table]

    async def match_report(
        self, file_name: str, fingerprint: Mapping[str, Any] | None, tables: Sequence[Mapping[str, Any]]
    ) -> dict[str, Any]:
        arguments: dict[str, Any] = {"file_name": file_name[:512], "tables": list(tables)[:1000]}
        if fingerprint:
            arguments["fingerprint"] = {k: fingerprint.get(k) for k in ("pages", "visuals", "model_tables")}
        return await self._client().call("match_report_to_l3", arguments)

    async def discover(self, query_text: str, top_k: int = 5) -> list[dict[str, Any]]:
        """The Databricks MCP's semantic table search: candidates with their matched columns."""
        result = await self._client().call(
            "discover", {"query_text": query_text[:500] or "table", "top_k": top_k, "max_columns_per_table": 8}
        )
        return list(result.get("candidates") or [])

    async def list_datasets(self) -> list[DatasetInfo]:
        # Columns are left out: describing every table would be one call each.
        return [
            DatasetInfo(
                name=str(t["table_name"]),
                label=str(t["table_name"]),
                description=str(t.get("description") or ""),
                columns=(),
            )
            for t in await self.tables()
        ]

    async def query(self, spec: QuerySpec) -> ResultSet:
        served = set(await self.report_tables())
        def is_served(name: str) -> bool:
            return name in served or any(name + suffix in served for suffix in ("_synced", "_api"))

        if not is_served(spec.dataset):
            raise QuerySpecError(f"L3 table {spec.dataset!r} is not served by the configured MCP")
        columns = await self.describe(spec.dataset)
        if not columns:
            raise QuerySpecError(f"unknown or empty L3 table {spec.dataset!r}")
        if spec.join:
            joined = spec.join
            if not is_served(joined.dataset):
                raise QuerySpecError(f"L3 table {joined.dataset!r} is not served by the configured MCP")
            right_columns = await self.describe(joined.dataset)
            if joined.left_key not in columns or joined.right_key not in right_columns:
                raise QuerySpecError("join keys must exist in their respective served tables")
            if columns[joined.left_key] != right_columns[joined.right_key]:
                raise QuerySpecError("join keys must have matching types")
            for name in joined.columns:
                alias = f"right__{name}"
                if name not in right_columns or alias in columns:
                    raise QuerySpecError(f"invalid joined column {name!r}")
                columns = {**columns, alias: right_columns[name]}
            checked_right = query_spec.validate(
                {"table": joined.dataset, "columns": [joined.right_key, *joined.columns], "limit": spec.limit},
                approved={joined.dataset: set(right_columns)},
            )
            if not checked_right.ok:
                raise QuerySpecError(checked_right.reason or "join validation failed")
        wanted = {*spec.dimensions, *(m.column for m in spec.measures), *(f.column for f in spec.filters),
                  *(f.column for m in spec.measures for f in m.filters)}
        if unknown := sorted(c for c in wanted - set(columns) if c and c != "*"):
            raise QuerySpecError(f"Unknown columns: {unknown}")
        ops = {"ne": "neq", "notnull": "is", "isnull": "is"}
        checked = query_spec.validate(
            {"table": spec.dataset, "columns": sorted(c for c in wanted if c != "*"),
             "filters": [{"column": f.column, "operator": ops.get(f.op, f.op), "value": f.value}
                         for f in (*spec.filters, *(f for m in spec.measures for f in m.filters))],
             "limit": spec.limit},
            approved={spec.dataset: set(columns)},
        )
        if not checked.ok:
            raise QuerySpecError(checked.reason or "L3 query validation failed")
        arguments: dict[str, Any] = {
            "table_name": spec.dataset,
            "filters": [_filter(f.column, f.op, f.value) for f in spec.filters] or None,
        }
        if spec.join:
            arguments["join"] = {"table_name": spec.join.dataset, "left_key": spec.join.left_key,
                                 "right_key": spec.join.right_key, "columns": list(spec.join.columns), "kind": spec.join.kind}
        aggregated = [m for m in spec.measures if m.agg != "none"]
        if aggregated:
            aliases: dict[str, str] = {}
            aggregations = []
            for index, measure in enumerate(aggregated):
                function = _AGGS.get(measure.agg)
                if function is None:
                    raise QuerySpecError(f"L3 reads cannot compute {measure.agg}")
                alias = f"m{index}"
                aliases[alias] = measure.label or f"{measure.agg}_{measure.column}"
                entry: dict[str, Any] = {"function": function, "alias": alias}
                # A count of a column counts its non-null values; a count of rows leaves the column out.
                if measure.column and not (function == "count" and measure.column == "*"):
                    entry["column"] = measure.column
                if measure.filters:
                    entry["filters"] = [_filter(f.column, f.op, f.value) for f in measure.filters]
                aggregations.append(entry)
            group_by: list[Any] = []
            for dimension in spec.dimensions:
                if spec.time and spec.time.column == dimension and spec.time.grain:
                    group_by.append({"column": dimension, "grain": spec.time.grain})
                else:
                    group_by.append(dimension)
            arguments.update(aggregations=aggregations, group_by=group_by or None, limit=min(spec.limit, _MAX_GROUPS))
            order = _order(spec.order, {**{v: k for k, v in aliases.items()}})
        else:
            arguments.update(columns=list(spec.dimensions) or None, limit=min(spec.limit, _MAX_ROWS))
            aliases = {}
            order = _order(spec.order, {})
        if order:
            arguments.update(order_by=order[0], descending=order[1])
        result = await self._client().call("query_table", {k: v for k, v in arguments.items() if v is not None})
        rows = [{aliases.get(k, k): v for k, v in row.items()} for row in result.get("rows", [])]
        return ResultSet.from_rows(
            rows,
            meta={
                "domain": "l3",
                "dataset": spec.dataset,
                "source": "Databricks MCP query_table",
                "matched_rows": result.get("total_count"),
                "returned_rows": result.get("row_count"),
                "truncated": bool(result.get("truncated")),
            },
        )

    def cache_tables(self, spec: QuerySpec) -> tuple[str, ...]:
        return ()


def _filter(column: str, op: str, value: Any) -> dict[str, Any]:
    mapped = _OPS.get(op)
    if mapped is None:
        raise QuerySpecError(f"L3 reads cannot filter with {op}")
    if mapped == "ilike":
        value = f"%{str(value).strip('%')}%"
    if mapped == "not_in_or_null":
        value = [value]
    entry: dict[str, Any] = {"column": column, "op": mapped}
    if mapped not in ("is_null", "not_null"):
        entry["value"] = value
    return entry


def _order(order: Sequence[str], labels: Mapping[str, str]) -> tuple[str, bool] | None:
    """query_table sorts by one field; the first in the spec wins."""
    if not order:
        return None
    name = order[0].lstrip("-")
    return labels.get(name, name), order[0].startswith("-")


DOMAIN = DataDomain(id="l3", label="L3 consumption (Databricks MCP)", order=300, datasets=L3Datasets())
