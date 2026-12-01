"""Tests for the report-generator parameter mechanism that replaced the old
auto_update on/off toggle — canvases are always rebuilt live; only the small
report_params dict (from/till date + enterprise filters) is persisted.
"""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent import interaction_events, saved_canvases

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "saved_canvases_test.db")


def test_new_canvas_has_no_report_params_by_default() -> None:
    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=OWNER, title="Ops", sections=[])
        assert canvas["report_params"] == {}
        assert "auto_update" not in canvas
        assert "static_widget" not in canvas

    asyncio.run(run())


def test_update_canvas_persists_report_params() -> None:
    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=OWNER, title="Ops", sections=[])
        updated = await saved_canvases.update_canvas(
            owner_id=OWNER,
            canvas_id=canvas["id"],
            report_params={"fromDate": "2026-01-01", "tillDate": "2026-03-31", "brand": "PANTOPRAZOLE"},
        )
        assert updated["report_params"] == {
            "fromDate": "2026-01-01",
            "tillDate": "2026-03-31",
            "brand": "PANTOPRAZOLE",
        }

        fetched = await saved_canvases.get_canvas(OWNER, canvas["id"])
        assert fetched["report_params"]["fromDate"] == "2026-01-01"

    asyncio.run(run())


def test_update_canvas_drops_non_string_or_unknown_report_param_keys() -> None:
    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=OWNER, title="Ops", sections=[])
        updated = await saved_canvases.update_canvas(
            owner_id=OWNER,
            canvas_id=canvas["id"],
            report_params={"fromDate": "2026-01-01", "bogusKey": "x", "opu": 123},
        )
        assert updated["report_params"] == {"fromDate": "2026-01-01"}

    asyncio.run(run())


def test_render_canvas_uses_persisted_report_params_by_default(monkeypatch) -> None:
    async def run() -> None:
        canvas = await saved_canvases.create_canvas(
            owner_id=OWNER, title="Ops", sections=[{"kind": "kpi", "metricName": "Inventory DIO"}]
        )
        await saved_canvases.update_canvas(
            owner_id=OWNER, canvas_id=canvas["id"], report_params={"fromDate": "2026-01-01", "tillDate": "2026-03-31"}
        )

        captured = {}

        async def fake_build_canvas(sections, report_params=None):
            captured["report_params"] = report_params
            return {"type": "Card", "children": []}

        monkeypatch.setattr(saved_canvases, "build_canvas", fake_build_canvas)

        rendered = await saved_canvases.render_canvas(OWNER, canvas["id"])
        assert rendered is not None
        assert captured["report_params"] == {"fromDate": "2026-01-01", "tillDate": "2026-03-31"}

    asyncio.run(run())


def test_render_canvas_override_does_not_persist(monkeypatch) -> None:
    """A one-off preview render with different params must not overwrite
    the canvas's saved report_params — only an explicit update_canvas call
    should change what's persisted."""

    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=OWNER, title="Ops", sections=[])
        await saved_canvases.update_canvas(
            owner_id=OWNER, canvas_id=canvas["id"], report_params={"fromDate": "2026-01-01"}
        )

        captured = {}

        async def fake_build_canvas(sections, report_params=None):
            captured["report_params"] = report_params
            return {"type": "Card", "children": []}

        monkeypatch.setattr(saved_canvases, "build_canvas", fake_build_canvas)

        await saved_canvases.render_canvas(OWNER, canvas["id"], report_params={"fromDate": "2025-06-01"})
        assert captured["report_params"] == {"fromDate": "2025-06-01"}

        fetched = await saved_canvases.get_canvas(OWNER, canvas["id"])
        assert fetched["report_params"] == {"fromDate": "2026-01-01"}

    asyncio.run(run())


