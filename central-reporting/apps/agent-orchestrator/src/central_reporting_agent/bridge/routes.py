"""Source Bridge routes — self-service PowerBI ingestion with agent-traced
Postgres lineage, mounted onto the shared agent-orchestrator FastAPI app.

Exposes:
  * POST /api/bridge/uploads                                  → upload a .pbix/.dax file (optionally with
      supplementary context documents — Excel/Word/Markdown/PDF/text), starts tracing
  * GET  /api/bridge/sessions/{id}/context-docs                → supplementary documents/notes attached so far
  * POST /api/bridge/sessions/{id}/context-docs                 → attach a supplementary document (file) the
      agent can consult, at any point in an active session — not just at upload time
  * POST /api/bridge/sessions/{id}/notes                        → add a free-text note the agent can consult,
      at any point in an active session — not just at upload time
  * GET  /api/bridge/sessions[, /{id}]                        → session status/list
  * DELETE /api/bridge/sessions/{id}                           → delete a session and its cascaded state
  * GET  /api/bridge/sessions/{id}/stream                     → SSE progress/HITL events
  * GET  /api/bridge/sessions/{id}/candidates                 → proposed lineage candidates
  * GET  /api/bridge/sessions/{id}/questions                  → open/answered agent questions
  * GET  /api/bridge/sessions/{id}/coverage                    → confirmed/needs-input/not-reached field congruency
  * GET  /api/bridge/sessions/{id}/layout                      → parsed original-report wireframe (pages/visuals),
                                                                  each visual annotated with live mapped-status
  * POST /api/bridge/sessions/{id}/questions/{qid}/answer      → answer a free-text question
  * POST /api/bridge/sessions/{id}/mappings/{field_id}/search  → typo-tolerant table/column search
  * POST /api/bridge/sessions/{id}/mappings/{field_id}/resolve → confirm/override a mapping
  * POST /api/bridge/sessions/{id}/mappings/{field_id}/measures/{name}/resolve → approve a proposed
      DAX-measure column + SQL aggregate translation (column-level lineage, see ADR-0006's follow-up)
  * POST /api/bridge/sessions/{id}/mappings/{field_id}/measures/{name}/reject  → reject one, permanently
      for this session — the ingested dashboard shows a table for that value instead of a chart
  * POST /api/bridge/sessions/{id}/ingest                      → finalize as a saved dashboard
  * POST /api/bridge/dashboards/fetch                          → live re-fetch for one ingested
      bridgeTable/bridgeChart/bridgeCard widget's stored binding (not session-scoped — an ingested
      dashboard outlives the session that built it)

This route group's own ``activity_registry`` (per-session SSE hub) and Entra
identity resolution stay independent of the main chat agent's global
``activity.hub`` — see ``docs/adr/0005-...md`` for why. Auth, CORS, and
``/api/health`` are handled once by the shared app in ``main.py``; this
router owns only the bridge-specific surface.
"""

from __future__ import annotations

import asyncio
from datetime import date
from collections.abc import Awaitable
from typing import TypeVar
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from central_reporting_core.auth import request_identity
from central_reporting_core.po_adherence_packs import with_date_range
from central_reporting_core.pg_bridge_connector import introspection, scope

from central_reporting_agent.bridge import (
    chat_session_surface,
    chat_surface,
    filter_options,
    mappings,
    orchestrator,
    po_adherence_tools,
    questions,
    sessions,
    uploads,
)
from central_reporting_agent.bridge.canvas import adherence_packs
from central_reporting_agent.bridge.activity import registry as activity_registry

router = APIRouter()

_CONTEXT_DOC_FIELDS = (
    "id",
    "session_id",
    "original_filename",
    "file_kind",
    "extracted_text",
    "extraction_error",
    "created_at",
)


def _owner(request: Request) -> str:
    # Entra username (UPN/email), not oid — see ADR-0008.
    return request_identity(request).username


def _public_context_doc(doc: dict[str, Any]) -> dict[str, Any]:
    return {k: doc[k] for k in _CONTEXT_DOC_FIELDS}


