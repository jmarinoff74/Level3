"""Self-hosted ChatKit server for the TakGen metric agent.

Mirrors the reference repo's pattern (`AssistantServer(ChatKitServer[...])`)
but stripped to the essentials: in-memory store, one agent, streaming
responses via `stream_agent_response`, plus a `transcribe()` override
that proxies to OpenAI's audio API.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from typing import Annotated, Any, Awaitable, Callable, cast

from chatkit.agents import AgentContext
from chatkit.server import ChatKitServer
from chatkit.store import Store
from chatkit.types import (
    AssistantMessageContent,
    AssistantMessageItem,
    ThreadItemAddedEvent,
    ThreadItemDoneEvent,
    ThreadMetadata,
    TranscriptionResult,
)
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from central_reporting_agent import interaction_events
from central_reporting_agent.activity import hub
from central_reporting_agent.db_chat_store import DbChatStore
from central_reporting_agent.provider import AgentProvider, create_agent_provider

LOGGER = logging.getLogger(__name__)

# Strong refs so background action tasks (e.g. a widget-button ingest) are
# never GC'd mid-flight — same pattern as claude_chat_provider._BACKGROUND_TASKS.
_BACKGROUND_ACTION_TASKS: set[asyncio.Task[Any]] = set()

# Tiny model used only to summarise the user's first message into a
# short conversation title. Cheap + fast + ignorable if it fails.
# Same shape as insight-center-dev-ai-agentic-chat → thread_titles.py.
TITLE_MODEL = os.getenv("OPENAI_TITLE_MODEL", "gpt-5.4-mini")
TITLE_INSTRUCTIONS = (
    "Generate a short, concise conversation title using 3 to 6 words "
    "based on the user's English message. Use English only. Title-case. No quotes. No trailing "
    "punctuation. Examples: 'Metric Trend Review', "
    "'Definition Lookup', 'Operating Unit Comparison'."
)
TITLE_MAX_WORDS = 6
TITLE_MAX_OUTPUT_TOKENS = 32
AGENT_TURN_TIMEOUT_SECONDS = max(5.0, float(os.getenv("AGENT_TURN_TIMEOUT_SECONDS", "75")))


class _ThreadTitleResponse(BaseModel):
    """Schema for the structured title-generation response."""

    title: Annotated[str, Field(min_length=1)]


def _normalize_title(raw: str | None, *, max_words: int = TITLE_MAX_WORDS) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.strip().split()).strip("\"'`").rstrip(".!?,:;").strip()
    if not cleaned:
        return None
    words = cleaned.split()
    if len(words) > max_words:
        cleaned = " ".join(words[:max_words])
    return cleaned[:80]


class TakGenServer(ChatKitServer[dict[str, Any]]):
    """Single-agent ChatKit server. One vector store, one model, and one MCP
    connection per installed data domain.

    The provider connects whichever domains ``framework.registry`` reports and
    exposes the reachable ones in ``_mcp_servers``, so ``aconnect``/``aclose``
    manage their lifecycle generically and REST handlers can call a domain's
    tools directly whatever the chat provider is.

    Store is ``DbChatStore`` — real persistence in ``gxp_gen_ai.
    txn_chat_thread``/``txn_chat_thread_item``/``txn_chat_attachment`` —
    chat history needs to survive a pod restart and be visible regardless
    of which replica a request lands on, not just a single process's uptime.
    """

    def __init__(self) -> None:
        store = DbChatStore()
        # Attachment store handles ChatKit's attachments.delete; uploads
        # arrive via the direct-strategy route POST /chatkit/attachments.
        from central_reporting_agent.chat_attachments import ChatAttachmentStore

        super().__init__(store, attachment_store=ChatAttachmentStore(store))
        self.provider: AgentProvider | None = None
        self._mcp_servers: list[Any] = []
        self._openai = AsyncOpenAI()

    async def aconnect(self) -> None:
        self.provider = create_agent_provider()
        await self.provider.connect()
        self._mcp_servers = self.provider.mcp_servers

    async def aclose(self) -> None:
        if self.provider is not None:
            await self.provider.close()

    async def diagnose_dashboard_readiness(self, report: dict[str, Any]) -> str:
        """Run the bounded, tool-free agent used by the daily scheduler."""
        if self.provider is None:
            raise RuntimeError("Chat server is not connected to an agent provider")
        return await self.provider.diagnose_dashboard_readiness(report)

    async def respond(self, thread, input_user_message, context):
        """Stream a turn back to the client.

        Canonical ChatKit ↔ Agents-SDK glue:
          1. Load the most recent slice of thread items from the store.
          2. Convert them (plus the new user message) into Agents-SDK input.
          3. Run the agent in streaming mode.
          4. Re-emit each Agents event as a ChatKit ThreadStreamEvent.

        Side effect: if this is the first user message and the thread has
        no title yet, kick off a background task to name it with
        ``gpt-5.4-mini``. Mutating ``thread.title`` from that task while
        we're still streaming makes ChatKit's server loop pick up the
        change and emit a ``ThreadUpdatedEvent`` automatically.
        """
        items_page = await self.store.load_thread_items(
            thread.id,
            after=None,
            limit=20,
            order="desc",
            context=context,
        )
        items = list(reversed(items_page.data))
        if input_user_message is not None and not any(getattr(it, "id", None) == input_user_message.id for it in items):
            items.append(input_user_message)

        # Surface the user's question to the activity stream.
        if input_user_message is not None:
            user_text = _extract_user_text(input_user_message)
            await hub.publish(
                "user_message",
                text=user_text,
                thread_id=getattr(thread, "id", None),
            )
            await _record_chat_query_event(context, thread_id=getattr(thread, "id", None), user_text=user_text)

            # Fire-and-forget: name the conversation off the first user
            # message. The mutation on `thread.title` is detected by the
            # ChatKit server loop and broadcast as ThreadUpdatedEvent.
            if user_text and not getattr(thread, "title", None):
                asyncio.create_task(
                    _generate_thread_title(
                        self._openai,
                        self.store,
                        thread,
                        user_text,
                        context,
                    )
                )

        agent_context = AgentContext(
            thread=thread,
            store=self.store,
            request_context=context,
        )

        if self.provider is None:
            raise RuntimeError("Chat server is not connected to an agent provider")
        # The provider yields ChatKit ThreadStreamEvents directly — the
        # Agents-SDK input/stream conversion (or the Claude equivalent) is
        # its own concern. See provider.AgentProvider.
        response_stream = self.provider.run_streamed(items, agent_context)
        in_flight: dict[str, dict[str, Any]] = {}
        try:
            async with asyncio.timeout(AGENT_TURN_TIMEOUT_SECONDS):
                async for event in response_stream:
                    try:
                        await _emit_activity(event, in_flight)
                    except Exception as e:  # never let telemetry break the response
                        LOGGER.debug("activity emit failed: %s", e)
                    yield event
        except TimeoutError:
            close_stream = getattr(response_stream, "aclose", None)
            if callable(close_stream):
                with suppress(Exception):
                    await cast(Callable[[], Awaitable[Any]], close_stream)()
            message = (
                f"This request exceeded {AGENT_TURN_TIMEOUT_SECONDS:g} seconds and was "
                "cancelled before completion. Please use Retry; completed data reads remain cached."
            )
            timeout_item = AssistantMessageItem(
                id="msg_" + uuid.uuid4().hex[:18],
                thread_id=thread.id,
                created_at=datetime.now(timezone.utc),
                content=[AssistantMessageContent(text=message)],
            )
            await self.store.add_thread_item(thread.id, timeout_item, context)
            await hub.publish(
                "info",
                text="Agent turn timed out",
                thread_id=thread.id,
                timeout_seconds=AGENT_TURN_TIMEOUT_SECONDS,
            )
            yield ThreadItemAddedEvent(item=timeout_item)
            yield ThreadItemDoneEvent(item=timeout_item)

    # ------------------------------------------------------------------
    # Widget button actions (BYOP one-click confirms)
    # ------------------------------------------------------------------

    def _assistant_line(self, thread_id: str, text: str) -> AssistantMessageItem:
        return AssistantMessageItem(
            id="msg_" + uuid.uuid4().hex[:18],
            thread_id=thread_id,
            created_at=datetime.now(timezone.utc),
            content=[AssistantMessageContent(text=text)],
        )

    async def action(self, thread, action, sender, context):  # type: ignore[override]
        """Server-handled widget button clicks — deterministic BYOP state
        transitions with no LLM in the loop. Yielded ThreadItemReplacedEvent/
        ThreadItemDoneEvent are persisted by ChatKit's own event loop."""
        from chatkit.types import ThreadItemReplacedEvent

        from central_reporting_agent import byop_thread_mirror, byop_widgets
        from central_reporting_agent.bridge import chat_session_surface, orchestrator

        owner = str((context or {}).get("x-takgen-user") or "")
        action_type = str(getattr(action, "type", "") or "")
        payload: dict[str, Any] = dict(getattr(action, "payload", None) or {})
        session_id = str(payload.get("session_id") or "")

        def _fail(message: str):
            item = self._assistant_line(thread.id, message)
            return ThreadItemDoneEvent(item=item)

        if not action_type.startswith("byop.") or not owner or not session_id:
            yield _fail("That button isn't wired to anything I can do here.")
            return

        try:
            if action_type == "byop.pick_candidate":
                field_id = str(payload.get("field_id") or "")
                schema = str(payload.get("schema") or "")
                table = str(payload.get("table") or "")
                column = payload.get("column") or None
                await chat_session_surface.resolve_mapping(
                    owner,
                    session_id,
                    field_id,
                    resolved_schema=schema,
                    resolved_table=table,
                    resolved_column=str(column) if column else None,
                    candidate_id=str(payload.get("candidate_id") or "") or None,
                )
                if sender is not None:
                    sender.widget = byop_widgets.build_candidate_card(
                        session_id,
                        field_id,
                        [],
                        resolved={"schema": schema, "table": table, "column": column},
                    )
                    yield ThreadItemReplacedEvent(item=sender)
                target = f"{schema}.{table}" + (f".{column}" if column else "")
                yield ThreadItemDoneEvent(
                    item=self._assistant_line(thread.id, f"Mapped **{field_id}** → `{target}`. Tracing continues…")
                )
                return

            if action_type in ("byop.approve_measure", "byop.reject_measure"):
                field_id = str(payload.get("field_id") or "")
                measure_name = str(payload.get("measure_name") or "")
                approved = action_type == "byop.approve_measure"
                if approved:
                    await chat_session_surface.resolve_measure(
                        owner,
                        session_id,
                        field_id,
                        measure_name,
                        resolved_column=str(payload.get("resolved_column") or ""),
                        sql_expression=str(payload.get("sql_expression") or ""),
                        candidate_id=str(payload.get("candidate_id") or "") or None,
                    )
                else:
                    await chat_session_surface.reject_measure(owner, session_id, field_id, measure_name)
                if sender is not None:
                    sender.widget = byop_widgets.build_measure_card(
                        session_id,
                        {
                            "field_id": field_id,
                            "measure_name": measure_name,
                            "evidence_json": {"sql_expression": payload.get("sql_expression") or ""},
                        },
                        decided="approved" if approved else "rejected",
                    )
                    yield ThreadItemReplacedEvent(item=sender)
                verdict = "approved — it becomes a live chart" if approved else "kept as a table instead"
                yield ThreadItemDoneEvent(
                    item=self._assistant_line(thread.id, f"Measure **{measure_name}** {verdict}.")
                )
                return

            if action_type == "byop.ingest":
                # Ingest does real work (dashboard build + cache prewarm) —
                # run it in the background rather than gambling this action
                # stream's HTTP lifetime on it; the thread mirror delivers
                # the final card when the `ingested` event lands.
                task = asyncio.create_task(
                    chat_session_surface.run_ingest(owner, session_id),
                    name=f"byop-chat-ingest-{session_id}",
                )
                _BACKGROUND_ACTION_TASKS.add(task)
                task.add_done_callback(_BACKGROUND_ACTION_TASKS.discard)
                if sender is not None:
                    sender.widget = byop_widgets.build_ingest_pending_card(session_id)
                    yield ThreadItemReplacedEvent(item=sender)
                yield ThreadItemDoneEvent(
                    item=self._assistant_line(thread.id, "Ingesting the report as a live dashboard…")
                )
                return

            if action_type == "byop.retry":
                await chat_session_surface.retry(owner, session_id)
                byop_thread_mirror.register_mirror(owner_id=owner, session_id=session_id, thread_id=thread.id)
                yield ThreadItemDoneEvent(item=self._assistant_line(thread.id, "Retrying the failed trace turn…"))
                return

            yield _fail(f"Unknown action {action_type!r}.")
        except chat_session_surface.SessionNotFound:
            yield _fail("That migration session doesn't exist anymore (or isn't yours).")
        except orchestrator.OrchestratorError as error:
            yield _fail(f"Can't do that yet: {error}")
        except ValueError as error:
            yield _fail(f"Can't do that: {error}")
        except Exception:  # noqa: BLE001 — never leak a stack trace into chat
            LOGGER.exception("BYOP widget action %s failed", action_type)
            yield _fail("Something went wrong handling that click — try again, or tell me in words.")

    async def transcribe(self, audio_input, context: dict[str, Any]) -> TranscriptionResult:
        """Dictation for ChatKit's mic button — defaults to gpt-transcribe."""
        import os

        response = await self._openai.audio.transcriptions.create(
            file=("voice", audio_input.data, audio_input.mime_type),
            model=os.getenv("OPENAI_TRANSCRIBE_MODEL", "gpt-transcribe"),
            language="en",
        )
        return TranscriptionResult(text=response.text)


