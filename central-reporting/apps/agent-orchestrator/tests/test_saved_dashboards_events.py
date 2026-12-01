"""Dashboard create/update record an interaction event — the same persona
signal wiring saved_canvases.py has, so a dashboard save also feeds
txn_user_interaction_event."""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent import interaction_events, saved_dashboards

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "saved_dashboards_events_test.db")


def test_create_and_update_dashboard_record_interaction_events() -> None:
    async def run() -> None:
        dashboard = await saved_dashboards.create_dashboard(
            owner_id=OWNER,
            title="Ops",
            subtitle=None,
            dashboard=({"widgets": [{"schema_name": "po_adh", "pack": "md_on_time_pct_card"}], "filters": {}}),
        )
        await saved_dashboards.update_dashboard(owner_id=OWNER, dashboard_id=dashboard["id"], title="Ops v2")

        events = await interaction_events.list_events_for_user(OWNER)
        event_types = [e["event_type"] for e in events]
        assert "dashboard_created" in event_types
        assert "dashboard_updated" in event_types
        created = next(e for e in events if e["event_type"] == "dashboard_created")
        assert created["entity_id"] == dashboard["id"]
        assert created["schema_touched"] == "po_adh"
        assert created["pack_used"] == "md_on_time_pct_card"

    asyncio.run(run())
