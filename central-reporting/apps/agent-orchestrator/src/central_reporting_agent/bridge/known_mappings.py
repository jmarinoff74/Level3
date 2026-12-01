"""Deterministic pre-seeding of verified crosswalk mappings — the fast path
for a recurring report family.

The domain pack (``domain_packs.py``) teaches the TRACE AGENT the verified
PO-adherence crosswalk as prose; this module encodes the same crosswalk
machine-readably and applies it BEFORE the agent runs: report tables whose
binding vocabulary matches get their table mapping and every known measure
translation written directly (``confirmed_by='crosswalk:po_adherence:v3'``),
and when that covers every traceable table the agent turn is skipped
entirely — upload → resolved in seconds instead of a ~2-minute Claude trace.

Every SQL string below is byte-identical to what a real, fully-verified
trace of this family stored (session ``sess_81d27e48…``, 2026-07-23, zero
human corrections): this registry is a cache of past verified work, not a
new source of truth. Anything not in the registry still goes through the
normal agent trace — pre-seeding narrows the agent's job, it never blocks
or replaces it for unknown content.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from central_reporting_core.pg_bridge_connector import introspection

from central_reporting_agent.bridge import mappings

LOGGER = logging.getLogger(__name__)

CONFIRMED_BY = "crosswalk:po_adherence:v3"
_SCHEMA = "po_adh"
_EVENT_TABLE = "txn_event_dtl_glbl"


@dataclass(frozen=True)
class MeasureRule:
    resolved_column: str
    sql_expression: str


def _lookup(target: str) -> MeasureRule:
    return MeasureRule(
        resolved_column="batch_num",
        sql_expression=f"MAX(LOOKUP_VALUE(\"batch_num\", 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', '{target}'))",
    )


# Delivery lateness is CALENDAR days (client-verified) — the curated packs
# carry the full measuring-leg logic; these are the generic fallbacks.
_MD_DAYS_LATE = MeasureRule(
    resolved_column="event_actual_dt",
    sql_expression="MAX(event_actual_dt - po_req_orig_dlvr_dt) FILTER(WHERE event_nm = 'material_delivered')",
)
_MD_AVG_DAYS_LATE = MeasureRule(
    resolved_column="event_actual_dt",
    sql_expression="AVG(event_actual_dt - po_req_orig_dlvr_dt) FILTER(WHERE event_nm = 'material_delivered')",
)
_UD_DAYS_LATE = MeasureRule(
    resolved_column="event_actual_dt",
    sql_expression="MAX(WORKDAYS_BETWEEN(event_theor_dt, event_actual_dt)) FILTER(WHERE event_nm = 'qa_usage_decision')",
)
_UD_AVG_DAYS_LATE = MeasureRule(
    resolved_column="event_actual_dt",
    sql_expression="AVG(WORKDAYS_BETWEEN(event_theor_dt, event_actual_dt)) FILTER(WHERE event_nm = 'qa_usage_decision')",
)

_SHARED_RULES: dict[str, MeasureRule] = {
    "batch number": MeasureRule("batch_num", '"batch_num"'),
    "po number": MeasureRule("po_num", '"po_num"'),
    "brand": _lookup("glbl_brand_nm"),
    "material number": _lookup("mat_id"),
    "material description": _lookup("mat_desc"),
}

# The delivery page ("On Time"): days-late compares the ORIGINAL requested
# delivery date to the material_delivered actual, in workdays.
_DELIVERY_RULES: dict[str, MeasureRule] = {
    **_SHARED_RULES,
    "requested delivery date": MeasureRule(
        "po_req_orig_dlvr_dt",
        "MAX(po_req_orig_dlvr_dt) FILTER(WHERE event_nm = 'material_delivered')",
    ),
    "actual delivered date": MeasureRule(
        "event_actual_dt",
        "MAX(event_actual_dt) FILTER(WHERE event_nm = 'material_delivered')",
    ),
    "days late power bi": _MD_DAYS_LATE,
    "days late measure": _MD_DAYS_LATE,
    "days late measure v2": _MD_DAYS_LATE,
    "days late measure v3": _MD_DAYS_LATE,
    "avg days late per batch on time": _MD_AVG_DAYS_LATE,
    "avg days late per batch": _MD_AVG_DAYS_LATE,
    "average days late per batch": _MD_AVG_DAYS_LATE,
}

# The usage-decision page ("UD"): days-late compares the UD expected end
# (event_theor_dt) to the UD actual, in workdays; released counts are
# completed-only (actual date present — the DAX's NOT ISBLANK).
_UD_RULES: dict[str, MeasureRule] = {
    **_SHARED_RULES,
    "usage decision start date": MeasureRule(
        "event_actual_dt",
        "MAX(event_actual_dt) FILTER(WHERE event_nm = 'qa_inspection_start')",
    ),
    "usage decision expected end date": MeasureRule(
        "event_theor_dt",
        "MAX(event_theor_dt) FILTER(WHERE event_nm = 'qa_usage_decision')",
    ),
    "qa usage decision actual date": MeasureRule(
        "event_actual_dt",
        "MAX(event_actual_dt) FILTER(WHERE event_nm = 'qa_usage_decision')",
    ),
    "days late power bi": _UD_DAYS_LATE,
    "days late": _UD_DAYS_LATE,
    "avg days late per batch": _UD_AVG_DAYS_LATE,
    "average days late per batch": _UD_AVG_DAYS_LATE,
    "released batches": MeasureRule(
        "event_actual_dt",
        "COUNT(DISTINCT batch_num) FILTER(WHERE event_nm = 'qa_usage_decision' AND NOT event_actual_dt IS NULL)",
    ),
}

# A table only pre-seeds when at least this many of its labels are covered —
# one coincidental "Brand" column on an unrelated table must not hijack it.
_MIN_RULE_HITS = 3


def _normalize(label: str) -> str:
    return " ".join(label.strip().lower().split())


def classify_table(table_name: str, labels: set[str]) -> dict[str, MeasureRule] | None:
    """Which rule set (if any) covers this report table. The TABLE NAME
    decides first — several labels ("Days Late Power BI", "Avg Days Late Per
    Batch") exist on BOTH pages with DIFFERENT formulas, and a real upload
    whose UD page carried no "usage decision"-flavored label got seeded with
    the delivery expressions. This family's table names ("UD", "On Time")
    are stable; labels are only the fallback signal."""
    normalized = {_normalize(label) for label in labels}
    name = _normalize(table_name)
    if name == "ud" or "usage decision" in name:
        rules = _UD_RULES
    elif name == "on time" or "deliver" in name or "on time" in name:
        rules = _DELIVERY_RULES
    elif any("usage decision" in label for label in normalized):
        rules = _UD_RULES
    else:
        rules = _DELIVERY_RULES
    hits = sum(1 for label in normalized if label in rules)
    return rules if hits >= _MIN_RULE_HITS else None


async def preseed_verified_mappings(
    *,
    session_id: str,
    labels_by_table: dict[str, set[str]],
) -> dict[str, int]:
    """Write table + measure mappings for every report table the verified
    crosswalk covers. Returns counts; ``{"tables": 0, ...}`` when the target
    warehouse table isn't reachable (non-Postgres test envs) or nothing
    matched — callers then just run the normal agent trace."""
    try:
        await introspection.describe_table(_SCHEMA, _EVENT_TABLE)
    except Exception as error:  # noqa: BLE001 — absence of the warehouse table simply disables the fast path
        LOGGER.info("crosswalk pre-seed skipped (cannot reach %s.%s: %s)", _SCHEMA, _EVENT_TABLE, error)
        return {"tables": 0, "measures": 0}

    notes = "Pre-seeded from the verified PO-adherence crosswalk (domain pack v3)."
    seeded_tables = 0
    measure_writes: list[Any] = []
    for table_name, labels in labels_by_table.items():
        rules = classify_table(table_name, labels)
        if rules is None:
            continue
        # Table mappings first (measure rows conceptually layer on top),
        # then every measure write concurrently — under the lambda bridge
        # each write is its own ~2s round trip, and a sequential loop turned
        # "seconds" into ~40s of pre-seeding (measured live).
        await mappings.resolve_field(
            session_id=session_id,
            field_id=table_name,
            resolved_schema=_SCHEMA,
            resolved_table=_EVENT_TABLE,
            resolved_column=None,
            confirmed_by=CONFIRMED_BY,
            notes=notes,
        )
        seeded_tables += 1
        for label in sorted(labels):
            rule = rules.get(_normalize(label))
            if rule is None:
                continue
            measure_writes.append(
                mappings.resolve_measure(
                    session_id=session_id,
                    field_id=table_name,
                    measure_name=label,
                    resolved_column=rule.resolved_column,
                    sql_expression=rule.sql_expression,
                    confirmed_by=CONFIRMED_BY,
                    candidate_id=None,
                    notes=notes,
                )
            )
    if measure_writes:
        # Sequential, not gather(): these writes contend on one row-store, and
        # concurrently under SQLite they reliably trip "database is locked".
        # A one-off pre-seed of a handful of measures does not need the
        # parallelism, and serialising removes the flake outright.
        failures: list[Exception] = []
        for write in measure_writes:
            try:
                await write
            except Exception as error:  # noqa: BLE001 — every failure is reported below
                failures.append(error)
        if failures:
            # Never leave a half-seeded surface looking complete — a caller
            # seeing fewer measures than expected must fall back to the agent.
            raise RuntimeError(f"crosswalk pre-seed failed on {len(failures)} measure write(s): {failures[0]}")
    return {"tables": seeded_tables, "measures": len(measure_writes)}
