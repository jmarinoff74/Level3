"""PO Adherence domain queries — the single shared implementation behind
BOTH the Order Adherence MCP service (``central_reporting_mcp.
po_adherence_server``) and the agent-orchestrator's internal uses (REST
entity lookup, ingest-time filter seeding, the open SQL guard). Ported from
the ``pic-ai-po-adh-mcp-services`` package.

Execution is INJECTED: every service function takes an ``executor`` —
``async (sql, *, intent) -> ExecResult`` — so the orchestrator can run these
through its audited ``execute_agent_sql`` path while the MCP service runs
them through ``central_reporting_core.db.query`` directly, without either
side importing the other's connector (see ADR-0005's isolation rule).

Semantics ported faithfully from the source package's
``services/purchase_order_insights.py``:

* **Primary PO line**: ``ref_po_dtl_glbl`` filtered to ``plant_rnk = 1``,
  deduped per ``(batch_num, mat_id)`` by ``po_actl_flg DESC NULLS LAST,
  po_num DESC NULLS LAST, po_item_num DESC NULLS LAST``.
* **Last-ranked plant** (delivery-to-LOC): deduped by ``plant_rnk DESC``
  first instead.
* **Finished goods**: ``batch_stg_cd = 'S'`` (stage codes: 1 = API/Drug
  Substance, B = Bulk/Drug Product, S = Finished Goods), deduped per
  ``(batch_num, mat_id)`` by ``aud_upd_dts DESC NULLS LAST, batch_crt_dt
  DESC NULLS LAST``.
* **Current-week coverage**: ``ref_woc_dtl_glbl`` at ``isoyear/week of
  CURRENT_DATE``, deduped by ``safe_stock_rnk_num DESC NULLS LAST``.
* **Requested delivery date**: ``COALESCE(po_req_upd_dlvr_dt,
  po_req_orig_dlvr_dt)`` (updated wins).
* **Status vocabulary**: matched on ``LOWER(TRIM(batch_stat_desc))``; the
  alias ``late`` maps to ``urgent``.

One deliberate deviation: the source package surfaces ``po_actl_flg`` as
``is_po_number_active``. In THIS warehouse the flag correlates with
dummy/synthetic PO numbers (the 5,000,000,000–6,000,000,000 range —
Confluence-confirmed), so it is surfaced raw as ``po_actl_flg`` and callers
are warned not to read it as "active".
"""

from __future__ import annotations

import re
import time
from typing import Any

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ExecResult:
    """The minimal execution outcome the query layer must provide."""

    ok: bool
    reason: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False


Executor = Callable[..., Awaitable[ExecResult]]

_SCHEMA = "po_adh"
_BATCH = f"{_SCHEMA}.ref_batch_dtl_glbl"
_PO = f"{_SCHEMA}.ref_po_dtl_glbl"
_EVENTS = f"{_SCHEMA}.txn_event_dtl_glbl"
_STAGES = f"{_SCHEMA}.ref_batch_stg_glbl"
_WOC = f"{_SCHEMA}.ref_woc_dtl_glbl"
# User status overrides written by the PO tool (one row per batch).
_UD_STATUS = f"{_SCHEMA}.txn_ud_batch_stat"


def tool_status(batch: str = "b", override: str = "u") -> str:
    """The PO tool's effective batch status, lower-cased ('' when unknown).

    Mirrors the PO service: a tool override of completed/incomplete always
    wins, any other override only when newer than the batch row. Callers
    LEFT JOIN the override table as ``override`` on batch_num.
    """
    return (
        f"LOWER(TRIM(COALESCE(CASE WHEN LOWER(TRIM({override}.batch_stat_desc)) IN ('completed', 'incomplete') "
        f"OR {override}.aud_upd_dts > {batch}.aud_upd_dts THEN {override}.batch_stat_desc "
        f"ELSE {batch}.batch_stat_desc END, '')))"
    )


# Batches the tool files under Incomplete, including cancelled-PO placeholders.
INCOMPLETE_BATCHES_SQL = (
    f"SELECT b.batch_num FROM {_BATCH} b LEFT JOIN {_UD_STATUS} u ON u.batch_num = b.batch_num "
    f"WHERE b.batch_num IS NOT NULL AND {tool_status()} = 'incomplete'"
)

_DEFAULT_LIMIT = 25
_HARD_LIMIT = 200
_USAGE_DECISION_RECENCY_DAYS = 180
_DEFAULT_PROJECTED_STOCKOUT_WEEKS = 8.0

# Curated brand-alias pairs from the source package's entity-lookup catalog —
# users say either name; the data may carry either.
_BRAND_ALIASES: dict[str, str] = {
    "BRIGATINIB": "ALUNBRIG",
    "IXAZOMIB": "NINLARO",
    "BRENTUXIMAB": "ADCETRIS",
    "FRUQUINTINIB": "FRUZAQLA",
    "AZILSARTAN MEDOXOMIL": "EDARBI",
    "METHYLPHENIDATE": "EQUASYM",
    "LISDEXAMFETAMINE": "VYVANSE",
    "MARIBAVIR": "LIVTENCITY",
    "VORTIOXETINE": "TRINTELLIX",
    "PONATINIB": "ICLUSIG",
}
_BRAND_ALIASES_REVERSED = {v: k for k, v in _BRAND_ALIASES.items()}

