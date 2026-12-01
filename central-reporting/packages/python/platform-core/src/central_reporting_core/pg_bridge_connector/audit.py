"""Audit log for every arbitrary-SQL execution run through
``pg_bridge_connector`` — the "auditable after the fact, not just at review
time" guardrail from ADR-0004.

Written via ``central_reporting_core.db`` (this platform's own app-state
store), not the bridge read-only connection — the audit trail is Central
Reporting's own operational data, not part of the external schema Source
Bridge explores.

Table lives in ``gxp_gen_ai.txn_bridge_query_audit`` — see
ADR-0008/``docs/architecture/gxp-gen-ai-data-model.md``. Under the Postgres
dialect (``rds``) the table is assumed to already exist, provisioned once via
``platform-core/migrations/gxp_gen_ai/``; this module never issues
``CREATE SCHEMA``/``CREATE TABLE`` against real Postgres. SQLite remains a
disposable local fallback that still creates its own table on-the-fly, since
it has no such privilege constraint.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from central_reporting_core.db import GXP_GEN_AI_SCHEMA, connect, query, quote_ident, use_postgres_dialect

TABLE_NAME = "txn_bridge_query_audit"

_SELECT_COLUMNS = (
    "audit_id AS id, session_id, audit_sql_hash_cd AS sql_hash, audit_sql_tx AS sql_text, "
    "audit_row_qty AS row_count, audit_truncated_flg AS truncated, audit_duration_ms_qty AS duration_ms, "
    "audit_ok_flg AS ok, audit_error_tx AS error_text, audit_executed_dtz AS executed_at"
)


async def ensure_table() -> None:
    """No-op under Postgres — the table is provisioned by the
    ``gxp_gen_ai`` migration, never created at request time (see module
    docstring). SQLite still creates its disposable local table here."""
    if use_postgres_dialect():
        return
    async with connect() as conn:
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref()} ("
            "id TEXT PRIMARY KEY, session_id TEXT NOT NULL, sql_hash TEXT NOT NULL, "
            "sql_text TEXT NOT NULL, row_count INTEGER NOT NULL, truncated INTEGER NOT NULL, "
            "duration_ms REAL NOT NULL, ok INTEGER NOT NULL, error_text TEXT, "
            "executed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )


async def record(
    *,
    session_id: str,
    sql_text: str,
    row_count: int = 0,
    truncated: bool = False,
    duration_ms: float = 0.0,
    ok: bool,
    error_text: str | None = None,
) -> None:
    await ensure_table()
    sql_hash = hashlib.sha256(sql_text.encode("utf-8")).hexdigest()
    audit_id = "bqa_" + uuid.uuid4().hex[:20]
    if use_postgres_dialect():
        insert_columns = (
            "audit_id, session_id, audit_sql_hash_cd, audit_sql_tx, audit_row_qty, "
            "audit_truncated_flg, audit_duration_ms_qty, audit_ok_flg, audit_error_tx, aud_load_user_id"
        )
        params = (audit_id, session_id, sql_hash, sql_text, row_count, truncated, duration_ms, ok, error_text, "SYSTEM")
    else:
        insert_columns = "id, session_id, sql_hash, sql_text, row_count, truncated, duration_ms, ok, error_text"
        params = (audit_id, session_id, sql_hash, sql_text, row_count, truncated, duration_ms, ok, error_text)
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref()} ({insert_columns}) VALUES ({', '.join(['?'] * len(params))})",
            params,
        )


async def for_session(session_id: str) -> list[dict[str, Any]]:
    await ensure_table()
    columns = (
        _SELECT_COLUMNS
        if use_postgres_dialect()
        else ("id, session_id, sql_hash, sql_text, row_count, truncated, duration_ms, ok, error_text, executed_at")
    )
    return await query(
        f"SELECT {columns} FROM {_table_ref()} WHERE session_id = ? ORDER BY executed_at DESC",
        (session_id,),
    )


def _table_ref() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(TABLE_NAME)}"
    return "bridge_query_audit"
