"""A stalled model turn becomes a visible, retryable ChatKit item."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import pytest
from central_reporting_core import db as db_module
from chatkit.types import AssistantMessageItem, ThreadMetadata

from central_reporting_agent import chat_server

_CONTEXT = {"x-takgen-user": "user-1"}


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "agent_turn_timeout_test.db")


class _Provider:
    """A provider whose event stream never yields — the Protocol's
    run_streamed contract (async iterator of ChatKit events) stalling."""

    async def run_streamed(self, thread_items: Any, context: Any):
        del thread_items, context
        await asyncio.sleep(1)
        if False:
            yield None


def test_stalled_turn_emits_timeout_message(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(chat_server, "AGENT_TURN_TIMEOUT_SECONDS", 0.01)

    async def run() -> tuple[list[Any], list[Any]]:
        server = chat_server.TakGenServer()
        server.provider = _Provider()  # type: ignore[assignment]
        thread = ThreadMetadata(
            id="thr_timeout",
            created_at=datetime.now(timezone.utc),
            title="Timeout test",
        )
        await server.store.save_thread(thread, _CONTEXT)
        events = [event async for event in server.respond(thread, None, _CONTEXT)]
        items = (
            await server.store.load_thread_items(
                thread.id,
                after=None,
                limit=20,
                order="asc",
                context=_CONTEXT,
            )
        ).data
        return events, items

    events, items = asyncio.run(run())

    assert [event.type for event in events] == [
        "thread.item.added",
        "thread.item.done",
    ]
    timeout_items = [item for item in items if isinstance(item, AssistantMessageItem)]
    assert len(timeout_items) == 1
    assert "Please use Retry" in timeout_items[0].content[0].text