def test_render_canvas_always_calls_build_canvas_live(monkeypatch) -> None:
    """No static/frozen path exists anymore — every render re-runs build_canvas."""

    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=OWNER, title="Ops", sections=[])

        calls = []

        async def fake_build_canvas(sections, report_params=None):
            calls.append(report_params)
            return {"type": "Card", "children": []}

        monkeypatch.setattr(saved_canvases, "build_canvas", fake_build_canvas)

        await saved_canvases.render_canvas(OWNER, canvas["id"])
        await saved_canvases.render_canvas(OWNER, canvas["id"])
        assert len(calls) == 2

    asyncio.run(run())


def test_list_canvases_for_readiness_returns_every_canvas() -> None:
    async def run() -> None:
        await saved_canvases.create_canvas(owner_id=OWNER, title="A", sections=[])
        await saved_canvases.create_canvas(owner_id=OWNER, title="B", sections=[])

        canvases = await saved_canvases.list_canvases_for_readiness()
        assert {c["title"] for c in canvases} == {"A", "B"}
        assert all("sections" in c for c in canvases)

    asyncio.run(run())


def test_delete_canvas_is_soft_not_hard() -> None:
    """ADR-0008: gxp_gen_ai's own convention is nullable *_del_dtz, never
    DELETE FROM — the row must still physically exist afterward, just
    excluded from every read path."""

    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=OWNER, title="Ops", sections=[])
        assert await saved_canvases.delete_canvas(OWNER, canvas["id"]) is True

        assert await saved_canvases.get_canvas(OWNER, canvas["id"]) is None
        assert canvas["id"] not in {c["id"] for c in await saved_canvases.list_canvases(OWNER)}
        assert canvas["id"] not in {c["id"] for c in await saved_canvases.list_canvases_for_readiness()}

        raw_rows = await db_module.query(
            "SELECT canvas_id, canvas_del_dtz FROM txn_canvas WHERE canvas_id = ?", (canvas["id"],)
        )
        assert len(raw_rows) == 1
        assert raw_rows[0]["canvas_del_dtz"] is not None

    asyncio.run(run())


def test_canvas_hist_appends_a_row_per_insert_update_delete() -> None:
    """Every create/update/soft-delete appends a txn_canvas_hist row (SCD2)
    instead of a DB trigger — see saved_canvases.py's module docstring."""

    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=OWNER, title="Ops", sections=[])
        await saved_canvases.update_canvas(owner_id=OWNER, canvas_id=canvas["id"], title="Ops v2")
        await saved_canvases.delete_canvas(OWNER, canvas["id"])

        hist_rows = await db_module.query(
            "SELECT rec_ver_num, actv_type_cd, scd_curr_ind_flg, canvas_title_nm, canvas_del_dtz "
            "FROM txn_canvas_hist WHERE canvas_id = ? ORDER BY rec_ver_num",
            (canvas["id"],),
        )
        assert [r["actv_type_cd"] for r in hist_rows] == ["INSERT", "UPDATE", "DELETE"]
        assert [r["rec_ver_num"] for r in hist_rows] == [1, 2, 3]
        # only the latest version is ever current
        assert [bool(r["scd_curr_ind_flg"]) for r in hist_rows] == [False, False, True]
        assert hist_rows[1]["canvas_title_nm"] == "Ops v2"
        assert hist_rows[2]["canvas_del_dtz"] is not None

    asyncio.run(run())


def test_create_and_update_canvas_record_interaction_events() -> None:
    async def run() -> None:
        canvas = await saved_canvases.create_canvas(
            owner_id=OWNER,
            title="Ops",
            sections=[{"schema_name": "po_adh", "pack": "md_avg_days_late_card"}],
        )
        await saved_canvases.update_canvas(owner_id=OWNER, canvas_id=canvas["id"], title="Ops v2")

        events = await interaction_events.list_events_for_user(OWNER)
        event_types = [e["event_type"] for e in events]
        assert "canvas_created" in event_types
        assert "canvas_updated" in event_types
        created = next(e for e in events if e["event_type"] == "canvas_created")
        assert created["entity_id"] == canvas["id"]
        assert created["schema_touched"] == "po_adh"
        assert created["pack_used"] == "md_avg_days_late_card"

    asyncio.run(run())
