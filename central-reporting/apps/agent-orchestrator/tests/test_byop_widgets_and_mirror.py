"""BYOP chat widgets validate against ChatKit's schema, and the thread
mirror writes/replaces the right items from durable snapshots."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from central_reporting_core import db as db_module
from chatkit.widgets import DynamicWidgetRoot

from central_reporting_agent import byop_thread_mirror, byop_widgets

OWNER = "user-1"

_SNAPSHOT: dict[str, Any] = {
    "session": {
        "id": "bs_1",
        "status": "tracing",
        "error_text": None,
        "state": {"report_title": "Pred Overview.pbix"},
    },
    "coverage": {"total": 4, "confirmed": 1, "needs_input": 2, "not_reached": 1, "congruency_pct": 25.0},
    "candidates": [],
    "pending_candidates": [],
    "questions": [],
    "open_questions": [],
    "mappings": [],
    "dashboard_id": None,
}


def test_every_builder_output_validates() -> None:
    candidate = {
        "id": "cand_1",
        "field_id": "Orders",
        "measure_name": None,
        "schema_name": "po_adh",
        "table_name": "txn_event_dtl_glbl",
        "column_name": None,
        "confidence": 0.92,
        "status": "proposed",
        "evidence_json": {},
    }
    measure = {
        "id": "cand_2",
        "field_id": "Orders",
        "measure_name": "Avg Days Late",
        "column_name": "days_late",
        "status": "proposed",
        "evidence_json": {"sql_expression": "AVG(days_late)", "notes": "workdays"},
    }
    failed_snapshot = {
        **_SNAPSHOT,
        "session": {**_SNAPSHOT["session"], "status": "failed", "error_text": "max turns"},
    }
    widgets = [
        byop_widgets.build_progress_card(_SNAPSHOT),
        byop_widgets.build_trace_log_card("bs_1", [], status="tracing"),
        byop_widgets.build_trace_log_card("bs_1", ["searched for 'batch'"] * 40, status="tracing"),
        byop_widgets.build_mapping_log_card(_SNAPSHOT),
        byop_widgets.build_mapping_log_card(
            {
                **_SNAPSHOT,
                "mappings": [
                    {
                        "field_id": f"F{i}",
                        "measure_name": None,
                        "resolved_schema": "po_adh",
                        "resolved_table": "t",
                        "resolved_column": None,
                    }
                    for i in range(20)
                ],
            }
        ),
        byop_widgets.build_progress_card(failed_snapshot),
        byop_widgets.build_candidate_card("bs_1", "Orders", [candidate]),
        byop_widgets.build_candidate_card(
            "bs_1", "Orders", [], resolved={"schema": "po_adh", "table": "t", "column": None}
        ),
        byop_widgets.build_measure_card("bs_1", measure),
        byop_widgets.build_measure_card("bs_1", measure, decided="approved"),
        byop_widgets.build_question_card({"id": "q_1", "question": "Which schema?"}),
        byop_widgets.build_ingest_ready_card({**_SNAPSHOT, "session": {**_SNAPSHOT["session"], "status": "resolved"}}),
        byop_widgets.build_ingested_card("bs_1", "dash_1", "Pred Overview"),
    ]
    for widget in widgets:
        assert isinstance(widget, DynamicWidgetRoot)
        # Round-trips through the schema ChatKit serializes to the browser.
        DynamicWidgetRoot.model_validate(widget.model_dump())


def test_candidate_card_buttons_carry_the_action_payload() -> None:
    candidate = {
        "id": "cand_1",
        "field_id": "Orders",
        "measure_name": None,
        "schema_name": "po_adh",
        "table_name": "txn_event_dtl_glbl",
        "column_name": "po_num",
        "confidence": 0.9,
        "status": "proposed",
    }
    widget = byop_widgets.build_candidate_card("bs_1", "Orders", [candidate])
    dumped = widget.model_dump()

    def _buttons(node: Any) -> list[dict[str, Any]]:
        found = []
        if isinstance(node, dict):
            if node.get("type") == "Button":
                found.append(node)
            for value in node.values():
                found.extend(_buttons(value))
        elif isinstance(node, list):
            for value in node:
                found.extend(_buttons(value))
        return found

    buttons = _buttons(dumped)
    pick = next(b for b in buttons if b["onClickAction"]["type"] == "byop.pick_candidate")
    assert pick["onClickAction"]["payload"] == {
        "session_id": "bs_1",
        "field_id": "Orders",
        "candidate_id": "cand_1",
        "schema": "po_adh",
        "table": "txn_event_dtl_glbl",
        "column": "po_num",
    }
    assert pick["onClickAction"]["handler"] == "server"
    search = next(b for b in buttons if b["onClickAction"]["type"] == "byop.prefill_search")
    assert search["onClickAction"]["handler"] == "client"


class _FakeStore:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.saved: list[Any] = []

    async def add_thread_item(self, thread_id: str, item: Any, context: Any) -> None:
        self.added.append(item)

    async def save_item(self, thread_id: str, item: Any, context: Any) -> None:
        self.saved.append(item)


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "mirror_test.db")


def test_mirror_refresh_writes_and_replaces_items(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshots = {
        "value": {
            **_SNAPSHOT,
            "pending_candidates": [
                {
                    "id": "cand_1",
                    "field_id": "Orders",
                    "measure_name": None,
                    "schema_name": "po_adh",
                    "table_name": "t1",
                    "column_name": None,
                    "confidence": 0.8,
                    "status": "proposed",
                },
            ],
            "open_questions": [{"id": "q_1", "field_id": "Orders", "question": "Which schema?", "status": "open"}],
        }
    }

    async def fake_snapshot(owner_id: str, session_id: str | None = None):
        return snapshots["value"]

    from central_reporting_agent.bridge import chat_session_surface

    monkeypatch.setattr(chat_session_surface, "session_snapshot", fake_snapshot)
    published: list[dict[str, Any]] = []

    async def fake_publish(kind: str, **payload: Any):
        published.append({"kind": kind, **payload})

    monkeypatch.setattr(byop_thread_mirror.global_hub, "publish", fake_publish)

    async def run() -> None:
        mirror = byop_thread_mirror._Mirror(owner_id=OWNER, session_id="bs_1", thread_id="thr_1")
        fake_store = _FakeStore()
        mirror.store = fake_store  # type: ignore[assignment]

        status = await mirror.refresh()
        assert status == "tracing"
        # progress + trace log + candidate + question, all fresh adds. No
        # mapping log yet — nothing is confirmed.
        assert len(fake_store.added) == 4
        assert mirror.trace_item_id is not None
        assert mirror.mapping_item_id is None
        assert not fake_store.saved
        assert published and published[-1]["kind"] == "byop_progress"
        assert published[-1]["thread_id"] == "thr_1"

        # Second refresh: field got resolved → progress card REPLACED in
        # place, candidate card replaced with confirmed state, no dupes.
        snapshots["value"] = {
            **snapshots["value"],
            "pending_candidates": [],
            "open_questions": [],
            "mappings": [
                {
                    "field_id": "Orders",
                    "measure_name": None,
                    "resolved_schema": "po_adh",
                    "resolved_table": "t1",
                    "resolved_column": None,
                }
            ],
        }
        status = await mirror.refresh()
        assert status == "tracing"
        # Only the mapping log is new; everything else is replaced in place.
        assert len(fake_store.added) == 5
        assert mirror.mapping_item_id is not None
        replaced_ids = {item.id for item in fake_store.saved}
        assert mirror.progress_item_id in replaced_ids
        assert mirror.trace_item_id in replaced_ids
        assert mirror.card_items["field:Orders"] in replaced_ids

        # Third: resolved → ingest-ready card added once; repeat is a no-op add.
        snapshots["value"] = {
            **snapshots["value"],
            "session": {**snapshots["value"]["session"], "status": "resolved"},
        }
        assert await mirror.refresh() == "resolved"
        assert len(fake_store.added) == 6
        assert await mirror.refresh() == "resolved"
        assert len(fake_store.added) == 6

        # Ingested → final card with the dashboard link.
        snapshots["value"] = {
            **snapshots["value"],
            "session": {
                **snapshots["value"]["session"],
                "status": "ingested",
                "state": {"report_title": "Pred Overview.pbix", "dashboard_id": "dash_9"},
            },
            "dashboard_id": "dash_9",
        }
        assert await mirror.refresh() == "ingested"
        assert len(fake_store.added) == 7

    asyncio.run(run())


def test_trace_lines_name_what_the_agent_actually_did() -> None:
    """ "checked search_schema" is not an audit trail. The /bridge log names
    the term searched and the table inspected; the chat log must too."""
    mirror = byop_thread_mirror._Mirror(owner_id=OWNER, session_id="bs_1", thread_id="thr_1")
    for event in (
        {"kind": "tracing"},
        {"kind": "tool_call", "tool": "search_schema", "arguments": {"term": "batch", "schema": "po_adh"}},
        {"kind": "tool_call", "tool": "describe_table", "arguments": {"schema": "po_adh", "table": "txn_event"}},
        {"kind": "tool_call", "tool": "run_readonly_sql", "arguments": {"sql": "select 1"}},
        {"kind": "mapping_resolved", "field_id": "Orders", "resolved_table": "txn_event"},
        {"kind": "question_asked", "question": "Which schema should I look in?"},
        {"kind": "info", "message": "resuming after your answer"},
    ):
        mirror._note_activity(event)

    assert mirror.recent_activity == [
        "tracing fields back to real tables",
        "searched for 'batch' in po_adh",
        "inspected columns of po_adh.txn_event",
        "ran a read-only query to test a join",
        "mapped Orders → txn_event",
        "asked: Which schema should I look in?",
        "resuming after your answer",
    ]


def test_the_log_keeps_scrollback_but_stays_bounded() -> None:
    mirror = byop_thread_mirror._Mirror(owner_id=OWNER, session_id="bs_1", thread_id="thr_1")
    for i in range(200):
        mirror._note_activity({"kind": "tool_call", "tool": "list_schemas", "arguments": {}})
    assert len(mirror.recent_activity) == 40


def test_tool_calls_are_log_only_so_a_trace_does_not_rebuild_every_card() -> None:
    # They must not be in REFRESH_ON_KINDS (a full snapshot read per tool call)
    # but must still move the log, which is what the thread shows during the
    # minutes a trace runs.
    assert byop_thread_mirror.LOG_ONLY_KINDS.isdisjoint(byop_thread_mirror.REFRESH_ON_KINDS)
    assert "tool_call" in byop_thread_mirror.LOG_ONLY_KINDS


def test_log_refresh_is_throttled_but_forceable() -> None:
    class _Store:
        def __init__(self) -> None:
            self.writes = 0

        async def add_thread_item(self, _t, _i, _c):
            self.writes += 1

        async def save_item(self, _t, _i, _c):
            self.writes += 1

    async def run() -> None:
        mirror = byop_thread_mirror._Mirror(owner_id=OWNER, session_id="bs_1", thread_id="thr_1")
        store = _Store()
        mirror.store = store  # type: ignore[assignment]
        mirror._nudge_frontend = lambda _s: asyncio.sleep(0)  # type: ignore[assignment]

        await mirror._refresh_trace_log()
        await mirror._refresh_trace_log()
        await mirror._refresh_trace_log()
        assert store.writes == 1, "a burst of tool calls must not write a widget each"

        await mirror._refresh_trace_log(force=True)
        assert store.writes == 2, "a structural refresh always rewrites the log"

    asyncio.run(run())


def test_the_terminal_nudge_carries_the_dashboard_id() -> None:
    """The browser needs the dashboard id on the completion event — without it
    the only way to the new dashboard is a button the user may never see."""
    published: list[dict[str, Any]] = []

    async def run() -> None:
        mirror = byop_thread_mirror._Mirror(owner_id=OWNER, session_id="bs_1", thread_id="thr_1")

        async def fake_publish(kind: str, **payload: Any):
            published.append({"kind": kind, **payload})

        mirror_hub = byop_thread_mirror.global_hub
        original = mirror_hub.publish
        mirror_hub.publish = fake_publish  # type: ignore[assignment]
        try:
            await mirror._nudge_frontend("ingested", dashboard_id="dash_9")
            await mirror._nudge_frontend("tracing")
        finally:
            mirror_hub.publish = original  # type: ignore[assignment]

    asyncio.run(run())
    assert published[0] == {
        "kind": "byop_progress",
        "thread_id": "thr_1",
        "session_id": "bs_1",
        "status": "ingested",
        "dashboard_id": "dash_9",
    }
    assert published[1]["dashboard_id"] is None


def test_cards_do_not_show_session_ids() -> None:
    """Session ids are plumbing. They belong in the server log, not on a card
    the person watching their report migrate has to read past."""
    cards = [
        byop_widgets.build_progress_card(_SNAPSHOT),
        byop_widgets.build_trace_log_card("sess_x", ["did a thing"], status="tracing"),
        byop_widgets.build_mapping_log_card(_SNAPSHOT),
        byop_widgets.build_ingest_pending_card("sess_x"),
    ]
    for card in cards:
        dumped = card.model_dump()
        assert "status" not in dumped, "no status strip"
        assert "sess_" not in json.dumps(dumped), "no session id anywhere in the card"


def test_trace_lines_render_as_markdown() -> None:
    card = byop_widgets.build_trace_log_card("sess_x", ["mapped `Orders` to **po_adh.txn_event**"], status="tracing")
    nodes = card.model_dump()["children"]
    assert nodes[1]["type"] == "Markdown"
    assert "**po_adh.txn_event**" in nodes[1]["value"]


def test_long_lines_clip_on_a_word_boundary() -> None:
    # Cutting mid-word ("aren't used in any re") reads as a rendering bug.
    line = "word " * 200
    card = byop_widgets.build_trace_log_card("sess_x", [line.strip()], status="tracing")
    value = card.model_dump()["children"][1]["value"]
    assert value.endswith("…")
    assert not value.rstrip("…").endswith("wor")
    assert byop_widgets._clip("short enough", 100) == "short enough"
