"""Persistence for the agent's free-text questions to the human.

Distinct from ``mappings.bridge_lineage_candidate``: a candidate is a
concrete schema/table/column guess the human picks from or overrides. A
question is what the agent asks when it has *no* guess yet — most commonly
"which schema should I look in?" — and the human's reply is free text fed
back into the next Claude turn, not a mapping resolution.

Table lives in ``gxp_gen_ai.txn_bridge_question`` — see
ADR-0008/``docs/architecture/gxp-gen-ai-data-model.md``. No owner column
(belongs to the session) and no ``_hist`` companion (a question is asked
once, answered once, terminal). Under Postgres dialects the table is
assumed to already exist, provisioned once via
``platform-core/migrations/gxp_gen_ai/``; this module never issues
``CREATE SCHEMA``/``CREATE TABLE`` against real Postgres. SQLite remains a
disposable local fallback that still creates its table on-the-fly, using the
same column names so every query below is dialect-agnostic. Rows are
hard-deleted on session deletion (unlike sessions/uploads/context docs) —
a question has no standalone historical value once its owning session is
gone.
"""

from __future__ import annotations

import uuid
from typing import Any

from central_reporting_core.db import GXP_GEN_AI_SCHEMA, connect, query, quote_ident, use_postgres_dialect

TABLE_NAME = "txn_bridge_question"

_SELECT_COLUMNS = (
    "question_id AS id, session_id, field_id, question_tx AS question, question_status_cd AS status, "
    "question_answer_tx AS answer, question_asked_dtz AS asked_at, question_answered_dtz AS answered_at"
)


async def ensure_table() -> None:
    """No-op under Postgres — ``txn_bridge_question`` is provisioned by the
    ``gxp_gen_ai`` migration, never created at request time (see module
    docstring). SQLite still creates its disposable local table here."""
    if use_postgres_dialect():
        return
    async with connect() as conn:
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref()} ("
            "question_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, field_id TEXT NOT NULL, "
            "question_tx TEXT NOT NULL, question_status_cd TEXT NOT NULL DEFAULT 'open', question_answer_tx TEXT, "
            "question_asked_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, question_answered_dtz TEXT, "
            "aud_load_user_id TEXT)"
        )


async def ask(session_id: str, field_id: str, question: str) -> dict[str, Any]:
    await ensure_table()
    question_id = "q_" + uuid.uuid4().hex[:20]
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref()} (question_id, session_id, field_id, question_tx, aud_load_user_id) "
            "VALUES (?, ?, ?, ?, 'SYSTEM')",
            (question_id, session_id, field_id, question),
        )
    rows = await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} WHERE question_id = ?",
        (question_id,),
    )
    return rows[0]


async def list_questions(session_id: str, *, status: str | None = None) -> list[dict[str, Any]]:
    await ensure_table()
    if status is not None:
        return await query(
            f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} "
            "WHERE session_id = ? AND question_status_cd = ? ORDER BY question_asked_dtz",
            (session_id, status),
        )
    return await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} WHERE session_id = ? ORDER BY question_asked_dtz",
        (session_id,),
    )


async def get(session_id: str, question_id: str) -> dict[str, Any] | None:
    await ensure_table()
    rows = await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} WHERE session_id = ? AND question_id = ?",
        (session_id, question_id),
    )
    return rows[0] if rows else None


async def answer(session_id: str, question_id: str, answer_text: str) -> dict[str, Any] | None:
    await ensure_table()
    current = await get(session_id, question_id)
    if current is None:
        return None
    async with connect() as conn:
        await conn.execute(
            f"UPDATE {_table_ref()} SET question_status_cd = 'answered', question_answer_tx = ?, "
            "question_answered_dtz = CURRENT_TIMESTAMP WHERE session_id = ? AND question_id = ?",
            (answer_text, session_id, question_id),
        )
    return await get(session_id, question_id)


async def delete_for_session(session_id: str) -> None:
    """Best-effort cleanup used when a session is deleted — mirrors
    ``mappings.delete_for_session``."""
    await ensure_table()
    async with connect() as conn:
        await conn.execute(f"DELETE FROM {_table_ref()} WHERE session_id = ?", (session_id,))


async def open_question_count(session_id: str) -> int:
    await ensure_table()
    rows = await query(
        f"SELECT COUNT(DISTINCT field_id) AS unresolved FROM {_table_ref()} "
        "WHERE session_id = ? AND question_status_cd = 'open'",
        (session_id,),
    )
    return int(rows[0]["unresolved"]) if rows else 0


def _table_ref() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(TABLE_NAME)}"
    return TABLE_NAME
