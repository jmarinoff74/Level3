"""A BYOP ingest records a byop_ingested interaction event — the persona
signal wiring in orchestrator.ingest_session."""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent import interaction_events
from central_reporting_agent.bridge.orchestrator import _record_ingest_event

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "orchestrator_events_test.db")


def test_records_a_byop_ingested_event_with_the_resolved_schema() -> None:
    async def run() -> None:
        await _record_ingest_event(
            owner_id=OWNER,
            session_id="sess_1",
            dashboard_id="dash_1",
            mappings=[{"resolved_schema": "po_adh", "resolved_table": "txn_event_dtl_glbl"}],
        )

        events = await interaction_events.list_events_for_user(OWNER)
        assert len(events) == 1
        assert events[0]["event_type"] == "byop_ingested"
        assert events[0]["entity_id"] == "dash_1"
        assert events[0]["schema_touched"] == "po_adh"

    asyncio.run(run())


def test_falls_back_to_session_id_when_no_dashboard_was_created() -> None:
    async def run() -> None:
        await _record_ingest_event(owner_id=OWNER, session_id="sess_1", dashboard_id=None, mappings=[])

        events = await interaction_events.list_events_for_user(OWNER)
        assert events[0]["entity_id"] == "sess_1"
        assert events[0]["schema_touched"] is None

    asyncio.run(run())
