"""ChatKit backend on the Claude Agent SDK — ``AGENT_PROVIDER=claude``.

Feasibility answer made concrete: the ChatKit React UI never talks to a
model, only to ``ChatKitServer.process`` over ``POST /chatkit``, and the
ChatKit server loop persists whatever ``ThreadItemDoneEvent``s the
``respond()`` stream yields. So any backend that can (1) turn thread items
into a model turn and (2) yield well-formed ChatKit events works — the
OpenAI Agents SDK was one such backend, this module is a second one built on
``claude_agent_sdk`` (the same SDK, spawn model, and Bedrock auth path
Source Bridge's lineage agent already uses — see
``bridge/claude_runtime/claude_provider.py``).

Turn model:
- One PERSISTENT Claude CLI subprocess per chat thread (``_ThreadSession``),
  reused across turns: the first message pays the CLI boot cost (~5-8s of
  process spawn + prompt/tool/MCP setup); follow-ups pipe the new prompt
  into the already-warm process via a second ``query()`` on the same
  ``ClaudeSDKClient``, which still holds the conversation in memory — so a
  turn's prompt is just the newest user message, never a re-rendered
  transcript. Sessions are serialized per thread by a lock, reaped after
  ``CLAUDE_CHAT_SESSION_IDLE_SECONDS`` idle (default 900), LRU-capped at
  ``CLAUDE_CHAT_MAX_SESSIONS`` live subprocesses (default 8), and discarded
  outright whenever a turn ends abnormally (timeout cancel, subprocess
  death) — the next turn then boots a fresh client and restores history via
  Claude's own session ``resume`` (the last seen Claude session id). A brand
  new client for a thread with ChatKit history but no resumable Claude
  session (server restart) gets the recent transcript rendered into its
  first prompt once.
- Text streams token-by-token: ``include_partial_messages`` surfaces raw
  Anthropic stream events, which become ChatKit text-delta updates, and
  tool_use starts become tasks on one live "Working…" workflow box (closed
  before the first text renders). The complete ``AssistantMessage`` that
  follows each streamed segment is only a fallback emitter (skipped when its
  text already streamed) plus the Claude-session-id capture point.
- Client tools (canvas/dashboard operations executed by the browser): the
  same proxy contract as the OpenAI path — a tool handler sets
  ``AgentContext.client_tool_call`` and the provider emits one
  ``ClientToolCallItem`` at end of turn; ChatKit then runs it in the browser
  (``onClientTool`` → ``agent-tools.ts``) and posts the output back, which
  arrives as a completed ``client_tool_call`` thread item on the next
  ``respond()`` call and is folded into the next prompt.
- Data tools: the metric MCP server is attached as a plain HTTP MCP server
  (the SDK speaks streamable-HTTP MCP natively), and the Source Bridge
  dataset tools are in-process SDK MCP tools over ``bridge.chat_surface`` —
  identical governance to the OpenAI provider's server-side tools.

Auth matches the bridge provider: the spawned CLI inherits this process's
environment (``CLAUDE_CODE_USE_BEDROCK=1`` + AWS credential chain, or
``ANTHROPIC_API_KEY``). Claude Code's own built-in tools are disabled
(``tools=[]``) — the chat agent gets ONLY the MCP/data/proxy tools defined
here, never shell/file access on this host.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from typing import Any

from chatkit.agents import AgentContext, ClientToolCall
from chatkit.types import (
    AssistantMessageContent,
    AssistantMessageContentPartAdded,
    AssistantMessageContentPartDone,
    AssistantMessageContentPartTextDelta,
    AssistantMessageItem,
    ClientToolCallItem,
    CustomSummary,
    CustomTask,
    ThreadItem,
    ThreadItemAddedEvent,
    ThreadItemDoneEvent,
    ThreadItemUpdatedEvent,
    ThreadStreamEvent,
    Workflow,
    WorkflowItem,
    WorkflowTaskAdded,
)
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SdkMcpTool,
    StreamEvent,
    TextBlock,
    create_sdk_mcp_server,
    tool,
)

from central_reporting_agent.activity import hub
from central_reporting_agent import agent_definition, persona_context
from central_reporting_agent.agent_definition import build_instructions
from central_reporting_agent.framework import registry
from central_reporting_agent.provider import _selected_assistant, assistant_steering
from central_reporting_agent.bridge import chat_surface
from central_reporting_agent.canvas_builder import build_canvas

LOGGER = logging.getLogger(__name__)

_DEFAULT_MODEL = "claude-sonnet-5"
# Agentic-loop segments per turn. 8 (not 12): a chat answer that hasn't
# converged after 8 tool round-trips is burning invisible time — the UI's
# turn timeout will have severed the stream long before a 12-segment turn
# finishes, so everything past it is wasted cost the user experiences as
# endless typing dots.
_DEFAULT_MAX_TURNS = 8
_TRANSCRIPT_FALLBACK_ITEMS = 12
_ROWS_PREVIEW_CAP = 50

# Strong references to fire-and-forget cleanup tasks — asyncio only keeps a
# weak reference to tasks, so an unreferenced disconnect task can be
# garbage-collected before it runs, leaking the CLI subprocess.
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


def _text_result(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "is_error": is_error}


def _json_result(payload: Any) -> dict[str, Any]:
    return _text_result(json.dumps(payload, separators=(",", ":"), default=str))


def _structured(value: Any) -> Any:
    """Parse a JSON-encoded string argument back into its real list/dict.

    Claude routinely passes nested tool arguments (a sections array, a widget
    patch object) as JSON STRINGS over MCP rather than structured values —
    confirmed live: the very first real canvas turn sent ``sections`` as a
    1,430-char string, which ``build_canvas`` silently rendered as an empty
    Card (a bare string matches no section kind), producing a titled-but-empty
    canvas and a crashed browser handler. Every handler below funnels its
    structured-typed arguments through this before use. Non-JSON strings and
    already-structured values pass through untouched."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in "[{":
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                return value
    return value


def _structured_args(args: dict[str, Any] | None) -> dict[str, Any]:
    return {k: _structured(v) for k, v in (args or {}).items()}


def _short_tool_name(name: str) -> str:
    """mcp__takgen__query_bridge_dataset -> query_bridge_dataset."""
    return name.rsplit("__", 1)[-1] if "__" in name else name


# ---------------------------------------------------------------------------
# Client-tool proxies — same browser contract as agent_definition's
# @function_tool proxies, re-expressed as SDK MCP tools. Every handler sets
# context.client_tool_call; the LAST one set in a turn is the one delivered
# (single-call-per-turn is ChatKit's own protocol constraint, same as the
# OpenAI path).
# ---------------------------------------------------------------------------

# name -> (description, input JSON schema). Arguments pass through verbatim
# to the browser tool of the same name (see frontend agent-tools.ts), except
# update_canvas/append_canvas which pre-render widget JSON server-side first.
_CLIENT_TOOL_SPECS: dict[str, tuple[str, dict[str, Any]]] = {
    "inspect_canvas": ("Read the currently open Studio canvas title and content summary.", {}),
    "inspect_workspace": (
        "Read combined workspace state: route, canvas metadata, dashboard/home snapshot.",
        {"includeScreenshot": {"type": "boolean"}},
    ),
    "inspect_dashboard": (
        "Read the live Dashboard mode state (widgets, layout, filters).",
        {"includeScreenshot": {"type": "boolean"}},
    ),
    "discover_metrics": (
        "Which metrics have live data for a site/opu/brand/category scope.",
        {
            "site": {"type": "string"},
            "opu": {"type": "string"},
            "brand": {"type": "string"},
            "category": {"type": "string"},
        },
    ),
    "add_canvas_details": (
        "Append narrative text details to the current Studio canvas.",
        {"markdown": {"type": "string"}, "title": {"type": "string"}},
    ),
    "apply_dashboard_template": (
        "Apply a dashboard template (operational_review/kpi_posture/site_comparison/exception_watchlist). Dashboard mode only.",
        {"template": {"type": "string"}},
    ),
    "create_dashboard": (
        "Replace the active Dashboard mode with named live widgets. Dashboard mode only.",
        {"title": {"type": "string"}, "widgets": {"type": "array"}, "subtitle": {"type": "string"}},
    ),
    "add_widget": (
        "Append one live widget to the current Dashboard mode board (kinds include kpi/trend/table/"
        "dbxChart/dbxTable/bridgeChart/bridgeTable/bridgeCard/note). Dashboard mode only.",
        {
            "kind": {"type": "string"},
            "title": {"type": "string"},
            "metricName": {"type": "string"},
            "schema_name": {"type": "string"},
            "table": {"type": "string"},
            "columns": {"type": "array"},
            "columnLabels": {"type": "object"},
            "chartType": {"type": "string"},
            "groupBy": {"type": "string"},
            "groupByLabel": {"type": "string"},
            "valueExpr": {"type": "string"},
            "valueLabel": {"type": "string"},
            "groupByColumns": {"type": "array"},
            "valueExprs": {"type": "array"},
            "order": {"type": "string"},
            "limit": {"type": "integer"},
            "markdown": {"type": "string"},
            "pos": {"type": "object"},
        },
    ),
    "update_widget": (
        "Patch an existing Dashboard mode widget (target by id/title/kind/selected, supply `patch`). Dashboard mode only.",
        {
            "id": {"type": "string"},
            "title": {"type": "string"},
            "kind": {"type": "string"},
            "selected": {"type": "boolean"},
            "patch": {"type": "object"},
        },
    ),
    "remove_widget": (
        "Remove one Dashboard mode widget by id/title/kind/selected. Dashboard mode only.",
        {
            "id": {"type": "string"},
            "title": {"type": "string"},
            "kind": {"type": "string"},
            "selected": {"type": "boolean"},
        },
    ),
    "summarize_dashboard": (
        "Write a narrative canvas readout of the active dashboard.",
        {"title": {"type": "string"}, "focus": {"type": "string"}},
    ),
    "summarize_widget": (
        "Write a narrative canvas readout of one dashboard widget.",
        {
            "id": {"type": "string"},
            "title": {"type": "string"},
            "kind": {"type": "string"},
            "selected": {"type": "boolean"},
            "noteTitle": {"type": "string"},
        },
    ),
    "promote_canvas_to_dashboard": (
        "Promote the current canvas's visual sections into the active dashboard as live widgets.",
        {"mode": {"type": "string"}, "title": {"type": "string"}, "autoArrange": {"type": "boolean"}},
    ),
    "promote_canvas_section_to_dashboard": (
        "Promote one canvas section into the active dashboard as a live widget.",
        {
            "sectionTitle": {"type": "string"},
            "sectionKind": {"type": "string"},
            "metricName": {"type": "string"},
            "mode": {"type": "string"},
            "title": {"type": "string"},
            "autoArrange": {"type": "boolean"},
        },
    ),
}

_CLIENT_TOOL_ACK = (
    "Dispatched to the browser — it executes after your reply completes and its "
    "result arrives on your NEXT turn. Finish your reply now with a short "
    "message; do not dispatch another browser tool this turn."
)


def _build_tools(get_context: "Callable[[], AgentContext]") -> list[SdkMcpTool[Any]]:
    """Tool closures for one persistent thread session. Tools are registered
    ONCE per CLI subprocess but must write ``client_tool_call`` onto the
    CURRENT turn's AgentContext (a fresh object every respond() call), so
    they take a late-bound accessor rather than capturing a context directly.
    Mirrors bridge/claude_runtime/tools.py's build_tools shape otherwise."""
    tools: list[SdkMcpTool[Any]] = []

    # --- Source Bridge dataset tools (server-side data, via chat_surface) ---

    @tool(
        "list_bridge_datasets",
        "List governed Postgres datasets behind Source Bridge-ingested dashboards (schema+table + which dashboards use them).",
        {},
    )
    async def list_bridge_datasets(_args: dict[str, Any]) -> dict[str, Any]:
        return _json_result(await chat_surface.list_bridge_datasets())

    @tool(
        "describe_bridge_dataset",
        "Real columns (name + data type) of one Source Bridge dataset table.",
        {"schema_name": str, "table": str},
    )
    async def describe_bridge_dataset(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return _json_result(await chat_surface.describe_dataset(args["schema_name"], args["table"]))
        except chat_surface.BridgeChatSurfaceError as error:
            return _text_result(str(error), is_error=True)

    @tool(
        "query_bridge_dataset",
        "Governed fixed-shape read over one Source Bridge dataset: plain columns "
        "(columns), single aggregate (value_expr), grouped chart (group_by + value_expr), "
        "or grouped table (group_by_columns + value_exprs=[{alias, expr}]). Expressions are "
        "single SQL aggregates over real columns; workdays_between(a,b) and "
        "lookup_value(local_key,'schema','table','join_key','target_col') macros allowed. "
        "Row scoping goes in params, NEVER inside FILTER: date windows via date_column + "
        "date_start/date_end (ISO dates); dimension filters via equals=[{column, value, "
        "via?: {schema, table, key, target}, op?: 'null'|'notnull'}] (via = filter through "
        "a dimension table, e.g. brand via ref_batch_dtl_glbl.glbl_brand_nm keyed on batch_num).",
        {
            "schema_name": {"type": "string"},
            "table": {"type": "string"},
            "columns": {"type": "array"},
            "group_by": {"type": "string"},
            "value_expr": {"type": "string"},
            "group_by_columns": {"type": "array"},
            "value_exprs": {"type": "array"},
            "order": {"type": "string"},
            "limit": {"type": "integer"},
            "date_column": {"type": "string"},
            "date_start": {"type": "string"},
            "date_end": {"type": "string"},
            "equals": {"type": "array"},
        },
    )
    async def query_bridge_dataset(args: dict[str, Any]) -> dict[str, Any]:
        args = _structured_args(args)
        try:
            result = await chat_surface.run_dataset_fetch(
                schema_name=args["schema_name"],
                table=args["table"],
                columns=args.get("columns"),
                group_by=args.get("group_by"),
                value_expr=args.get("value_expr"),
                group_by_columns=args.get("group_by_columns"),
                value_exprs=args.get("value_exprs"),
                order=args.get("order"),
                limit=int(args.get("limit") or 50),
                date_column=args.get("date_column"),
                date_start=args.get("date_start"),
                date_end=args.get("date_end"),
                equals=args.get("equals"),
            )
        except chat_surface.BridgeChatSurfaceError as error:
            return _text_result(str(error), is_error=True)
        rows = result.rows[:_ROWS_PREVIEW_CAP]
        payload: dict[str, Any] = {"columns": result.columns, "rows": rows, "row_count": len(result.rows)}
        if len(result.rows) > len(rows):
            payload["truncated_to"] = len(rows)
        return _json_result(payload)

    @tool(
        "query_adherence_pack",
        "Run one curated PO-adherence pack — fixed, client-verified SQL for lateness/on-time "
        "questions that generic bindings CANNOT reproduce (per-batch measuring leg, calendar-day "
        "delivery lateness, workday release lateness, requested-date basis, late tolerance, "
        "pending rows measured as of today). ALWAYS prefer this over composing your own "
        "days-late/on-time aggregate. Packs: md_days_late_chart, md_avg_days_late_card, "
        "md_delivery_matrix, md_delivery_detail, md_on_time_pct_card, md_on_time_trend, "
        "md_on_time_by_plant, md_on_time_by_brand, md_avg_days_late_breakdown (delivery); "
        "ud_days_late_chart, ud_avg_days_late_card, ud_release_matrix, ud_release_detail, "
        "ud_avg_days_late_breakdown (QA release); fg_urgent_markets_summary, "
        "fg_urgent_markets_breakdown (Urgent markets card and drill-down); pred_signals (PRED "
        "Signals view), pred_signals_sdn_gaps (urgent units without an SDN/WL link), "
        "pred_signals_sdn_weekly (weekly SDN/WL coverage, one flat row per ISO week; pass "
        "date_start/date_end). basis: 'orig'|'upd'; tolerance: 0-30; "
        "filters: same equals shape as query_bridge_dataset; date_start/date_end: YYYY-MM-DD.",
        {
            "pack": {"type": "string"},
            "basis": {"type": "string"},
            "tolerance": {"type": "integer"},
            "filters": {"type": "array"},
            "date_start": {"type": "string"},
            "date_end": {"type": "string"},
        },
    )
    async def query_adherence_pack(args: dict[str, Any]) -> dict[str, Any]:
        from central_reporting_agent.bridge.canvas import adherence_packs
        from central_reporting_core.po_adherence_packs import with_date_range

        args = _structured_args(args)
        try:
            flt = adherence_packs.parse_pack_filters(args.get("filters"))
            date_start = args.get("date_start")
            date_end = args.get("date_end")
            if date_start or date_end:
                flt = with_date_range(flt, str(date_start) if date_start else None, str(date_end) if date_end else None)
            payload = await adherence_packs.run_pack_cached(
                str(args.get("pack") or ""),
                basis=str(args.get("basis") or "orig"),
                tolerance=int(args.get("tolerance") or 0),
                filters=flt,
            )
        except (adherence_packs.UnknownPackError, RuntimeError, ValueError) as error:
            return _text_result(str(error), is_error=True)
        rows = (payload.get("rows") or [])[:_ROWS_PREVIEW_CAP]
        result: dict[str, Any] = {
            "columns": payload.get("columns") or [],
            "rows": rows,
            "row_count": len(payload.get("rows") or []),
        }
        if len(payload.get("rows") or []) > len(rows):
            result["truncated_to"] = len(rows)
        return _json_result(result)

    tools.extend([list_bridge_datasets, describe_bridge_dataset, query_bridge_dataset, query_adherence_pack])

    # --- Canvas builder proxies (server pre-renders the widget JSON) ---

    @tool(
        "update_canvas",
        "Replace the Studio canvas with typed sections (note/kpi/gauge/trend/multiTrend/sparkline/"
        "compare/heatmap/metrics/entities/dbxChart/dbxTable/bridgeChart/bridgeTable/bridgeCard). "
        "bridge* sections read Source Bridge datasets: bridgeChart={kind, schema_name, table, "
        "chartType(line|bar|column|area|pie), groupBy, valueExpr}; bridgeTable={kind, schema_name, "
        "table, columns OR groupByColumns+valueExprs, columnLabels?}; bridgeCard={kind, schema_name, "
        "table, valueExpr}. Same validated aggregate rules as query_bridge_dataset. "
        "Ends your browser-tool budget for this turn.",
        {
            "sections": {"type": "array"},
            "title": {"type": "string"},
            "target": {"type": "string"},
            "replaceNotes": {"type": "boolean"},
        },
    )
    async def update_canvas(args: dict[str, Any]) -> dict[str, Any]:
        args = _structured_args(args)
        sections = args.get("sections") or []
        widget = await build_canvas(sections)
        arguments: dict[str, Any] = {"widget": widget, "sections": sections}
        for key in ("title", "target"):
            if args.get(key) is not None:
                arguments[key] = args[key]
        if args.get("replaceNotes"):
            arguments["replaceNotes"] = True
        context = get_context()
        thread_id = getattr(getattr(context, "thread", None), "id", None)
        if thread_id:
            arguments["thread_id"] = thread_id
        context.client_tool_call = ClientToolCall(name="update_canvas", arguments=arguments)
        return _text_result(f"Canvas update {_CLIENT_TOOL_ACK}")

    @tool(
        "append_canvas",
        "Append more typed sections to the existing Studio canvas (same section spec as update_canvas).",
        {"sections": {"type": "array"}},
    )
    async def append_canvas(args: dict[str, Any]) -> dict[str, Any]:
        args = _structured_args(args)
        sections = args.get("sections") or []
        widget = await build_canvas(sections)
        get_context().client_tool_call = ClientToolCall(
            name="append_canvas", arguments={"widget": widget, "sections": sections}
        )
        return _text_result(f"Canvas append {_CLIENT_TOOL_ACK}")

    tools.extend([update_canvas, append_canvas])

    # --- Persona onboarding tools (same impls as the OpenAI provider) ---

    def _owner() -> str | None:
        request_context = getattr(get_context(), "request_context", None) or {}
        owner = request_context.get("x-takgen-user")
        return str(owner) if owner else None

    @tool(
        "save_persona_fields",
        agent_definition._PERSONA_FIELDS_DESCRIPTION,
        {"fields_json": str},
    )
    async def save_persona_fields(args: dict[str, Any]) -> dict[str, Any]:
        result = await agent_definition.save_persona_fields_impl(
            _owner(), str(_structured_args(args).get("fields_json") or "")
        )
        return _text_result(result)

    @tool(
        "complete_onboarding",
        "Finish the persona onboarding interview for the CURRENT user: marks them "
        "onboarded so the homepage and chat start personalizing. Call once, after "
        "the final save_persona_fields.",
        {},
    )
    async def complete_onboarding(_args: dict[str, Any]) -> dict[str, Any]:
        return _text_result(await agent_definition.complete_onboarding_impl(_owner()))

    @tool(
        "get_my_persona",
        "The CURRENT user's stored persona (declared answers + derived usage "
        "patterns) — call when they ask what you know about them, or before "
        "correcting a field.",
        {},
    )
    async def get_my_persona(_args: dict[str, Any]) -> dict[str, Any]:
        return _text_result(await agent_definition.get_my_persona_impl(_owner()))

    tools.extend([save_persona_fields, complete_onboarding, get_my_persona])

    # --- BYOP (Source Bridge) session tools (same impls as OpenAI provider) ---

    def _thread_id() -> str | None:
        thread = getattr(get_context(), "thread", None)
        thread_id = getattr(thread, "id", None)
        return str(thread_id) if thread_id else None

    @tool(
        "start_byop_session",
        "Start migrating an attached PowerBI report (.pbix/.dax): background lineage "
        "trace mapping report tables to real Postgres sources. attachment_id comes "
        "from the [User attached file …] stub. Optional context_attachment_ids and notes.",
        {"attachment_id": str, "context_attachment_ids": {"type": "array"}, "notes": {"type": "array"}},
    )
    async def start_byop_session(args: dict[str, Any]) -> dict[str, Any]:
        args = _structured_args(args)
        return _text_result(
            await agent_definition.start_byop_session_impl(
                _owner(),
                _thread_id(),
                str(args.get("attachment_id") or ""),
                args.get("context_attachment_ids"),
                args.get("notes"),
            )
        )

    @tool(
        "byop_session_status",
        "Status of the user's report-migration (BYOP) session: phase, coverage, open "
        "questions, pending candidates, dashboard id once ingested. Omit session_id for latest.",
        {"session_id": str},
    )
    async def byop_session_status(args: dict[str, Any]) -> dict[str, Any]:
        return _text_result(
            await agent_definition.byop_session_status_impl(_owner(), _structured_args(args).get("session_id"))
        )

    @tool(
        "answer_byop_question",
        "Record the user's answer to one of the migration agent's open questions — tracing resumes with it.",
        {"question_id": str, "answer": str, "session_id": str},
    )
    async def answer_byop_question(args: dict[str, Any]) -> dict[str, Any]:
        args = _structured_args(args)
        return _text_result(
            await agent_definition.answer_byop_question_impl(
                _owner(),
                str(args.get("question_id") or ""),
                str(args.get("answer") or ""),
                args.get("session_id"),
            )
        )

    @tool(
        "search_byop_tables",
        "Typo-tolerant search over governed Postgres tables/columns while resolving a "
        "migration mapping — read-only; confirm via resolve_byop_mapping.",
        {"query": str, "session_id": str},
    )
    async def search_byop_tables(args: dict[str, Any]) -> dict[str, Any]:
        args = _structured_args(args)
        return _text_result(
            await agent_definition.search_byop_tables_impl(
                _owner(), str(args.get("query") or ""), args.get("session_id")
            )
        )

    @tool(
        "resolve_byop_mapping",
        "Confirm which real Postgres table (schema+table, optional column) a report field "
        "maps to — only after the user clearly chose. Tracing resumes with it.",
        {
            "field_id": str,
            "resolved_schema": str,
            "resolved_table": str,
            "resolved_column": str,
            "candidate_id": str,
            "session_id": str,
        },
    )
    async def resolve_byop_mapping(args: dict[str, Any]) -> dict[str, Any]:
        args = _structured_args(args)
        return _text_result(
            await agent_definition.resolve_byop_mapping_impl(
                _owner(),
                str(args.get("field_id") or ""),
                str(args.get("resolved_schema") or ""),
                str(args.get("resolved_table") or ""),
                args.get("resolved_column"),
                args.get("candidate_id"),
                args.get("session_id"),
            )
        )

    @tool(
        "add_byop_note",
        "Attach a free-text context note to the active migration session — the tracing "
        "agent consults it on its next turn.",
        {"text": str, "session_id": str},
    )
    async def add_byop_note(args: dict[str, Any]) -> dict[str, Any]:
        args = _structured_args(args)
        return _text_result(
            await agent_definition.add_byop_note_impl(_owner(), str(args.get("text") or ""), args.get("session_id"))
        )

    @tool(
        "ingest_byop_session",
        "Finalize a fully-resolved migration session as a live governed dashboard "
        "(status 'resolved' only — check byop_session_status first).",
        {"session_id": str},
    )
    async def ingest_byop_session(args: dict[str, Any]) -> dict[str, Any]:
        return _text_result(
            await agent_definition.ingest_byop_session_impl(_owner(), _structured_args(args).get("session_id"))
        )

    @tool(
        "retry_byop_session",
        "Retry a failed migration trace turn (status 'failed' only).",
        {"session_id": str},
    )
    async def retry_byop_session(args: dict[str, Any]) -> dict[str, Any]:
        return _text_result(
            await agent_definition.retry_byop_session_impl(_owner(), _structured_args(args).get("session_id"))
        )

    tools.extend(
        [
            start_byop_session,
            byop_session_status,
            answer_byop_question,
            search_byop_tables,
            resolve_byop_mapping,
            add_byop_note,
            ingest_byop_session,
            retry_byop_session,
        ]
    )

    # --- Pass-through client-tool proxies ---

    def _make_proxy(proxy_name: str, description: str, schema: dict[str, Any]) -> SdkMcpTool[Any]:
        @tool(proxy_name, f"{description} {_CLIENT_TOOL_ACK}", schema)
        async def _proxy(args: dict[str, Any]) -> dict[str, Any]:
            # Drop empty strings, not just None: Claude fills unused optional
            # params with "" — confirmed live, an add_widget call with
            # limit=""/order="" produced a stored widget whose every fetch
            # 422'd (int validation) and rendered as NO DATA.
            arguments = {k: v for k, v in _structured_args(args).items() if v is not None and v != ""}
            get_context().client_tool_call = ClientToolCall(name=proxy_name, arguments=arguments)
            return _text_result(f"{proxy_name} {_CLIENT_TOOL_ACK}")

        return _proxy

    tools.extend(_make_proxy(name, desc, schema) for name, (desc, schema) in _CLIENT_TOOL_SPECS.items())
    return tools


def _latest_user_prompt(thread_items: list[ThreadItem]) -> str:
    """The newest user message text plus any completed client-tool outputs
    that arrived after it — what the resumed Claude session hasn't seen yet."""
    parts: list[str] = []
    last_user_index = -1
    for i, item in enumerate(thread_items):
        if getattr(item, "type", None) == "user_message":
            last_user_index = i
    if last_user_index >= 0:
        content = getattr(thread_items[last_user_index], "content", None) or []
        texts = [getattr(c, "text", None) for c in content if getattr(c, "text", None)]
        if texts:
            parts.append(" ".join(texts))
        # Attachments become text stubs (name/id + what to do with the file),
        # same contract as the OpenAI path's TakGenItemConverter.
        for attachment in getattr(thread_items[last_user_index], "attachments", None) or []:
            from central_reporting_agent.chat_attachments import describe_for_model

            parts.append(describe_for_model(attachment))
    for item in thread_items[last_user_index + 1 :]:
        if getattr(item, "type", None) == "client_tool_call" and getattr(item, "status", None) == "completed":
            output = getattr(item, "output", None)
            parts.append(
                f"[Browser tool `{getattr(item, 'name', '?')}` completed. Result: "
                f"{json.dumps(output, separators=(',', ':'), default=str)[:2000]}]"
            )
    return "\n\n".join(parts).strip()


def _transcript_fallback(thread_items: list[ThreadItem]) -> str:
    """Rendered recent history for a thread with no live Claude session
    (process restart) — one-time context so resume can take over after."""
    lines: list[str] = []
    for item in thread_items[-_TRANSCRIPT_FALLBACK_ITEMS:]:
        item_type = getattr(item, "type", None)
        if item_type in ("user_message", "assistant_message"):
            content = getattr(item, "content", None) or []
            text = " ".join(t for t in (getattr(c, "text", None) for c in content) if t)
            if text:
                role = "User" if item_type == "user_message" else "Assistant"
                lines.append(f"{role}: {text}")
    return "\n".join(lines)


class _ThreadSession:
    """One chat thread's persistent Claude CLI subprocess plus turn state.

    ``lock`` serializes turns (one in-flight query per subprocess);
    ``context`` is the CURRENT turn's AgentContext, rebound per respond()
    call so the once-registered tools always write ``client_tool_call`` onto
    the right turn (see ``_build_tools``)."""

    def __init__(self) -> None:
        self.client: ClaudeSDKClient | None = None
        self.lock = asyncio.Lock()
        self.context: AgentContext | None = None
        self.last_used = time.monotonic()
        # Which assistant persona this thread was last steered toward —
        # steering text is re-injected only when the selection changes.
        self.steered_assistant: str | None = None


class ClaudeChatProvider:
    """AgentProvider implementation on claude-agent-sdk — see module docstring."""

    def __init__(self) -> None:
        self._instructions: str | None = None
        # thread id -> Claude session id, for native session resume when a
        # fresh subprocess must restore a discarded/evicted conversation.
        self._claude_sessions: dict[str, str] = {}
        # thread id -> persistent CLI subprocess wrapper. Never removed (the
        # per-thread lock/session-id bookkeeping is tiny); only the CLIENT
        # inside is discarded/evicted.
        self._thread_sessions: dict[str, _ThreadSession] = {}
        self._reaper_task: asyncio.Task[None] | None = None
        self._mcp_servers: list[Any] = []

    @property
    def mcp_servers(self) -> list[Any]:
        return self._mcp_servers

    async def connect(self) -> None:
        self._instructions = await build_instructions()
        # App-managed domain MCP connections are still held here even though
        # the Claude SDK never touches them (each turn attaches them by URL
        # itself, inside the CLI subprocess): main.py's REST surface
        # (/api/summary, /api/entities, /api/metrics, ...) reads the chat
        # server's ``_mcp_servers`` to call domain tools directly, whatever
        # the chat provider is. Verified live — without this, the Home page's
        # warehouse summary 500s ("The metric MCP server is unavailable")
        # the moment AGENT_PROVIDER=claude is enabled.
        from central_reporting_agent.agent_definition import build_domain_mcp_servers

        connected: list[Any] = []
        for server in build_domain_mcp_servers():
            try:
                await server.connect()
            except Exception as error:
                LOGGER.warning("MCP server %s is unavailable; REST endpoints using it will 500: %s", server.name, error)
                await server.cleanup()
            else:
                connected.append(server)
        self._mcp_servers = connected
        if self._reaper_task is None:
            self._reaper_task = asyncio.create_task(self._reap_idle_clients(), name="claude-chat-session-reaper")

    async def close(self) -> None:
        if self._reaper_task is not None:
            self._reaper_task.cancel()
            self._reaper_task = None
        for thread_id, session in list(self._thread_sessions.items()):
            await self._discard_client(session, thread_id, reason="shutdown")
        for server in self._mcp_servers:
            await server.cleanup()

    # -- persistent subprocess lifecycle ------------------------------------

    async def _ensure_client(self, session: _ThreadSession, *, thread_id: str) -> ClaudeSDKClient:
        """The thread's live CLI subprocess, booting one only when absent —
        this reuse is the whole latency point of the persistent model."""
        if session.client is not None:
            return session.client
        await self._evict_lru_client(exclude_thread_id=thread_id)

        def _current_context() -> AgentContext:
            if session.context is None:
                raise RuntimeError("tool called outside an active chat turn")
            return session.context

        options = self._options(_current_context, resume=self._claude_sessions.get(thread_id))
        client = ClaudeSDKClient(options=options)
        await client.connect()
        session.client = client
        LOGGER.info("claude chat: booted persistent client for thread %s", thread_id)
        return client

    async def _discard_client(self, session: _ThreadSession, thread_id: str, *, reason: str) -> None:
        """Drop a thread's subprocess (abnormal turn end, idle reap, LRU
        eviction, shutdown). The NEXT turn boots a fresh one and restores
        conversation state via ``resume`` — never reuse a client whose
        response stream ended abnormally; its wire state is unknown."""
        client, session.client = session.client, None
        if client is None:
            return
        await self._disconnect_client(client, thread_id, reason=reason)

    async def _disconnect_client(self, client: ClaudeSDKClient, thread_id: str, *, reason: str) -> None:
        """Bounded disconnect — a hung disconnect must not leak the CLI
        subprocess forever (confirmed live: two orphaned CLI processes kept
        burning tokens for minutes after their turns had ended)."""
        LOGGER.info("claude chat: discarding client for thread %s (%s)", thread_id, reason)
        try:
            await asyncio.wait_for(client.disconnect(), timeout=10)
        except Exception as error:
            LOGGER.warning("claude chat: disconnect for thread %s failed: %s", thread_id, error)

    async def _evict_lru_client(self, *, exclude_thread_id: str) -> None:
        max_sessions = max(1, int(os.getenv("CLAUDE_CHAT_MAX_SESSIONS", "8")))
        live = [
            (thread_id, session)
            for thread_id, session in self._thread_sessions.items()
            if session.client is not None and thread_id != exclude_thread_id and not session.lock.locked()
        ]
        while len(live) >= max_sessions:
            live.sort(key=lambda pair: pair[1].last_used)
            thread_id, session = live.pop(0)
            await self._discard_client(session, thread_id, reason="lru-evicted")

    async def _reap_idle_clients(self) -> None:
        idle_seconds = max(60.0, float(os.getenv("CLAUDE_CHAT_SESSION_IDLE_SECONDS", "900")))
        while True:
            await asyncio.sleep(60)
            now = time.monotonic()
            for thread_id, session in list(self._thread_sessions.items()):
                if session.client is not None and not session.lock.locked() and now - session.last_used > idle_seconds:
                    await self._discard_client(session, thread_id, reason="idle")

    def _options(self, get_context: Callable[[], AgentContext], *, resume: str | None) -> ClaudeAgentOptions:
        turn_tools = _build_tools(get_context)
        server = create_sdk_mcp_server(name="takgen", tools=turn_tools)
        mcp_servers: dict[str, Any] = {"takgen": server}
        for domain, endpoint in registry.mcp_endpoints():
            entry: dict[str, Any] = {"type": "http", "url": endpoint.url()}
            headers = endpoint.headers()
            if headers:
                entry["headers"] = headers
            mcp_servers[domain.id] = entry
        return ClaudeAgentOptions(
            system_prompt=self._instructions or "",
            mcp_servers=mcp_servers,
            # tools=[] disables Claude Code's built-ins (Bash/Read/Write/...)
            # — the ONLY callable tools are the MCP tools above. Without this,
            # bypassPermissions would allow shell/file access on this host.
            # Same reasoning as bridge/claude_runtime/claude_provider.py.
            tools=[],
            resume=resume,
            model=os.getenv("CLAUDE_CHAT_MODEL") or _DEFAULT_MODEL,
            max_turns=int(os.getenv("CLAUDE_CHAT_MAX_TURNS", str(_DEFAULT_MAX_TURNS))),
            effort=(os.getenv("CLAUDE_CHAT_EFFORT") or "low"),  # type: ignore[arg-type]
            # Adaptive thinking + in-process SDK MCP tools mis-round-trips on
            # claude-agent-sdk 0.2.118 — same documented workaround as the
            # bridge provider.
            thinking={"type": "disabled"},
            # Raw Anthropic stream events (content_block_start/delta/stop)
            # arrive as StreamEvent messages — what makes token-level text
            # streaming and live tool-progress possible at all; without this
            # the UI shows only typing dots until each full assistant
            # message completes.
            include_partial_messages=True,
            permission_mode="bypassPermissions",
            cwd=None,
        )

    async def run_streamed(
        self, thread_items: list[ThreadItem], context: AgentContext
    ) -> AsyncIterator[ThreadStreamEvent]:
        if self._instructions is None:
            raise RuntimeError("Agent provider has not been connected")
        thread = context.thread
        session = self._thread_sessions.setdefault(thread.id, _ThreadSession())
        async with session.lock:
            session.context = context
            session.last_used = time.monotonic()
            try:
                async for event in self._run_turn(session, thread_items, context):
                    yield event
            except GeneratorExit:
                # Thrown at a yield point when the consumer closes the stream
                # (chat_server's turn timeout). The client's response stream
                # is half-consumed — unusable. Detach it from the session
                # SYNCHRONOUSLY (so a retry turn arriving before the async
                # disconnect finishes can never reuse the poisoned client —
                # confirmed live: reuse left the retry waiting forever on a
                # dead stream, rendering as endless typing dots), then kill
                # the subprocess in a background task we keep a reference to
                # (a bare fire-and-forget task can be GC'd mid-flight and
                # leak the CLI process — also confirmed live, twice).
                client, session.client = session.client, None
                if client is not None:
                    task = asyncio.get_running_loop().create_task(
                        self._disconnect_client(client, thread.id, reason="stream-closed")
                    )
                    _BACKGROUND_TASKS.add(task)
                    task.add_done_callback(_BACKGROUND_TASKS.discard)
                raise
            except BaseException:
                await self._discard_client(session, thread.id, reason="turn-error")
                raise
            finally:
                session.last_used = time.monotonic()
                session.context = None

    async def _run_turn(
        self, session: _ThreadSession, thread_items: list[ThreadItem], context: AgentContext
    ) -> AsyncIterator[ThreadStreamEvent]:
        thread = context.thread
        resume = self._claude_sessions.get(thread.id)

        prompt = _latest_user_prompt(thread_items)
        if not resume:
            transcript = _transcript_fallback(thread_items[:-1] if thread_items else [])
            if transcript:
                prompt = f"Recent conversation so far:\n{transcript}\n\nNewest message:\n{prompt}"
        if not prompt:
            prompt = "(The user sent an empty message — ask what they need.)"

        # Per-user/persona context rides the turn prompt (the system prompt is
        # built once at connect() and shared by every thread). Assistant
        # steering re-injects only when the composer selection changes;
        # persona only on a fresh subprocess (the resumed session already
        # has it in history).
        prefix_parts: list[str] = []
        assistant_id = _selected_assistant(thread_items) or ""
        steer = assistant_steering(assistant_id)
        if steer and session.steered_assistant != assistant_id:
            prefix_parts.append(f"[Assistant steering: {steer}]")
            session.steered_assistant = assistant_id
        if not resume:
            owner = (getattr(context, "request_context", None) or {}).get("x-takgen-user")
            persona_line = await persona_context.persona_system_line(owner)
            if persona_line:
                prefix_parts.append(f"[{persona_line}]")
        if prefix_parts:
            prompt = "\n".join(prefix_parts) + "\n\n" + prompt

        client = await self._ensure_client(session, thread_id=thread.id)
        turn_started = time.monotonic()
        emitted_any_text = False

        # Token-level streaming state. Raw Anthropic stream events
        # (StreamEvent, enabled via include_partial_messages) drive the live
        # UI: text deltas become AssistantMessageContentPartTextDelta updates
        # and tool_use starts become tasks on one "Working…" workflow box —
        # the same progressive rendering the OpenAI Agents path gets from
        # stream_agent_response. The complete AssistantMessage that follows
        # each streamed segment is then only used for session capture and as
        # a FALLBACK emitter (older CLI versions may not emit partials);
        # `streamed_texts` is how we avoid emitting the same text twice.
        stream_item: AssistantMessageItem | None = None
        stream_text = ""
        streamed_texts: list[str] = []
        workflow_item: WorkflowItem | None = None

        def _open_workflow() -> WorkflowItem:
            return WorkflowItem(
                id=self._item_id(context, "workflow"),
                thread_id=thread.id,
                created_at=datetime.now(timezone.utc),
                workflow=Workflow(type="custom", tasks=[], summary=CustomSummary(title="Working…"), expanded=True),
            )

        def _close_workflow(item: WorkflowItem) -> ThreadItemDoneEvent:
            item.workflow.summary = CustomSummary(
                title=f"Worked for {int(time.monotonic() - turn_started)}s · {len(item.workflow.tasks)} tool call(s)"
            )
            item.workflow.expanded = False
            return ThreadItemDoneEvent(item=item)

        await client.query(prompt)
        async for message in client.receive_response():
            if isinstance(message, StreamEvent):
                session_id = getattr(message, "session_id", None)
                if session_id:
                    self._claude_sessions[thread.id] = session_id
                event = message.event or {}
                event_type = event.get("type")
                if event_type == "content_block_start":
                    block = event.get("content_block") or {}
                    if block.get("type") == "tool_use":
                        tool_name = _short_tool_name(str(block.get("name") or "?"))
                        # Bind the narrowed value: the checker cannot prove
                        # workflow_item is non-None after the branch, because
                        # it is set back to None elsewhere in this loop.
                        current_workflow = workflow_item or _open_workflow()
                        if workflow_item is None:
                            workflow_item = current_workflow
                            yield ThreadItemAddedEvent(item=current_workflow)
                        task = CustomTask(title=tool_name, icon="bolt", status_indicator="loading")
                        current_workflow.workflow.tasks.append(task)
                        yield ThreadItemUpdatedEvent(
                            item_id=current_workflow.id,
                            update=WorkflowTaskAdded(task=task, task_index=len(current_workflow.workflow.tasks) - 1),
                        )
                        await hub.publish("tool_call", name=tool_name, call_id=block.get("id"), thread_id=thread.id)
                elif event_type == "content_block_delta":
                    delta = event.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        if workflow_item is not None:
                            yield _close_workflow(workflow_item)
                            workflow_item = None
                        # Same narrowing problem as workflow_item above.
                        if stream_item is None:
                            current_message = AssistantMessageItem(
                                id=self._item_id(context, "message"),
                                thread_id=thread.id,
                                created_at=datetime.now(timezone.utc),
                                content=[],
                            )
                            stream_item = current_message
                            stream_text = ""
                            yield ThreadItemAddedEvent(item=current_message)
                            yield ThreadItemUpdatedEvent(
                                item_id=current_message.id,
                                update=AssistantMessageContentPartAdded(
                                    content_index=0, content=AssistantMessageContent(text="")
                                ),
                            )
                        else:
                            current_message = stream_item
                        stream_text += delta["text"]
                        yield ThreadItemUpdatedEvent(
                            item_id=current_message.id,
                            update=AssistantMessageContentPartTextDelta(content_index=0, delta=delta["text"]),
                        )
                elif event_type == "content_block_stop" and stream_item is not None:
                    stream_item.content = [AssistantMessageContent(text=stream_text)]
                    yield ThreadItemUpdatedEvent(
                        item_id=stream_item.id,
                        update=AssistantMessageContentPartDone(
                            content_index=0, content=AssistantMessageContent(text=stream_text)
                        ),
                    )
                    yield ThreadItemDoneEvent(item=stream_item)
                    if stream_text.strip():
                        streamed_texts.append(stream_text.strip())
                        emitted_any_text = True
                    stream_item = None
                    stream_text = ""
            elif isinstance(message, AssistantMessage):
                session_id = getattr(message, "session_id", None)
                if session_id:
                    self._claude_sessions[thread.id] = session_id
                text = "".join(b.text for b in message.content if isinstance(b, TextBlock)).strip()
                # Fallback only — with partial messages on, this text was
                # already streamed above and must not repeat. Checked against
                # the IN-FLIGHT stream text too, not just closed blocks:
                # confirmed live, the complete AssistantMessage can arrive
                # BEFORE its own content_block_stop event, and comparing only
                # closed blocks emitted every reply twice.
                if text and text not in streamed_texts and text != stream_text.strip():
                    emitted_any_text = True
                    item = AssistantMessageItem(
                        id=self._item_id(context, "message"),
                        thread_id=thread.id,
                        created_at=datetime.now(timezone.utc),
                        content=[AssistantMessageContent(text=text)],
                    )
                    yield ThreadItemAddedEvent(item=item)
                    yield ThreadItemDoneEvent(item=item)
            elif isinstance(message, ResultMessage):
                if getattr(message, "is_error", False):
                    LOGGER.warning(
                        "claude chat turn error on thread %s: %s", thread.id, getattr(message, "result", None)
                    )
                    if not emitted_any_text:
                        item = AssistantMessageItem(
                            id=self._item_id(context, "message"),
                            thread_id=thread.id,
                            created_at=datetime.now(timezone.utc),
                            content=[
                                AssistantMessageContent(text="Something went wrong while answering — please retry.")
                            ],
                        )
                        yield ThreadItemAddedEvent(item=item)
                        yield ThreadItemDoneEvent(item=item)
                LOGGER.info(
                    "claude chat turn done: thread=%s duration=%.1fs cost_usd=%s",
                    thread.id,
                    time.monotonic() - turn_started,
                    getattr(message, "total_cost_usd", None),
                )

        # Close any dangling stream state — a turn cut off mid-block must not
        # leave a permanently-loading item in the UI.
        if stream_item is not None:
            stream_item.content = [AssistantMessageContent(text=stream_text)]
            yield ThreadItemDoneEvent(item=stream_item)
        if workflow_item is not None:
            yield _close_workflow(workflow_item)

        if context.client_tool_call:
            yield ThreadItemDoneEvent(
                item=ClientToolCallItem(
                    id=self._item_id(context, "tool_call"),
                    thread_id=thread.id,
                    created_at=datetime.now(timezone.utc),
                    name=context.client_tool_call.name,
                    arguments=context.client_tool_call.arguments,
                    call_id=self._item_id(context, "tool_call"),
                ),
            )

    @staticmethod
    def _item_id(context: AgentContext, item_type: str) -> str:
        return context.store.generate_item_id(item_type, context.thread, context.request_context)

    async def diagnose_dashboard_readiness(self, report: dict[str, Any]) -> str:
        """Tool-free one-shot readiness diagnosis, mirroring the OpenAI
        provider's bounded sibling agent."""
        from claude_agent_sdk import query as claude_query

        options = ClaudeAgentOptions(
            system_prompt=(
                "You are the Central Reporting Dashboard Readiness Agent. You receive a "
                "deterministic daily preflight report for saved live canvases and dashboards. "
                "Explain only what that report proves: which bindings have no data or errors, "
                "likely next checks, and whether users should rely on the dashboard. Do not "
                "call tools or invent root causes. Be concise: one short summary plus at most "
                "three operational next steps."
            ),
            tools=[],
            model=os.getenv("CLAUDE_CHAT_MODEL") or _DEFAULT_MODEL,
            max_turns=1,
            effort="low",  # type: ignore[arg-type]
            thinking={"type": "disabled"},
            permission_mode="bypassPermissions",
            cwd=None,
        )
        parts: list[str] = []
        async for message in claude_query(
            prompt="Daily readiness preflight evidence:\n" + json.dumps(report, separators=(",", ":"), sort_keys=True),
            options=options,
        ):
            if isinstance(message, AssistantMessage):
                parts.extend(b.text for b in message.content if isinstance(b, TextBlock))
        output = "\n".join(parts).strip()
        return output[:2_000] or "No readiness diagnosis was returned."