# ---------------------------------------------------------------------------
# Thread title generation
# ---------------------------------------------------------------------------
#
# The official chatkit-python server already streams a ThreadUpdatedEvent any
# time `thread.title` mutates while a respond() turn is in flight (see
# chatkit/server.py around the streaming loop). All we need to do is:
#   1. Spawn an asyncio task that summarises the first user message.
#   2. Mutate thread.title and persist via the store.
# The React ChatKit will receive the event and re-render the history label.


async def _generate_thread_title(
    client: AsyncOpenAI,
    store: Store[Any],
    thread: ThreadMetadata,
    user_text: str,
    context: Any,
) -> None:
    """Set ``thread.title`` to a short summary of ``user_text``.

    Uses the OpenAI Responses API with a Pydantic-schema parse, same shape
    as agentic-chat's ``thread_titles.generate_thread_title``. Runs in the
    background; failures are logged and swallowed.
    """
    try:
        snippet = user_text.strip()[:600]
        title: str | None = None
        try:
            response = await client.responses.parse(
                model=TITLE_MODEL,
                instructions=TITLE_INSTRUCTIONS,
                input=snippet,
                max_output_tokens=TITLE_MAX_OUTPUT_TOKENS,
                text_format=_ThreadTitleResponse,
            )
            parsed = response.output_parsed
            if parsed is not None:
                title = _normalize_title(parsed.title)
            if not title:
                title = _normalize_title(getattr(response, "output_text", None))
        except Exception as e:
            LOGGER.warning("title generation failed for thread %s: %s", thread.id, e)
            return

        if not title:
            return

        # Re-fetch in case the thread was deleted while we were generating.
        try:
            current = await store.load_thread(thread.id, context)
        except Exception:
            return
        if getattr(current, "title", None):
            return  # someone else set it (manual rename, race)

        current.title = title
        # Also mutate the in-flight `thread` reference so the streaming loop
        # picks it up immediately and emits a ThreadUpdatedEvent without
        # waiting for the next /chatkit roundtrip.
        thread.title = title
        await store.save_thread(current, context=context)
        LOGGER.info("titled thread %s: %r", thread.id, title)
    except Exception as e:
        LOGGER.warning("title generation failed for thread %s: %s", thread.id, e)