_STAGE_CODES = {"1", "B", "S"}
_STATUS_ALIASES = {"late": "urgent"}


class PoAdherenceError(ValueError):
    """Raised for caller mistakes (bad stage code, empty batch list, ...)."""


# Back-compat alias — the orchestrator's earlier module used this name.
PoAdherenceToolError = PoAdherenceError


def _lit(value: str) -> str:
    """Inline one string literal safely — the lambda bridge path has no bind
    parameters, so literals are single-quote-doubled and control-checked."""
    if "\x00" in value or "\n" in value or "\r" in value:
        raise PoAdherenceError("string filters must be single-line text")
    return "'" + value.replace("'", "''") + "'"


def _clamp_limit(limit: int | None, default: int = _DEFAULT_LIMIT) -> int:
    if limit is None:
        return default
    return max(1, min(int(limit), _HARD_LIMIT))


def _brand_predicate(alias: str, brand_name: str) -> str:
    """Match the brand OR its curated alias, normalized like the source
    package (lower/trim)."""
    wanted = brand_name.strip()
    if not wanted:
        raise PoAdherenceError("brand_name must not be blank")
    upper = wanted.upper()
    candidates = {wanted.lower()}
    for other in (_BRAND_ALIASES.get(upper), _BRAND_ALIASES_REVERSED.get(upper)):
        if other:
            candidates.add(other.lower())
    values = ", ".join(_lit(c) for c in sorted(candidates))
    return f"LOWER(TRIM({alias}.glbl_brand_nm)) IN ({values})"


def _status_predicate(alias: str, statuses: list[str]) -> str:
    normalized = sorted({_STATUS_ALIASES.get(s.strip().lower(), s.strip().lower()) for s in statuses if s.strip()})
    normalized = [s for s in normalized if s.replace("_", "").replace("-", "").replace(" ", "") != "incomplete"]
    if not normalized:
        raise PoAdherenceError("batch_statuses must include a selectable status; incomplete batches are excluded")
    values = ", ".join(_lit(s) for s in normalized)
    return f"LOWER(TRIM({alias}.batch_stat_desc)) IN ({values})"


def _stage_predicate(alias: str, stage_codes: list[str]) -> str:
    normalized_set = {s.strip().upper() for s in stage_codes if s.strip()}
    unknown = normalized_set - _STAGE_CODES
    if unknown:
        raise PoAdherenceError(f"unknown stage codes {sorted(unknown)}; valid: 1 (API), B (Bulk), S (Finished Goods)")
    if not normalized_set:
        raise PoAdherenceError("stage_codes must not be empty when provided")
    values = ", ".join(_lit(s) for s in sorted(normalized_set))
    return f"UPPER(TRIM({alias}.batch_stg_cd)) IN ({values})"


def _plant_predicate(alias: str, plant_name: str) -> str:
    needle = _lit(f"%{plant_name.strip()}%")
    return f"({alias}.plant_nm ILIKE {needle} OR {alias}.plant_id ILIKE {needle})"


def _batch_filters(
    *,
    brand_name: str | None,
    batch_statuses: list[str] | None,
    stage_codes: list[str] | None,
) -> list[str]:
    predicates: list[str] = [f"b.batch_num NOT IN ({INCOMPLETE_BATCHES_SQL})"]
    if brand_name:
        predicates.append(_brand_predicate("b", brand_name))
    if batch_statuses:
        predicates.append(_status_predicate("b", batch_statuses))
    if stage_codes:
        predicates.append(_stage_predicate("b", stage_codes))
    return predicates


