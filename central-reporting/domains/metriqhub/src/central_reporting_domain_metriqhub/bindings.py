"""Live values inside note prose, computed from the metric warehouse.

Lets a canvas ``note`` embed a number recomputed on every render instead of a
static one that goes stale. Same aggregate vocabulary as the DBX side
(count/sum/avg/min/max/latest), but scoped by metricName/opu/site/brand/
category/rangeCd. Reuses this domain's own slice-filter and latest-value
helpers rather than re-deriving query logic: every identifier in the SQL below
is a hardcoded column name in this codebase, never a caller-supplied string.
"""

from __future__ import annotations

from typing import Any

from central_reporting_agent.framework.bindings import BindingResult

from central_reporting_domain_metriqhub import canvas as cb

AGGREGATES: frozenset[str] = frozenset({"count", "sum", "avg", "min", "max", "latest"})


async def resolve_binding(raw: dict[str, Any]) -> BindingResult:
    if not isinstance(raw, dict):
        return BindingResult(ok=False, reason="binding must be an object")
    aggregate = raw.get("aggregate")
    if aggregate not in AGGREGATES:
        return BindingResult(ok=False, reason=f"'aggregate' must be one of {sorted(AGGREGATES)}")

    if aggregate == "latest":
        row = await cb._latest_value(raw)
        return BindingResult(ok=True, value=row.get("actual") if row else None)

    where, params = cb._resolve_slice_filters(raw)
    agg_sql = {
        "count": "COUNT(*)",
        "sum": "SUM(t.metric_actl_num)",
        "avg": "AVG(t.metric_actl_num)",
        "min": "MIN(t.metric_actl_num)",
        "max": "MAX(t.metric_actl_num)",
    }[aggregate]
    sql = (
        f"SELECT {agg_sql} AS value FROM {cb.REF_METRIC} r "
        f"JOIN {cb.TXN_METRIC_DTL} t ON t.metric_id = r.metric_id"
        f"{where} AND t.metric_actl_num IS NOT NULL"
    )
    rows = await cb._query_metric_rows(sql, params)
    return BindingResult(ok=True, value=rows[0]["value"] if rows else None)


class MetricBindings:
    """``BindingResolver`` for ``source: "metric"`` note bindings."""

    async def resolve(self, raw: dict[str, Any]) -> BindingResult:
        return await resolve_binding(raw)

    def cache_tables(self, _raw: dict[str, Any]) -> tuple[str, ...]:
        return cb.CACHE_TABLES
