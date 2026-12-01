"""The deterministic crosswalk pre-seed fast path (known_mappings.py) —
what lets a recognized PO-adherence report skip the minutes-long agent trace
entirely. The registry strings are asserted against the exact expressions a
real verified trace stored; classification must never hijack an unrelated
table off one coincidental label."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent.bridge import known_mappings, mappings, sessions
from central_reporting_agent.bridge.uploads import StoredUpload

OWNER = "user-1"

UD_LABELS = {
    "Batch number",
    "Brand",
    "Material Number",
    "Material Description",
    "Usage Decision Start Date",
    "Usage Decision Expected End Date",
    "QA Usage Decision Actual Date",
    "Days Late Power BI",
    "Released Batches",
}
DELIVERY_LABELS = {
    "Batch number",
    "PO Number",
    "Brand",
    "Requested delivery date",
    "Actual delivered date",
    "Days Late Measure v3",
    "Avg Days Late Per Batch On Time",
}


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_known_mappings_test.db")


@pytest.fixture()
def _reachable_warehouse(monkeypatch: pytest.MonkeyPatch):
    async def _ok(schema: str, table: str):
        return []

    monkeypatch.setattr(known_mappings.introspection, "describe_table", _ok)


async def _seed_session() -> dict:
    upload = await sessions.create_upload(
        OWNER,
        StoredUpload(
            upload_id="up_test",
            original_filename="Pred Overview.pbix",
            file_kind="pbix",
            storage_path=Path("/tmp/fake.pbix"),
            sha256="abc",
            size_bytes=10,
        ),
    )
    return await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])


def test_classification_routes_ud_vs_delivery_and_rejects_thin_matches() -> None:
    assert known_mappings.classify_table("UD", UD_LABELS) is known_mappings._UD_RULES
    assert known_mappings.classify_table("On Time", DELIVERY_LABELS) is known_mappings._DELIVERY_RULES
    # One coincidental label ("Brand" on a sales table) must not hijack it.
    assert known_mappings.classify_table("Sales", {"Brand", "Revenue", "Region"}) is None


def test_table_name_beats_ambiguous_labels() -> None:
    """A real upload's UD page carried shared labels ("Avg Days Late Per
    Batch") but NO usage-decision-flavored label — label-only classification
    seeded it with the DELIVERY formula. The table name must decide."""
    ambiguous = {"Batch number", "Brand", "Material Number", "Avg Days Late Per Batch", "Days Late Power BI"}
    ud_rules = known_mappings.classify_table("UD", ambiguous)
    assert ud_rules is known_mappings._UD_RULES
    assert "qa_usage_decision" in ud_rules["avg days late per batch"].sql_expression


def test_registry_strings_match_the_verified_trace() -> None:
    ud = known_mappings._UD_RULES
    # Released Batches must carry the completed-only guard (the DAX's NOT ISBLANK).
    assert "AND NOT event_actual_dt IS NULL" in ud["released batches"].sql_expression
    # UD days-late is expected-end vs actual, in workdays.
    assert "WORKDAYS_BETWEEN(event_theor_dt, event_actual_dt)" in ud["days late power bi"].sql_expression
    # Delivery days-late is ORIGINAL requested date vs material_delivered
    # actual, in CALENDAR days (client-verified — supersedes the source
    # report's own workday column).
    md = known_mappings._DELIVERY_RULES
    assert "event_actual_dt - po_req_orig_dlvr_dt" in md["days late measure v3"].sql_expression
    assert "WORKDAYS_BETWEEN" not in md["days late measure v3"].sql_expression
    assert "'material_delivered'" in md["actual delivered date"].sql_expression
    # UD start date opens with inspection start, NOT material delivered.
    assert "'qa_inspection_start'" in ud["usage decision start date"].sql_expression


def test_preseed_writes_table_and_measure_mappings(_reachable_warehouse) -> None:
    async def run() -> None:
        session = await _seed_session()
        seeded = await known_mappings.preseed_verified_mappings(
            session_id=session["id"],
            labels_by_table={"On Time": DELIVERY_LABELS, "UD": UD_LABELS, "Sales": {"Revenue", "Region"}},
        )
        assert seeded == {"tables": 2, "measures": len(DELIVERY_LABELS) + len(UD_LABELS)}
        table_mappings = {m["field_id"]: m for m in await mappings.list_mappings(session["id"])}
        assert set(table_mappings) == {"On Time", "UD"}
        assert table_mappings["UD"]["resolved_table"] == "txn_event_dtl_glbl"
        assert table_mappings["UD"]["confirmed_by"] == known_mappings.CONFIRMED_BY
        measures = await mappings.list_measure_mappings(session["id"])
        by_name = {(m["field_id"], m["measure_name"]): m for m in measures}
        released = by_name[("UD", "Released Batches")]
        assert "AND NOT event_actual_dt IS NULL" in released["sql_expression"]

    asyncio.run(run())


def test_preseed_is_a_noop_when_the_warehouse_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    # Simulate the unreachable warehouse explicitly. Relying on the real
    # connector to fail made this depend on import side effects elsewhere in
    # the suite: it passed alone and in tests/bridge, but failed once
    # mcp-services' metric_server had been imported.
    async def _unreachable(schema: str, table: str):
        raise RuntimeError("warehouse unreachable")

    monkeypatch.setattr(known_mappings.introspection, "describe_table", _unreachable)

    async def run() -> None:
        session = await _seed_session()
        # The fast path must degrade to "do nothing" so the normal agent
        # trace proceeds.
        seeded = await known_mappings.preseed_verified_mappings(
            session_id=session["id"],
            labels_by_table={"UD": UD_LABELS},
        )
        assert seeded == {"tables": 0, "measures": 0}
        assert await mappings.list_mappings(session["id"]) == []

    asyncio.run(run())
