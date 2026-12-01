"""Write-capable Source Bridge session surface shared by the REST routes and
the chat agent's BYOP tools.

``chat_surface.py`` stays the read-only post-ingest gateway; this module is
its session-lifecycle sibling: one implementation of "start a session from
raw bytes / answer a question / resolve a mapping / ingest", used verbatim by
``routes.py`` (the /bridge page) and by the chat tools + widget actions (the
in-chat BYOP experience) — so the two UIs can never drift.

Contract: every function takes ``owner_id`` first and enforces ownership via
``sessions.get_session`` (raising :class:`SessionNotFound` — routes translate
it to 404, chat tools to a polite message). Functions publish the same
activity events and fire the same background ``orchestrator.resume_*`` tasks
the routes always did.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

from central_reporting_agent.bridge import (
    context_docs,
    fuzzy_search,
    mappings,
    orchestrator,
    questions,
    sessions,
    uploads,
)
from central_reporting_agent.bridge.activity import registry as activity_registry

# Statuses with nothing left to do — used when picking an owner's "current"
# session for chat tools called without an explicit session id.
TERMINAL_STATUSES = frozenset({"ingested", "cancelled"})


class SessionNotFound(LookupError):
    """The session doesn't exist or isn't owned by the caller."""


class QuestionNotFound(LookupError):
    """The question id doesn't exist in this session."""


async def _require_session(owner_id: str, session_id: str) -> dict[str, Any]:
    session = await sessions.get_session(owner_id, session_id)
    if session is None:
        raise SessionNotFound(f"session {session_id} not found")
    return session


async def start_session_from_bytes(
    owner_id: str,
    *,
    filename: str,
    content: bytes,
    context_files: Sequence[tuple[str, bytes]] = (),
    notes: Sequence[str] = (),
    chat_thread_id: str | None = None,
) -> dict[str, Any]:
    """Create upload + session + context docs/notes, then launch the trace —
    the exact POST /api/bridge/uploads behavior, callable with raw bytes.
    Raises ``uploads.UploadRejected`` on validation failure.

    ``chat_thread_id`` records which ChatKit thread started this session (in
    session state, before the trace launches — the orchestrator's own state
    writes merge over a fresh read so the linkage survives)."""
    stored = await uploads.save_upload(filename=filename, content=content)
    upload = await sessions.create_upload(owner_id, stored)
    session = await sessions.create_session(owner_id=owner_id, upload_id=upload["id"])
    if chat_thread_id:
        updated = await sessions.update_session(
            owner_id=owner_id,
            session_id=session["id"],
            state={**(session.get("state") or {}), "chat_thread_id": chat_thread_id},
        )
        session = updated or session

    for doc_filename, doc_content in context_files:
        if not doc_filename:
            continue
        doc_stored = await uploads.save_context_doc(filename=doc_filename, content=doc_content)
        try:
            extracted_text = context_docs.extract_text(doc_stored.storage_path, doc_stored.file_kind)
            extraction_error = None
        except context_docs.ContextDocExtractionError as error:
            extracted_text = None
            extraction_error = str(error)
        await sessions.create_context_doc(
            owner_id=owner_id,
            session_id=session["id"],
            stored=doc_stored,
            extracted_text=extracted_text,
            extraction_error=extraction_error,
        )

    for note_text in notes:
        if note_text.strip():
            await sessions.create_context_note(owner_id=owner_id, session_id=session["id"], text=note_text.strip())

    asyncio.create_task(
        orchestrator.start_session(owner_id=owner_id, session_id=session["id"]),
        name=f"bridge-start-{session['id']}",
    )
    return session


async def latest_session(owner_id: str) -> dict[str, Any] | None:
    """The owner's most recent non-terminal session, else their most recent
    session of any status, else None — the ambient default for chat tools."""
    rows = await sessions.list_sessions(owner_id)
    if not rows:
        return None
    for row in rows:
        if row["status"] not in TERMINAL_STATUSES:
            return row
    return rows[0]


async def session_snapshot(owner_id: str, session_id: str | None = None) -> dict[str, Any] | None:
    """The one payload chat tools and thread-mirror widgets render from:
    session + coverage + candidates + open/answered questions + counts."""
    if session_id is None:
        session = await latest_session(owner_id)
        if session is None:
            return None
        session_id = session["id"]
    else:
        session = await _require_session(owner_id, session_id)

    coverage, candidates, question_rows, mapping_rows = await asyncio.gather(
        orchestrator.get_coverage(owner_id=owner_id, session_id=session_id),
        mappings.list_candidates(session_id),
        questions.list_questions(session_id),
        mappings.list_mappings(session_id),
    )
    open_questions = [q for q in question_rows if q["status"] == "open"]
    pending_candidates = [c for c in candidates if c["status"] == "proposed"]
    return {
        "session": session,
        "coverage": coverage,
        "candidates": candidates,
        "pending_candidates": pending_candidates,
        "questions": question_rows,
        "open_questions": open_questions,
        "mappings": mapping_rows,
        "dashboard_id": (session.get("state") or {}).get("dashboard_id"),
    }


