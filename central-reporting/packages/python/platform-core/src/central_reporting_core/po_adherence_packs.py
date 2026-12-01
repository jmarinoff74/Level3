"""Curated PO-adherence measure packs — fixed, code-reviewed SQL for Days
Late / On-Time% figures, keyed by pack id so a caller can only ever pick
WHICH pack runs, never its SQL.

These measures need shapes ``pg_bridge_connector.query_validator.
validate_scalar_aggregate`` rightly forbids for agent-authored expressions
(composite distincts, column-vs-column FILTER comparisons, ratios), so they
live here as fixed SQL instead. Execution still goes through
an injected Source Bridge executor (read-only validation, schema allow-list,
row caps, audit logging) or the MCP service's ordinary database read path.
The measure logic is a verified translation of the source
report's DAX + Power Query M against ``po_adh`` — see
docs/engineering/adherence-measure-crosswalk.md in the repo root, and
docs/architecture/persona-memory-data-model.md for why this module lives
in platform-core rather than the agent-orchestrator app: it has two
independent callers — ``central_reporting_agent.bridge.canvas.
adherence_packs`` (dashboard/canvas widget rendering) and
``central_reporting_mcp.po_adherence_server`` (the chat/voice agent's
``po_adh_measure_pack`` tool) — and belongs to neither one specifically.

Canvas-widget-tree shaping (``curated_pred_overview_widgets`` and friends)
stays in ``central_reporting_agent.bridge.canvas.adherence_packs`` — that's
a UI-rendering concern, not a measure definition, and it imports the pack
registry from here.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

# In-package import of a deliberately non-public template: the whole point is
# to reuse the ONE verified business-day formula rather than fork a second
# copy that could drift (see query_validator's derivation note).
from central_reporting_core.po_adherence import _UD_STATUS, INCOMPLETE_BATCHES_SQL, ExecResult, tool_status
from central_reporting_core.query_cache import query_cache
from central_reporting_core.workday_sql import WORKDAYS_BETWEEN_TEMPLATE as _WORKDAYS_BETWEEN_TEMPLATE


async def _execute_pack_sql(sql: str, *, session_id: str, row_cap: int) -> ExecResult:
    """Execute only this module's fixed packs through the ordinary read path.

    Source Bridge injects its governed executor instead; the MCP service must
    never import the lineage agent's arbitrary-SQL connector.
    """
    from central_reporting_core.db import po_adh_query

    rows = await po_adh_query(sql, ())
    return ExecResult(
        ok=True,
        columns=list(rows[0]) if rows else [],
        rows=rows[:row_cap],
        row_count=len(rows),
        truncated=len(rows) > row_cap,
    )


LOGGER = logging.getLogger(__name__)

SCHEMA = "po_adh"
_EVENTS = f"{SCHEMA}.txn_event_dtl_glbl"
_PO = f"{SCHEMA}.ref_po_dtl_glbl"
_BATCH = f"{SCHEMA}.ref_batch_dtl_glbl"

# The report's matrix scrolls a rolling ~18-month window; the detail grids
# start at the same horizon so their top rows match what the matrix covers.
MONTHS_BACK = 17
_DETAIL_LIMIT = 200

_MONTH_WINDOW = (
    "{col} >= date_trunc('month', CURRENT_DATE) - INTERVAL '{back} months' "
    "AND {col} < date_trunc('month', CURRENT_DATE) + INTERVAL '1 month'"
)


def _workdays(a: str, b: str) -> str:
    """The exact closed-form weekday count ``workdays_between(a, b)`` expands
    to (signed; see query_validator's derivation + verification note), for
    arbitrary date expressions rather than the validator's plain-column-only
    shape."""
    lo = f"LEAST({a}::date, {b}::date)"
    hi = f"GREATEST({a}::date, {b}::date)"
    wa = f"EXTRACT(ISODOW FROM ({lo} + 1))::int"
    return _WORKDAYS_BETWEEN_TEMPLATE.format(a=a, b=b, lo=lo, hi=hi, wa=wa)


def _month_window(col: str, back: int = MONTHS_BACK) -> str:
    return _MONTH_WINDOW.format(col=col, back=back)


# Homepage DATE control presets (calendar months back); the report-fidelity
# default (MONTHS_BACK) stays available as the unselected/"18M" state.
MONTHS_BACK_MIN = 1
MONTHS_BACK_MAX = 36


def _resolve_months_back(flt: "PackFilters") -> int:
    # Include the current calendar month: 24M is 23 prior months + this one.
    return flt.months_back - 1 if flt.months_back is not None else MONTHS_BACK


_UD_DAYS_LATE = _workdays("e.event_theor_dt", "e.event_actual_dt")

# Material Delivered days late is measured at ONE leg per batch: the first
# leg by plant_rnk (the CMO) for external batches, the last leg by rank (the
# final destination) for internal — an undated measuring leg is N/A, never a
# fallback to an earlier leg. Calendar days, negative = early; two selectable
# requested-date bases (original vs updated, COALESCE'd back to original).
MD_BASES = ("orig", "upd")

# Late tolerance: deliveries up to N calendar days past the requested date
# still count as on time. 0 = strict; only the classification moves with the
# slider, never the days-late values themselves.
TOLERANCE_MAX = 30


class UnknownPackError(ValueError):
    pass


# Dashboard filter chips forwarded into pack SQL. Only the shapes below are
# accepted, values must match this pattern, and quotes are doubled — the
# client can narrow WHICH rows a fixed query sees, never change its SQL.
_FILTER_VALUE_RE = re.compile(r"^[\w \-.,()/&+·'’]{1,80}$")


def _lit(value: str) -> str:
    if not _FILTER_VALUE_RE.match(value or ""):
        raise UnknownPackError(f"unsupported filter value {value!r}")
    return "'" + value.replace("'", "''") + "'"


@dataclass(frozen=True)
class PackFilters:
    batch: str | None = None
    brand: str | None = None
    stage: str | None = None
    plant_nm: str | None = None
    plant_id: str | None = None
    status_op: str | None = None  # "null" (Pending) | "notnull" (Complete)
    # Window length override (calendar months back from today) — a page-level
    # scope choice (the homepage's DATE 3M/6M/12M control), not a dashboard
    # filter chip, so it's excluded from __bool__'s "any chips active" check.
    months_back: int | None = None
    date_start: str | None = None
    date_end: str | None = None

    def __bool__(self) -> bool:
        return any((self.batch, self.brand, self.stage, self.plant_nm, self.plant_id, self.status_op))


_NO_FILTERS = PackFilters()


def with_date_range(flt: PackFilters, start: str | None, end: str | None) -> PackFilters:
    """Validate explicit dashboard dates before they reach a fixed SQL template."""
    try:
        start = date.fromisoformat(start).isoformat() if start else None
        end = date.fromisoformat(end).isoformat() if end else None
    except ValueError as error:
        raise UnknownPackError("dates must use YYYY-MM-DD") from error
    if start and end and start > end:
        raise UnknownPackError("start date must not be after end date")
    return replace(flt, date_start=start, date_end=end)


def _filter_window(col: str, flt: PackFilters, *, keep_future: bool = False) -> str:
    flt = with_date_range(flt, flt.date_start, flt.date_end)
    if flt.date_start or flt.date_end:
        conds = []
        if flt.date_start:
            conds.append(f"{col} >= DATE '{flt.date_start}'")
        if flt.date_end:
            conds.append(f"{col} < DATE '{flt.date_end}' + INTERVAL '1 day'")
        return " AND ".join(conds)
    if keep_future:
        return f"{col} >= date_trunc('month', CURRENT_DATE) - INTERVAL '{_resolve_months_back(flt)} months'"
    return _month_window(col, _resolve_months_back(flt))


# (via table, via target) -> PackFilters field, mirroring the seeded chips.
_VIA_FIELDS = {
    ("ref_batch_dtl_glbl", "glbl_brand_nm"): "brand",
    ("ref_batch_dtl_glbl", "batch_stg_cd"): "stage",
    ("ref_po_dtl_glbl", "plant_nm"): "plant_nm",
    ("ref_po_dtl_glbl", "plant_id"): "plant_id",
}


def parse_pack_filters(filters: list[dict[str, Any]] | None) -> PackFilters:
    """Translate the dashboard's equals-filter chips into the fixed filter
    slots packs support. Anything outside the whitelist raises."""
    if not filters:
        return _NO_FILTERS
    kw: dict[str, str] = {}
    for item in filters:
        column = str(item.get("column") or "")
        op = item.get("op")
        if column == "event_actual_dt" and op in ("null", "notnull"):
            kw["status_op"] = str(op)
            continue
        value = item.get("value")
        if not isinstance(value, str) or not value:
            raise UnknownPackError(f"filter on {column!r} needs a value")
        via = item.get("via")
        if isinstance(via, dict):
            field = _VIA_FIELDS.get((str(via.get("table")), str(via.get("target"))))
        else:
            field = "batch" if column == "batch_num" else None
        if field is None:
            raise UnknownPackError(f"pack widgets cannot filter on {column!r}")
        kw[field] = value.strip()
    return PackFilters(**kw)


_STATUS_WORDS = {"pending": "null", "complete": "notnull"}


def build_filters(
    *,
    batch: str | None = None,
    brand: str | None = None,
    stage: str | None = None,
    plant_nm: str | None = None,
    plant_id: str | None = None,
    status: str | None = None,
    months_back: int | None = None,
) -> PackFilters:
    """Build ``PackFilters`` straight from named values — the shape an MCP
    tool caller supplies (plain params), as opposed to ``parse_pack_filters``'s
    dashboard equals-filter-chip shape (``{"column", "value", "via"}`` dicts,
    seeded from the widget filter bar). Every string value still passes
    through ``_lit``'s validation via the SQL builders themselves; ``status``
    is the one field that needs its own translation, from the word a caller
    would naturally use ("pending"/"complete") to the internal null-check
    operator."""
    status_op = None
    if status is not None:
        normalized = status.strip().lower()
        status_op = _STATUS_WORDS.get(normalized)
        if status_op is None:
            raise UnknownPackError(f"status must be 'pending' or 'complete', got {status!r}")
    return PackFilters(
        batch=batch,
        brand=brand,
        stage=stage,
        plant_nm=plant_nm,
        plant_id=plant_id,
        status_op=status_op,
        months_back=months_back,
    )


def _and(conds: list[str]) -> str:
    return "".join(f"\n              AND {c}" for c in conds)


def _md_req(basis: str, alias: str = "e") -> str:
    if basis == "upd":
        return f"COALESCE({alias}.po_req_upd_dlvr_dt, {alias}.po_req_orig_dlvr_dt)"
    return f"{alias}.po_req_orig_dlvr_dt"


def _overview_site_condition(alias: str) -> str:
    """Additional Overview exclusion, not a substitute for source plant rank.

    ref_po_dtl_glbl has no site-type field. Its source plant names identify
    LOCs/RDCs by prefix; CMOs remain eligible at rank 1.
    Alias is supplied only by these fixed, server-authored SQL builders.
    """
    name = f"UPPER(TRIM(COALESCE({alias}.plant_nm, '')))"
    return f"{name} NOT LIKE 'LOC%' AND {name} NOT LIKE 'RDC%'"


def _md_measured_cte(
    basis: str, flt: PackFilters = _NO_FILTERS, *, keep_future_req: bool = False, primary_only: bool = False
) -> str:
    """``md_measured``: one row per (batch, PO) at the batch's measuring leg
    with the basis requested date as ``req_dt``. The rank is chosen over ALL
    legs (dated or not) before undated measuring legs are dropped as N/A.
    ``keep_future_req`` keeps rows whose requested date is still ahead (they
    render as Pending with no days-late figure)."""
    req = _md_req(basis)
    rank_condition = "ranked.plant_rnk = ranked.measured_rnk"
    origin_cte = ""
    origin_join = ""
    site_projection = "l.plant_id, l.plant_nm"
    if primary_only:
        # Attribute to the manufacturing/packaging site, but measure internal
        # delivery at the final destination. Never exclude LOC/RDC measuring
        # lanes: the exclusion applies only to the displayed origin site.
        origin_cte = f"""origin_sites AS (
            SELECT DISTINCT ON (batch_num) batch_num, plant_id, plant_nm
            FROM po_legs
            WHERE plant_rnk = 1 AND {_overview_site_condition("po_legs")}
            ORDER BY batch_num, plant_id, plant_nm, po_num
        ),"""
        origin_join = "JOIN origin_sites origin ON origin.batch_num = l.batch_num"
        site_projection = "origin.plant_id, origin.plant_nm"
        rank_condition += " AND (ranked.batch_ext_flg = 'External' OR ranked.measured_rnk > 1)"
        # An internal FG route ending at an RDC is not a LOC delivery. Use
        # the final LOC lane, regardless of whether its ordinal is 2, 3, etc.
        rank_condition += (
            " AND (ranked.batch_ext_flg = 'External' OR ranked.batch_stg_cd <> 'S'"
            " OR UPPER(TRIM(ranked.measuring_plant_nm)) LIKE 'LOC%')"
        )
    # A batch filter narrows every scan; the others apply at the measuring
    # leg (post-rank), where brand/stage/plant/status are all resolved.
    batch_where = f"WHERE batch_num = {_lit(flt.batch)}" if flt.batch else ""
    # batch_dim is also where batches the tool files as Incomplete are
    # dropped for good — po_measure's INNER JOIN to it (below) then removes
    # their legs from every downstream MD pack.
    batch_dim_where = f"WHERE {tool_status()} <> 'incomplete'" + (
        f" AND b.batch_num = {_lit(flt.batch)}" if flt.batch else ""
    )
    conds: list[str] = []
    if flt.batch:
        conds.append(f"e.batch_num = {_lit(flt.batch)}")
    if flt.brand:
        conds.append(f"pm.brand = {_lit(flt.brand)}")
    if flt.stage:
        conds.append(f"pm.batch_stg_cd = {_lit(flt.stage)}")
    if flt.plant_nm:
        conds.append(f"pm.plant_nm = {_lit(flt.plant_nm)}")
    if flt.plant_id:
        conds.append(f"pm.plant_id::text = {_lit(flt.plant_id)}")
    window = _filter_window(req, flt, keep_future=keep_future_req)
    # DEV's lane-join cardinality is underestimated, so an inlined event
    # scan can be repeated for every lane. Fence the date/event restriction
    # once for Dashboard queries; do not change legacy Spaces execution.
    event_cte = ""
    event_source = _EVENTS
    if primary_only:
        event_cte = f"""delivery_events AS MATERIALIZED (
            SELECT e.batch_num, e.po_num, e.event_nm, e.event_actual_dt,
                   e.po_req_orig_dlvr_dt, e.po_req_upd_dlvr_dt
            FROM {_EVENTS} e
            WHERE e.event_nm = 'material_delivered' AND {req} IS NOT NULL
              AND {window}{_and([f"e.batch_num = {_lit(flt.batch)}"] if flt.batch else [])}
        ),"""
        event_source = "delivery_events"
    # Pending/Complete applies after the per-PO dedup so a stray undated
    # duplicate event can never resurrect a delivered row as Pending.
    status = f"WHERE event_actual_dt IS {'NOT ' if flt.status_op == 'notnull' else ''}NULL" if flt.status_op else ""
    return f"""
        WITH {event_cte} batch_dim AS (
            -- One row per batch (duplicates exist — keep the freshest, with
            -- trailing columns breaking exact-timestamp ties so every scan
            -- measures the same leg).
            SELECT DISTINCT ON (b.batch_num)
                   b.batch_num, b.glbl_brand_nm, b.mat_id, b.mat_desc, b.batch_stg_cd,
                   COALESCE(b.batch_ext_flg, 'Internal') AS batch_ext_flg
            FROM {_BATCH} b
            LEFT JOIN {_UD_STATUS} u ON u.batch_num = b.batch_num
            {batch_dim_where}
            ORDER BY b.batch_num, b.aud_upd_dts DESC, batch_ext_flg NULLS LAST, glbl_brand_nm, batch_stg_cd, mat_id
        ),
        po_legs AS (
            SELECT DISTINCT ON (batch_num, po_num)
                   batch_num, po_num, plant_id, plant_nm, plant_rnk
            FROM {_PO}
            {batch_where}
            ORDER BY batch_num, po_num, aud_upd_dts DESC, plant_rnk, plant_id, plant_nm
        ),
        {origin_cte}
        po_measure AS (
            -- The measuring leg per batch, chosen over ALL its legs straight
            -- from the PO dimension so undated legs still count in the rank.
            SELECT * FROM (
                SELECT l.batch_num, l.po_num, {site_projection}, l.plant_rnk,
                       l.plant_id AS measuring_plant_id, l.plant_nm AS measuring_plant_nm,
                       bd.glbl_brand_nm AS brand, bd.mat_id, bd.mat_desc, bd.batch_stg_cd,
                       COALESCE(bd.batch_ext_flg, 'Internal') AS batch_ext_flg,
                       CASE WHEN COALESCE(bd.batch_ext_flg, 'Internal') = 'External'
                            THEN MIN(l.plant_rnk) OVER (PARTITION BY l.batch_num)
                            ELSE MAX(l.plant_rnk) OVER (PARTITION BY l.batch_num)
                       END AS measured_rnk
                FROM po_legs l
                JOIN batch_dim bd ON bd.batch_num = l.batch_num
                {origin_join}
            ) ranked
            WHERE {rank_condition}
        ),
        md_rows AS (
            -- No dated delivery event at the measuring leg -> the batch is
            -- N/A, never measured at an earlier leg.
            SELECT DISTINCT ON (e.batch_num, e.po_num)
                   e.batch_num, e.po_num, pm.plant_id, pm.plant_nm, pm.plant_rnk,
                   pm.brand, pm.mat_id, pm.mat_desc, pm.batch_ext_flg, pm.batch_stg_cd,
                   pm.measuring_plant_id, pm.measuring_plant_nm,
                   e.event_actual_dt, {req} AS req_dt
            FROM {event_source} e
            JOIN po_measure pm ON pm.po_num = e.po_num AND pm.batch_num = e.batch_num
            WHERE e.event_nm = 'material_delivered'
              AND {req} IS NOT NULL
              AND {window}{_and(conds)}
            ORDER BY e.batch_num, e.po_num, e.event_actual_dt DESC NULLS LAST, {req} DESC
        ),
        md_measured AS (
            SELECT * FROM md_rows {status}
        )
    """


# Calendar days late at the measuring leg. Pending DELIVERY rows show
# lateness as of today; pending RELEASE rows stay null, as in the source.
_MD_DAYS_LATE = "(m.event_actual_dt::date - m.req_dt::date)"
_MD_DAYS_LATE_ASOF = "(CURRENT_DATE - m.req_dt::date)"


def _md_effective_actual(primary_only: bool, alias: str = "m") -> str:
    if not primary_only:
        return f"{alias}.event_actual_dt"
    return (
        f"CASE WHEN {alias}.batch_ext_flg = 'Internal' "
        f"THEN COALESCE({alias}.event_actual_dt, CURRENT_DATE) ELSE {alias}.event_actual_dt END"
    )


def _md_lateness(primary_only: bool) -> str:
    if not primary_only:
        return _MD_DAYS_LATE
    return f"(({_md_effective_actual(True)})::date - m.req_dt::date)"


def _md_countable(primary_only: bool, alias: str = "m") -> str:
    return f"({_md_effective_actual(primary_only, alias)}) IS NOT NULL"


def filter_base_sql(family: str, basis: str = "orig", dates: PackFilters = _NO_FILTERS) -> str:
    """Uncapped dimension rows for slicers, using the report's measuring legs.

    Categorical constraints are applied AFTER this base is deduplicated, once
    per facet with its own selection excluded. Callers supply no identifiers.
    """
    if family not in {"md", "md_primary", "ud", "ud_primary"} or basis not in {"orig", "upd"}:
        raise UnknownPackError("unsupported filter family or date basis")
    dates = with_date_range(_NO_FILTERS, dates.date_start, dates.date_end)
    if family in {"md", "md_primary"}:
        return f"""{_md_measured_cte(basis, dates, keep_future_req=True, primary_only=family == "md_primary")}
            SELECT brand, batch_stg_cd AS stage, plant_nm, plant_id::text AS plant_id,
                   batch_num AS batch,
                   CASE WHEN event_actual_dt IS NULL THEN 'Pending' ELSE 'Complete' END AS status
            FROM md_measured"""
    site_scope = f" AND {_overview_site_condition('p')}" if family == "ud_primary" else ""
    return f"""
        SELECT DISTINCT ON (e.batch_num, p.plant_id, e.event_theor_dt)
               b.glbl_brand_nm AS brand, b.batch_stg_cd AS stage,
               p.plant_nm, p.plant_id::text AS plant_id, e.batch_num AS batch,
               CASE WHEN e.event_actual_dt IS NULL THEN 'Pending' ELSE 'Complete' END AS status
        FROM {_EVENTS} e
        JOIN {_PO} p ON p.po_num = e.po_num AND p.batch_num = e.batch_num AND p.plant_rnk = 1
        LEFT JOIN {_BATCH} b ON b.batch_num = e.batch_num
        WHERE e.event_nm = 'qa_usage_decision' AND e.event_theor_dt IS NOT NULL
          AND {_filter_window("e.event_theor_dt", dates)}{site_scope}{_and(_ud_conditions(_NO_FILTERS, plant_alias="p"))}
        ORDER BY e.batch_num, p.plant_id, e.event_theor_dt, b.aud_upd_dts DESC
    """


# Stage labels use the source workbook's vocabulary ('S' Drug Product,
# 'B' Bulk); anything else passes through raw.
_STAGE_LABEL = (
    "CASE b.batch_stg_cd WHEN 'S' THEN 'Drug Product' WHEN 'B' THEN 'Bulk' ELSE COALESCE(b.batch_stg_cd, '—') END"
)

# Unrestricted, ~40 rank-1 plants x 18 months overflows the governed row cap,
# so the matrices keep the top-N busiest plants in the same window.
MATRIX_TOP_PLANTS = 8


def _ud_conditions(flt: PackFilters, *, plant_alias: str | None) -> list[str]:
    """Filter predicates for the Usage Decision family (events alias ``e``,
    rank-1 plant join alias when the query has one). Status is intentionally
    absent here — detail applies it on the derived column, and the measure
    packs are completed-only by definition."""
    conds: list[str] = [f"e.batch_num NOT IN ({INCOMPLETE_BATCHES_SQL})"]
    if flt.batch:
        conds.append(f"e.batch_num = {_lit(flt.batch)}")
    if flt.brand:
        # Keep membership as a boolean subplan. DEV statistics drastically
        # underestimate the event/PO join (one row), which otherwise pulls
        # this into a nested-loop semi join and rescans the dimension for
        # every joined event. IS TRUE preserves WHERE's NULL semantics and
        # lets Postgres hash the fixed membership set once; no DDL needed.
        conds.append(
            f"(e.batch_num IN (SELECT batch_num FROM {_BATCH} WHERE glbl_brand_nm = {_lit(flt.brand)})) IS TRUE"
        )
    if flt.stage:
        conds.append(
            f"(e.batch_num IN (SELECT batch_num FROM {_BATCH} WHERE batch_stg_cd = {_lit(flt.stage)})) IS TRUE"
        )
    for field, column in ((flt.plant_nm, "plant_nm"), (flt.plant_id, "plant_id::text")):
        if not field:
            continue
        if plant_alias:
            conds.append(f"{plant_alias}.{column} = {_lit(field)}")
        else:
            conds.append(
                f"EXISTS (SELECT 1 FROM {_PO} pf WHERE pf.po_num = e.po_num "
                f"AND pf.batch_num = e.batch_num AND pf.plant_rnk = 1 AND pf.{column} = {_lit(field)})"
            )
    return conds


def _ud_status_where(flt: PackFilters, alias: str = "x") -> str:
    if not flt.status_op:
        return ""
    return f"WHERE {alias}.status = '{'Complete' if flt.status_op == 'notnull' else 'Pending'}'"


def _top_plants_subquery(
    event_nm: str, date_col: str, flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False
) -> str:
    site_scope = f" AND {_overview_site_condition('p2')}" if primary_only else ""
    return f"""(
        SELECT p2.plant_id
        FROM {_EVENTS} e2
        JOIN {_PO} p2 ON p2.po_num = e2.po_num AND p2.batch_num = e2.batch_num AND p2.plant_rnk = 1
        WHERE e2.event_nm = '{event_nm}' AND e2.event_actual_dt IS NOT NULL
          AND {_filter_window(f"e2.{date_col}", flt)}{site_scope}
          {_and([condition.replace("e.", "e2.").replace("p.", "p2.") for condition in _ud_conditions(flt, plant_alias="p")])}
        GROUP BY p2.plant_id
        ORDER BY count(*) DESC
        LIMIT {MATRIX_TOP_PLANTS}
    )"""


def _ud_matrix_sql(flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False) -> str:
    site_scope = f" AND {_overview_site_condition('p')}" if primary_only else ""
    key = "(e.batch_num, p.plant_id, e.event_theor_dt)"
    if primary_only:
        # Dashboard: every batch expected in the month is to be released; one
        # still unreleased past its expected date is late as of today, one
        # not yet due is neither late nor on time.
        to_release, has_rows, status = "", "count(*) > 0", ""
        late = "e.event_actual_dt > e.event_theor_dt OR (e.event_actual_dt IS NULL AND e.event_theor_dt < CURRENT_DATE)"
        if flt.status_op:
            status = f"AND e.event_actual_dt IS {'NOT ' if flt.status_op == 'notnull' else ''}NULL"
    else:
        to_release = " FILTER (WHERE e.event_actual_dt IS NOT NULL)"
        has_rows = "count(*) FILTER (WHERE e.event_actual_dt IS NOT NULL) > 0"
        late, status = "e.event_actual_dt > e.event_theor_dt", ""
    return f"""
        SELECT p.plant_nm AS row_label,
               to_char(date_trunc('month', e.event_theor_dt), 'YYYY-MM') AS bucket,
               count(DISTINCT {key}){to_release} AS batches_to_be_released,
               count(DISTINCT {key}) FILTER (WHERE {late}) AS late_released,
               count(DISTINCT {key}) FILTER (WHERE e.event_actual_dt <= e.event_theor_dt) AS on_time_released
        FROM {_EVENTS} e
        JOIN {_PO} p ON p.po_num = e.po_num AND p.batch_num = e.batch_num AND p.plant_rnk = 1
        WHERE e.event_nm = 'qa_usage_decision'
          AND e.event_theor_dt IS NOT NULL
          {status}
          AND {_filter_window("e.event_theor_dt", flt)}
          AND (p.plant_id IN {_top_plants_subquery("qa_usage_decision", "event_theor_dt", flt, primary_only=primary_only)}) IS TRUE{_and(_ud_conditions(flt, plant_alias="p"))}{site_scope}
        GROUP BY 1, 2
        HAVING {has_rows}
        ORDER BY 1, 2
        LIMIT 500
    """


def _md_matrix_sql(
    basis: str = "orig", tolerance: int = 0, flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False
) -> str:
    # Dashboard attributes the final-lane measure to the rank-one origin.
    # Legacy Spaces continues grouping by the measuring lane itself.
    days_late = _md_lateness(primary_only)
    countable = _md_countable(primary_only)
    return f"""
        {_md_measured_cte(basis, flt, primary_only=primary_only)}
        SELECT m.plant_id::text || ' · ' || m.plant_nm AS row_label,
               to_char(date_trunc('month', m.req_dt), 'YYYY-MM') AS bucket,
               count(DISTINCT (m.batch_num, m.po_num, m.req_dt))
                   FILTER (WHERE {countable}) AS total_batches,
               count(DISTINCT (m.batch_num, m.po_num, m.req_dt))
                   FILTER (WHERE {days_late} > {tolerance}) AS late_batches,
               count(DISTINCT (m.batch_num, m.po_num, m.req_dt))
                   FILTER (WHERE {days_late} <= {tolerance}) AS on_time_batches
        FROM md_measured m
        WHERE m.plant_id IN (
            SELECT m2.plant_id FROM md_measured m2
            WHERE {_md_countable(primary_only, "m2")}
            GROUP BY m2.plant_id
            ORDER BY count(*) DESC
            LIMIT {MATRIX_TOP_PLANTS}
        )
        GROUP BY 1, 2
        HAVING count(*) FILTER (WHERE {countable}) > 0
        ORDER BY 1, 2
        LIMIT 500
    """


def _ud_card_sql(flt: PackFilters = _NO_FILTERS) -> str:
    # 2dp, not the DAX's ROUND(...,0) — that was display rounding, and a true
    # average of -0.13 shown as "0.00" reads as fake precision.
    return f"""
        SELECT round(avg({_UD_DAYS_LATE})::numeric, 2) AS value
        FROM {_EVENTS} e
        WHERE e.event_nm = 'qa_usage_decision'
          AND e.event_actual_dt IS NOT NULL AND e.event_theor_dt IS NOT NULL
          AND {_filter_window("e.event_theor_dt", flt)}{_and(_ud_conditions(flt, plant_alias=None))}
    """


def _ud_summary_sql(flt: PackFilters = _NO_FILTERS) -> str:
    """One governed scan for the card and chart; preserve their event grain.

    Do NOT reuse the detail grid: its rank-one PO join and deduplication have
    different semantics from these event-level measures.
    """
    chart_sql = _ud_chart_metadata("""
        SELECT batch_num, max(value) AS value FROM ud_values
        GROUP BY batch_num ORDER BY 2 DESC, 1 ASC LIMIT 200
    """)
    return f"""
        WITH ud_values AS MATERIALIZED (
            SELECT e.batch_num, {_UD_DAYS_LATE} AS value
            FROM {_EVENTS} e
            WHERE e.event_nm = 'qa_usage_decision'
              AND e.event_actual_dt IS NOT NULL AND e.event_theor_dt IS NOT NULL
              AND {_filter_window("e.event_theor_dt", flt)}{_and(_ud_conditions(flt, plant_alias=None))}
        )
        SELECT 'card' AS kind, jsonb_agg(c) AS rows FROM (
            SELECT round(avg(value)::numeric, 2) AS value FROM ud_values
        ) c
        UNION ALL
        SELECT 'chart' AS kind, jsonb_agg(c ORDER BY c.value DESC, c.batch_num) AS rows FROM (
            {chart_sql}
        ) c
    """


async def _fetch_ud_summary(flt: PackFilters, executor: Any = None) -> dict[str, Any]:
    result = await (executor or _execute_pack_sql)(_ud_summary_sql(flt), session_id="adherence-ud-summary", row_cap=2)
    if not result.ok or result.truncated:
        raise RuntimeError("Usage Decision summary could not be loaded; please retry.")
    return {str(row["kind"]): row.get("rows") or [] for row in result.rows or []}


def _md_card_sql(basis: str = "orig", flt: PackFilters = _NO_FILTERS) -> str:
    # Same 2dp rationale as _ud_card_sql.
    return f"""
        {_md_measured_cte(basis, flt)}
        SELECT round(avg({_MD_DAYS_LATE})::numeric, 2) AS value
        FROM md_measured m
        WHERE m.event_actual_dt IS NOT NULL
    """


def _ud_chart_metadata(chart_sql: str, *, primary_only: bool = False) -> str:
    # Enrich only the selected batches AFTER aggregation/limit. One dimension
    # row per batch prevents lookup duplicates from changing event averages.
    site_scope = f" AND {_overview_site_condition('metadata_po')}" if primary_only else ""
    return f"""WITH chart AS MATERIALIZED ({chart_sql})
        SELECT c.batch_num, c.value, b.brand, b.stage, p.plant_name, 'Complete' AS status
               {", c.sample_date" if primary_only else ""}
        FROM chart c
        LEFT JOIN (
            SELECT DISTINCT ON (batch_num) batch_num, glbl_brand_nm AS brand, batch_stg_cd AS stage
            FROM {_BATCH} WHERE batch_num IN (SELECT batch_num FROM chart)
            ORDER BY batch_num, aud_upd_dts DESC NULLS LAST, glbl_brand_nm, batch_stg_cd
        ) b ON b.batch_num = c.batch_num
        LEFT JOIN (
            SELECT batch_num, string_agg(DISTINCT plant_nm, ', ' ORDER BY plant_nm) AS plant_name
            FROM {_PO} metadata_po WHERE plant_rnk = 1{site_scope} AND batch_num IN (SELECT batch_num FROM chart)
            GROUP BY batch_num
        ) p ON p.batch_num = c.batch_num
        ORDER BY {"c.sample_date DESC NULLS LAST" if primary_only else "c.value DESC"}, c.batch_num
    """


def _ud_chart_sql(flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False) -> str:
    # Windowed like the matrices (legacy 2003-era rows would monopolize the
    # top-200 otherwise); aliases match the generic bridgeChart wire shape.
    # Restrict events before aggregation, without multiplying them by PO rows.
    primary = (
        f" AND EXISTS (SELECT 1 FROM {_PO} primary_po "
        "WHERE primary_po.batch_num = e.batch_num AND primary_po.po_num = e.po_num "
        f"AND primary_po.plant_rnk = 1 AND {_overview_site_condition('primary_po')})"
        if primary_only
        else ""
    )
    return _ud_chart_metadata(
        f"""
        SELECT e.batch_num AS batch_num, max({_UD_DAYS_LATE}) AS value
               {", max(e.event_theor_dt) AS sample_date" if primary_only else ""}
        FROM {_EVENTS} e
        WHERE e.event_nm = 'qa_usage_decision'
          AND e.event_actual_dt IS NOT NULL AND e.event_theor_dt IS NOT NULL
          {"AND FALSE" if primary_only and flt.status_op == "null" else ""}
          AND {_filter_window("e.event_theor_dt", flt)}{_and(_ud_conditions(flt, plant_alias=None))}{primary}
        GROUP BY e.batch_num
        ORDER BY {"sample_date DESC NULLS LAST" if primary_only else "2 DESC"}, 1 ASC
        LIMIT 200
    """,
        primary_only=primary_only,
    )


def _md_chart_sql(basis: str = "orig", flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False) -> str:
    # Undelivered rows past their requested date measure as of today; rows
    # requested in the future stay out (Pending, nothing to measure yet).
    legacy_lateness = f"""CASE WHEN m.event_actual_dt IS NOT NULL THEN {_MD_DAYS_LATE}
                        WHEN m.req_dt < CURRENT_DATE THEN {_MD_DAYS_LATE_ASOF} END"""
    lateness = (
        f"CASE WHEN m.batch_ext_flg = 'Internal' THEN {_md_lateness(True)} ELSE {legacy_lateness} END"
        if primary_only
        else legacy_lateness
    )
    return f"""
        {_md_measured_cte(basis, flt, primary_only=primary_only)}
        SELECT m.batch_num AS batch_num,
               max({lateness}) AS value,
               string_agg(DISTINCT m.brand, ', ' ORDER BY m.brand) AS brand,
               string_agg(DISTINCT m.plant_nm, ', ' ORDER BY m.plant_nm) AS plant_name,
               string_agg(DISTINCT m.batch_stg_cd, ', ' ORDER BY m.batch_stg_cd) AS stage,
               CASE WHEN bool_and(m.event_actual_dt IS NOT NULL) THEN 'Complete'
                    WHEN bool_and(m.event_actual_dt IS NULL) THEN 'Pending' ELSE 'Mixed' END AS status
               {", max(m.req_dt) AS sample_date" if primary_only else ""}
        FROM md_measured m
        WHERE m.event_actual_dt IS NOT NULL OR m.req_dt < CURRENT_DATE
              {"OR m.batch_ext_flg = 'Internal'" if primary_only else ""}
        GROUP BY m.batch_num
        ORDER BY {"sample_date DESC NULLS LAST" if primary_only else "2 DESC"}, 1 ASC
        LIMIT 200
    """


def _md_primary_chart_sql(basis: str = "orig", flt: PackFilters = _NO_FILTERS) -> str:
    return _md_chart_sql(basis, flt, primary_only=True)


def _ud_primary_chart_sql(flt: PackFilters = _NO_FILTERS) -> str:
    return _ud_chart_sql(flt, primary_only=True)


def _ud_detail_sql(flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False) -> str:
    site_scope = f" AND {_overview_site_condition('p')}" if primary_only else ""
    return f"""
        SELECT * FROM (
            SELECT DISTINCT ON (e.batch_num, p.plant_id, e.event_theor_dt)
                   b.glbl_brand_nm AS brand,
                   {_STAGE_LABEL} AS stage,
                   p.plant_nm AS plant_name,
                   b.mat_id AS material_number,
                   b.mat_desc AS material_description,
                   e.batch_num AS batch_number,
                   s.event_actual_dt AS ud_start_date,
                   e.event_theor_dt AS ud_expected_end_date,
                   e.event_actual_dt AS ud_actual_date,
                   CASE WHEN e.event_actual_dt IS NOT NULL THEN {_UD_DAYS_LATE} END AS days_late,
                   CASE WHEN e.event_actual_dt IS NOT NULL THEN 'Complete' ELSE 'Pending' END AS status,
                   CASE
                       WHEN e.event_actual_dt IS NOT NULL AND e.event_actual_dt > e.event_theor_dt THEN 'Late Release'
                       WHEN e.event_actual_dt IS NOT NULL AND e.event_actual_dt < e.event_theor_dt THEN 'Early Release'
                       WHEN e.event_actual_dt IS NOT NULL THEN 'On Time Release'
                       WHEN e.event_theor_dt < CURRENT_DATE THEN 'Outstanding Release - Late'
                       ELSE 'Outstanding Release - On Time'
                   END AS comments
            FROM {_EVENTS} e
            JOIN {_PO} p ON p.po_num = e.po_num AND p.batch_num = e.batch_num AND p.plant_rnk = 1
            LEFT JOIN {_EVENTS} s
              ON s.batch_num = e.batch_num AND s.po_num = e.po_num AND s.event_nm = 'qa_inspection_start'
            LEFT JOIN {_BATCH} b ON b.batch_num = e.batch_num
            WHERE e.event_nm = 'qa_usage_decision'
              AND e.event_theor_dt IS NOT NULL
              AND {_filter_window("e.event_theor_dt", flt)}{_and(_ud_conditions(flt, plant_alias="p"))}{site_scope}
            ORDER BY e.batch_num, p.plant_id, e.event_theor_dt, b.aud_upd_dts DESC
        ) x
        {_ud_status_where(flt)}
        ORDER BY x.days_late DESC NULLS LAST
        LIMIT {_DETAIL_LIMIT}
    """


def _md_detail_sql(
    basis: str = "orig", tolerance: int = 0, flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False
) -> str:
    # Tolerance moves only the Late/On-Time boundary; "Early" stays "before
    # the requested date". At tolerance 0 this is the original strict logic.
    # keep_future_req: a not-yet-due batch shows as a Pending row with no
    # days-late figure instead of vanishing.
    return f"""
        {_md_measured_cte(basis, flt, keep_future_req=True, primary_only=primary_only)}
        SELECT * FROM (
            SELECT m.brand AS brand,
                   m.mat_id AS material_no,
                   m.mat_desc AS material_description,
                   m.batch_num AS batch_no,
                   m.po_num AS po_no,
                   m.plant_id AS plant_id,
                   m.plant_nm AS plant_name,
                   {("m.measuring_plant_nm AS measuring_plant_name, m.plant_rnk AS measuring_plant_rank," if primary_only else "")}
                   m.req_dt AS req_del_date,
                   m.event_actual_dt AS actual_del_date,
                   {(f"{_md_effective_actual(True)} AS evaluated_delivery_date," if primary_only else "")}
                   CASE
                       {(f"WHEN m.batch_ext_flg = 'Internal' THEN {_md_lateness(True)}" if primary_only else "")}
                       WHEN m.event_actual_dt IS NOT NULL THEN {_MD_DAYS_LATE}
                       WHEN m.req_dt < CURRENT_DATE THEN {_MD_DAYS_LATE_ASOF}
                   END AS days_late,
                   CASE WHEN m.event_actual_dt IS NOT NULL THEN 'Complete' ELSE 'Pending' END AS status,
                   CASE
                       WHEN m.event_actual_dt IS NOT NULL AND {_MD_DAYS_LATE} > {tolerance} THEN 'Late Delivery'
                       WHEN m.event_actual_dt IS NOT NULL AND m.event_actual_dt::date < m.req_dt::date THEN 'Early Delivery'
                       WHEN m.event_actual_dt IS NOT NULL THEN 'Delivery On Time'
                       WHEN {_MD_DAYS_LATE_ASOF} > {tolerance} THEN 'Outstanding Delivery - Late'
                       ELSE 'Outstanding Delivery - On Time'
                   END AS comments
            FROM md_measured m
        ) x
        ORDER BY x.days_late DESC NULLS LAST
        LIMIT {_DETAIL_LIMIT}
    """


# The Delivered-On-Time packs share one base scan: per-dimension days-late
# counts, clamped to [-1, 31]. Classification against any tolerance in 0..30
# only needs the boundary, so one tolerance-FREE query serves every slider
# position — moving the slider is pure arithmetic on cached rows.
_ON_TIME_DL = f"LEAST(GREATEST({_MD_DAYS_LATE}, -1), 31)"

# Server-authored packs carry their own LIMITs — lift the connector's 200-row
# default so those limits govern (the 500-combo breakdowns were silently
# truncated to their 200 busiest groups).
_PACK_ROW_CAP = 5000

_ON_TIME_PACK_DIMS = {
    "md_on_time_pct_card": "all",
    "md_on_time_trend": "month",
    "md_on_time_by_plant": "plant",
    "md_on_time_by_brand": "brand",
    "md_primary_on_time_pct_card": "all",
    "md_primary_on_time_trend": "month",
    "md_primary_on_time_by_plant": "plant",
    "md_primary_on_time_by_brand": "brand",
    "md_primary_on_time_plant_trend": "plant_month",
}


def _md_on_time_base_sql(basis: str = "orig", flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False) -> str:
    days_late = f"LEAST(GREATEST({_md_lateness(primary_only)}, -1), 31)"
    countable = _md_countable(primary_only, "md_measured") if primary_only else "event_actual_dt IS NOT NULL"
    return f"""
        {_md_measured_cte(basis, flt, primary_only=primary_only)},
        completed AS (SELECT * FROM md_measured WHERE {countable})
        SELECT 'all' AS dim, 'all' AS label, {days_late} AS days_late, count(*) AS n, NULL::text AS bucket
        FROM completed m GROUP BY 1, 2, 3
        UNION ALL
        SELECT 'month', to_char(date_trunc('month', m.req_dt), 'YYYY-MM'), {days_late}, count(*), NULL::text
        FROM completed m GROUP BY 1, 2, 3
        UNION ALL
        SELECT 'plant', m.plant_nm, {days_late}, count(*), NULL::text
        FROM completed m WHERE m.plant_nm IS NOT NULL GROUP BY 1, 2, 3
        UNION ALL
        SELECT 'brand', m.brand, {days_late}, count(*), NULL::text
        FROM completed m WHERE m.brand IS NOT NULL GROUP BY 1, 2, 3
        {("UNION ALL SELECT 'plant_month', m.plant_nm, " + days_late + ", count(*), to_char(m.req_dt, 'YYYY-MM') FROM completed m WHERE m.plant_nm IS NOT NULL GROUP BY 1,2,3,5") if primary_only else ""}
    """


def _md_primary_on_time_base_sql(basis: str = "orig", flt: PackFilters = _NO_FILTERS) -> str:
    return _md_on_time_base_sql(basis, flt, primary_only=True)


def _overview_on_time_cube_sql(basis: str, dates: PackFilters) -> str:
    # Retain joint dimensions, not separate marginal totals: filtering those
    # totals could mix brands/sites and produce incorrect percentages.
    return f"""{_md_measured_cte(basis, dates, primary_only=True)}
        SELECT m.brand, m.plant_nm, m.plant_id::text AS plant_id, m.batch_stg_cd AS stage,
               to_char(date_trunc('month', m.req_dt), 'YYYY-MM') AS month,
               LEAST(GREATEST({_md_lateness(True)}, -1), 31) AS days_late, count(*) AS n,
               CASE WHEN m.event_actual_dt IS NULL THEN 'Pending' ELSE 'Complete' END AS status
        FROM md_measured m WHERE {_md_countable(True)}
        GROUP BY 1, 2, 3, 4, 5, 6, 8"""


async def _fetch_overview_on_time_cube(basis: str, dates: PackFilters, executor: Any = None) -> list[dict[str, Any]]:
    # Aggregate to a single transport row, avoiding the Lambda's transport row
    # cap. The inner LIMIT + sentinel rejects an oversized cube, never clips it.
    sql = f"SELECT jsonb_agg(cube) AS groups FROM ({_overview_on_time_cube_sql(basis, dates)} LIMIT {_PACK_ROW_CAP + 1}) cube"
    result = await (executor or _execute_pack_sql)(sql, session_id="adherence-overview-on-time", row_cap=2)
    if not result.ok or result.truncated:
        raise RuntimeError("Overview on-time summary could not be loaded")
    rows = (result.rows or [{}])[0].get("groups") or []
    if len(rows) > _PACK_ROW_CAP:
        raise RuntimeError("Overview on-time summary exceeds its safe group limit; use a shorter date window")
    return rows


def _filter_overview_on_time_cube(rows: list[dict[str, Any]], flt: PackFilters) -> list[dict[str, Any]]:
    selections = {"brand": flt.brand, "plant_nm": flt.plant_nm, "plant_id": flt.plant_id, "stage": flt.stage}
    base = []
    for row in rows:
        status = row.get("status", "Complete")
        if flt.status_op and status != ("Pending" if flt.status_op == "null" else "Complete"):
            continue
        if any(value is not None and str(row.get(field)) != value for field, value in selections.items()):
            continue
        for dim, label in (
            ("all", "all"),
            ("month", row["month"]),
            ("plant", row["plant_nm"]),
            ("brand", row["brand"]),
            ("plant_month", row["plant_nm"]),
        ):
            if label is not None:
                base.append(
                    {"dim": dim, "label": label, "days_late": row["days_late"], "n": row["n"], "bucket": row["month"]}
                )
    return base


def _round1(numerator: int, denominator: int) -> float:
    from decimal import ROUND_HALF_UP, Decimal

    # Match Postgres round(numeric, 1): exact division, half-up.
    return float((Decimal(100 * numerator) / Decimal(denominator)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _trend_cutoff_bucket(window_months: int = 12) -> str:
    from datetime import date

    today = date.today()
    months = today.year * 12 + (today.month - 1) - (window_months - 1)
    return f"{months // 12:04d}-{months % 12 + 1:02d}"


def _derive_on_time(
    pack_id: str,
    base_rows: list[dict[str, Any]],
    tolerance: int,
    window_months: int = 12,
    *,
    explicit_window: bool = False,
) -> dict[str, Any]:
    """Fold the cached base rows into one pack payload, matching the shapes
    the former per-pack SQL produced."""
    dim = _ON_TIME_PACK_DIMS[pack_id]
    if dim == "plant_month":
        plant_months: dict[tuple[str, str], list[int]] = {}
        for row in base_rows:
            if row.get("dim") != dim:
                continue
            bucket = str(row["bucket"])
            counts = plant_months.setdefault((bucket, str(row["label"])), [0, 0])
            n = int(row.get("n") or 0)
            counts[1] += n
            if int(row.get("days_late") or 0) <= tolerance:
                counts[0] += n
        cutoff = "" if explicit_window else _trend_cutoff_bucket(window_months)
        return {
            "columns": ["bucket", "label", "value", "total_count"],
            "rows": [
                {"bucket": bucket, "label": label, "value": _round1(on, total), "total_count": total}
                for (bucket, label), (on, total) in sorted(plant_months.items())
                if total > 0 and bucket >= cutoff
            ],
        }
    groups: dict[str, list[int]] = {}
    for row in base_rows:
        if row.get("dim") != dim:
            continue
        counts = groups.setdefault(str(row.get("label")), [0, 0])
        n = int(row.get("n") or 0)
        counts[1] += n
        if int(row.get("days_late") or 0) <= tolerance:
            counts[0] += n
    if dim == "all":
        on_time, total = groups.get("all", [0, 0])
        value = _round1(on_time, total) if total else None
        return {
            "columns": ["value", "on_time_count", "total_count"],
            "rows": [{"value": value, "on_time_count": on_time, "total_count": total}],
        }
    if dim == "month":
        cutoff = "" if explicit_window else _trend_cutoff_bucket(window_months)
        rows = [
            {"bucket": bucket, "value": _round1(on, total), "total_count": total}
            for bucket, (on, total) in sorted(groups.items())
            if bucket >= cutoff and total > 0
        ][:MONTHS_BACK_MAX]
        return {"columns": ["bucket", "value", "total_count"], "rows": rows}
    # by plant / by brand: top 20 by completed volume, presented best-first.
    top = sorted(groups.items(), key=lambda item: item[1][1], reverse=True)[:20]
    rows = [
        {"label": label, "value": _round1(on, total), "total_count": total} for label, (on, total) in top if total > 0
    ]
    rows.sort(key=lambda r: (-float(r["value"]), -int(r["total_count"])))
    return {"columns": ["label", "value", "total_count"], "rows": rows}


async def _fetch_on_time_base(
    basis: str, flt: PackFilters, executor: Any = None, *, primary_only: bool = False
) -> list[dict[str, Any]]:
    sql = _md_on_time_base_sql(basis, flt, primary_only=primary_only)
    result = await (executor or _execute_pack_sql)(
        sql, session_id=f"adherence-pack-base:{basis}", row_cap=_PACK_ROW_CAP
    )
    if not result.ok:
        raise RuntimeError(f"on-time base query rejected/failed: {result.reason}")
    if result.truncated:
        # Wrong-but-plausible percentages are worse than an error.
        raise RuntimeError("on-time base result truncated at the row cap; refusing to derive from partial counts")
    return result.rows or []


def _md_avg_breakdown_sql(basis: str = "orig", flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False) -> str:
    # Avg days late per (brand, site) with group sizes, so the landing-page
    # card can filter client-side and recombine as a weighted average.
    return f"""
        {_md_measured_cte(basis, flt, primary_only=primary_only)}
        SELECT m.brand AS brand, m.plant_nm AS plant_name, m.batch_stg_cd AS stage,
               round(avg({_md_lateness(primary_only)})::numeric, 2) AS value,
               count(*) AS n
        FROM md_measured m
        WHERE {_md_countable(primary_only)}
        GROUP BY 1, 2, 3
        ORDER BY count(*) DESC
    """


def _md_primary_avg_breakdown_sql(basis: str = "orig", flt: PackFilters = _NO_FILTERS) -> str:
    return _md_avg_breakdown_sql(basis, flt, primary_only=True)


def _ud_avg_breakdown_sql(flt: PackFilters = _NO_FILTERS, *, primary_only: bool = False) -> str:
    # QA-release counterpart: per (rank-1 site, internal/external, brand) groups.
    site_scope = f" AND {_overview_site_condition('p')}" if primary_only else ""
    return f"""
        SELECT p.plant_nm AS plant_name,
               COALESCE(b.batch_ext_flg, 'Internal') AS site_type,
               b.glbl_brand_nm AS brand,
               b.batch_stg_cd AS stage,
               round(avg({_UD_DAYS_LATE})::numeric, 2) AS value,
               count(*) AS n
        FROM {_EVENTS} e
        JOIN {_PO} p ON p.po_num = e.po_num AND p.batch_num = e.batch_num AND p.plant_rnk = 1
        LEFT JOIN (
            SELECT DISTINCT ON (batch_num) batch_num, batch_ext_flg, glbl_brand_nm, batch_stg_cd
            FROM {_BATCH} ORDER BY batch_num, aud_upd_dts DESC
        ) b ON b.batch_num = e.batch_num
        WHERE e.event_nm = 'qa_usage_decision'
          AND e.event_actual_dt IS NOT NULL AND e.event_theor_dt IS NOT NULL
          {"AND FALSE" if primary_only and flt.status_op == "null" else ""}
          AND {_filter_window("e.event_theor_dt", flt)}{site_scope}{_and(_ud_conditions(flt, plant_alias="p"))}
        GROUP BY 1, 2, 3, 4
        ORDER BY count(*) DESC
    """


def _ud_primary_avg_breakdown_sql(flt: PackFilters = _NO_FILTERS) -> str:
    return _ud_avg_breakdown_sql(flt, primary_only=True)


def _urgent_markets_summary_sql(flt: PackFilters = _NO_FILTERS) -> str:
    # This Overview card is all-stage, unlike the MCP's explicitly named
    # urgent Finished Goods tool. Preserve that population and count at source.
    return f"""SELECT COUNT(DISTINCT mat_mrkt) AS value, COUNT(DISTINCT batch_num) AS batch_count
        FROM {_BATCH} WHERE COALESCE(LOWER(TRIM(batch_stat_desc)), '') = 'urgent'"""


# One current record per batch/material, so an older status row can never
# resurrect urgency. Shared by the Urgent markets card and PRED Signals so the
# card's figures equal the Signals totals for the same scope.
_CURRENT_BATCH_SQL = f"""SELECT DISTINCT ON (b.batch_num, b.mat_id) b.batch_num, b.mat_id, b.mat_desc,
               b.glbl_brand_nm AS brand, b.mat_mrkt AS market, b.batch_stg_cd AS stage,
               {tool_status()} AS status, b.batch_crt_dt
        FROM {_BATCH} b
        LEFT JOIN {_UD_STATUS} u ON u.batch_num = b.batch_num
        ORDER BY b.batch_num, b.mat_id, b.aud_upd_dts DESC NULLS LAST, b.batch_stat_desc, b.glbl_brand_nm, b.mat_mrkt"""


def _fg_urgent_markets_summary_sql(flt: PackFilters = _NO_FILTERS) -> str:
    # Explicit Overview population; keep legacy all-stage consumers unchanged.
    return f"""WITH current_batch AS ({_CURRENT_BATCH_SQL})
        SELECT COUNT(DISTINCT market) AS value, COUNT(DISTINCT batch_num) AS batch_count,
               COUNT(DISTINCT mat_id) AS material_count
        FROM current_batch WHERE stage = 'S' AND status = 'urgent'"""


URGENT_MARKETS_FORMULA = (
    "Latest record per (batch, material) in ref_batch_dtl_glbl; keep stage S (Finished Goods) with status "
    "'urgent'. Urgent markets = COUNT(DISTINCT mat_mrkt); urgent FG material numbers = COUNT(DISTINCT mat_id); "
    "urgent batches = COUNT(DISTINCT batch_num). One market can hold several materials and brands, so "
    "per-brand market counts do not add up to the total."
)


def _fg_urgent_markets_breakdown_sql(flt: PackFilters = _NO_FILTERS) -> str:
    """Drill-down behind the Urgent markets card, from the card's own population."""
    brand = f" AND brand = {_lit(flt.brand)}" if flt.brand else ""
    return f"""WITH current_batch AS ({_CURRENT_BATCH_SQL}),
    urgent AS MATERIALIZED (
        SELECT * FROM current_batch WHERE stage = 'S' AND status = 'urgent'{brand}
    )
    SELECT 'summary' AS kind, jsonb_agg(x) AS rows FROM (
        SELECT count(DISTINCT market) AS urgent_markets, count(DISTINCT mat_id) AS urgent_materials,
               count(DISTINCT batch_num) AS urgent_batches, count(DISTINCT brand) AS brands
        FROM urgent
    ) x
    UNION ALL
    SELECT 'by_brand', COALESCE(jsonb_agg(x ORDER BY x.materials DESC, x.brand), '[]'::jsonb) FROM (
        SELECT brand, count(DISTINCT mat_id) AS materials, count(DISTINCT market) AS markets,
               count(DISTINCT batch_num) AS batches
        FROM urgent GROUP BY brand
    ) x
    UNION ALL
    SELECT 'by_market', COALESCE(jsonb_agg(x ORDER BY x.materials DESC, x.market), '[]'::jsonb) FROM (
        SELECT COALESCE(market, '(no market)') AS market, count(DISTINCT mat_id) AS materials,
               count(DISTINCT batch_num) AS batches, string_agg(DISTINCT brand, ', ' ORDER BY brand) AS brands
        FROM urgent GROUP BY 1
    ) x
    UNION ALL
    SELECT 'materials', COALESCE(jsonb_agg(x ORDER BY x.brand, x.market, x.material_number), '[]'::jsonb) FROM (
        SELECT mat_id AS material_number, max(mat_desc) AS material_description, brand,
               COALESCE(market, '(no market)') AS market, count(DISTINCT batch_num) AS batches
        FROM urgent GROUP BY mat_id, brand, market
    ) x
    """


def _pred_signals_scope(flt: PackFilters) -> tuple[str, str, str]:
    """PRED Signals population CTEs ending in ``scoped``, plus the brand and site conditions.

    Current source status, never reconstructed historical status: every current
    record, the same population as the Urgent markets card. A semi-join to
    SDN/WL matches the PO service's linked-material definition and cannot
    multiply counts.
    """
    if flt.stage not in (None, "S", "B", "1"):
        raise UnknownPackError("PRED Signals stage must be S, B or 1")
    flt = replace(flt, stage=flt.stage or "S")
    conditions = ["b.status <> 'incomplete'"]
    for value, column in (
        (flt.stage, "b.stage"),
        (flt.batch, "b.batch_num"),
        (flt.plant_id, "p.plant_id::text"),
    ):
        if value:
            conditions.append(f"{column} = {_lit(value)}")
    brand_condition = f"brand = {_lit(flt.brand)}" if flt.brand else "TRUE"
    site_condition = f"site = {_lit(flt.plant_nm)}" if flt.plant_nm else "TRUE"
    scope = f"""WITH batches AS MATERIALIZED (
        {_CURRENT_BATCH_SQL}
    ), origins AS MATERIALIZED (
        SELECT DISTINCT ON (batch_num) batch_num, plant_id, plant_nm
        FROM {_PO} WHERE plant_rnk = 1 AND {_overview_site_condition("ref_po_dtl_glbl")}
        ORDER BY batch_num, aud_upd_dts DESC NULLS LAST, plant_id, plant_nm
    ), eligible AS MATERIALIZED (
        SELECT b.*, COALESCE(p.plant_nm, '(Unassigned)') AS site,
               CASE WHEN b.stage = 'S' THEN b.mat_id::text ELSE b.batch_num END AS unit,
               EXISTS (SELECT 1 FROM po_adh.txn_mat_sdn_watchlist w WHERE w.mat_id::text = b.mat_id::text) AS has_sdn_wl
        FROM batches b LEFT JOIN origins p ON p.batch_num = b.batch_num
        WHERE {" AND ".join(conditions)}
    ), scoped AS MATERIALIZED (
        SELECT * FROM eligible WHERE {brand_condition} AND {site_condition}
    )"""
    return scope, brand_condition, site_condition


def _pred_signals_sql(flt: PackFilters = _NO_FILTERS) -> str:
    """Status mix, coverage and summary over the current population; only the
    monthly cohort chart is limited by the creation-date window."""
    scope, brand_condition, site_condition = _pred_signals_scope(flt)
    # Urgent units with no SDN/WL link, one entry per (unit, market).
    missing = (
        "COALESCE(jsonb_agg(DISTINCT jsonb_build_object('unit', unit, 'market', market)) "
        "FILTER (WHERE NOT has_sdn_wl), '[]'::jsonb)"
    )
    return f"""{scope}
    SELECT 'status' AS kind, COALESCE(jsonb_agg(x), '[]'::jsonb) AS rows FROM (
        SELECT brand, status, count(DISTINCT unit) AS value FROM scoped
        GROUP BY brand,status ORDER BY brand,status
    ) x
    UNION ALL
    SELECT 'monthly', COALESCE(jsonb_agg(x), '[]'::jsonb) FROM (
        SELECT brand, status, to_char(batch_crt_dt, 'YYYY-MM') AS bucket,
               count(DISTINCT unit) AS value FROM scoped
        WHERE {_filter_window("batch_crt_dt", flt)}
        GROUP BY brand,status,bucket ORDER BY bucket,brand,status
    ) x
    UNION ALL
    SELECT 'coverage', COALESCE(jsonb_agg(x), '[]'::jsonb) FROM (
        SELECT 'brand' AS dimension, brand AS label, count(DISTINCT unit) AS total_count,
               count(DISTINCT unit) FILTER (WHERE has_sdn_wl) AS covered_count,
               count(DISTINCT market) AS market_count, {missing} AS missing
        FROM scoped WHERE status = 'urgent' GROUP BY brand
        UNION ALL
        SELECT 'site', site, count(DISTINCT unit), count(DISTINCT unit) FILTER (WHERE has_sdn_wl),
               count(DISTINCT market), {missing}
        FROM scoped WHERE status = 'urgent' GROUP BY site
    ) x
    UNION ALL
    SELECT 'summary', jsonb_agg(x) FROM (
        SELECT count(DISTINCT market) FILTER (WHERE stage = 'S' AND status = 'urgent') AS urgent_markets,
               count(DISTINCT mat_id) FILTER (WHERE stage = 'S' AND status = 'urgent') AS urgent_materials,
               count(DISTINCT unit) FILTER (WHERE status = 'urgent') AS urgent_units,
               count(DISTINCT batch_num) AS tracked_batches
        FROM scoped
    ) x
    UNION ALL
    SELECT 'facets', jsonb_agg(x) FROM (
        SELECT (SELECT array_agg(DISTINCT brand ORDER BY brand) FROM eligible WHERE {site_condition}) AS brands,
               (SELECT array_agg(DISTINCT site ORDER BY site) FROM eligible WHERE {brand_condition}) AS sites
    ) x
    """


def _pred_signals_sdn_gaps_sql(flt: PackFilters = _NO_FILTERS) -> str:
    """One row per urgent unit and market without an SDN/WL link (the coverage rows' ``missing`` list)."""
    scope, _, _ = _pred_signals_scope(flt)
    return f"""{scope}
    SELECT brand, unit AS material_number, max(mat_desc) AS material_description, market,
           string_agg(DISTINCT site, ', ') AS sites, count(DISTINCT batch_num) AS urgent_batches
    FROM scoped WHERE status = 'urgent' AND NOT has_sdn_wl
    GROUP BY brand, unit, market ORDER BY brand, unit, market
    """


_SDN_WEEKLY_DEFAULT_WEEKS = 26
_SDN_WEEKLY_MAX_WEEKS = 520


def _week_series_cte(flt: PackFilters) -> str:
    """``weeks`` CTE: one row per ISO week (Monday ``week_start``, exclusive
    ``week_end``, ``iso_week`` label such as 2026-W14).

    The dates define the series, not a row predicate, so this does not go
    through ``_filter_window``. Every piece of Postgres-only SQL in the weekly
    pack (``generate_series``, ``date_trunc('week')``, ``to_char`` ISO formats,
    intervals) lives here so the SQLite population tests can substitute a
    fixed list of weeks, the same way they stub ``_filter_window``.
    """
    flt = with_date_range(flt, flt.date_start, flt.date_end)
    if bool(flt.date_start) != bool(flt.date_end):
        raise UnknownPackError("pred_signals_sdn_weekly needs both date_start and date_end, or neither")
    if flt.date_start and flt.date_end:
        span_weeks = (date.fromisoformat(flt.date_end) - date.fromisoformat(flt.date_start)).days // 7 + 1
        if span_weeks > _SDN_WEEKLY_MAX_WEEKS:
            raise UnknownPackError(f"pred_signals_sdn_weekly covers at most {_SDN_WEEKLY_MAX_WEEKS} weeks")
        first = f"date_trunc('week', DATE {_lit(flt.date_start)})"
        last = f"date_trunc('week', DATE {_lit(flt.date_end)})"
    else:
        first = f"date_trunc('week', CURRENT_DATE) - INTERVAL '{_SDN_WEEKLY_DEFAULT_WEEKS - 1} weeks'"
        last = "date_trunc('week', CURRENT_DATE)"
    return f"""weeks AS (
        SELECT gs::date AS week_start, (gs + INTERVAL '7 days')::date AS week_end,
               to_char(gs, 'IYYY-"W"IW') AS iso_week
        FROM generate_series({first}, {last}, INTERVAL '1 week') AS gs
    )"""


def _pred_signals_sdn_weekly_sql(flt: PackFilters = _NO_FILTERS) -> str:
    """One flat row per ISO week for the SDN/WL coverage trend.

    The denominator is the current urgent population of ``_pred_signals_scope``
    (the same units the coverage chart counts) and is repeated on every row.
    "SDN/WL created" is the FIRST watchlist row per material,
    ``MIN(aud_load_dts)`` — a warehouse load time, the closest proxy the table
    offers. ``new_linked_units`` counts units whose first row landed inside the
    week; ``cumulative_linked_units`` counts first rows on or before the week's
    end, so links older than ``date_start`` sit in the first cumulative figure
    but are never "new". Materials whose rows carry no load timestamp count in
    ``has_sdn_wl`` coverage but never in this series.
    """
    scope, _, _ = _pred_signals_scope(flt)
    new_cnt = (
        "(SELECT count(*) FROM first_sdn f "
        "WHERE f.first_linked_dt >= wk.week_start AND f.first_linked_dt < wk.week_end)"
    )
    cum_cnt = "(SELECT count(*) FROM first_sdn f WHERE f.first_linked_dt < wk.week_end)"
    return f"""{scope}, urgent_units AS MATERIALIZED (
        SELECT DISTINCT unit, mat_id FROM scoped WHERE status = 'urgent'
    ), first_sdn AS MATERIALIZED (
        SELECT u.unit, MIN(w.aud_load_dts)::date AS first_linked_dt
        FROM urgent_units u JOIN po_adh.txn_mat_sdn_watchlist w ON w.mat_id::text = u.mat_id::text
        GROUP BY u.unit
    ), totals AS (
        SELECT count(DISTINCT unit) AS urgent_units FROM urgent_units
    ), {_week_series_cte(flt)}
    SELECT wk.week_start, wk.iso_week, t.urgent_units,
           {new_cnt} AS new_linked_units,
           {cum_cnt} AS cumulative_linked_units,
           COALESCE(round(100.0 * {new_cnt} / NULLIF(t.urgent_units, 0), 1), 0) AS new_linked_pct,
           COALESCE(round(100.0 * {cum_cnt} / NULLIF(t.urgent_units, 0), 1), 0) AS cumulative_linked_pct
    FROM weeks wk CROSS JOIN totals t
    ORDER BY wk.week_start
    """


@dataclass(frozen=True)
class AdherencePack:
    id: str
    title: str
    # () -> str, (basis) -> str when basis_aware, or (basis, tolerance) -> str
    # when also tolerance_aware.
    sql_builder: Any
    # Material Delivered packs honor the "Days Late basis" dropdown; Usage
    # Decision packs have a single theoretical date and ignore it.
    basis_aware: bool = False
    # Packs whose late/on-time classification honors the late-tolerance
    # slider. Implies basis_aware for the builder call signature.
    tolerance_aware: bool = False
    # One-line description of what a caller (an MCP tool, a dashboard) can
    # expect back — shown by pack_catalog() so a caller can pick the right
    # pack without reading this module's source.
    description: str = ""


_PACKS: dict[str, AdherencePack] = {
    pack.id: pack
    for pack in (
        AdherencePack(
            "pred_signals",
            "PRED Signals",
            _pred_signals_sql,
            description=(
                "Current status by brand (same population as the Urgent markets card), creation-month cohorts "
                "within the date window, and material-linked SDN/WL (SDN/watchlist) coverage. Coverage rows, "
                "per brand and per site: total_count urgent units, covered_count with an SDN/WL link, "
                "market_count, and missing = every urgent {unit (FG material number), market} without an SDN/WL "
                "link. Not historical month-end status."
            ),
        ),
        AdherencePack(
            "pred_signals_sdn_gaps",
            "Urgent materials without SDN/WL",
            _pred_signals_sdn_gaps_sql,
            description=(
                "Flat table of the PRED Signals SDN/WL (SDN/watchlist) gaps: one row per urgent brand, "
                "material_number (FG material number; batch number for Bulk/API) and market with no SDN/WL "
                "link, plus material_description, sites and urgent_batches. Same population as pred_signals; "
                "use it for any list or canvas table of SDN/WL gaps."
            ),
        ),
        AdherencePack(
            "pred_signals_sdn_weekly",
            "SDN/WL coverage by ISO week",
            _pred_signals_sdn_weekly_sql,
            description=(
                "Flat weekly series for the PRED Signals SDN/WL (SDN/watchlist) coverage trend: one row per ISO "
                "week between date_start and date_end (YYYY-MM-DD; default the trailing 26 weeks) with week_start "
                "(Monday), iso_week (e.g. 2026-W14), urgent_units (current urgent units in scope, the same "
                "denominator on every row), new_linked_units (urgent units whose first SDN/WL row was created that "
                "week), cumulative_linked_units (first SDN/WL on or before the week's end, including links created "
                "before date_start), and new_linked_pct / cumulative_linked_pct (100 * count / urgent_units, 1 dp, "
                "0 when there are no urgent units). 'Created' = MIN(aud_load_dts) per material in "
                "txn_mat_sdn_watchlist, a warehouse load time. Same population and Stage/Brand/Site filters as "
                "pred_signals; weeks with no new SDNs still appear with 0. Bind canvas charts or tables to it for "
                "'SDNs created per week' or 'weekly SDN coverage' questions (x axis week_start)."
            ),
        ),
        AdherencePack("urgent_markets_summary", "Urgent markets (all stages)", _urgent_markets_summary_sql),
        AdherencePack(
            "ud_release_matrix",
            "Released On Time by Plant / Month",
            _ud_matrix_sql,
            description="QA-release plant x month matrix: batches to be released, late, on time.",
        ),
        AdherencePack(
            "md_delivery_matrix",
            "Delivered On Time by Plant / Month",
            _md_matrix_sql,
            basis_aware=True,
            tolerance_aware=True,
            description="Delivery plant x month matrix: total, late, on-time batches at the measuring leg.",
        ),
        AdherencePack(
            "ud_avg_days_late_card",
            "Avg Days Late Per Batch (Release)",
            _ud_card_sql,
            description="Single average workdays-late figure across completed QA releases (early = negative).",
        ),
        AdherencePack(
            "md_avg_days_late_card",
            "Avg Days Late Per Batch (Delivery)",
            _md_card_sql,
            basis_aware=True,
            description="Single average calendar-days-late figure across completed deliveries at the measuring leg.",
        ),
        AdherencePack(
            "ud_days_late_chart",
            "Days Late Per Batch (Release)",
            _ud_chart_sql,
            description="Top 200 QA-release batches by workdays late (worst tail, not the full population).",
        ),
        AdherencePack(
            "md_days_late_chart",
            "Days Late Per Batch (Delivery)",
            _md_chart_sql,
            basis_aware=True,
            description="Top 200 delivery batches by calendar days late at the measuring leg (worst tail).",
        ),
        AdherencePack(
            "ud_release_detail",
            "Usage Decision detail",
            _ud_detail_sql,
            description="Row-level QA-release detail: dates, days late, status, comments — up to 200 rows.",
        ),
        AdherencePack(
            "md_delivery_detail",
            "Material Delivered detail",
            _md_detail_sql,
            basis_aware=True,
            tolerance_aware=True,
            description="Row-level delivery detail at the measuring leg: dates, days late, status, comments (includes Pending rows) — up to 200 rows.",
        ),
        AdherencePack(
            "md_on_time_pct_card",
            "Delivered On Time %",
            _md_on_time_base_sql,
            basis_aware=True,
            tolerance_aware=True,
            description="Single delivered-on-time percentage across all completed deliveries.",
        ),
        AdherencePack(
            "md_on_time_trend",
            "Delivered On Time % by Month",
            _md_on_time_base_sql,
            basis_aware=True,
            tolerance_aware=True,
            description="Delivered-on-time percentage per month, last 12 months.",
        ),
        AdherencePack(
            "md_on_time_by_plant",
            "Delivered On Time % by Plant",
            _md_on_time_base_sql,
            basis_aware=True,
            tolerance_aware=True,
            description="Delivered-on-time percentage per plant, top 20 by completed volume.",
        ),
        AdherencePack(
            "md_on_time_by_brand",
            "Delivered On Time % by Brand",
            _md_on_time_base_sql,
            basis_aware=True,
            tolerance_aware=True,
            description="Delivered-on-time percentage per brand, top 20 by completed volume.",
        ),
        AdherencePack(
            "md_avg_days_late_breakdown",
            "Avg Days Late (Delivery) by Brand / Site",
            _md_avg_breakdown_sql,
            basis_aware=True,
            description="Average delivery days-late per (brand, plant) pair with group sizes, for weighted recombination.",
        ),
        AdherencePack(
            "md_primary_avg_days_late_breakdown",
            "Avg Days Late (Delivery) at Plant Rank 1",
            _md_primary_avg_breakdown_sql,
            basis_aware=True,
            description="Completed delivery records at plant_rnk = 1, grouped by brand/site/stage for the brand-selected Overview KPI.",
        ),
        AdherencePack(
            "ud_avg_days_late_breakdown",
            "Avg Days Late (Release) by Site / Type",
            _ud_avg_breakdown_sql,
            description="Average QA-release days-late per (plant, site type, brand) triple with group sizes.",
        ),
        AdherencePack(
            "ud_primary_avg_days_late_breakdown",
            "Avg Days Late (Release) at Overview sites",
            _ud_primary_avg_breakdown_sql,
            description="Dashboard only: completed QA events at rank-1 sites excluding LOC/RDC plant-name prefixes; CMOs included.",
        ),
        AdherencePack(
            "md_primary_days_late_chart",
            "Delivery Days Late at Plant Rank 1",
            _md_primary_chart_sql,
            basis_aware=True,
            description="Dashboard: latest 200 delivery batches by requested date, attributed to rank-1 origin sites and measured at the delivery lane; includes overdue internal pending deliveries.",
        ),
        AdherencePack(
            "ud_primary_days_late_chart",
            "QA Release Days Late at Plant Rank 1",
            _ud_primary_chart_sql,
            description="Dashboard: latest 200 completed QA batches by expected release date at rank-1 manufacturing and packaging sites.",
        ),
    )
}


# Separate IDs prevent Overview population changes from altering saved reports
# or reusing their measuring-leg cache entries.
for _primary_id in (key for key in _ON_TIME_PACK_DIMS if key.startswith("md_primary_")):
    _legacy = _PACKS[
        "md_on_time_trend"
        if _primary_id == "md_primary_on_time_plant_trend"
        else _primary_id.replace("md_primary_", "md_")
    ]
    _PACKS[_primary_id] = replace(
        _legacy,
        id=_primary_id,
        title=f"{_legacy.title} — manufacturing and packaging sites",
        sql_builder=_md_primary_on_time_base_sql,
        description=f"Overview only: plant_rnk = 1. {_legacy.description}",
    )
_PACKS["fg_urgent_markets_summary"] = AdherencePack(
    "fg_urgent_markets_summary",
    "Finished Goods markets at risk",
    _fg_urgent_markets_summary_sql,
    description=f"The Urgent markets card: value = urgent markets, material_count, batch_count. {URGENT_MARKETS_FORMULA}",
)
_PACKS["fg_urgent_markets_breakdown"] = AdherencePack(
    "fg_urgent_markets_breakdown",
    "Urgent markets drill-down",
    _fg_urgent_markets_breakdown_sql,
    description=(
        "How the Urgent markets card is derived, with its breakdown: kinds summary (equals the card), "
        f"by_brand, by_market, materials (every urgent FG material number). Optional brand filter. {URGENT_MARKETS_FORMULA}"
    ),
)


# Dashboard copies of the report visuals have an explicitly different site
# population. Never mutate the existing saved PBIX/Spaces pack definitions.
def _md_primary_matrix_sql(basis: str = "orig", tolerance: int = 0, flt: PackFilters = _NO_FILTERS) -> str:
    return _md_matrix_sql(basis, tolerance, flt, primary_only=True)


def _ud_primary_matrix_sql(flt: PackFilters = _NO_FILTERS) -> str:
    return _ud_matrix_sql(flt, primary_only=True)


def _md_primary_detail_sql(basis: str = "orig", tolerance: int = 0, flt: PackFilters = _NO_FILTERS) -> str:
    return _md_detail_sql(basis, tolerance, flt, primary_only=True)


def _ud_primary_detail_sql(flt: PackFilters = _NO_FILTERS) -> str:
    return _ud_detail_sql(flt, primary_only=True)


for _report_id, _report_builder in (
    ("md_delivery_matrix", _md_primary_matrix_sql),
    ("ud_release_matrix", _ud_primary_matrix_sql),
    ("md_delivery_detail", _md_primary_detail_sql),
    ("ud_release_detail", _ud_primary_detail_sql),
):
    _dashboard_id = _report_id.replace("_", "_primary_", 1)
    _PACKS[_dashboard_id] = replace(
        _PACKS[_report_id],
        id=_dashboard_id,
        sql_builder=_report_builder,
        description="Dashboard: manufacturing and packaging sites, rank 1 including CMO, excluding LOC/RDC.",
    )


def pack_ids() -> list[str]:
    return list(_PACKS)


def pack_catalog() -> list[dict[str, Any]]:
    """Every pack's id/title/description and which params it honors — what
    an MCP tool caller (or anything else that isn't reading this module's
    source) needs to pick the right pack. Call before ``run_pack``/
    ``run_pack_cached`` with an unfamiliar pack id."""
    return [
        {
            "id": pack.id,
            "title": pack.title,
            "description": pack.description,
            "basis_aware": pack.basis_aware,
            "tolerance_aware": pack.tolerance_aware,
        }
        for pack in _PACKS.values()
    ]


def _require_pack(pack_id: str, basis: str, tolerance: int, months_back: int | None = None) -> AdherencePack:
    pack = _PACKS.get(pack_id)
    if pack is None:
        raise UnknownPackError(f"unknown adherence pack {pack_id!r}")
    if basis not in MD_BASES:
        raise UnknownPackError(f"unknown days-late basis {basis!r} (expected one of {MD_BASES})")
    if not isinstance(tolerance, int) or isinstance(tolerance, bool) or not 0 <= tolerance <= TOLERANCE_MAX:
        raise UnknownPackError(f"late tolerance must be an integer in 0..{TOLERANCE_MAX}, got {tolerance!r}")
    if months_back is not None and (
        not isinstance(months_back, int)
        or isinstance(months_back, bool)
        or not MONTHS_BACK_MIN <= months_back <= MONTHS_BACK_MAX
    ):
        raise UnknownPackError(
            f"months_back must be an integer in {MONTHS_BACK_MIN}..{MONTHS_BACK_MAX}, got {months_back!r}"
        )
    return pack


async def run_pack(
    pack_id: str,
    *,
    basis: str = "orig",
    tolerance: int = 0,
    filters: list[dict[str, Any]] | PackFilters | None = None,
    months_back: int | None = None,
    executor: Any = None,
) -> dict[str, Any]:
    """Execute one curated pack -> ``{"columns": [...], "rows": [...]}``.
    Raises ``UnknownPackError`` for a bad id/basis/tolerance/months_back/
    filter (404 upstream) and ``RuntimeError`` when governed execution fails
    (502). ``months_back`` overrides the pack's default window length (the
    homepage's DATE 3M/6M/12M control) — ``None`` keeps the report-fidelity
    default. ``filters`` accepts either the dashboard's equals-filter-chip
    list or an already-built ``PackFilters`` (e.g. from ``build_filters``)."""
    pack = _require_pack(pack_id, basis, tolerance, months_back)
    flt = filters if isinstance(filters, PackFilters) else parse_pack_filters(filters)
    if months_back is not None:
        flt = replace(flt, months_back=months_back)
    if pack.id in _ON_TIME_PACK_DIMS:
        base = await _fetch_on_time_base(basis, flt, executor, primary_only=pack.id.startswith("md_primary_"))
        return _derive_on_time(
            pack.id,
            base,
            tolerance,
            _resolve_months_back(flt) + 1,
            explicit_window=bool(flt.date_start or flt.date_end),
        )
    if pack.tolerance_aware:
        sql = pack.sql_builder(basis, tolerance, flt)
    elif pack.basis_aware:
        sql = pack.sql_builder(basis, flt)
    else:
        sql = pack.sql_builder(flt)
    # Breakdown facets/weighted averages require ALL groups. Aggregate the
    # compact groups into one row rather than silently clipping at a row cap.
    breakdown = pack_id.endswith("_avg_days_late_breakdown")
    if breakdown:
        sql = f"SELECT jsonb_agg(groups) AS groups FROM ({sql}) groups"
    result = await (executor or _execute_pack_sql)(
        sql, session_id=f"adherence-pack:{pack_id}:{basis}:{tolerance}", row_cap=_PACK_ROW_CAP
    )
    if not result.ok or result.truncated:
        raise RuntimeError(f"pack {pack_id!r} query rejected/failed: {result.reason}")
    if breakdown:
        rows = (result.rows or [{}])[0].get("groups") or []
        return {"columns": list(rows[0]) if rows else [], "rows": rows}
    return {"columns": result.columns or [], "rows": result.rows or []}


# The heavy scans refresh hourly (the source tables load daily); a failed
# refresh keeps serving the previous result for one more cycle. Backend is
# Redis with in-process LRU fallback — QUERY_CACHE_BACKEND=memory pins local.
_PACK_TTL_SECONDS = int(os.getenv("ADHERENCE_PACK_TTL_SECONDS", "3600"))
_PACK_STALE_GRACE_SECONDS = _PACK_TTL_SECONDS
_PACK_TABLES = (_EVENTS, _PO, _BATCH, _UD_STATUS, "po_adh.txn_mat_sdn_watchlist")
# Bump a pack here when its result semantics change, so cached rows from the
# previous definition are never served; other packs keep their warm entries.
_PACK_REVISIONS = {
    "pred_signals": 4,
    "pred_signals_sdn_weekly": 1,
    "fg_urgent_markets_summary": 2,
    "fg_urgent_markets_breakdown": 1,
}


async def run_pack_cached(
    pack_id: str,
    *,
    basis: str = "orig",
    tolerance: int = 0,
    filters: list[dict[str, Any]] | PackFilters | None = None,
    months_back: int | None = None,
    refresh: bool = False,
    executor: Any = None,
) -> dict[str, Any]:
    pack = _PACKS.get(pack_id)
    # Normalize ignored params so callers can't fragment the cache.
    if pack is not None and not pack.tolerance_aware:
        tolerance = 0
    if pack is not None and not pack.basis_aware:
        basis = "orig"
    resolved_filters = filters if isinstance(filters, PackFilters) else parse_pack_filters(filters)
    if pack_id in {"ud_avg_days_late_card", "ud_days_late_chart"}:
        _require_pack(pack_id, basis, tolerance, months_back)
        flt = replace(resolved_filters, months_back=months_back) if months_back is not None else resolved_filters
        summary = await query_cache.get_or_set(
            "adherence-ud-summary:v5",
            {"filters": repr(flt)},
            lambda: _fetch_ud_summary(flt, executor),
            tables=_PACK_TABLES,
            ttl_seconds=_PACK_TTL_SECONDS,
            stale_grace_seconds=_PACK_STALE_GRACE_SECONDS,
            refresh=refresh,
        )
        card = pack_id == "ud_avg_days_late_card"
        rows = summary["card" if card else "chart"]
        return {
            "columns": list(rows[0])
            if rows
            else (["value"] if card else ["batch_num", "value", "brand", "stage", "plant_name", "status"]),
            "rows": rows,
        }
    if pack is not None and pack.id in _ON_TIME_PACK_DIMS:
        # The cached artifact is the tolerance-free base; every slider
        # position derives from the same rows without another scan.
        _require_pack(pack_id, basis, tolerance, months_back)
        flt = resolved_filters
        if months_back is not None:
            flt = replace(flt, months_back=months_back)
        if pack_id.startswith("md_primary_") and not flt.batch:
            dates = replace(flt, brand=None, stage=None, plant_nm=None, plant_id=None, status_op=None)
            cube = await query_cache.get_or_set(
                "adherence-overview-on-time:v4",
                {"basis": basis, "dates": repr(dates), "as_of": date.today().isoformat()},
                lambda: _fetch_overview_on_time_cube(basis, dates, executor),
                tables=_PACK_TABLES,
                ttl_seconds=_PACK_TTL_SECONDS,
                stale_grace_seconds=_PACK_STALE_GRACE_SECONDS,
                refresh=refresh,
                # Keep one cold fill alive across bounded HTTP retries. DEV's
                # initial scan can exceed 60s including local bridge queueing.
                fill_timeout_seconds=120,
            )
            return _derive_on_time(
                pack_id,
                _filter_overview_on_time_cube(cube, flt),
                tolerance,
                _resolve_months_back(flt) + 1,
                explicit_window=bool(flt.date_start or flt.date_end),
            )
        base_rows = await query_cache.get_or_set(
            "adherence-pack-base:v6",
            {
                "basis": basis,
                "filters": repr(flt),
                "primary_only": pack_id.startswith("md_primary_"),
                "as_of": date.today().isoformat(),
            },
            lambda: _fetch_on_time_base(basis, flt, executor, primary_only=pack_id.startswith("md_primary_")),
            tables=_PACK_TABLES,
            ttl_seconds=_PACK_TTL_SECONDS,
            stale_grace_seconds=_PACK_STALE_GRACE_SECONDS,
            refresh=refresh,
        )
        return _derive_on_time(
            pack_id,
            base_rows,
            tolerance,
            _resolve_months_back(flt) + 1,
            explicit_window=bool(flt.date_start or flt.date_end),
        )
    cache_flt = resolved_filters
    if months_back is not None:
        cache_flt = replace(cache_flt, months_back=months_back)
    key = {
        "pack": pack_id,
        "basis": basis,
        "tolerance": tolerance,
        "filters": repr(cache_flt),
        "as_of": date.today().isoformat(),
    }
    if pack_id in _PACK_REVISIONS:
        key["rev"] = _PACK_REVISIONS[pack_id]
    return await query_cache.get_or_set(
        "adherence-pack:v7",
        key,
        lambda: run_pack(
            pack_id,
            basis=basis,
            tolerance=tolerance,
            filters=resolved_filters,
            months_back=months_back,
            executor=executor,
        ),
        tables=_PACK_TABLES,
        ttl_seconds=_PACK_TTL_SECONDS,
        stale_grace_seconds=_PACK_STALE_GRACE_SECONDS,
        refresh=refresh,
    )


def _warm_specs() -> list[dict[str, Any]]:
    """Default-view packs behind the landing page and the replica dashboards
    (no filters, tolerance handled by the shared on-time base)."""
    specs: list[dict[str, Any]] = []
    for basis in MD_BASES:
        for pack_id in (
            "md_on_time_pct_card",
            "md_avg_days_late_breakdown",
            "md_avg_days_late_card",
            "md_days_late_chart",
            "md_delivery_matrix",
            "md_delivery_detail",
        ):
            specs.append({"pack_id": pack_id, "basis": basis})
    for pack_id in (
        "ud_avg_days_late_breakdown",
        "ud_days_late_chart",
        "ud_avg_days_late_card",
        "ud_release_matrix",
        "ud_release_detail",
    ):
        specs.append({"pack_id": pack_id})
    return specs


async def warm_packs_forever(stop: asyncio.Event, *, executor: Any = None) -> None:
    """Optional, delayed prefetch. User requests take precedence by default.

    Never force a refresh on restart: persistent Redis entries may be fresh.
    """
    if (os.getenv("ADHERENCE_PACK_WARM_ENABLED") or "false").lower() not in {"true", "1", "yes"}:
        return
    if (os.getenv("DATABASE_MODE") or "").strip().lower() == "sqlite":
        return
    try:
        await asyncio.wait_for(stop.wait(), timeout=max(0, float(os.getenv("ADHERENCE_PACK_WARM_DELAY_SECONDS", "60"))))
        return
    except TimeoutError:
        pass
    while not stop.is_set():
        started = asyncio.get_event_loop().time()
        for spec in _warm_specs():
            if stop.is_set():
                return
            try:
                await run_pack_cached(**spec, executor=executor)
            except Exception:  # noqa: BLE001 — warming must never take the app down
                LOGGER.warning("pack warm failed for %s", spec, exc_info=True)
        LOGGER.info(
            "adherence pack warm cycle done in %.0fs; next in %ss",
            asyncio.get_event_loop().time() - started,
            _PACK_TTL_SECONDS,
        )
        try:
            await asyncio.wait_for(stop.wait(), timeout=_PACK_TTL_SECONDS)
        except TimeoutError:
            continue