def _scope_cte(
    *,
    brand_name: str | None,
    batch_statuses: list[str] | None,
    stage_codes: list[str] | None,
    plant_name: str | None,
) -> str:
    """The shared hot-path scope: every batch joined to its primary PO line."""
    batch_where = " AND ".join(
        ["TRUE", *_batch_filters(brand_name=brand_name, batch_statuses=batch_statuses, stage_codes=stage_codes)]
    )
    plant_where = f" AND {_plant_predicate('p', plant_name)}" if plant_name else ""
    # MATERIALIZED mirrors the source package's own fix: letting the planner
    # inline these unindexed CTEs produced nested-loop re-evaluation that
    # blew the lambda-bridge 30s cap (verified live: >30s inlined → ~13s
    # materialized on the delivered-awaiting-QA path).
    return f"""
po_line AS MATERIALIZED (
    SELECT p.batch_num, p.mat_id, p.po_num, p.po_item_num, p.po_actl_flg,
           p.plant_id, p.plant_nm, p.plant_rnk, p.prod_qa_decision_cd,
           p.po_plnd_dlvr_time_days_val, p.po_gr_proc_time_days_val,
           ROW_NUMBER() OVER (
               PARTITION BY p.batch_num, p.mat_id
               ORDER BY p.po_actl_flg DESC NULLS LAST, p.po_num DESC NULLS LAST, p.po_item_num DESC NULLS LAST
           ) AS po_rn
    FROM {_PO} p
    WHERE p.plant_rnk = 1{plant_where}
),
scope AS MATERIALIZED (
    SELECT b.batch_num, b.mat_id, b.glbl_brand_nm AS brand_name, b.mat_desc AS material_description,
           b.mat_mrkt AS market, LOWER(TRIM(b.batch_stat_desc)) AS status,
           UPPER(TRIM(b.batch_stg_cd)) AS stage_code, b.batch_ext_flg AS site_type,
           b.batch_crt_dt AS creation_date, b.loc_gr_dt AS delivery_date,
           b.po_qty_req_val AS requested_quantity, b.po_qty_dlvr_val AS delivered_quantity,
           b.vendor_batch_num AS vendor_batch_number,
           p.po_num, p.po_item_num, p.po_actl_flg, p.plant_id, p.plant_nm AS plant_name, p.plant_rnk,
           p.prod_qa_decision_cd AS qa_decision_code
    FROM {_BATCH} b
    JOIN po_line p ON p.batch_num = b.batch_num AND p.mat_id = b.mat_id AND p.po_rn = 1
    WHERE {batch_where}
)""".strip()


async def _run(executor: Executor, sql: str, *, intent: str) -> dict[str, Any]:
    result = await executor(sql, intent=intent)
    if not result.ok:
        return {"error": result.reason or "query failed"}
    return {
        "columns": result.columns or [],
        "rows": result.rows or [],
        "row_count": result.row_count,
        "truncated": result.truncated,
    }


def _view_projection(view: str, limit: int) -> str:
    if view == "count":
        return (
            "SELECT COUNT(DISTINCT s.batch_num) AS batch_count, COUNT(DISTINCT s.mat_id) AS material_count, "
            "COUNT(DISTINCT s.batch_num) FILTER (WHERE LOWER(TRIM(s.site_type)) = 'internal') AS internal_batch_count, "
            "COUNT(DISTINCT s.batch_num) FILTER (WHERE LOWER(TRIM(s.site_type)) = 'external') AS external_batch_count "
            "FROM scope s"
        )
    if view == "markets":
        return f"SELECT DISTINCT s.market FROM scope s WHERE s.market IS NOT NULL ORDER BY s.market LIMIT {limit}"
    if view == "market_materials":
        return (
            "SELECT DISTINCT s.market, s.mat_id AS material_id, s.material_description, s.brand_name "
            f"FROM scope s ORDER BY s.market, s.mat_id LIMIT {limit}"
        )
    # "batches" — full row detail with stage description.
    return (
        "SELECT s.batch_num AS batch_number, s.brand_name, s.mat_id AS material_id, s.material_description, "
        "s.market, s.vendor_batch_number, s.stage_code, st.batch_stg_desc AS stage_description, s.site_type, "
        "s.status, s.creation_date, s.delivery_date, s.requested_quantity, s.delivered_quantity, "
        "s.po_num AS po_number, s.po_item_num AS po_item_number, s.plant_id, s.plant_name, s.plant_rnk AS plant_rank, "
        "s.po_actl_flg, s.qa_decision_code "
        f"FROM scope s LEFT JOIN {_STAGES} st ON UPPER(TRIM(st.batch_stg_cd)) = s.stage_code "
        f"ORDER BY s.creation_date DESC NULLS LAST, s.batch_num LIMIT {limit}"
    )


_VALID_VIEWS = {"batches", "markets", "count", "market_materials"}


async def list_batches(
    *,
    executor: Executor,
    brand_name: str | None = None,
    batch_statuses: list[str] | None = None,
    stage_codes: list[str] | None = None,
    plant_name: str | None = None,
    view: str = "batches",
    limit: int | None = None,
) -> dict[str, Any]:
    """Status/stage/brand-scoped batch listing — the generalized form of the
    source package's urgent-FG and status-scoped hot paths (urgent FG
    escalations = statuses ['urgent'] + stages ['S'])."""
    if view not in _VALID_VIEWS:
        raise PoAdherenceError(f"unknown view {view!r}; valid: {sorted(_VALID_VIEWS)}")
    bounded = _clamp_limit(limit)
    scope = _scope_cte(
        brand_name=brand_name, batch_statuses=batch_statuses, stage_codes=stage_codes, plant_name=plant_name
    )
    return await _run(executor, f"WITH {scope}\n{_view_projection(view, bounded)}", intent="po_adh:list_batches")


async def batch_status_counts(
    *,
    executor: Executor,
    brand_name: str | None = None,
    plant_name: str | None = None,
    stage_codes: list[str] | None = None,
) -> dict[str, Any]:
    """Batches counted per status (urgent vs priority vs in_progress...)."""
    scope = _scope_cte(brand_name=brand_name, batch_statuses=None, stage_codes=stage_codes, plant_name=plant_name)
    return await _run(
        executor,
        f"WITH {scope}\n"
        "SELECT s.status, COUNT(DISTINCT s.batch_num) AS batch_count "
        "FROM scope s GROUP BY s.status ORDER BY batch_count DESC",
        intent="po_adh:batch_status_counts",
    )


