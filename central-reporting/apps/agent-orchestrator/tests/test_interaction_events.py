from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent import interaction_events

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "interaction_events_test.db")


def test_record_event_rejects_an_unknown_event_type() -> None:
    async def run() -> None:
        with pytest.raises(ValueError, match="unknown event_type"):
            await interaction_events.record_event(owner_id=OWNER, event_type="not_a_real_type")

    asyncio.run(run())


def test_record_event_and_list_events_for_user_round_trips() -> None:
    async def run() -> None:
        await interaction_events.record_event(
            owner_id=OWNER,
            event_type="canvas_created",
            entity_id="can_1",
            schema_touched="po_adh",
            domain_touched="po_adherence",
            detail={"title": "My canvas"},
        )

        events = await interaction_events.list_events_for_user(OWNER)

        assert len(events) == 1
        assert events[0]["event_type"] == "canvas_created"
        assert events[0]["entity_id"] == "can_1"
        assert events[0]["schema_touched"] == "po_adh"
        assert events[0]["detail"] == {"title": "My canvas"}

    asyncio.run(run())


def test_events_are_scoped_to_their_owner() -> None:
    async def run() -> None:
        await interaction_events.record_event(owner_id="user-a", event_type="chat_query")
        await interaction_events.record_event(owner_id="user-b", event_type="chat_query")

        events_a = await interaction_events.list_events_for_user("user-a")

        assert len(events_a) == 1

    asyncio.run(run())


def test_top_schemas_for_user_groups_and_ranks_by_frequency() -> None:
    async def run() -> None:
        for _ in range(3):
            await interaction_events.record_event(
                owner_id=OWNER,
                event_type="chat_query",
                schema_touched="po_adh",
            )
        for _ in range(1):
            await interaction_events.record_event(
                owner_id=OWNER,
                event_type="chat_query",
                schema_touched="gxp_metric",
            )

        top = await interaction_events.top_schemas_for_user(OWNER)

        assert top[0]["schema_name"] == "po_adh"
        assert top[0]["n"] == 3
        assert top[1]["schema_name"] == "gxp_metric"

    asyncio.run(run())


def test_top_domains_for_user_groups_and_ranks_by_frequency() -> None:
    async def run() -> None:
        await interaction_events.record_event(
            owner_id=OWNER, event_type="canvas_created", domain_touched="po_adherence"
        )
        await interaction_events.record_event(
            owner_id=OWNER, event_type="canvas_created", domain_touched="po_adherence"
        )
        await interaction_events.record_event(
            owner_id=OWNER, event_type="canvas_created", domain_touched="metric_warehouse"
        )

        top = await interaction_events.top_domains_for_user(OWNER)

        assert top[0]["domain_name"] == "po_adherence"
        assert top[0]["n"] == 2

    asyncio.run(run())


def test_events_missing_schema_or_domain_are_excluded_from_grouping() -> None:
    async def run() -> None:
        await interaction_events.record_event(owner_id=OWNER, event_type="chat_query")

        assert await interaction_events.top_schemas_for_user(OWNER) == []
        assert await interaction_events.top_domains_for_user(OWNER) == []

    asyncio.run(run())