# ---------------------------------------------------------------------------
# Activity extraction
#
# The Agents-SDK ↔ ChatKit bridge yields a heterogeneous stream of events.
# We sniff each one for the things we want to *show* on the activity panel:
# tool calls (metric-warehouse + DBX data tools, plus client tools),
# vector-store searches, reasoning hints, and final messages. Unknown shapes
# are skipped — this is best-effort telemetry, not a contract.
# ---------------------------------------------------------------------------

_MCP_TOOL_NAMES = {
    "list_metrics",
    "get_metric_trend",
    "get_metric_value",
    "list_entities",
    "query_dbx_data",
    "list_dbx_tables",
    "describe_dbx_table",
}


async def _record_chat_query_event(context: Any, *, thread_id: str | None, user_text: str) -> None:
    """Best-effort persona signal for a chat turn — never raises, since
    logging this must never break the actual turn it's describing. schema/
    domain/pack are left unset here (which tool the agent ends up calling
    isn't known yet at this point in the turn); the raw question text is
    enough of a signal on its own for now."""
    owner_id = context.get("x-takgen-user") if isinstance(context, dict) else None
    if not owner_id or not user_text:
        return
    try:
        await interaction_events.record_event(
            owner_id=owner_id,
            event_type="chat_query",
            entity_id=thread_id,
            detail={"text": user_text[:500]},
        )
    except Exception:  # noqa: BLE001 — telemetry must never break a chat turn
        pass