@router.post("/api/bridge/uploads")
async def upload_report(
    request: Request,
    file: UploadFile,
    context_files: list[UploadFile] = File(default=[]),
    context_notes: list[str] = Form(default=[]),
) -> dict[str, Any]:
    owner_id = _owner(request)
    content = await file.read()
    doc_pairs: list[tuple[str, bytes]] = []
    for context_file in context_files:
        if context_file.filename:
            doc_pairs.append((context_file.filename, await context_file.read()))
    try:
        return await chat_session_surface.start_session_from_bytes(
            owner_id,
            filename=file.filename or "",
            content=content,
            context_files=doc_pairs,
            notes=context_notes,
        )
    except uploads.UploadRejected as error:
        raise HTTPException(400, str(error)) from error


@router.get("/api/bridge/sessions/{session_id}/context-docs")
async def list_context_docs(request: Request, session_id: str) -> list[dict[str, Any]]:
    owner_id = _owner(request)
    if await sessions.get_session(owner_id, session_id) is None:
        raise HTTPException(404, "session not found")
    docs = await sessions.list_context_docs(session_id)
    return [_public_context_doc(d) for d in docs]


@router.post("/api/bridge/sessions/{session_id}/context-docs")
async def add_context_doc(session_id: str, request: Request, file: UploadFile) -> dict[str, Any]:
    """Attach a supplementary document (Excel/Word/Markdown/PDF/text) at any
    point in an active session — not just at upload time (see
    ``/api/bridge/uploads``'s ``context_files``). Same extraction + resume-turn
    shape as ``add_context_note`` below, just for a file instead of typed text."""
    owner_id = _owner(request)
    if not file.filename:
        raise HTTPException(400, "a file is required")
    content = await file.read()
    try:
        doc = await chat_session_surface.add_context_doc(owner_id, session_id, filename=file.filename, content=content)
    except chat_session_surface.SessionNotFound as error:
        raise HTTPException(404, "session not found") from error
    except uploads.UploadRejected as error:
        raise HTTPException(400, str(error)) from error
    return _public_context_doc(doc)


class NoteRequest(BaseModel):
    text: str


@router.post("/api/bridge/sessions/{session_id}/notes")
async def add_context_note(session_id: str, body: NoteRequest, request: Request) -> dict[str, Any]:
    owner_id = _owner(request)
    try:
        doc = await chat_session_surface.add_note(owner_id, session_id, body.text)
    except chat_session_surface.SessionNotFound as error:
        raise HTTPException(404, "session not found") from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return _public_context_doc(doc)


@router.get("/api/bridge/sessions")
async def list_sessions(request: Request) -> list[dict[str, Any]]:
    return await sessions.list_sessions(_owner(request))


@router.get("/api/bridge/sessions/{session_id}")
async def get_session(session_id: str, request: Request) -> dict[str, Any]:
    session = await sessions.get_session(_owner(request), session_id)
    if session is None:
        raise HTTPException(404, "session not found")
    return session


@router.delete("/api/bridge/sessions/{session_id}")
async def delete_session(session_id: str, request: Request) -> dict[str, bool]:
    deleted = await sessions.delete_session(_owner(request), session_id)
    if not deleted:
        raise HTTPException(404, "session not found")
    return {"ok": True}


