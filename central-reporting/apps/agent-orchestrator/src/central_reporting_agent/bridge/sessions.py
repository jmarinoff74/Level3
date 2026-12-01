"""Persistence for Source Bridge uploads and ingestion sessions.

Tables live in ``gxp_gen_ai.txn_bridge_upload`` / ``txn_bridge_session``
(+ ``txn_bridge_session_hist``) / ``txn_bridge_context_doc`` — see
ADR-0008/``docs/architecture/gxp-gen-ai-data-model.md``. Under Postgres
dialects the tables are assumed to already exist, provisioned once via
``platform-core/migrations/gxp_gen_ai/``; this module never issues
``CREATE SCHEMA``/``CREATE TABLE`` against real Postgres. SQLite remains a
disposable local fallback that still creates its tables on-the-fly, using the
same column names so every query below is dialect-agnostic.

Every session status transition also appends a row to
``txn_bridge_session_hist`` (SCD2) — a session moves through up to nine
statuses over its life, and knowing exactly when each transition happened is
genuinely useful audit trail, populated at the application layer rather than
a DB trigger (the ``gxp_gen_ai`` role's ``CREATE TRIGGER`` privilege is
unverified).

Deletes are soft (``*_del_dtz``) for uploads/sessions/context docs — matching
``gxp_gen_ai``'s own convention throughout. The uploaded file on disk is still
removed once no session references it (same as before this migration), even
though the DB row is retained.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from central_reporting_core.db import (
    GXP_GEN_AI_SCHEMA,
    connect,
    query,
    quote_ident,
    rows as fetch_rows,
    use_postgres_dialect,
)

from central_reporting_agent.bridge.uploads import StoredUpload, delete_upload

UPLOAD_TABLE = "txn_bridge_upload"
SESSION_TABLE = "txn_bridge_session"
SESSION_HIST_TABLE = "txn_bridge_session_hist"
CONTEXT_DOC_TABLE = "txn_bridge_context_doc"

_UPLOAD_SELECT_COLUMNS = (
    "upload_id AS id, upload_own_user_id AS owner_id, upload_orig_file_nm AS original_filename, "
    "upload_file_type_cd AS file_kind, upload_stg_obj_key_cd AS storage_path, upload_sha256_cd AS sha256, "
    "upload_size_byte_qty AS size_bytes, upload_crt_dtz AS uploaded_at"
)
_SESSION_SELECT_COLUMNS = (
    "session_id AS id, session_own_user_id AS owner_id, upload_id, session_status_cd AS status, "
    "session_claude_session_id AS claude_session_id, session_state_json_obj AS state_json, "
    "session_error_tx AS error_text, session_crt_dtz AS created_at, session_upd_dtz AS updated_at"
)
_CONTEXT_DOC_SELECT_COLUMNS = (
    "doc_id AS id, session_id, doc_own_user_id AS owner_id, doc_orig_file_nm AS original_filename, "
    "doc_file_type_cd AS file_kind, doc_stg_obj_key_cd AS storage_path, doc_extracted_tx AS extracted_text, "
    "doc_extraction_err_tx AS extraction_error, doc_crt_dtz AS created_at"
)

# uploaded          → an upload row exists but tracing hasn't started
# extracting        → pbixray static extraction in progress
# tracing           → the Claude session is actively resolving lineage
# awaiting_human    → paused on one or more unresolved bridge_lineage_candidate rows
# resolved          → every candidate has a confirmed bridge_mapping row
# ingesting         → building the widget tree and calling POST /api/dashboards
# ingested          → terminal success
# failed            → a turn ended in error (see error_text) — NOT terminal. A
#                     turn failing (e.g. hitting max_turns mid-investigation)
#                     is a soft/recoverable failure: resolving a still-open
#                     mapping or answering a still-open question resumes the
#                     same Claude session for another turn, and
#                     orchestrator._settle_status_after_turn must be able to
#                     move status forward out of "failed" if that turn
#                     succeeds — the whole point of deriving status from
#                     mappings/questions state on every turn (see
#                     orchestrator.py's module docstring) is that a session
#                     is never permanently stuck here.
# cancelled         → terminal, user-abandoned
STATUSES = frozenset(
    {"uploaded", "extracting", "tracing", "awaiting_human", "resolved", "ingesting", "ingested", "failed", "cancelled"}
)
_TERMINAL_STATUSES = frozenset({"ingested", "cancelled"})


async def ensure_tables() -> None:
    """No-op under Postgres — these tables are provisioned by the
    ``gxp_gen_ai`` migration, never created at request time (see module
    docstring). SQLite still creates its disposable local tables here."""
    if use_postgres_dialect():
        return
    async with connect() as conn:
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref(UPLOAD_TABLE)} ("
            "upload_id TEXT PRIMARY KEY, upload_own_user_id TEXT NOT NULL, upload_orig_file_nm TEXT NOT NULL, "
            "upload_file_type_cd TEXT NOT NULL, upload_stg_obj_key_cd TEXT NOT NULL, upload_sha256_cd TEXT NOT NULL, "
            "upload_size_byte_qty INTEGER NOT NULL, upload_crt_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "upload_del_dtz TEXT, aud_load_user_id TEXT)"
        )
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref(SESSION_TABLE)} ("
            "session_id TEXT PRIMARY KEY, session_own_user_id TEXT NOT NULL, upload_id TEXT NOT NULL, "
            "session_status_cd TEXT NOT NULL, session_claude_session_id TEXT, "
            "session_state_json_obj TEXT NOT NULL DEFAULT '{}', session_error_tx TEXT, "
            "session_crt_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "session_upd_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, session_del_dtz TEXT, "
            "aud_load_user_id TEXT, aud_upd_dtz TEXT)"
        )
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref(SESSION_HIST_TABLE)} ("
            "session_id TEXT NOT NULL, session_own_user_id TEXT NOT NULL, upload_id TEXT NOT NULL, "
            "session_status_cd TEXT NOT NULL, session_claude_session_id TEXT, session_state_json_obj TEXT NOT NULL, "
            "session_error_tx TEXT, session_crt_dtz TEXT NOT NULL, session_upd_dtz TEXT NOT NULL, "
            "session_del_dtz TEXT, rec_ver_num INTEGER NOT NULL, rec_eff_start_dtz TEXT NOT NULL, "
            "rec_eff_end_dtz TEXT, scd_curr_ind_flg INTEGER NOT NULL, actv_type_cd TEXT NOT NULL, "
            "aud_load_user_id TEXT, PRIMARY KEY (session_id, rec_ver_num))"
        )
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref(CONTEXT_DOC_TABLE)} ("
            "doc_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, doc_own_user_id TEXT NOT NULL, "
            "doc_orig_file_nm TEXT NOT NULL, doc_file_type_cd TEXT NOT NULL, doc_stg_obj_key_cd TEXT, "
            "doc_extracted_tx TEXT, doc_extraction_err_tx TEXT, doc_crt_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "doc_del_dtz TEXT, aud_load_user_id TEXT)"
        )


async def create_upload(owner_id: str, stored: StoredUpload) -> dict[str, Any]:
    await ensure_tables()
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref(UPLOAD_TABLE)} "
            "(upload_id, upload_own_user_id, upload_orig_file_nm, upload_file_type_cd, upload_stg_obj_key_cd, "
            "upload_sha256_cd, upload_size_byte_qty, aud_load_user_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stored.upload_id,
                owner_id,
                stored.original_filename,
                stored.file_kind,
                str(stored.storage_path),
                stored.sha256,
                stored.size_bytes,
                owner_id,
            ),
        )
    upload = await get_upload(owner_id, stored.upload_id)
    if upload is None:
        raise RuntimeError("bridge upload insert failed")
    return upload


async def get_upload(owner_id: str, upload_id: str) -> dict[str, Any] | None:
    await ensure_tables()
    rows = await query(
        f"SELECT {_UPLOAD_SELECT_COLUMNS} FROM {_table_ref(UPLOAD_TABLE)} "
        "WHERE upload_own_user_id = ? AND upload_id = ? AND upload_del_dtz IS NULL",
        (owner_id, upload_id),
    )
    return rows[0] if rows else None


async def create_session(*, owner_id: str, upload_id: str) -> dict[str, Any]:
    await ensure_tables()
    session_id = "sess_" + uuid.uuid4().hex[:20]
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref(SESSION_TABLE)} "
            "(session_id, session_own_user_id, upload_id, session_status_cd, aud_load_user_id) "
            "VALUES (?, ?, ?, 'uploaded', ?)",
            (session_id, owner_id, upload_id, owner_id),
        )
        await _append_session_hist(
            conn,
            session_id=session_id,
            owner_id=owner_id,
            upload_id=upload_id,
            status="uploaded",
            claude_session_id=None,
            state_json="{}",
            error_text=None,
            action="INSERT",
        )
    session = await get_session(owner_id, session_id)
    if session is None:
        raise RuntimeError("bridge session insert failed")
    return session


async def get_session(owner_id: str, session_id: str) -> dict[str, Any] | None:
    await ensure_tables()
    rows = await query(
        f"SELECT {_SESSION_SELECT_COLUMNS} FROM {_table_ref(SESSION_TABLE)} "
        "WHERE session_own_user_id = ? AND session_id = ? AND session_del_dtz IS NULL",
        (owner_id, session_id),
    )
    return _with_state(rows[0]) if rows else None


async def get_session_by_id(session_id: str) -> dict[str, Any] | None:
    """Owner-agnostic lookup — for internal use only, by in-process Claude
    Agent SDK tools (``claude_runtime/tools.py``). ``build_tools(session_id)``
    has no ``owner_id`` in scope, and never needs one: a tool built for one
    session only ever runs inside that exact session's own live turn, never
    given an externally/client-supplied session_id to look up, so the owner
    check ``get_session`` enforces for client-facing routes isn't a
    meaningful boundary here. Never expose this via a route."""
    await ensure_tables()
    rows = await query(
        f"SELECT {_SESSION_SELECT_COLUMNS} FROM {_table_ref(SESSION_TABLE)} "
        "WHERE session_id = ? AND session_del_dtz IS NULL",
        (session_id,),
    )
    return _with_state(rows[0]) if rows else None


async def list_sessions(owner_id: str) -> list[dict[str, Any]]:
    await ensure_tables()
    rows = await query(
        f"SELECT {_SESSION_SELECT_COLUMNS} FROM {_table_ref(SESSION_TABLE)} "
        "WHERE session_own_user_id = ? AND session_del_dtz IS NULL ORDER BY session_upd_dtz DESC",
        (owner_id,),
    )
    return [_with_state(row) for row in rows]


async def list_active_chat_linked_sessions() -> list[dict[str, Any]]:
    """Owner-spanning: every non-terminal session whose state carries a
    ``chat_thread_id`` — used once at startup to re-attach BYOP thread
    mirrors after a process restart. Not exposed via any route."""
    await ensure_tables()
    rows = await query(
        f"SELECT {_SESSION_SELECT_COLUMNS} FROM {_table_ref(SESSION_TABLE)} "
        "WHERE session_del_dtz IS NULL AND session_status_cd NOT IN ('ingested', 'cancelled') "
        "AND session_state_json_obj LIKE ? ORDER BY session_upd_dtz DESC",
        ("%chat_thread_id%",),
    )
    return [_with_state(row) for row in rows]


async def update_session(
    *,
    owner_id: str,
    session_id: str,
    status: str | None = None,
    claude_session_id: str | None = None,
    state: dict[str, Any] | None = None,
    error_text: str | None = None,
) -> dict[str, Any] | None:
    if status is not None and status not in STATUSES:
        raise ValueError(f"unknown bridge session status {status!r}")
    current = await get_session(owner_id, session_id)
    if current is None:
        return None
    if current["status"] in _TERMINAL_STATUSES and status is not None and status != current["status"]:
        raise ValueError(f"session {session_id} is already in a terminal status ({current['status']!r})")

    next_status = status or current["status"]
    next_claude_session_id = claude_session_id if claude_session_id is not None else current.get("claude_session_id")
    next_state = state if state is not None else current.get("state") or {}
    next_error = error_text if error_text is not None else current.get("error_text")
    next_state_json = json.dumps(next_state, separators=(",", ":"))

    async with connect() as conn:
        await conn.execute(
            f"UPDATE {_table_ref(SESSION_TABLE)} SET session_status_cd = ?, session_claude_session_id = ?, "
            "session_state_json_obj = ?, session_error_tx = ?, session_upd_dtz = CURRENT_TIMESTAMP, "
            "aud_upd_dtz = CURRENT_TIMESTAMP WHERE session_own_user_id = ? AND session_id = ?",
            (
                next_status,
                next_claude_session_id,
                next_state_json,
                next_error,
                owner_id,
                session_id,
            ),
        )
        await _append_session_hist(
            conn,
            session_id=session_id,
            owner_id=owner_id,
            upload_id=current["upload_id"],
            status=next_status,
            claude_session_id=next_claude_session_id,
            state_json=next_state_json,
            error_text=next_error,
            action="UPDATE",
        )
    return await get_session(owner_id, session_id)


async def create_context_doc(
    *, owner_id: str, session_id: str, stored: StoredUpload, extracted_text: str | None, extraction_error: str | None
) -> dict[str, Any]:
    await ensure_tables()
    doc_id = "cdoc_" + uuid.uuid4().hex[:20]
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref(CONTEXT_DOC_TABLE)} "
            "(doc_id, session_id, doc_own_user_id, doc_orig_file_nm, doc_file_type_cd, doc_stg_obj_key_cd, "
            "doc_extracted_tx, doc_extraction_err_tx, aud_load_user_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                doc_id,
                session_id,
                owner_id,
                stored.original_filename,
                stored.file_kind,
                str(stored.storage_path),
                extracted_text,
                extraction_error,
                owner_id,
            ),
        )
    doc = await get_context_doc(session_id, doc_id)
    if doc is None:
        raise RuntimeError("bridge context doc insert failed")
    return doc


async def create_context_note(*, owner_id: str, session_id: str, text: str) -> dict[str, Any]:
    """A free-text note, typed directly by the human rather than attached as
    a file — stored in the same table/shape as an uploaded context document
    (``file_kind="note"``, no ``storage_path`` on disk) so it goes through
    the identical ``list_context_docs``/``read_context_doc`` tool path the
    agent already uses for attached Excel/Word/PDF documents. Lets a user add
    context whenever it comes to mind (e.g. mid-trace, or in response to a
    question), not only at upload time. ``original_filename`` gets a stable
    per-session ordinal ("Note 1", "Note 2", ...) since notes have no real
    filename of their own but still need a unique name for
    ``read_context_doc``'s by-name lookup."""
    await ensure_tables()
    doc_id = "cdoc_" + uuid.uuid4().hex[:20]
    existing_notes = [d for d in await list_context_docs(session_id) if d["file_kind"] == "note"]
    label = f"Note {len(existing_notes) + 1}"
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref(CONTEXT_DOC_TABLE)} "
            "(doc_id, session_id, doc_own_user_id, doc_orig_file_nm, doc_file_type_cd, doc_stg_obj_key_cd, "
            "doc_extracted_tx, doc_extraction_err_tx, aud_load_user_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (doc_id, session_id, owner_id, label, "note", "", text, None, owner_id),
        )
    doc = await get_context_doc(session_id, doc_id)
    if doc is None:
        raise RuntimeError("bridge context note insert failed")
    return doc


