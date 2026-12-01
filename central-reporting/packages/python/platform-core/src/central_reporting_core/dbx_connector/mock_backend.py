"""In-memory fixture backend — lets the DBX connector run end-to-end without
a live EDB gateway credential.

Seeded with a small number of synthetic rows shaped exactly like the real
tables (same column names/types as ``catalog.py``), so the whole
NL -> query spec -> fetch -> canvas/homepage pipeline is demoable and
testable today. Swapped out for ``connection.fetch`` the moment
``USE_DBX=true`` and ``DBX_BASE_URL`` are configured — see ``connection.use_dbx()``.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Any

from central_reporting_core.dbx_connector.query_spec import QuerySpec

_SEED = 20260101  # deterministic fixture data
_RNG = random.Random(_SEED)

_OWNING_GROUPS = ["Rieti Plant - Italy", "Los Angeles Plant - USA", "Vienna Plant - Austria"]
_RESULT_CLASSIFICATIONS = ["Atypical", "Confirmed OOL", "Confirmed OOS", "No Impact"]
_LI_TYPES = ["Lab Investigation", "OOS Investigation", "OOL Investigation"]
_STATUSES = ["Open", "Pending Approval", "Closed"]
_TEST_TYPES = [
    "RI-A3_A9_L4-PRODBIO-MF-TAMC",
    "RI-A3_A9_L4-PRODBIO-MF-TYMC",
    "RI-B1_D1-PRODBIO-MF-TAMC",
    "RI-B1_D1-PRODBIO-MF-TYMC",
]
_SITES = ["Rieti", "Los Angeles", "Vienna"]
_ORGANISMS = ["None Detected", "Bacillus subtilis", "Aspergillus niger", "Candida albicans"]


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _random_date(start_days_ago: int, end_days_ago: int) -> datetime:
    now = datetime(2026, 6, 30, tzinfo=timezone.utc)
    offset = _RNG.randint(end_days_ago, start_days_ago)
    return now - timedelta(days=offset)


def _random_future_date(start_days_ahead: int, end_days_ahead: int) -> datetime:
    now = datetime(2026, 6, 30, tzinfo=timezone.utc)
    offset = _RNG.randint(start_days_ahead, end_days_ahead)
    return now + timedelta(days=offset)


def _build_lab_investigations(n: int = 60) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i in range(n):
        opened = _random_date(400, 5)
        status = _RNG.choice(_STATUSES)
        closed = opened + timedelta(days=_RNG.randint(3, 45)) if status == "Closed" else None
        rows.append(
            {
                "pr_id": 90000000 + i,
                "Title": f"Lab Investigation #{i + 1}",
                "Status_Name": status,
                "opened_dt": _iso(opened),
                "Target_Date": _iso(opened + timedelta(days=30)),
                "closed_dt": _iso(closed) if closed else None,
                "original_closed_dt": _iso(closed) if closed else None,
                "originator": f"analyst{i % 7}@takeda.com",
                "AssignedTo": f"Investigator {i % 5}",
                "AssignedTo_Email": f"investigator{i % 5}@takeda.com",
                "proj_nm": "GMSGQ",
                "LI Test Type": _RNG.choice(["Microbiology", "Chemistry", "Bioassay"]),
                "Method/SOP#": f"SOP-{1000 + i % 20}",
                "LI Type": _RNG.choice(_LI_TYPES),
                "LI Party": "Quality",
                "Result Classification": _RNG.choice(_RESULT_CLASSIFICATIONS),
                "Operational Unit": "Plasma Operating Unit",
                "Owning Dept.": "Quality Control",
                "Owning Group": _RNG.choice(_OWNING_GROUPS),
                "Investigation Lead": f"Lead {i % 4}",
                "LI Owner": f"Owner {i % 4}",
                "entity_nm": _RNG.choice(_SITES),
                "Initial Risk Classification": _RNG.choice(["Low", "Medium", "High"]),
                "Final Risk Classification": _RNG.choice(["Low", "Medium", "High"]),
                "CAPA Required?": _RNG.choice(["Yes", "No"]),
                "Impact on Other Lots?": _RNG.choice(["Yes", "No"]),
                "Lot/Material Impact?": _RNG.choice(["Yes", "No"]),
                "Month_Opened_Date": opened.month,
                "Month_Closed_Date": closed.month if closed else None,
                "Month_Target_Date": (opened + timedelta(days=30)).month,
                "Year_Opened_Date": opened.year,
                "Year_Closed_Date": closed.year if closed else None,
                "Year_Target_Date": (opened + timedelta(days=30)).year,
                "SEMAFORO": _RNG.choice([0, 1, 2]),
                "Late Release": _RNG.choice([0, 1]),
                "Residual Days": max(0, 30 - (datetime(2026, 6, 30, tzinfo=timezone.utc) - opened).days),
                "Sample Number": f"S{100000 + i}",
            }
        )
    return rows


def _build_microbiology_readings(n: int = 200) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i in range(n):
        test_type = _RNG.choice(_TEST_TYPES)
        alert = 10.0
        action = 50.0
        value = max(0.0, _RNG.gauss(5.0, 8.0))
        start = _random_date(365, 1)
        rows.append(
            {
                "rpt_sample_mart_id": 500000 + i,
                "sample_id": 700000 + i,
                "test_id": 800000 + (i % 40),
                "site_id": 1 + (i % 3),
                "site_name": _SITES[i % 3],
                "test_type_desc": test_type,
                "start_date": _iso(start),
                "end_date": _iso(start + timedelta(days=1)),
                "product_1": "RI_PLASMA",
                "batch_1": f"B{2000 + i % 50}",
                "product_2": None,
                "batch_2": None,
                "organism_1": _RNG.choice(_ORGANISMS) if value > alert else "None Detected",
                "organism_2": None,
                "test_result_value": int(value > alert),
                "test_result_number_value": round(value, 2),
                "uom": "cfu/mL",
                "most_severe_deviation": "Alert Exceeded" if value > alert else None,
                "most_severe_limit": "Alert" if alert < value <= action else ("Action" if value > action else None),
                "action_limit_value": action,
                "alert_limit_value": alert,
                "low_action_limit_value": None,
                "low_alert_limit_value": None,
                "location_full_name": f"{_SITES[i % 3]} / Manufacturing / Point {chr(65 + i % 6)}{1 + i % 9}",
                "workflow_completed_date": _iso(start + timedelta(days=2)),
                "LOT_ID": f"LOT{3000 + i % 50}",
            }
        )
    return rows


def _build_glims_samples(n: int = 40) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i in range(n):
        rows.append(
            {
                "sample_number": 900000 + i,
                "text_id": f"TXT{i}",
                "status": _RNG.choice(["C", "P", "X"]),
                "product": "RI_PLASMA",
                "product_grade": "GMP",
                "sampling_point": f"Point {chr(65 + i % 6)}{1 + i % 9}",
                "sample_type": "In Process",
                "lot": 3000 + i % 50,
                "spec_type": "RI_FP_CRYO_POOR_SUDDIVISION",
                "stage": "RI_FP_CRYO_POOR",
                "batch": f"B{2000 + i % 50}",
                "released": _RNG.choice(["Y", "N"]),
                "approved": _RNG.choice(["Y", "N"]),
                "group_name": "RI",
                "sampled_date": _iso(_random_date(300, 1)),
                "recd_date": _iso(_random_date(300, 1)),
                "date_completed": _iso(_random_date(290, 1)),
                "in_spec": _RNG.choice(["Y", "N"]),
                "investigation": None,
                "LOT_ID": f"LOT{3000 + i % 50}",
            }
        )
    return rows


def _build_glims_lots(n: int = 20) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i in range(n):
        rows.append(
            {
                "LOT_ID": f"LOT{3000 + i}",
                "lot_number": 3000 + i,
                "lot_name": f"Lot {3000 + i}",
                "product": "RI_PLASMA",
                "product_grade": "GMP",
                "group_name": "RI",
                "date_created": _iso(_random_date(400, 30)),
                "changed_by": "system",
                "changed_on": _iso(_random_date(30, 1)),
                "description": "Plasma pool lot",
                "closed": _RNG.choice(["Y", "N"]),
                "production_date": _iso(_random_date(400, 30)),
                "expiry_date": _iso(_random_future_date(1, 300)),
                "in_spec": _RNG.choice(["Y", "N"]),
                "batch": f"B{2000 + i}",
            }
        )
    return rows


_FIXTURES: dict[str, list[dict[str, Any]]] = {
    "trkw_glbl_lab_investigation_vw": _build_lab_investigations(),
    "trkw_lab_investigation_gsqm_vw": _build_lab_investigations(40),
    "gmsgq_moda_ripa_rpt_sample_mart_t": _build_microbiology_readings(),
    "gmsgq_glims_sample": _build_glims_samples(),
    "gmsgq_glims_lot": _build_glims_lots(),
    "gmsgq_moda_ripa_sample_t": [],
    "gmsgqmi_sql_lims_ri_sqa_lot_request_history": [],
}


def _matches(row: dict[str, Any], column: str, operator: str, value: Any) -> bool:
    row_value = row.get(column)
    if operator == "eq":
        return row_value == value
    if operator == "neq":
        return row_value != value
    if operator == "is":
        if value in (None, "null"):
            return row_value is None
        if value == "not.null":
            return row_value is not None
        return row_value == value
    if operator in ("gt", "gte", "lt", "lte"):
        if row_value is None:
            return False
        try:
            lhs, rhs = float(row_value), float(value)
        except (TypeError, ValueError):
            lhs, rhs = str(row_value), str(value)
        return {"gt": lhs > rhs, "gte": lhs >= rhs, "lt": lhs < rhs, "lte": lhs <= rhs}[operator]
    if operator in ("like", "ilike"):
        # PostgREST wildcard is '*'; tolerate stray SQL-style '%' too so a
        # slightly-off LLM-generated pattern still matches in the mock.
        pattern = str(value).replace("*", "").replace("%", "")
        haystack = str(row_value or "")
        if operator == "ilike":
            return pattern.lower() in haystack.lower()
        return pattern in haystack
    if operator == "in":
        return row_value in value
    return False


async def fetch(spec: QuerySpec) -> list[dict[str, Any]]:
    rows = _FIXTURES.get(spec.table, [])
    for f in spec.filters:
        rows = [r for r in rows if _matches(r, f.column, f.operator, f.value)]
    if spec.order_by:
        rows = sorted(rows, key=lambda r: (r.get(spec.order_by) is None, r.get(spec.order_by)), reverse=spec.order_desc)
    rows = rows[: spec.limit]
    if spec.columns:
        rows = [{k: r.get(k) for k in spec.columns} for r in rows]
    return [dict(r) for r in rows]