@router.get("/api/bridge/sessions/{session_id}/stream")
async def session_stream(session_id: str, request: Request) -> StreamingResponse:
    owner_id = _owner(request)
    if await sessions.get_session(owner_id, session_id) is None:
        raise HTTPException(404, "session not found")
    return StreamingResponse(
        activity_registry.subscribe(session_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.get("/api/bridge/sessions/{session_id}/candidates")
async def list_candidates(session_id: str, request: Request) -> list[dict[str, Any]]:
    owner_id = _owner(request)
    if await sessions.get_session(owner_id, session_id) is None:
        raise HTTPException(404, "session not found")
    return await mappings.list_candidates(session_id)


@router.get("/api/bridge/sessions/{session_id}/questions")
async def list_questions(session_id: str, request: Request) -> list[dict[str, Any]]:
    owner_id = _owner(request)
    if await sessions.get_session(owner_id, session_id) is None:
        raise HTTPException(404, "session not found")
    return await questions.list_questions(session_id)


@router.get("/api/bridge/sessions/{session_id}/coverage")
async def get_coverage(session_id: str, request: Request) -> dict[str, Any]:
    owner_id = _owner(request)
    if await sessions.get_session(owner_id, session_id) is None:
        raise HTTPException(404, "session not found")
    return await orchestrator.get_coverage(owner_id=owner_id, session_id=session_id)


@router.get("/api/bridge/sessions/{session_id}/layout")
async def get_layout(session_id: str, request: Request) -> dict[str, Any]:
    owner_id = _owner(request)
    if await sessions.get_session(owner_id, session_id) is None:
        raise HTTPException(404, "session not found")
    return await orchestrator.get_layout(owner_id=owner_id, session_id=session_id)


class AnswerQuestionRequest(BaseModel):
    answer: str


@router.post("/api/bridge/sessions/{session_id}/questions/{question_id}/answer")
async def answer_question(
    session_id: str, question_id: str, payload: AnswerQuestionRequest, request: Request
) -> dict[str, Any]:
    try:
        return await chat_session_surface.answer_question(_owner(request), session_id, question_id, payload.answer)
    except chat_session_surface.SessionNotFound as error:
        raise HTTPException(404, "session not found") from error
    except chat_session_surface.QuestionNotFound as error:
        raise HTTPException(404, "question not found") from error


class ResolveMappingRequest(BaseModel):
    resolved_schema: str
    resolved_table: str
    resolved_column: str | None = None
    candidate_id: str | None = None
    notes: str | None = None


class SearchMappingRequest(BaseModel):
    query: str


@router.post("/api/bridge/sessions/{session_id}/mappings/{field_id}/search")
async def search_mapping(
    session_id: str, field_id: str, payload: SearchMappingRequest, request: Request
) -> list[dict[str, Any]]:
    """Typo-tolerant table/column search for the conversational mapping UI —
    a read-only lookup, not a resolution. The user still confirms via
    ``.../resolve`` before anything is written."""
    try:
        return await chat_session_surface.search_tables(_owner(request), session_id, payload.query)
    except chat_session_surface.SessionNotFound as error:
        raise HTTPException(404, "session not found") from error


@router.post("/api/bridge/sessions/{session_id}/mappings/{field_id}/resolve")
async def resolve_mapping(
    session_id: str, field_id: str, payload: ResolveMappingRequest, request: Request
) -> dict[str, Any]:
    try:
        return await chat_session_surface.resolve_mapping(
            _owner(request),
            session_id,
            field_id,
            resolved_schema=payload.resolved_schema,
            resolved_table=payload.resolved_table,
            resolved_column=payload.resolved_column,
            candidate_id=payload.candidate_id,
            notes=payload.notes,
        )
    except chat_session_surface.SessionNotFound as error:
        raise HTTPException(404, "session not found") from error


class ResolveMeasureRequest(BaseModel):
    resolved_column: str
    sql_expression: str
    candidate_id: str | None = None
    notes: str | None = None


@router.post("/api/bridge/sessions/{session_id}/mappings/{field_id}/measures/{measure_name}/resolve")
async def resolve_measure(
    session_id: str, field_id: str, measure_name: str, payload: ResolveMeasureRequest, request: Request
) -> dict[str, Any]:
    """Human approval of one DAX measure's agent-proposed column + SQL
    aggregate translation — see ``mappings.resolve_measure`` for why this is
    a separate, purely additive confirmation layered on top of the field's
    own already-confirmed table mapping, never a gate on session status."""
    try:
        return await chat_session_surface.resolve_measure(
            _owner(request),
            session_id,
            field_id,
            measure_name,
            resolved_column=payload.resolved_column,
            sql_expression=payload.sql_expression,
            candidate_id=payload.candidate_id,
            notes=payload.notes,
        )
    except chat_session_surface.SessionNotFound as error:
        raise HTTPException(404, "session not found") from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/api/bridge/sessions/{session_id}/mappings/{field_id}/measures/{measure_name}/reject")
async def reject_measure(session_id: str, field_id: str, measure_name: str, request: Request) -> dict[str, bool]:
    """Human declines a proposed measure translation — permanent for this
    session (the ingested dashboard shows a table for that value instead of
    a chart), never silently retried on a later turn."""
    try:
        await chat_session_surface.reject_measure(_owner(request), session_id, field_id, measure_name)
    except chat_session_surface.SessionNotFound as error:
        raise HTTPException(404, "session not found") from error
    return {"ok": True}


@router.post("/api/bridge/sessions/{session_id}/ingest")
async def ingest_session(session_id: str, request: Request) -> dict[str, Any]:
    try:
        return await chat_session_surface.run_ingest(_owner(request), session_id)
    except chat_session_surface.SessionNotFound as error:
        raise HTTPException(404, "session not found") from error
    except orchestrator.OrchestratorError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/api/bridge/sessions/{session_id}/retry")
async def retry_session(session_id: str, request: Request) -> dict[str, Any]:
    """Resume a failed session for another turn — for when a turn errored
    (typically hitting max_turns) before leaving any mapping/question for the
    human to act on, so nothing else would otherwise trigger a resume."""
    try:
        return await chat_session_surface.retry(_owner(request), session_id)
    except chat_session_surface.SessionNotFound as error:
        raise HTTPException(404, "session not found") from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


class BridgeValueExpr(BaseModel):
    alias: str
    expr: str


class BridgeDashboardFetchRequest(BaseModel):
    """A saved ``bridgeTable``/``bridgeChart``/``bridgeCard`` widget's own
    stored binding, replayed live on every dashboard render — mirrors
    ``main.py``'s ``DbxFetchRequest``/``dbx_fetch`` shape exactly, just
    executed through ``pg_bridge_connector`` against Postgres instead of the
    Databricks connector. Any ``value_expr``/``value_exprs`` entry is a bare
    aggregate expression a human already approved during tracing
    (``resolve_measure``); each is re-validated here via
    ``validate_scalar_aggregate`` against the table's *current* real columns
    before use — defense in depth against a tampered request, not just trust
    in what ingest originally wrote.

    ``group_by_columns``/``value_exprs`` (plural) is the general grouped
    shape — a live table with one or more plain group-by columns and one or
    more aggregated value columns, e.g. a PowerBI pivotTable/matrix visual's
    rows/columns dimensions plus its measure columns. ``group_by``/
    ``value_expr`` (singular) remains the simpler bridgeChart shape
    (one category axis, one plotted value) — kept separate rather than
    forcing chart widgets through the plural/list shape for a single value.
    """

    schema_name: str
    table: str
    columns: list[str] | None = None
    group_by: str | None = None
    value_expr: str | None = None
    value_alias: str = "value"
    group_by_columns: list[str] | None = None
    value_exprs: list[BridgeValueExpr] | None = None
    order: str | None = None
    limit: int = 200
    # The dashboard's global date-range filter (see FiltersBar's date-range
    # control) only applies to a widget that names its own date_column — the
    # RANGE is one dashboard-wide setting, but which real column it means
    # (an actual-delivery-date column for one widget, an expected/requested-
    # date column for another) is a per-widget choice, since that varies by
    # table/data model. Both bounds are inclusive; either may be omitted for
    # an open-ended range.
    date_column: str | None = None
    date_start: str | None = None
    date_end: str | None = None
    # Dashboard custom-filter chips: plain equality on a real column, or a
    # semi-join (`via`) for dimensions living on a lookup table (brand/plant/
    # status keyed by batch_num) — see chat_surface._equals_filter_conditions.
    equals: list["BridgeEqualsFilter"] | None = None


class BridgeFilterVia(BaseModel):
    schema_name: str = Field(alias="schema")
    table: str
    key: str
    target: str

    model_config = {"populate_by_name": True}


class BridgeEqualsFilter(BaseModel):
    column: str
    # Equality filters carry a value; presence filters (op "null"/"notnull",
    # e.g. the adherence Status chip's Pending/Complete on event_actual_dt)
    # carry only the operator.
    value: str | None = None
    op: str | None = None
    via: BridgeFilterVia | None = None


BridgeDashboardFetchRequest.model_rebuild()


_ReadResult = TypeVar("_ReadResult")


async def _dashboard_read(operation: Awaitable[_ReadResult]) -> _ReadResult:
    try:
        return await asyncio.wait_for(operation, timeout=35)
    except TimeoutError as error:
        raise HTTPException(
            504, "Dashboard query timed out. Please retry; cached results may now be available."
        ) from error


@router.post("/api/bridge/dashboards/fetch")
async def bridge_dashboard_fetch(payload: BridgeDashboardFetchRequest, request: Request) -> dict[str, Any]:
    _owner(
        request
    )  # any authenticated user may replay an ingested widget's binding — same trust model as /api/dbx/fetch
    # All validation and SQL construction lives in chat_surface.run_dataset_fetch —
    # one shared implementation with the chat agent's query_bridge_dataset tool,
    # so the two callers can't drift apart in shape or governance.
    try:
        result = await _dashboard_read(
            chat_surface.run_dataset_fetch_cached(
                schema_name=payload.schema_name,
                table=payload.table,
                columns=payload.columns,
                group_by=payload.group_by,
                value_expr=payload.value_expr,
                value_alias=payload.value_alias,
                group_by_columns=payload.group_by_columns,
                value_exprs=[{"alias": v.alias, "expr": v.expr} for v in payload.value_exprs]
                if payload.value_exprs
                else None,
                order=payload.order,
                limit=payload.limit,
                date_column=payload.date_column,
                date_start=payload.date_start,
                date_end=payload.date_end,
                equals=[f.model_dump(by_alias=True) for f in payload.equals] if payload.equals else None,
            )
        )
    except chat_surface.BridgeChatSurfaceError as error:
        raise HTTPException(400, str(error)) from error
    return {"columns": result.columns, "rows": result.rows}


class BridgePackFetchRequest(BaseModel):
    pack: str
    # Days-Late requested-date basis: "orig" or "upd" (COALESCE'd back to
    # original). Only Material Delivered packs honor it.
    basis: str = "orig"
    # Late tolerance in calendar days — deliveries up to this many days past
    # the requested date still classify as on time.
    tolerance: int = Field(0, ge=0, le=30)
    # The dashboard's active filter chips (same wire shape as
    # bridge_dashboard_fetch's equals), narrowed server-side to the
    # whitelisted slots packs support — see adherence_packs.parse_pack_filters.
    filters: list[BridgeEqualsFilter] | None = None
    # Window length override in calendar months back (the homepage's DATE
    # 3M/6M/12M control) — omitted keeps each pack's report-fidelity default.
    months_back: int | None = Field(None, ge=1, le=36)
    date_start: date | None = None
    date_end: date | None = None


@router.post("/api/bridge/dashboards/pack-fetch")
async def bridge_dashboard_pack_fetch(payload: BridgePackFetchRequest, request: Request) -> dict[str, Any]:
    """Live fetch for a widget bound to a curated adherence PACK instead of a
    raw table binding (``bridgeMatrix``, and ``bridgeTable``/``bridgeCard``
    carrying a ``pack`` key). The client names WHICH fixed, code-authored
    query runs — never its SQL — so a failure here is 404 (no such pack) or
    502 (infrastructure), never a 400 the client could correct."""
    _owner(request)  # same trust model as bridge_dashboard_fetch
    try:
        return await _dashboard_read(
            adherence_packs.run_pack_cached(
                payload.pack,
                basis=payload.basis,
                tolerance=payload.tolerance,
                filters=with_date_range(
                    adherence_packs.parse_pack_filters(
                        [f.model_dump(by_alias=True) for f in payload.filters] if payload.filters else None
                    ),
                    payload.date_start.isoformat() if payload.date_start else None,
                    payload.date_end.isoformat() if payload.date_end else None,
                )
                if payload.date_start or payload.date_end
                else ([f.model_dump(by_alias=True) for f in payload.filters] if payload.filters else None),
                months_back=payload.months_back,
            )
        )
    except adherence_packs.UnknownPackError as error:
        raise HTTPException(404, str(error)) from error
    except RuntimeError as error:
        raise HTTPException(502, str(error)) from error


@router.get("/api/bridge/po-adherence/entity-lookup")
async def po_adherence_entity_lookup(request: Request) -> dict[str, Any]:
    """Live PO-adherence vocabulary (brands + aliases, plants, statuses,
    stages, markets, event names) — consumed by the realtime VOICE session's
    instructions and the frontend's entity-grounding client tool, so a
    spoken 'brigatinib' resolves as a BRAND instead of a demand for a site."""
    _owner(request)
    return await po_adherence_tools.entity_lookup()


@router.get("/api/bridge/po-adherence/quick-inserts")
async def po_adherence_quick_inserts(request: Request) -> dict[str, Any]:
    """The Order Adherence chart/card quick-insert bindings for the
    dashboard's +CHARTS menu, sourced from the curated Pred Overview
    crosswalk — the frontend never re-declares these column names itself."""
    _owner(request)
    return adherence_packs.quick_insert_bindings()


@router.get("/api/bridge/dashboards/datasets")
async def bridge_dashboard_datasets(request: Request) -> list[dict[str, Any]]:
    """Every ingested dataset any bridge dashboard reads from — the frontend's
    source picker for generic charts, sharing chat_surface.list_bridge_datasets
    with the chat agent's discovery tool so the two surfaces can't drift."""
    _owner(request)
    return await chat_surface.list_bridge_datasets()


@router.get("/api/bridge/dashboards/filter-candidates")
async def bridge_dashboard_filter_candidates(schema_name: str, request: Request) -> dict[str, Any]:
    """Live global-filter chips for a bridge dashboard reading from
    ``schema_name`` — the PowerBI-slicer parity path. The FiltersBar polls
    this whenever the dashboard holds bridge widgets, so its filter row
    tracks the data (options only for values that actually exist, straight
    from the 15-min-cached entity vocabulary) and the widget set (adding a
    chart to a dashboard that never had chips grows them on the next sync)
    instead of being frozen at ingest time. Unknown schemas return an empty
    list — per-domain candidate builders register here as domains grow."""
    _owner(request)  # same trust model as bridge_dashboard_fetch
    if schema_name != "po_adh":
        return {"filters": []}
    chips = await orchestrator.po_adherence_filter_candidates()
    return {"filters": chips or []}


class BridgeFilterOptionsRequest(BaseModel):
    model_config = {"extra": "forbid"}
    schema_name: Literal["po_adh"] = "po_adh"
    family: Literal["md", "md_primary", "ud", "ud_primary"] = "md"
    basis: Literal["orig", "upd"] = "orig"
    brand: str | None = Field(None, max_length=200)
    stage: str | None = Field(None, max_length=200)
    plant_nm: str | None = Field(None, max_length=200)
    plant_id: str | None = Field(None, max_length=200)
    batch: str | None = Field(None, max_length=200)
    status: Literal["Pending", "Complete"] | None = None
    date_start: date | None = None
    date_end: date | None = None


@router.post("/api/bridge/dashboards/filter-options")
async def bridge_dashboard_filter_options(payload: BridgeFilterOptionsRequest, request: Request) -> dict[str, Any]:
    owner = _owner(request)
    try:
        dates = with_date_range(
            adherence_packs.PackFilters(),
            payload.date_start.isoformat() if payload.date_start else None,
            payload.date_end.isoformat() if payload.date_end else None,
        )
        selections = {
            key: value for key in filter_options.FIELDS if isinstance(value := getattr(payload, key), str) and value
        }
        options = await _dashboard_read(
            filter_options.get_options(
                owner=owner,
                selections=selections,
                family=payload.family,
                basis=payload.basis,
                dates=dates,
            )
        )
        return {
            "filters": await orchestrator.po_adherence_filter_candidates(options),
            "cache_ttl_seconds": filter_options.TTL_SECONDS,
        }
    except adherence_packs.UnknownPackError as error:
        raise HTTPException(422, str(error)) from error
    except PermissionError as error:
        raise HTTPException(403, str(error)) from error
    except RuntimeError as error:
        raise HTTPException(502, str(error)) from error


@router.get("/api/bridge/dashboards/describe")
async def bridge_dashboard_describe(schema_name: str, table: str, request: Request) -> dict[str, Any]:
    """Real columns (name + data type) of one ingested widget's own table —
    used only so PropertiesPanel can offer a real dropdown when a human sets
    a widget's date_column (see BridgeDashboardFetchRequest), rather than a
    free-text field with no idea what columns actually exist."""
    _owner(
        request
    )  # same trust model as bridge_dashboard_fetch — any authenticated user may inspect an already-ingested widget's own table
    if not scope.is_schema_allowed(schema_name):
        raise HTTPException(400, f"schema {schema_name!r} is outside the configured allow-list")
    try:
        columns = await introspection.describe_table(schema_name, table)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return {"columns": [{"name": c.name, "data_type": c.data_type} for c in columns]}