# The events aggregation JOINS scope inside the CTE — aggregating all of
# txn_event_dtl_glbl's (batch, po, item) groups first and joining after blew
# the lambda-bridge 30s cap on real data (verified live); scoped-first it
# lands in the same budget as the curated packs.
_DELIVERY_CTE = f"""
delivery AS MATERIALIZED (
    SELECT e.batch_num, e.po_num, e.po_item_num,
           MAX(e.event_actual_dt) FILTER (WHERE LOWER(TRIM(e.event_nm)) = 'material_delivered') AS material_delivered_actual_date,
           MAX(e.event_theor_dt) FILTER (WHERE LOWER(TRIM(e.event_nm)) = 'material_delivered') AS material_delivered_due_date,
           MAX(e.event_actual_dt) FILTER (WHERE LOWER(TRIM(e.event_nm)) IN ('qa_usage_decision', 'qa usage decision')) AS qa_usage_decision_actual_date,
           MAX(e.event_theor_dt) FILTER (WHERE LOWER(TRIM(e.event_nm)) IN ('qa_usage_decision', 'qa usage decision')) AS qa_usage_decision_due_date,
           MAX(COALESCE(e.po_req_upd_dlvr_dt, e.po_req_orig_dlvr_dt)) AS requested_delivery_date
    FROM {_EVENTS} e
    JOIN scope sc ON sc.batch_num = e.batch_num AND sc.po_num = e.po_num AND sc.po_item_num = e.po_item_num
    GROUP BY e.batch_num, e.po_num, e.po_item_num
)""".strip()


