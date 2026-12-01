"""Cross-table joins and aggregations for the DBX connector.

PostgREST-style row fetches can't express ``GROUP BY`` or joins over HTTP, so
the handful of aggregate/trend views these dashboards need are hand-written
here: fetch filtered rows per table via ``connection.fetch``, then
join/aggregate in pandas (already a dependency). This mirrors what
``canvas_builder.py``'s old SQL-based trend helpers did, just sourced from EDB
rows instead of local SQL — and is why the Home page / curated REST endpoints
call these functions directly rather than going through the NL layer.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from central_reporting_core.dbx_connector import connection, query_spec


async def _fetch(table: str, filters: list[dict[str, Any]] | None = None, *, limit: int = 5000) -> pd.DataFrame:
    raw = {"table": table, "filters": filters or [], "limit": limit}
    result = query_spec.validate(raw)
    if not result.ok or result.spec is None:
        raise ValueError(f"internal analytics query for {table!r} was rejected: {result.reason}")
    rows = await connection.fetch(result.spec)
    return pd.DataFrame(rows)


async def distinct_values(table: str, column: str, *, limit: int = 200) -> list[str]:
    """Distinct values for one column, deduped client-side (no GROUP BY over PostgREST)."""
    raw = {"table": table, "columns": [column], "limit": limit}
    result = query_spec.validate(raw)
    if not result.ok or result.spec is None:
        return []
    rows = await connection.fetch(result.spec)
    seen: list[str] = []
    for row in rows:
        value = row.get(column)
        if isinstance(value, str) and value.strip() and value not in seen:
            seen.append(value.strip())
    return seen


async def investigation_monthly_trend(
    *, owning_group: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """Monthly opened vs. closed Lab Investigation counts."""
    filters = []
    if owning_group:
        filters.append({"column": "Owning Group", "operator": "ilike", "value": f"*{owning_group}*"})
    if status:
        filters.append({"column": "Status_Name", "operator": "eq", "value": status})

    df = await _fetch("trkw_glbl_lab_investigation_vw", filters)
    if df.empty:
        return []

    opened = (
        df.dropna(subset=["Year_Opened_Date", "Month_Opened_Date"])
        .groupby(["Year_Opened_Date", "Month_Opened_Date"])
        .size()
    )
    opened.index.names = ["year", "month"]
    opened = opened.rename("opened")

    closed = (
        df.dropna(subset=["Year_Closed_Date", "Month_Closed_Date"])
        .groupby(["Year_Closed_Date", "Month_Closed_Date"])
        .size()
    )
    closed.index.names = ["year", "month"]
    closed = closed.rename("closed")

    combined = pd.concat([opened, closed], axis=1).fillna(0).reset_index()
    combined["period"] = combined.apply(lambda r: f"{int(r['year']):04d}-{int(r['month']):02d}", axis=1)
    combined = combined.sort_values("period")
    return combined[["period", "opened", "closed"]].astype({"opened": int, "closed": int}).to_dict("records")


async def microbiology_trend(
    *, test_type: str | None = None, site: str | None = None, limit: int = 500
) -> list[dict[str, Any]]:
    """Microbial-count readings vs. alert/action limits over time for one test point."""
    filters = []
    if test_type:
        filters.append({"column": "test_type_desc", "operator": "eq", "value": test_type})
    if site:
        filters.append({"column": "site_name", "operator": "eq", "value": site})

    df = await _fetch("gmsgq_moda_ripa_rpt_sample_mart_t", filters, limit=limit)
    if df.empty:
        return []
    df = df.sort_values("start_date")
    columns = [
        "start_date",
        "test_result_number_value",
        "alert_limit_value",
        "action_limit_value",
        "site_name",
        "test_type_desc",
    ]
    return df[columns].to_dict("records")


async def investigation_summary() -> dict[str, Any]:
    """Headline investigation counters for the Home page."""
    df = await _fetch("trkw_glbl_lab_investigation_vw", limit=5000)
    if df.empty:
        return {"open_investigations": 0, "closed_investigations": 0, "total": 0}
    open_count = int((df["Status_Name"] != "Closed").sum())
    closed_count = int((df["Status_Name"] == "Closed").sum())
    return {"open_investigations": open_count, "closed_investigations": closed_count, "total": len(df)}


async def microbiology_out_of_limit_counts() -> dict[str, Any]:
    """Count of TAMC/TYMC readings that breached their alert/action limit."""
    df = await _fetch("gmsgq_moda_ripa_rpt_sample_mart_t", limit=5000)
    if df.empty:
        return {"tamc_out_of_limit": 0, "tymc_out_of_limit": 0}
    breached = df["most_severe_deviation"].notna()
    tamc = df["test_type_desc"].str.contains("TAMC", na=False)
    tymc = df["test_type_desc"].str.contains("TYMC", na=False)
    return {
        "tamc_out_of_limit": int((breached & tamc).sum()),
        "tymc_out_of_limit": int((breached & tymc).sum()),
    }
