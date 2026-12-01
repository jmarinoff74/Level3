"""BYOP thread mirror — keeps a chat thread's widgets in sync with a Source
Bridge session that runs in the background.

One asyncio task per (session, thread): subscribes to the session's activity
hub (structured events), and on state-changing events rebuilds the durable
``session_snapshot`` and rewrites the thread's widgets via ``DbChatStore``
(out-of-turn item writes — same precedent as chat_server's timeout message).
After every write it publishes ``byop_progress`` on the GLOBAL activity hub;
the frontend uses that as its ``fetchUpdates()`` trigger.

Events are TRIGGERS only — widget content always renders from the durable
snapshot, never reconstructed from the event payloads (the same proven
design as the /bridge page's ``bridge-session-state.ts``).

Card lifecycle: the progress card is one item replaced in place (its id is
persisted in session state at registration so a restarted process could
re-attach); candidate/measure/question cards are added once per key and
replaced with their decided state when the underlying row settles.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from chatkit.types import WidgetItem

from central_reporting_agent import byop_widgets
from central_reporting_agent.activity import hub as global_hub
from central_reporting_agent.bridge import chat_session_surface
from central_reporting_agent.bridge.activity import registry as bridge_activity
from central_reporting_agent.db_chat_store import DbChatStore

LOGGER = logging.getLogger(__name__)

# Same set the /bridge frontend refreshes on (lib/bridge-session-state.ts),
# plus the terminal/report kinds the mirror renders cards for.
REFRESH_ON_KINDS = frozenset(
    {
        "session_created",
        "extracting",
        "tracing",
        "mapping_proposed",
        "mapping_resolved",
        "measure_sql_proposed",
        "measure_sql_resolved",
        "question_asked",
        "question_answered",
        "awaiting_human",
        "resolved",
        "ingesting",
        "ingested",
        "failed",
        "retrying",
        "note_added",
        "context_doc_added",
    }
)
# Kinds that move the trace log but change no durable state — they refresh the
# log widget alone, throttled, instead of rebuilding every card.
LOG_ONLY_KINDS = frozenset({"tool_call", "tool_result", "info"})
_LOG_REFRESH_SECONDS = 1.5
_MIRROR_TASKS: dict[tuple[str, str], asyncio.Task[None]] = {}

_STATUS_PHRASES = {
    "session_created": "session started",
    "extracting": "reading the report's tables, measures and layout",
    "tracing": "tracing fields back to real tables",
    "awaiting_human": "waiting on your input",
    "resolved": "every field resolved",
    "ingesting": "building the dashboard",
    "ingested": "dashboard created",
    "failed": "trace failed",
    "retrying": "retrying",
    "note_added": "context note added",
    "context_doc_added": "context document attached",
}


def _tool_phrase(tool: str, arguments: Any) -> str:
    """A tracing tool call as a line a human can follow."""
    args = arguments if isinstance(arguments, dict) else {}
    schema, table, term = args.get("schema"), args.get("table"), args.get("term")
    if tool == "search_schema" and term:
        return f"searched for {term!r}" + (f" in {schema}" if schema else "")
    if tool in ("describe_table", "sample_rows") and table:
        verb = "inspected columns of" if tool == "describe_table" else "sampled rows from"
        return f"{verb} {schema + '.' if schema else ''}{table}"
    if tool == "list_tables" and schema:
        return f"listed tables in {schema}"
    if tool == "list_schemas":
        return "listed available schemas"
    if tool == "run_readonly_sql":
        return "ran a read-only query to test a join"
    if tool == "propose_mapping_candidates":
        return f"proposed candidates for {args.get('field_id', 'a field')}"
    if tool == "record_confident_mapping":
        return f"mapped {args.get('field_id', 'a field')} → {args.get('resolved_table', '?')}"
    if tool in ("propose_measure_sql", "confirm_measure_sql"):
        return f"worked out SQL for {args.get('measure_name', 'a measure')}"
    if tool == "decline_measure":
        return f"skipped measure {args.get('measure_name', '')}".strip()
    if tool in ("list_context_docs", "read_context_doc"):
        return "consulted the attached context documents"
    return f"ran {tool}"


def _item_id() -> str:
    return "wdg_" + uuid.uuid4().hex[:18]


def register_mirror(*, owner_id: str, session_id: str, thread_id: str) -> None:
    """Idempotently start the mirror task for one (session, thread) pair.
    Never raises — mirroring must not break the tool call that started it."""
    key = (session_id, thread_id)
    existing = _MIRROR_TASKS.get(key)
    if existing is not None and not existing.done():
        return
    try:
        task = asyncio.get_running_loop().create_task(
            _mirror_loop(owner_id=owner_id, session_id=session_id, thread_id=thread_id),
            name=f"byop-mirror-{session_id}",
        )
        _MIRROR_TASKS[key] = task
        task.add_done_callback(lambda _t: _MIRROR_TASKS.pop(key, None))
    except Exception:  # noqa: BLE001 — see docstring
        LOGGER.warning("could not start BYOP thread mirror for %s", session_id, exc_info=True)


class _Mirror:
    def __init__(self, *, owner_id: str, session_id: str, thread_id: str) -> None:
        self.owner_id = owner_id
        self.session_id = session_id
        self.thread_id = thread_id
        self.store = DbChatStore()
        self.context: dict[str, Any] = {"x-takgen-user": owner_id}
        self.progress_item_id: str | None = None
        # card-key ("field:<id>" / "measure:<field>:<name>" / "question:<id>"
        # / "ingest_ready" / "ingested") -> thread item id
        self.card_items: dict[str, str] = {}
        self.trace_item_id: str | None = None
        self.mapping_item_id: str | None = None
        self.recent_activity: list[str] = []
        self.last_status: str = "uploaded"
        self._last_log_write = 0.0

    async def _write_widget(self, item_id: str | None, widget: Any, *, replace: bool) -> str:
        widget_item = WidgetItem(
            id=item_id or _item_id(),
            thread_id=self.thread_id,
            created_at=datetime.now(timezone.utc),
            widget=widget,
        )
        if replace and item_id is not None:
            await self.store.save_item(self.thread_id, widget_item, self.context)
        else:
            await self.store.add_thread_item(self.thread_id, widget_item, self.context)
        return widget_item.id

    async def _nudge_frontend(self, status: str, *, dashboard_id: str | None = None) -> None:
        # dashboard_id rides along on the terminal event so the browser can act
        # on completion without another round-trip.
        await global_hub.publish(
            "byop_progress",
            thread_id=self.thread_id,
            session_id=self.session_id,
            status=status,
            dashboard_id=dashboard_id,
        )

    def _note_activity(self, event: dict[str, Any]) -> None:
        """One human-readable line per event. The arguments matter: "checked
        search_schema" says nothing, "searched for 'batch'" is the audit trail
        the /bridge log gives."""
        kind = event.get("kind")
        line: str | None = None
        if kind == "info" and event.get("message"):
            line = str(event["message"])
        elif kind == "tool_call" and event.get("tool"):
            line = _tool_phrase(str(event["tool"]), event.get("arguments"))
        elif kind == "mapping_resolved":
            line = f"mapped {event.get('field_id', 'a field')} → {event.get('resolved_table', '?')}"
        elif kind == "measure_sql_resolved":
            line = f"confirmed measure {event.get('measure_name', '')}".strip()
        elif kind == "question_asked":
            line = f"asked: {str(event.get('question', ''))[:120]}"
        elif kind == "question_answered":
            line = "recorded your answer"
        elif kind in _STATUS_PHRASES:
            line = _STATUS_PHRASES[kind]
        if line:
            self.recent_activity.append(line[:180])
        del self.recent_activity[:-40]

    async def _refresh_trace_log(self, *, force: bool = False) -> None:
        """Rewrite the log card alone — no snapshot read, so it can keep up
        with tool calls."""
        now = time.monotonic()
        if not force and now - self._last_log_write < _LOG_REFRESH_SECONDS:
            return
        self._last_log_write = now
        widget = byop_widgets.build_trace_log_card(self.session_id, self.recent_activity, status=self.last_status)
        self.trace_item_id = await self._write_widget(
            self.trace_item_id, widget, replace=self.trace_item_id is not None
        )
        await self._nudge_frontend(self.last_status)

    async def refresh(self) -> str | None:
        """Rebuild all widgets from the durable snapshot. Returns status."""
        snapshot = await chat_session_surface.session_snapshot(self.owner_id, self.session_id)
        if snapshot is None:
            return None
        session = snapshot["session"]
        status = session["status"]

        self.last_status = status
        progress = byop_widgets.build_progress_card(snapshot)
        self.progress_item_id = await self._write_widget(
            self.progress_item_id, progress, replace=self.progress_item_id is not None
        )
        await self._refresh_trace_log(force=True)
        if snapshot.get("mappings"):
            mapping_widget = byop_widgets.build_mapping_log_card(snapshot)
            self.mapping_item_id = await self._write_widget(
                self.mapping_item_id, mapping_widget, replace=self.mapping_item_id is not None
            )

        resolved_by_field = {m["field_id"]: m for m in snapshot["mappings"] if not m.get("measure_name")}
        pending_by_field: dict[str, list[dict[str, Any]]] = {}
        for candidate in snapshot["pending_candidates"]:
            if not candidate.get("measure_name"):
                pending_by_field.setdefault(candidate["field_id"], []).append(candidate)

        for field_id, field_candidates in pending_by_field.items():
            key = f"field:{field_id}"
            if key in self.card_items or field_id in resolved_by_field:
                continue
            widget = byop_widgets.build_candidate_card(self.session_id, field_id, field_candidates)
            self.card_items[key] = await self._write_widget(None, widget, replace=False)

        for field_id, mapping in resolved_by_field.items():
            key = f"field:{field_id}"
            item_id = self.card_items.get(key)
            if item_id and not self.card_items.get(key + ":done"):
                widget = byop_widgets.build_candidate_card(
                    self.session_id,
                    field_id,
                    [],
                    resolved={
                        "schema": mapping.get("resolved_schema"),
                        "table": mapping.get("resolved_table"),
                        "column": mapping.get("resolved_column"),
                    },
                )
                await self._write_widget(item_id, widget, replace=True)
                self.card_items[key + ":done"] = item_id

        decided_measures = {(m["field_id"], m["measure_name"]) for m in snapshot["mappings"] if m.get("measure_name")}
        for candidate in snapshot["candidates"]:
            measure_name = candidate.get("measure_name")
            if not measure_name:
                continue
            key = f"measure:{candidate['field_id']}:{measure_name}"
            decided = (candidate["field_id"], measure_name) in decided_measures
            declined = candidate.get("status") == "rejected"
            if key not in self.card_items:
                if candidate.get("status") != "proposed":
                    continue
                widget = byop_widgets.build_measure_card(self.session_id, candidate)
                self.card_items[key] = await self._write_widget(None, widget, replace=False)
            elif (decided or declined) and not self.card_items.get(key + ":done"):
                widget = byop_widgets.build_measure_card(
                    self.session_id, candidate, decided="approved" if decided else "rejected"
                )
                await self._write_widget(self.card_items[key], widget, replace=True)
                self.card_items[key + ":done"] = self.card_items[key]

        for question in snapshot["open_questions"]:
            key = f"question:{question['id']}"
            if key not in self.card_items:
                widget = byop_widgets.build_question_card(question)
                self.card_items[key] = await self._write_widget(None, widget, replace=False)

        if status == "resolved" and "ingest_ready" not in self.card_items:
            widget = byop_widgets.build_ingest_ready_card(snapshot)
            self.card_items["ingest_ready"] = await self._write_widget(None, widget, replace=False)
        if status == "ingested" and "ingested" not in self.card_items and snapshot.get("dashboard_id"):
            state = session.get("state") or {}
            widget = byop_widgets.build_ingested_card(
                self.session_id, str(snapshot["dashboard_id"]), state.get("report_title")
            )
            self.card_items["ingested"] = await self._write_widget(None, widget, replace=False)

        await self._nudge_frontend(status, dashboard_id=snapshot.get("dashboard_id"))
        return status


async def _mirror_loop(*, owner_id: str, session_id: str, thread_id: str) -> None:
    mirror = _Mirror(owner_id=owner_id, session_id=session_id, thread_id=thread_id)
    try:
        # Initial render so the thread shows the card immediately.
        status = await mirror.refresh()
        if status in ("ingested", "cancelled"):
            return
        async for event in bridge_activity.subscribe_events(session_id):
            if event is None:
                continue
            mirror._note_activity(event)
            if event.get("kind") in LOG_ONLY_KINDS:
                # A tool call changes no durable state, so rewriting every card
                # would be waste — but leaving the thread silent for the minutes
                # a trace runs is exactly the complaint this log answers.
                try:
                    await mirror._refresh_trace_log()
                except Exception:  # noqa: BLE001 — the log is best-effort
                    LOGGER.warning("BYOP trace log refresh failed for %s", session_id, exc_info=True)
                continue
            if event.get("kind") not in REFRESH_ON_KINDS:
                continue
            try:
                status = await mirror.refresh()
            except Exception:  # noqa: BLE001 — one bad refresh must not kill the mirror
                LOGGER.warning("BYOP mirror refresh failed for %s", session_id, exc_info=True)
                continue
            if status in ("ingested", "cancelled") or status is None:
                return
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — the mirror is best-effort by design
        LOGGER.warning("BYOP thread mirror for %s exited on error", session_id, exc_info=True)