async def answer_question(owner_id: str, session_id: str, question_id: str, answer: str) -> dict[str, Any]:
    await _require_session(owner_id, session_id)
    answered = await questions.answer(session_id, question_id, answer)
    if answered is None:
        raise QuestionNotFound(f"question {question_id} not found")
    await activity_registry.publish(session_id, "question_answered", field_id=answered["field_id"])
    asyncio.create_task(
        orchestrator.resume_after_answer(owner_id=owner_id, session_id=session_id, question_id=question_id),
        name=f"bridge-resume-answer-{session_id}-{question_id}",
    )
    return answered


async def search_tables(owner_id: str, session_id: str, query: str) -> list[dict[str, Any]]:
    """Typo-tolerant read-only table/column search (confirmation still goes
    through resolve_mapping)."""
    await _require_session(owner_id, session_id)
    matches = await fuzzy_search.search(query)
    return [
        {"schema_name": m.schema_name, "table_name": m.table_name, "column_name": m.column_name, "score": m.score}
        for m in matches
    ]


async def resolve_mapping(
    owner_id: str,
    session_id: str,
    field_id: str,
    *,
    resolved_schema: str,
    resolved_table: str,
    resolved_column: str | None = None,
    candidate_id: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    await _require_session(owner_id, session_id)
    mapping = await mappings.resolve_field(
        session_id=session_id,
        field_id=field_id,
        resolved_schema=resolved_schema,
        resolved_table=resolved_table,
        resolved_column=resolved_column,
        confirmed_by=owner_id,
        candidate_id=candidate_id,
        notes=notes,
    )
    await activity_registry.publish(session_id, "mapping_resolved", field_id=field_id)
    asyncio.create_task(
        orchestrator.resume_after_resolution(owner_id=owner_id, session_id=session_id, field_id=field_id),
        name=f"bridge-resume-{session_id}-{field_id}",
    )
    return mapping


async def resolve_measure(
    owner_id: str,
    session_id: str,
    field_id: str,
    measure_name: str,
    *,
    resolved_column: str,
    sql_expression: str,
    candidate_id: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Raises ``ValueError`` when the field's table isn't confirmed yet —
    routes translate to 409."""
    await _require_session(owner_id, session_id)
    mapping = await mappings.resolve_measure(
        session_id=session_id,
        field_id=field_id,
        measure_name=measure_name,
        resolved_column=resolved_column,
        sql_expression=sql_expression,
        confirmed_by=owner_id,
        candidate_id=candidate_id,
        notes=notes,
    )
    await activity_registry.publish(session_id, "measure_sql_resolved", field_id=field_id, measure_name=measure_name)
    return mapping


async def reject_measure(owner_id: str, session_id: str, field_id: str, measure_name: str) -> None:
    await _require_session(owner_id, session_id)
    await mappings.reject_measure(session_id, field_id, measure_name)


async def add_note(owner_id: str, session_id: str, text: str) -> dict[str, Any]:
    await _require_session(owner_id, session_id)
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("note text must not be empty")
    doc = await sessions.create_context_note(owner_id=owner_id, session_id=session_id, text=cleaned)
    await activity_registry.publish(session_id, "note_added", text=cleaned)
    asyncio.create_task(
        orchestrator.resume_after_note(owner_id=owner_id, session_id=session_id, note_text=cleaned),
        name=f"bridge-note-{session_id}",
    )
    return doc


async def add_context_doc(owner_id: str, session_id: str, *, filename: str, content: bytes) -> dict[str, Any]:
    await _require_session(owner_id, session_id)
    if not filename:
        raise ValueError("a file is required")
    doc_stored = await uploads.save_context_doc(filename=filename, content=content)
    try:
        extracted_text = context_docs.extract_text(doc_stored.storage_path, doc_stored.file_kind)
        extraction_error = None
    except context_docs.ContextDocExtractionError as error:
        extracted_text = None
        extraction_error = str(error)
    doc = await sessions.create_context_doc(
        owner_id=owner_id,
        session_id=session_id,
        stored=doc_stored,
        extracted_text=extracted_text,
        extraction_error=extraction_error,
    )
    await activity_registry.publish(session_id, "context_doc_added", filename=filename)
    asyncio.create_task(
        orchestrator.resume_after_context_doc(owner_id=owner_id, session_id=session_id, filename=filename),
        name=f"bridge-context-doc-{session_id}",
    )
    return doc


async def run_ingest(owner_id: str, session_id: str) -> dict[str, Any]:
    """Raises ``orchestrator.OrchestratorError`` unless status is resolved —
    routes translate to 409."""
    await _require_session(owner_id, session_id)
    return await orchestrator.ingest_session(owner_id=owner_id, session_id=session_id)


async def retry(owner_id: str, session_id: str) -> dict[str, Any]:
    session = await _require_session(owner_id, session_id)
    if session["status"] != "failed":
        raise ValueError(f"session must be 'failed' to retry (currently {session['status']!r})")
    await activity_registry.publish(session_id, "retrying")
    asyncio.create_task(
        orchestrator.retry_after_failure(owner_id=owner_id, session_id=session_id),
        name=f"bridge-retry-{session_id}",
    )
    return session