async def currently_late_batches(
    *,
    executor: Executor,
    brand_name: str,
    stage_codes: list[str] | None = None,
    plant_name: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Pure date-comparison lateness: no material_delivered actual yet AND the
    requested delivery date is already in the past."""
    bounded = _clamp_limit(limit)
    scope = _scope_cte(brand_name=brand_name, batch_statuses=None, stage_codes=stage_codes, plant_name=plant_name)
    return await _run(
        executor,
        f"WITH {scope},\n{_DELIVERY_CTE}\n"
        "SELECT s.batch_num AS batch_number, s.brand_name, s.mat_id AS material_id, s.material_description, "
        "s.market, s.status, s.stage_code, s.site_type, s.plant_name, s.po_num AS po_number, "
        "d.requested_delivery_date, d.material_delivered_actual_date "
        "FROM scope s JOIN delivery d ON d.batch_num = s.batch_num AND d.po_num = s.po_num AND d.po_item_num = s.po_item_num "
        "WHERE d.material_delivered_actual_date IS NULL AND d.requested_delivery_date IS NOT NULL "
        "AND d.requested_delivery_date < CURRENT_DATE "
        f"ORDER BY d.requested_delivery_date DESC LIMIT {bounded}",
        intent="po_adh:currently_late",
    )


async def usage_decision_waiting(
    *,
    executor: Executor,
    brand_name: str,
    plant_name: str | None = None,
    overdue_only: bool = False,
    include_stale_usage_decisions: bool = False,
    finished_goods_only: bool = False,
    status_scope: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Delivered batches still missing their QA usage decision.

    status_scope: 'benchmark' = urgent finished goods only; 'active_workflow'
    = in_progress/priority/urgent across stages.
    """
    statuses: list[str] | None = None
    stages: list[str] | None = ["S"] if finished_goods_only else None
    if status_scope == "benchmark":
        statuses, stages = ["urgent"], ["S"]
    elif status_scope == "active_workflow":
        statuses = ["in_progress", "priority", "urgent"]
    elif status_scope not in (None, ""):
        raise PoAdherenceError("status_scope must be 'benchmark' or 'active_workflow'")

    bounded = _clamp_limit(limit)
    scope = _scope_cte(brand_name=brand_name, batch_statuses=statuses, stage_codes=stages, plant_name=plant_name)
    conditions = [
        "d.qa_usage_decision_actual_date IS NULL",
        "d.material_delivered_actual_date IS NOT NULL",
    ]
    if overdue_only:
        conditions.append("d.qa_usage_decision_due_date < CURRENT_DATE")
    if not include_stale_usage_decisions:
        conditions.append(
            f"d.qa_usage_decision_due_date >= CURRENT_DATE - INTERVAL '{_USAGE_DECISION_RECENCY_DAYS} days'"
        )
    return await _run(
        executor,
        f"WITH {scope},\n{_DELIVERY_CTE}\n"
        "SELECT s.batch_num AS batch_number, s.brand_name, s.mat_id AS material_id, s.material_description, "
        "s.market, s.status, s.stage_code, s.site_type, s.plant_name, s.po_num AS po_number, "
        "d.material_delivered_actual_date, d.material_delivered_due_date, "
        "d.qa_usage_decision_due_date, d.requested_delivery_date, "
        "(d.qa_usage_decision_due_date < CURRENT_DATE) AS is_overdue "
        "FROM scope s JOIN delivery d ON d.batch_num = s.batch_num AND d.po_num = s.po_num AND d.po_item_num = s.po_item_num "
        f"WHERE {' AND '.join(conditions)} "
        f"ORDER BY d.qa_usage_decision_due_date ASC NULLS LAST LIMIT {bounded}",
        intent="po_adh:usage_decision_waiting",
    )


_COVERAGE_MODES = {"stocked_out", "at_risk", "projected_stockout"}


async def stock_coverage(
    *,
    executor: Executor,
    brand_name: str,
    mode: str,
    threshold_weeks: float | None = None,
    plant_name: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Finished-goods weeks-of-coverage hot paths at the last-ranked
    (delivery-to-LOC) plant, evaluated at the CURRENT ISO week:

    - stocked_out:        current_weeks_of_coverage = 0
    - at_risk:            0 < coverage < planned safety stock (urgent excluded)
    - projected_stockout: 0 < coverage < threshold_weeks (default 8)
    """
    if mode not in _COVERAGE_MODES:
        raise PoAdherenceError(f"unknown mode {mode!r}; valid: {sorted(_COVERAGE_MODES)}")
    bounded = _clamp_limit(limit)
    threshold = float(threshold_weeks) if threshold_weeks is not None else _DEFAULT_PROJECTED_STOCKOUT_WEEKS
    if threshold <= 0:
        raise PoAdherenceError("threshold_weeks must be positive")

    batch_where = " AND ".join(
        [
            "UPPER(TRIM(b.batch_stg_cd)) = 'S'",
            *_batch_filters(brand_name=brand_name, batch_statuses=None, stage_codes=None),
        ]
    )
    if mode == "at_risk":
        batch_where += " AND LOWER(TRIM(b.batch_stat_desc)) <> 'urgent'"
    plant_where = f" AND {_plant_predicate('p', plant_name)}" if plant_name else ""

    if mode == "stocked_out":
        coverage_where = "c.current_weeks_of_coverage = 0"
        order = "c.current_weeks_of_coverage ASC, f.mat_id"
    elif mode == "at_risk":
        coverage_where = (
            "c.current_weeks_of_coverage > 0 AND c.planned_safety_stock_weeks > c.current_weeks_of_coverage"
        )
        order = "(c.planned_safety_stock_weeks - c.current_weeks_of_coverage) DESC"
    else:
        coverage_where = f"c.current_weeks_of_coverage > 0 AND c.current_weeks_of_coverage < {threshold}"
        order = "c.current_weeks_of_coverage ASC, f.mat_id"

    sql = f"""
WITH fg AS (
    SELECT b.batch_num, b.mat_id, b.glbl_brand_nm AS brand, b.mat_desc AS material_description,
           b.mat_mrkt AS market, LOWER(TRIM(b.batch_stat_desc)) AS status, b.batch_ext_flg AS site_type,
           ROW_NUMBER() OVER (
               PARTITION BY b.batch_num, b.mat_id
               ORDER BY b.aud_upd_dts DESC NULLS LAST, b.batch_crt_dt DESC NULLS LAST, b.batch_num ASC
           ) AS fg_rn
    FROM {_BATCH} b
    WHERE {batch_where}
),
last_plant AS (
    SELECT p.batch_num, p.mat_id, p.plant_id, p.plant_nm,
           ROW_NUMBER() OVER (
               PARTITION BY p.batch_num, p.mat_id
               ORDER BY p.plant_rnk DESC NULLS LAST, p.po_actl_flg DESC NULLS LAST, p.po_num DESC, p.po_item_num DESC
           ) AS lp_rn
    FROM {_PO} p
    JOIN fg fb ON fb.batch_num = p.batch_num AND fb.mat_id = p.mat_id AND fb.fg_rn = 1
    WHERE TRUE{plant_where}
),
coverage AS (
    SELECT w.mat_id, w.plant_id, w.wk_of_cvrg_val AS current_weeks_of_coverage,
           w.pln_sfty_stck_wk_val AS planned_safety_stock_weeks,
           ROW_NUMBER() OVER (
               PARTITION BY w.mat_id, w.plant_id, w.cldr_year_num, w.wk_of_yr_iso_cd
               ORDER BY w.safe_stock_rnk_num DESC NULLS LAST, w.plant_nm ASC NULLS LAST
           ) AS cov_rn
    FROM {_WOC} w
    WHERE w.cldr_year_num = EXTRACT(isoyear FROM CURRENT_DATE)
      AND w.wk_of_yr_iso_cd = EXTRACT(week FROM CURRENT_DATE)
      AND w.wk_of_cvrg_val IS NOT NULL
)
SELECT f.brand, f.market, f.mat_id AS material_number, f.batch_num AS sap_batch_number,
       f.material_description, f.status, f.site_type,
       c.current_weeks_of_coverage, c.planned_safety_stock_weeks,
       lp.plant_id, lp.plant_nm AS plant_name
FROM fg f
JOIN last_plant lp ON lp.batch_num = f.batch_num AND lp.mat_id = f.mat_id AND lp.lp_rn = 1
JOIN coverage c ON c.mat_id = f.mat_id AND c.plant_id = lp.plant_id AND c.cov_rn = 1
WHERE f.fg_rn = 1 AND {coverage_where}
ORDER BY {order}
LIMIT {bounded}
""".strip()
    payload = await _run(executor, sql, intent="po_adh:stock_coverage")
    payload["mode"] = mode
    if mode == "projected_stockout":
        payload["threshold_weeks"] = threshold
    payload["as_of"] = "current ISO week"
    return payload


async def batch_lookup(*, executor: Executor, batch_numbers: list[str], limit: int | None = None) -> dict[str, Any]:
    """Direct lookup of specific batches with their latest event and LOC
    delivery dates — not brand-scoped."""
    cleaned = sorted({b.strip() for b in batch_numbers if b and b.strip()})
    if not cleaned:
        raise PoAdherenceError("batch_numbers must contain at least one batch number")
    if len(cleaned) > 50:
        raise PoAdherenceError("at most 50 batch numbers per lookup")
    bounded = _clamp_limit(limit, default=_HARD_LIMIT)
    in_list = ", ".join(_lit(b) for b in cleaned)
    scope = _scope_cte(brand_name=None, batch_statuses=None, stage_codes=None, plant_name=None)
    sql = f"""
WITH {scope},
latest_event AS (
    SELECT e.batch_num, e.po_num, e.po_item_num, e.event_nm, e.event_actual_dt, e.event_theor_dt,
           ROW_NUMBER() OVER (
               PARTITION BY e.batch_num, e.po_num, e.po_item_num
               ORDER BY COALESCE(e.event_actual_dt, e.event_theor_dt) DESC NULLS LAST, e.event_id DESC
           ) AS ev_rn
    FROM {_EVENTS} e
),
loc_delivery AS (
    SELECT e.batch_num, e.po_num, e.po_item_num,
           MAX(e.event_theor_dt) AS expected_loc_delivery_date,
           MAX(e.event_actual_dt) AS actual_loc_delivery_date
    FROM {_EVENTS} e
    WHERE LOWER(TRIM(e.event_nm)) = 'material_delivered'
    GROUP BY e.batch_num, e.po_num, e.po_item_num
)
SELECT s.batch_num AS batch_number, s.brand_name, s.mat_id AS material_id, s.material_description,
       s.market, s.status, s.stage_code, st.batch_stg_desc AS stage_description, s.site_type,
       s.creation_date, s.plant_name,
       le.event_nm AS latest_event_name, le.event_actual_dt AS latest_event_actual_date,
       le.event_theor_dt AS latest_event_due_date,
       ld.expected_loc_delivery_date, ld.actual_loc_delivery_date
FROM scope s
LEFT JOIN {_STAGES} st ON UPPER(TRIM(st.batch_stg_cd)) = s.stage_code
LEFT JOIN latest_event le ON le.batch_num = s.batch_num AND le.po_num = s.po_num AND le.po_item_num = s.po_item_num AND le.ev_rn = 1
LEFT JOIN loc_delivery ld ON ld.batch_num = s.batch_num AND ld.po_num = s.po_num AND ld.po_item_num = s.po_item_num
WHERE s.batch_num IN ({in_list})
ORDER BY s.batch_num
LIMIT {bounded}
""".strip()
    return await _run(executor, sql, intent="po_adh:batch_lookup")


DOMAIN_REFERENCE = f"""
# PO Adherence — schema & domain reference (ported from pic-ai-po-adh-mcp-services)

## Tables (schema `{_SCHEMA}`)
- `ref_batch_dtl_glbl` — one row per batch/material: batch_num, mat_id, glbl_brand_nm, mat_desc,
  mat_mrkt (market), batch_stat_desc (status), batch_stg_cd (stage), batch_ext_flg (site type:
  internal/external), batch_crt_dt, loc_gr_dt (LOC goods receipt), po_qty_req_val/po_qty_dlvr_val,
  vendor_batch_num, aud_upd_dts.
- `ref_po_dtl_glbl` — PO lines/plants per batch: po_num, po_item_num, po_actl_flg, plant_id,
  plant_nm, plant_rnk, prod_qa_decision_cd, planned-delivery/GR-processing day counts.
- `txn_event_dtl_glbl` — event stream per (batch, po, item): event_nm, event_actual_dt (actual),
  event_theor_dt (expected), po_req_orig_dlvr_dt / po_req_upd_dlvr_dt (requested delivery, updated
  wins via COALESCE).
- `ref_batch_stg_glbl` — stage lookup: 1 = API/Drug Substance, B = Bulk/Drug Product,
  S = Finished Goods.
- `ref_woc_dtl_glbl` — weekly weeks-of-coverage per material/plant: wk_of_cvrg_val (current WOC),
  pln_sfty_stck_wk_val (planned safety stock weeks), cldr_year_num + wk_of_yr_iso_cd (ISO week),
  safe_stock_rnk_num, prod_brand_nm.
- `txn_mat_sdn_watchlist` — SDN/watchlist (SDN/WL) notification rows per material: mat_id (varchar
  here, integer on ref_batch_dtl_glbl — always compare as text), aud_load_dts (warehouse load
  timestamp; the packs use MIN(aud_load_dts) per material as the "SDN/WL created" proxy). Several
  rows per material are normal: test linkage with EXISTS, never a join that multiplies counts.

## Milestones (event_nm, lowercase/underscored)
po_issued, po_confirmation, qa_inspection_start, qa_usage_decision, material_delivered,
material_shipped, packaging_start/end, lims_inspection_start/end, release_dt. "Waiting on usage
decision" = material_delivered has an actual date AND qa_usage_decision actual date is NULL.

## Key semantics
- Primary PO line = plant_rnk 1, deduped per (batch, material). Last-ranked plant (highest
  plant_rnk) = the delivery-to-LOC lane used for stock coverage.
- 'days late': positive = late, negative = early. QA RELEASES count WORKDAYS —
  workdays_between(qa_usage_decision event_theor_dt, event_actual_dt). MATERIAL DELIVERIES count
  CALENDAR days (client-verified): material_delivered event_actual_dt minus the requested delivery
  date, measured at ONE leg per batch (External batches at their first/CMO leg, Internal at their
  final-destination leg; an undated measuring leg is N/A, never a fallback). The curated measure
  packs (the po_adh_measure_pack MCP tool / pack-bound dashboard widgets) implement this exactly —
  prefer them for any delivery-lateness number over free-form SQL.
- Status vocabulary (batch_stat_desc, lowercased): urgent, priority, in_progress, ... The word
  'late' as a STATUS maps to 'urgent'; date-late is a different concept (see currently-late tool).
- CAVEAT — po_actl_flg: the source package reads it as "active PO"; in THIS warehouse true
  correlates with dummy/synthetic PO numbers (5,000,000,000–6,000,000,000 range). Never filter
  days-late metrics by it (actual-flagged rows have NULL delivery dates).
- Brand aliases (either name may appear): {", ".join(f"{k}↔{v}" for k, v in sorted(_BRAND_ALIASES.items()))}.
- Stock coverage questions ("stocked out", "at risk", "projected stockout in N weeks") are answered
  from ref_woc_dtl_glbl at the CURRENT ISO week, at the last-ranked plant, finished goods only.
""".strip()


# ---------------------------------------------------------------------------
# Dynamic entity lookup — ported from the MCP package's entity-lookup resource
# ---------------------------------------------------------------------------

# 60/section keeps the whole catalog inside the connector's total row cap —
# at 150 the alphabetically-late sections (site_types, stages) were silently
# truncated away by the 200-row ceiling (observed live).
_ENTITY_SECTION_CAP = 60
_ENTITY_CACHE_TTL_SECONDS = 15 * 60
_entity_cache: tuple[float, dict[str, Any]] | None = None

_ENTITY_LOOKUP_SQL = f"""
WITH eligible_batches AS MATERIALIZED (
    SELECT * FROM {_BATCH} WHERE batch_num NOT IN ({INCOMPLETE_BATCHES_SQL})
)
SELECT section, value, attribute, occurrences FROM (
    SELECT section, value, attribute, occurrences,
           ROW_NUMBER() OVER (PARTITION BY section ORDER BY occurrences DESC, value) AS section_rank
    FROM (
        SELECT 'brands' AS section, UPPER(TRIM(b.glbl_brand_nm)) AS value, NULL AS attribute, COUNT(*) AS occurrences
        FROM eligible_batches b WHERE TRIM(COALESCE(b.glbl_brand_nm, '')) <> '' GROUP BY UPPER(TRIM(b.glbl_brand_nm))
        UNION ALL
        SELECT 'batch_statuses', LOWER(TRIM(b.batch_stat_desc)), NULL, COUNT(*)
        FROM eligible_batches b WHERE TRIM(COALESCE(b.batch_stat_desc, '')) <> '' GROUP BY LOWER(TRIM(b.batch_stat_desc))
        UNION ALL
        SELECT 'stages', UPPER(TRIM(b.batch_stg_cd)), MAX(TRIM(s.batch_stg_desc)), COUNT(*)
        FROM eligible_batches b LEFT JOIN {_STAGES} s ON UPPER(TRIM(s.batch_stg_cd)) = UPPER(TRIM(b.batch_stg_cd))
        WHERE TRIM(COALESCE(b.batch_stg_cd, '')) <> '' GROUP BY UPPER(TRIM(b.batch_stg_cd))
        UNION ALL
        SELECT 'markets', UPPER(TRIM(b.mat_mrkt)), NULL, COUNT(*)
        FROM eligible_batches b WHERE TRIM(COALESCE(b.mat_mrkt, '')) <> '' GROUP BY UPPER(TRIM(b.mat_mrkt))
        UNION ALL
        SELECT 'site_types', LOWER(TRIM(b.batch_ext_flg)), NULL, COUNT(*)
        FROM eligible_batches b WHERE TRIM(COALESCE(b.batch_ext_flg, '')) <> '' GROUP BY LOWER(TRIM(b.batch_ext_flg))
        UNION ALL
        SELECT 'plants', TRIM(p.plant_nm), MAX(TRIM(CAST(p.plant_id AS text))), COUNT(*)
        FROM {_PO} p WHERE TRIM(COALESCE(p.plant_nm, '')) <> ''
          AND p.batch_num NOT IN ({INCOMPLETE_BATCHES_SQL})
        GROUP BY TRIM(p.plant_nm)
        UNION ALL
        SELECT 'event_names', LOWER(TRIM(e.event_nm)), NULL, COUNT(*)
        FROM {_EVENTS} e WHERE TRIM(COALESCE(e.event_nm, '')) <> ''
          AND e.batch_num NOT IN ({INCOMPLETE_BATCHES_SQL})
        GROUP BY LOWER(TRIM(e.event_nm))
    ) sections
) ranked
WHERE section_rank <= {_ENTITY_SECTION_CAP}
ORDER BY section, occurrences DESC, value
""".strip()


async def entity_lookup(*, executor: Executor, force_refresh: bool = False) -> dict[str, Any]:
    """The live vocabulary of the PO-adherence domain — real brand names
    (with curated aliases), plants, statuses, stages, markets, site types,
    and event names, straight from the warehouse. Ported from the MCP
    package's ``resource://po-adherence/entity-lookup``; cached in-process
    (values change only with the daily ETL). This is what lets an agent —
    including the realtime VOICE agent — recognize that 'brigatinib' is a
    BRAND rather than demanding a site name."""
    global _entity_cache
    now = time.monotonic()
    if not force_refresh and _entity_cache is not None and _entity_cache[0] > now:
        return _entity_cache[1]
    result = await executor(_ENTITY_LOOKUP_SQL, intent="po_adh:entity_lookup")
    if not result.ok:
        if _entity_cache is not None:
            return _entity_cache[1]  # stale beats absent for a vocabulary
        return {"error": result.reason or "entity lookup failed"}
    sections: dict[str, list[dict[str, Any]]] = {}
    for row in result.rows or []:
        section = str(row.get("section"))
        entry: dict[str, Any] = {"value": row.get("value"), "occurrences": row.get("occurrences")}
        if row.get("attribute"):
            entry["attribute"] = row.get("attribute")
        if section == "brands":
            alias = _BRAND_ALIASES.get(str(row.get("value", "")).upper()) or _BRAND_ALIASES_REVERSED.get(
                str(row.get("value", "")).upper()
            )
            if alias:
                entry["alias"] = alias
        sections.setdefault(section, []).append(entry)
    payload = {
        **sections,
        "brand_aliases": dict(sorted(_BRAND_ALIASES.items())),
        "note": (
            "Values are normalized live warehouse vocabulary (capped per section by frequency). "
            "Brand values match glbl_brand_nm; either a brand name or its alias may be spoken/typed."
        ),
    }
    _entity_cache = (now + _ENTITY_CACHE_TTL_SECONDS, payload)
    return payload


# ---------------------------------------------------------------------------
# Open read-only SQL connector
# ---------------------------------------------------------------------------

_SQL_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|grant|revoke|truncate|vacuum|copy|call|do|"
    r"reset|listen|notify|refresh|reindex|cluster|lock|comment|prepare|deallocate)\b",
    re.IGNORECASE,
)


def _guard_open_sql(sql: str) -> str:
    body = re.sub(r"--[^\n]*", " ", sql)
    body = re.sub(r"/\*.*?\*/", " ", body, flags=re.DOTALL)
    body = body.strip().rstrip(";").strip()
    if not body:
        raise PoAdherenceError("sql must not be empty")
    if ";" in body:
        raise PoAdherenceError("exactly one statement per call")
    if not re.match(r"^(select|with)\b", body, re.IGNORECASE):
        raise PoAdherenceError("read-only: the statement must start with SELECT or WITH")
    match = _SQL_FORBIDDEN.search(body)
    if match:
        raise PoAdherenceError(f"read-only: {match.group(0).upper()} is not allowed")
    return body


async def run_open_sql(*, executor: Executor, sql: str, limit: int | None = None) -> dict[str, Any]:
    """The open Postgres connector: one read-only SELECT/WITH statement,
    row-capped, executed through the platform's validated + audited read path
    (schema allow-list still applies — the app's own control-plane schemas
    are never reachable)."""
    body = _guard_open_sql(sql)
    bounded = _clamp_limit(limit, default=_HARD_LIMIT)
    wrapped = f"SELECT * FROM (\n{body}\n) __open_sql LIMIT {bounded}"
    result = await executor(wrapped, intent="open_sql")
    if not result.ok:
        return {"error": result.reason or "query failed"}
    return {
        "columns": result.columns or [],
        "rows": result.rows or [],
        "row_count": result.row_count,
        "truncated": result.truncated or result.row_count >= bounded,
        "limit_applied": bounded,
    }
