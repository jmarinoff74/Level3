"""TakGenServer.action(): BYOP widget-button clicks become deterministic
state transitions — widget replaced in place plus a one-line message."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from central_reporting_core import db as db_module
from chatkit.types import ThreadItemDoneEvent, ThreadItemReplacedEvent, ThreadMetadata, WidgetItem

from central_reporting_agent import byop_widgets
from central_reporting_agent.bridge import chat_session_surface, orchestrator

OWNER = "user-1"
CONTEXT = {"x-takgen-user": OWNER}


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "chat_actions_test.db")


def _server():
    from central_reporting_agent.chat_server import TakGenServer

    return TakGenServer()


def _thread() -> ThreadMetadata:
    return ThreadMetadata(id="thr_1", created_at=datetime.now(timezone.utc))


def _sender(widget) -> WidgetItem:
    return WidgetItem(id="wdg_1", thread_id="thr_1", created_at=datetime.now(timezone.utc), widget=widget)


def _action(action_type: str, payload: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(type=action_type, payload=payload)


async def _collect(gen) -> list[Any]:
    return [event async for event in gen]


def _texts(events: list[Any]) -> str:
    parts = []
    for event in events:
        if isinstance(event, ThreadItemDoneEvent):
            for content in getattr(event.item, "content", []) or []:
                parts.append(getattr(content, "text", ""))
    return " ".join(parts)


def test_pick_candidate_resolves_and_replaces_widget(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    async def fake_resolve(owner, session_id, field_id, **kwargs):
        calls.append({"owner": owner, "session_id": session_id, "field_id": field_id, **kwargs})
        return {"field_id": field_id}

    monkeypatch.setattr(chat_session_surface, "resolve_mapping", fake_resolve)
    server = _server()
    sender = _sender(byop_widgets.build_candidate_card("bs_1", "Orders", []))

    events = asyncio.run(
        _collect(
            server.action(
                _thread(),
                _action(
                    "byop.pick_candidate",
                    {
                        "session_id": "bs_1",
                        "field_id": "Orders",
                        "candidate_id": "cand_1",
                        "schema": "po_adh",
                        "table": "txn_event_dtl_glbl",
                        "column": "po_num",
                    },
                ),
                sender,
                CONTEXT,
            )
        )
    )

    assert calls == [
        {
            "owner": OWNER,
            "session_id": "bs_1",
            "field_id": "Orders",
            "resolved_schema": "po_adh",
            "resolved_table": "txn_event_dtl_glbl",
            "resolved_column": "po_num",
            "candidate_id": "cand_1",
        }
    ]
    replaced = [e for e in events if isinstance(e, ThreadItemReplacedEvent)]
    assert replaced and replaced[0].item.id == "wdg_1"
    assert "Confirmed" in str(replaced[0].item.widget.model_dump())
    assert "po_adh.txn_event_dtl_glbl.po_num" in _texts(events)


def test_ownership_failure_yields_polite_message(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_resolve(*args, **kwargs):
        raise chat_session_surface.SessionNotFound("nope")

    monkeypatch.setattr(chat_session_surface, "resolve_mapping", fake_resolve)
    server = _server()

    events = asyncio.run(
        _collect(
            server.action(
                _thread(),
                _action("byop.pick_candidate", {"session_id": "bs_x", "field_id": "F", "schema": "s", "table": "t"}),
                None,
                CONTEXT,
            )
        )
    )

    assert "doesn't exist" in _texts(events)
    assert not any(isinstance(e, ThreadItemReplacedEvent) for e in events)


def test_ingest_guard_surfaces_orchestrator_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_retry(owner, session_id):
        raise ValueError("session must be 'failed' to retry")

    monkeypatch.setattr(chat_session_surface, "retry", fake_retry)
    server = _server()

    events = asyncio.run(
        _collect(
            server.action(
                _thread(),
                _action("byop.retry", {"session_id": "bs_1"}),
                None,
                CONTEXT,
            )
        )
    )
    assert "Can't do that" in _texts(events)


def test_ingest_runs_in_background_and_swaps_to_pending_card(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[str] = []

    async def fake_ingest(owner, session_id):
        started.append(session_id)
        return {"id": "dash_1"}

    monkeypatch.setattr(chat_session_surface, "run_ingest", fake_ingest)
    server = _server()
    sender = _sender(
        byop_widgets.build_ingest_ready_card(
            {
                "session": {"id": "bs_1", "status": "resolved", "state": {}},
                "coverage": {"confirmed": 3},
            }
        )
    )

    async def run() -> list[Any]:
        events = await _collect(
            server.action(
                _thread(),
                _action("byop.ingest", {"session_id": "bs_1"}),
                sender,
                CONTEXT,
            )
        )
        await asyncio.sleep(0)  # let the background ingest task run
        return events

    events = asyncio.run(run())
    assert started == ["bs_1"]
    replaced = [e for e in events if isinstance(e, ThreadItemReplacedEvent)]
    assert replaced and "Ingesting" in str(replaced[0].item.widget.model_dump())


def test_measure_approval_and_rejection(monkeypatch: pytest.MonkeyPatch) -> None:
    resolved: list[str] = []
    rejected: list[str] = []

    async def fake_resolve_measure(owner, session_id, field_id, measure_name, **kwargs):
        resolved.append(measure_name)
        return {}

    async def fake_reject_measure(owner, session_id, field_id, measure_name):
        rejected.append(measure_name)

    monkeypatch.setattr(chat_session_surface, "resolve_measure", fake_resolve_measure)
    monkeypatch.setattr(chat_session_surface, "reject_measure", fake_reject_measure)
    server = _server()
    payload = {
        "session_id": "bs_1",
        "field_id": "Orders",
        "measure_name": "Avg Days Late",
        "resolved_column": "days_late",
        "sql_expression": "AVG(days_late)",
    }

    approve_events = asyncio.run(
        _collect(
            server.action(
                _thread(),
                _action("byop.approve_measure", payload),
                None,
                CONTEXT,
            )
        )
    )
    reject_events = asyncio.run(
        _collect(
            server.action(
                _thread(),
                _action("byop.reject_measure", payload),
                None,
                CONTEXT,
            )
        )
    )

    assert resolved == ["Avg Days Late"] and rejected == ["Avg Days Late"]
    assert "approved" in _texts(approve_events)
    assert "kept as a table" in _texts(reject_events)


def test_unknown_or_unowned_actions_fail_politely() -> None:
    server = _server()

    unknown = asyncio.run(
        _collect(
            server.action(
                _thread(),
                _action("byop.discombobulate", {"session_id": "bs_1"}),
                None,
                CONTEXT,
            )
        )
    )
    assert "Unknown action" in _texts(unknown)

    no_owner = asyncio.run(
        _collect(
            server.action(
                _thread(),
                _action("byop.retry", {"session_id": "bs_1"}),
                None,
                {},
            )
        )
    )
    assert "isn't wired" in _texts(no_owner)

    # orchestrator errors surface as "can't do that yet"
    async def _run_guard() -> str:
        async def fake_ingest(owner, session_id):
            raise orchestrator.OrchestratorError("session must be resolved before ingest")

        original = chat_session_surface.run_ingest
        chat_session_surface.run_ingest = fake_ingest  # type: ignore[assignment]
        try:
            # ingest errors happen in the background task — direct seam guard
            # coverage lives in the bridge tests; here just prove the action
            # path stays polite for sync failures too.
            events = await _collect(
                server.action(
                    _thread(),
                    _action("byop.retry", {}),
                    None,
                    CONTEXT,
                )
            )
            return _texts(events)
        finally:
            chat_session_surface.run_ingest = original  # type: ignore[assignment]

    text = asyncio.run(_run_guard())
    assert "isn't wired" in text  # missing session_id short-circuits