async def list_context_docs(session_id: str) -> list[dict[str, Any]]:
    await ensure_tables()
    return await query(
        f"SELECT {_CONTEXT_DOC_SELECT_COLUMNS} FROM {_table_ref(CONTEXT_DOC_TABLE)} "
        "WHERE session_id = ? AND doc_del_dtz IS NULL ORDER BY doc_crt_dtz",
        (session_id,),
    )


async def get_context_doc(session_id: str, doc_id: str) -> dict[str, Any] | None:
    await ensure_tables()
    rows = await query(
        f"SELECT {_CONTEXT_DOC_SELECT_COLUMNS} FROM {_table_ref(CONTEXT_DOC_TABLE)} "
        "WHERE session_id = ? AND doc_id = ? AND doc_del_dtz IS NULL",
        (session_id, doc_id),
    )
    return rows[0] if rows else None


async def delete_session(owner_id: str, session_id: str) -> bool:
    """Soft-delete a session and everything scoped to it — its lineage
    candidates, mappings, questions, and context docs — plus the uploaded
    file on disk (the upload row itself is only soft-deleted, and its file
    only removed, if no other session still references it — which never
    happens today since each upload creates exactly one session, but checking
    is cheap and avoids a future foot-gun if that ever changes).

    Statement layout matters here: under the local-dev Lambda-bridge
    technique every statement is its own gateway round trip (~1.5-4s) and
    each ``connect()`` block is
    autocommit-per-statement anyway, so the original one-connection
    sequential cascade cost ~13 round trips (a real "Delete all" in the BYOP
    UI sat on a spinner for minutes). The steps below are written to be
    order-independent (the upload check explicitly excludes THIS session
    rather than relying on seeing the session row's own soft-delete) and run
    concurrently under Postgres; SQLite (tests/local) keeps them sequential —
    concurrent writers would just contend on the single database file."""
    import asyncio

    from central_reporting_agent.bridge import mappings, questions  # local import: avoids a cycle at module load time

    current = await get_session(owner_id, session_id)
    if current is None:
        return False

    context_docs = await list_context_docs(session_id)

    async def _soft_delete_context_docs() -> None:
        async with connect() as conn:
            await conn.execute(
                f"UPDATE {_table_ref(CONTEXT_DOC_TABLE)} SET doc_del_dtz = CURRENT_TIMESTAMP WHERE session_id = ?",
                (session_id,),
            )

    async def _soft_delete_session_row() -> None:
        async with connect() as conn:
            await conn.execute(
                f"UPDATE {_table_ref(SESSION_TABLE)} SET session_del_dtz = CURRENT_TIMESTAMP, "
                "aud_upd_dtz = CURRENT_TIMESTAMP WHERE session_own_user_id = ? AND session_id = ?",
                (owner_id, session_id),
            )

    async def _record_hist() -> None:
        async with connect() as conn:
            await _append_session_hist(
                conn,
                session_id=session_id,
                owner_id=owner_id,
                upload_id=current["upload_id"],
                status=current["status"],
                claude_session_id=current.get("claude_session_id"),
                state_json=json.dumps(current.get("state") or {}, separators=(",", ":")),
                error_text=current.get("error_text"),
                action="DELETE",
            )

    async def _release_upload() -> list[dict[str, Any]]:
        # One statement replacing the previous other-sessions SELECT +
        # upload SELECT + upload UPDATE trio. The NOT EXISTS excludes the
        # session being deleted explicitly, so this no longer depends on
        # the session row's own soft-delete being visible first.
        async with connect() as conn:
            cursor = await conn.execute(
                f"UPDATE {_table_ref(UPLOAD_TABLE)} SET upload_del_dtz = CURRENT_TIMESTAMP "
                "WHERE upload_own_user_id = ? AND upload_id = ? AND upload_del_dtz IS NULL "
                f"AND NOT EXISTS (SELECT 1 FROM {_table_ref(SESSION_TABLE)} s "
                "WHERE s.session_own_user_id = ? AND s.upload_id = ? "
                "AND s.session_del_dtz IS NULL AND s.session_id <> ?) "
                "RETURNING upload_stg_obj_key_cd AS storage_path",
                (owner_id, current["upload_id"], owner_id, current["upload_id"], session_id),
            )
            return await fetch_rows(cursor)

    steps = (
        lambda: mappings.delete_for_session(session_id),
        lambda: questions.delete_for_session(session_id),
        _soft_delete_context_docs,
        _soft_delete_session_row,
        _record_hist,
        _release_upload,
    )
    if use_postgres_dialect():
        results = await asyncio.gather(*(step() for step in steps))
    else:
        results = [await step() for step in steps]

    for upload in results[-1] or []:
        if upload["storage_path"]:
            delete_upload(Path(upload["storage_path"]))
    for doc in context_docs:
        if doc["storage_path"]:  # a typed note has no file on disk to remove
            delete_upload(Path(doc["storage_path"]))
    return True


