"""Dependent report slicers: fixed dimensions, governed reads, six-hour TTL."""

from __future__ import annotations

from datetime import date
from typing import Any

from central_reporting_core.pg_bridge_connector import execute_agent_sql, scope
from central_reporting_core.po_adherence_packs import PackFilters, UnknownPackError, _lit, filter_base_sql
from central_reporting_core.query_cache import query_cache

TTL_SECONDS = 6 * 60 * 60
TABLES = ("po_adh.ref_batch_dtl_glbl", "po_adh.ref_po_dtl_glbl", "po_adh.txn_event_dtl_glbl")
DIMENSIONS = {
    "cf_brand": "brand",
    "cf_stage": "stage",
    "cf_plant": "plant_nm",
    "cf_plant_id": "plant_id",
    "cf_status": "status",
}
FIELDS = frozenset((*DIMENSIONS.values(), "batch"))


def options_sql(selections: dict[str, str], family: str, basis: str, dates: PackFilters) -> str:
    if selections.keys() - FIELDS:
        raise UnknownPackError("unsupported filter dimension")
    # Validate values before any cache lookup or execution. Identifiers below
    # come only from DIMENSIONS; callers can never provide SQL or column names.
    literals = {key: _lit(value) for key, value in selections.items()}
    if selections.get("status") not in (None, "Pending", "Complete"):
        raise UnknownPackError("unsupported status")
    facets = []
    for chip_id, field in DIMENSIONS.items():
        conditions = [f"{key} = {value}" for key, value in literals.items() if key != field]
        conditions += [f"{field} IS NOT NULL", f"{field} <> ''"]
        # Aggregate to one row per facet: no silent truncation of dropdown
        # values by the connector's row cap, and no five independent DB scans.
        facets.append(
            f"SELECT '{chip_id}' AS id, array_agg(DISTINCT {field} ORDER BY {field}) AS options "
            f"FROM filter_base WHERE {' AND '.join(conditions)}"
        )
    return f"WITH filter_base AS MATERIALIZED ({filter_base_sql(family, basis, dates)}) " + " UNION ALL ".join(facets)


async def get_options(
    *,
    owner: str,
    selections: dict[str, str],
    family: str = "md",
    basis: str = "orig",
    dates: PackFilters = PackFilters(),
) -> dict[str, list[str]]:
    if not scope.is_schema_allowed("po_adh"):
        raise PermissionError("PO adherence schema is not enabled")
    selections = {key: value.strip() for key, value in selections.items() if value.strip()}
    basis = basis if family in {"md", "md_primary"} else "orig"
    sql = options_sql(selections, family, basis, dates)

    async def build() -> dict[str, list[str]]:
        result = await execute_agent_sql(sql, session_id="dashboard-filter-options", row_cap=10)
        if not result.ok or result.truncated:
            raise RuntimeError("Filter options could not be loaded; please retry.")
        rows: list[dict[str, Any]] = result.rows or []
        return {str(row["id"]): list(row.get("options") or []) for row in rows}

    return await query_cache.get_or_set(
        "bridge-filter-options:v6",
        {
            "owner": owner,
            "schema": "po_adh",
            "selections": selections,
            "family": family,
            "basis": basis,
            "start": dates.date_start,
            "end": dates.date_end,
            "today": date.today().isoformat(),
        },
        build,
        tables=TABLES,
        ttl_seconds=TTL_SECONDS,
    )