def _extract_user_text(item: Any) -> str:
    """Best-effort: pull the text out of a ChatKit user message."""
    content = getattr(item, "content", None)
    if isinstance(content, list):
        parts: list[str] = []
        for c in content:
            txt = getattr(c, "text", None) or (c.get("text") if isinstance(c, dict) else None)
            if isinstance(txt, str):
                parts.append(txt)
        if parts:
            return " ".join(parts).strip()
    if isinstance(content, str):
        return content.strip()
    return ""


def _coerce(obj: Any) -> Any:
    """Recursively turn pydantic models / dataclasses into plain dicts."""
    if isinstance(obj, dict):
        return {k: _coerce(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_coerce(v) for v in obj]
    if hasattr(obj, "model_dump") and callable(obj.model_dump):
        try:
            return obj.model_dump()
        except Exception:
            pass
    if hasattr(obj, "__dict__"):
        return {k: _coerce(v) for k, v in obj.__dict__.items() if not k.startswith("_")}
    return obj


def _shorten(payload: Any, limit: int = 360) -> Any:
    """Compact a result preview so it doesn't blow up the wire."""
    try:
        if isinstance(payload, list):
            return [_shorten(x, limit) for x in payload[:6]]
        if isinstance(payload, dict):
            return {k: _shorten(v, limit) for k, v in list(payload.items())[:12]}
        if isinstance(payload, str) and len(payload) > limit:
            return payload[:limit] + "…"
    except Exception:
        return None
    return payload


async def _emit_activity(event: Any, in_flight: dict[str, dict[str, Any]]) -> None:
    """Look at one bridge event and emit zero-or-more activity entries."""
    et = getattr(event, "type", None)
    if not et:
        # ChatKit-side ThreadStreamEvent: peek at .event_type / .item
        et = getattr(event, "event_type", None)

    # Agents-SDK raw events come through as RawResponsesStreamEvent /
    # RunItemStreamEvent / ToolCallItem / ToolCallOutputItem etc.
    # We attempt several shapes — whatever sticks.

    # 1) Tool call started.
    item = getattr(event, "item", None) or getattr(event, "data", None)
    name = getattr(item, "name", None) or getattr(item, "tool_name", None)
    call_id = getattr(item, "call_id", None) or getattr(item, "id", None) or getattr(event, "call_id", None)
    raw_args = getattr(item, "arguments", None) or getattr(item, "input", None)

    if name and call_id and call_id not in in_flight:
        kind = "mcp_call" if name in _MCP_TOOL_NAMES else "tool_call"
        if name in {"file_search", "FileSearchTool"}:
            kind = "rag_query"
        in_flight[call_id] = {"name": name, "kind": kind, "started": True}
        await hub.publish(
            kind,
            name=name,
            call_id=call_id,
            arguments=_shorten(_coerce(raw_args)),
        )
        return

    # 2) Tool result. ChatKit's RunItemStreamEvent wraps a ToolCallOutputItem.
    output = getattr(item, "output", None) or getattr(event, "output", None) or getattr(item, "result", None)
    if call_id and call_id in in_flight and output is not None:
        meta = in_flight.pop(call_id)
        result_kind = (
            "rag_result"
            if meta["kind"] == "rag_query"
            else ("mcp_result" if meta["kind"] == "mcp_call" else "tool_result")
        )
        await hub.publish(
            result_kind,
            name=meta["name"],
            call_id=call_id,
            result=_shorten(_coerce(output)),
        )
        return

    # 3) Final assistant message — only emit once we have a non-empty draft.
    if et and "message" in str(et).lower() and getattr(event, "item", None):
        msg_item = event.item
        msg_text = ""
        content = getattr(msg_item, "content", None)
        if isinstance(content, list):
            for c in content:
                t = getattr(c, "text", None)
                if isinstance(t, str):
                    msg_text += t
        if msg_text:
            await hub.publish("agent_message", text=_shorten(msg_text, 600))