async def _append_session_hist(
    conn: Any,
    *,
    session_id: str,
    owner_id: str,
    upload_id: str,
    status: str,
    claude_session_id: str | None,
    state_json: str,
    error_text: str | None,
    action: str,
) -> None:
    await conn.execute(
        f"UPDATE {_table_ref(SESSION_HIST_TABLE)} SET rec_eff_end_dtz = CURRENT_TIMESTAMP, scd_curr_ind_flg = ? "
        "WHERE session_id = ? AND scd_curr_ind_flg = ?",
        (False, session_id, True),
    )
    # rec_ver_num is computed inline (INSERT..SELECT over the same table)
    # rather than via a prior SELECT — under the local-dev Lambda-bridge
    # technique every statement is its own ~1.5-4s gateway round trip, and
    # this runs on EVERY session
    # status change. An aggregate-only SELECT always yields exactly one row,
    # so the previous "no rows -> version 1" fallback is preserved by
    # COALESCE alone.
    await conn.execute(
        f"INSERT INTO {_table_ref(SESSION_HIST_TABLE)} "
        "(session_id, session_own_user_id, upload_id, session_status_cd, session_claude_session_id, "
        "session_state_json_obj, session_error_tx, session_crt_dtz, session_upd_dtz, session_del_dtz, "
        "rec_ver_num, rec_eff_start_dtz, scd_curr_ind_flg, actv_type_cd, aud_load_user_id) "
        "SELECT ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, "
        "(CASE WHEN ? = 'DELETE' THEN CURRENT_TIMESTAMP ELSE NULL END), "
        "COALESCE(MAX(rec_ver_num), 0) + 1, CURRENT_TIMESTAMP, ?, ?, ? "
        f"FROM {_table_ref(SESSION_HIST_TABLE)} WHERE session_id = ?",
        (
            session_id,
            owner_id,
            upload_id,
            status,
            claude_session_id,
            state_json,
            error_text,
            action,
            True,
            action,
            owner_id,
            session_id,
        ),
    )


def _with_state(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("state_json")
    try:
        state = json.loads(raw) if isinstance(raw, str) else {}
    except json.JSONDecodeError:
        state = {}
    row = {**row, "state": state if isinstance(state, dict) else {}}
    row.pop("state_json", None)
    return row


def _table_ref(table_name: str) -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(table_name)}"
    return table_name
