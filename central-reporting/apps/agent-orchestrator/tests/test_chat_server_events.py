"""A chat turn records a chat_query interaction event — the persona signal
wiring in chat_server.py's respond()."""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent import interaction_events
from central_reporting_agent.chat_server import _record_chat_query_event

OWNER = "user-1"
CONTEXT = {"x-takgen-user": OWNER}


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "chat_server_events_test.db")


def test_records_a_chat_query_event_with_the_question_text() -> None:
    async def run() -> None:
        await _record_chat_query_event(CONTEXT, thread_id="thr_1", user_text="what's late for BRIGATINIB?")

        events = await interaction_events.list_events_for_user(OWNER)
        assert len(events) == 1
        assert events[0]["event_type"] == "chat_query"
        assert events[0]["entity_id"] == "thr_1"
        assert events[0]["detail"]["text"] == "what's late for BRIGATINIB?"

    asyncio.run(run())


def test_skips_silently_when_context_has_no_owner() -> None:
    async def run() -> None:
        await _record_chat_query_event({}, thread_id="thr_1", user_text="hello")

        assert await interaction_events.list_events_for_user(OWNER) == []

    asyncio.run(run())


def test_skips_silently_for_blank_user_text() -> None:
    async def run() -> None:
        await _record_chat_query_event(CONTEXT, thread_id="thr_1", user_text="")

        assert await interaction_events.list_events_for_user(OWNER) == []

    asyncio.run(run())
