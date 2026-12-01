"""Append-only fact log of every meaningful user interaction — canvas saved,
dashboard saved, chat query, BYOP report ingested.

This is the raw signal ``persona.derive_persona_from_events`` reads FROM.
"Which kind of data/schema does this user work with" is answered by a
``GROUP BY schema_touched_nm`` over this table, never by parsing a summary
blob back apart — see ``docs/architecture/persona-memory-data-model.md``.

Table lives in ``gxp_gen_ai.txn_user_interaction_event`` — see
ADR-0008/``docs/architecture/gxp-gen-ai-data-model.md`` and this migration's
own doc. No ``_hist`` companion: the table is already immutable/append-only
by construction, so there is nothing to keep a history OF.

Called from ``saved_canvases.create_canvas``/``update_canvas``,
``saved_dashboards.create_dashboard``/``update_dashboard``, the ChatKit
turn-completion path in ``main.py``, and ``orchestrator.ingest_session``.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from central_reporting_core.db import GXP_GEN_AI_SCHEMA, connect, query, quote_ident, use_postgres_dialect
from central_reporting_core.employee_identity import resolve_emp_id

TABLE_NAME = "txn_user_interaction_event"

# The app's own fixed vocabulary (see the table comment applied by the
# migration) — kept as a plain tuple, not a DB enum, so a new event type
# never needs a migration; validated here instead so a typo doesn't silently
# create an unrecognized event_type_cd no query will ever GROUP BY correctly.
EVENT_TYPES = (
    "canvas_created",
    "canvas_updated",
    "dashboard_created",
    "dashboard_updated",
    "chat_query",
    "byop_ingested",
    "byop_started",
    "onboarding_completed",
    "persona_updated",
)

_SELECT_COLUMNS = (
    "event_id AS id, own_user_id AS owner_id, emp_id, event_type_cd AS event_type, "
    "entity_id, schema_touched_nm AS schema_touched, domain_touched_nm AS domain_touched, "
    "pack_used_cd AS pack_used, event_detail_json_obj AS detail_json, event_dtz AS event_at"
)


async def record_event(
    *,
    owner_id: str,
    event_type: str,
    entity_id: str | None = None,
    schema_touched: str | None = None,
    domain_touched: str | None = None,
    pack_used: str | None = None,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append one fact row. Never raises for a bad/unknown ``event_type`` in
    a way that would break the caller's own request — logging the signal
    must not be able to take down the interaction it's logging — but does
    reject it here rather than silently writing junk no future GROUP BY will
    ever match."""
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown event_type {event_type!r} (expected one of {EVENT_TYPES})")
    await ensure_table()
    event_id = "evt_" + uuid.uuid4().hex[:20]
    emp_id = await resolve_emp_id(owner_id)
    detail_json = json.dumps(detail or {}, separators=(",", ":"))
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref()} "
            "(event_id, own_user_id, emp_id, event_type_cd, entity_id, schema_touched_nm, "
            "domain_touched_nm, pack_used_cd, event_detail_json_obj, aud_load_user_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id,
                owner_id,
                emp_id,
                event_type,
                entity_id,
                schema_touched,
                domain_touched,
                pack_used,
                detail_json,
                owner_id,
            ),
        )
    # Each new fact nudges the persona's derived half (debounced, best-effort,
    # never raises). Lazy import: persona already imports this module.
    from central_reporting_agent import persona

    await persona.rederive_after_event(owner_id)
    return {
        "id": event_id,
        "owner_id": owner_id,
        "emp_id": emp_id,
        "event_type": event_type,
        "entity_id": entity_id,
        "schema_touched": schema_touched,
        "domain_touched": domain_touched,
        "pack_used": pack_used,
        "detail": detail or {},
    }


def _first_schema_and_pack(widgets: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """Which schema/pack a canvas/dashboard's widget tree actually touches,
    from the first widget that names one. Widgets are agent-authored specs
    of varying shape (chart/table/card/note), so this is a lead, not a
    guarantee every widget tree has one."""
    for widget in widgets:
        if not isinstance(widget, dict):
            continue
        schema = widget.get("schema_name")
        pack = widget.get("pack")
        if isinstance(schema, str) and schema:
            return schema, pack if isinstance(pack, str) else None
    return None, None


async def record_widget_tree_event(
    *,
    owner_id: str,
    event_type: str,
    entity_id: str,
    widgets: list[dict[str, Any]],
) -> None:
    """Best-effort persona signal for a canvas/dashboard save — never raises,
    since logging this signal must never break the save it's describing."""
    try:
        schema_touched, pack_used = _first_schema_and_pack(widgets)
        await record_event(
            owner_id=owner_id,
            event_type=event_type,
            entity_id=entity_id,
            schema_touched=schema_touched,
            pack_used=pack_used,
        )
    except Exception:  # noqa: BLE001 — telemetry must never break the caller
        pass


async def list_events_for_user(owner_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
    await ensure_table()
    bounded = max(1, min(limit, 1000))
    rows = await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} WHERE own_user_id = ? ORDER BY event_dtz DESC LIMIT {bounded}",
        (owner_id,),
    )
    return [_with_detail(row) for row in rows]


async def top_schemas_for_user(owner_id: str, *, limit: int = 5) -> list[dict[str, Any]]:
    """The core "which kind of data does this user work with" signal — a
    plain GROUP BY, not a derived summary. Used by ``persona.
    derive_persona_from_events``, but also directly usable by anything that
    just wants the current live answer without waiting for a recompute."""
    await ensure_table()
    bounded = max(1, min(limit, 50))
    rows = await query(
        f"SELECT schema_touched_nm AS schema_name, COUNT(*) AS n FROM {_table_ref()} "
        "WHERE own_user_id = ? AND schema_touched_nm IS NOT NULL "
        f"GROUP BY schema_touched_nm ORDER BY n DESC LIMIT {bounded}",
        (owner_id,),
    )
    return rows


async def top_domains_for_user(owner_id: str, *, limit: int = 5) -> list[dict[str, Any]]:
    await ensure_table()
    bounded = max(1, min(limit, 50))
    rows = await query(
        f"SELECT domain_touched_nm AS domain_name, COUNT(*) AS n FROM {_table_ref()} "
        "WHERE own_user_id = ? AND domain_touched_nm IS NOT NULL "
        f"GROUP BY domain_touched_nm ORDER BY n DESC LIMIT {bounded}",
        (owner_id,),
    )
    return rows


async def ensure_table() -> None:
    """No-op under Postgres — provisioned by the ``gxp_gen_ai`` migration.
    SQLite still creates its disposable local table here."""
    if use_postgres_dialect():
        return
    async with connect() as conn:
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref()} ("
            "event_id TEXT PRIMARY KEY, own_user_id TEXT NOT NULL, emp_id INTEGER, "
            "event_type_cd TEXT NOT NULL, entity_id TEXT, schema_touched_nm TEXT, "
            "domain_touched_nm TEXT, pack_used_cd TEXT, event_detail_json_obj TEXT NOT NULL DEFAULT '{}', "
            "event_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, aud_load_user_id TEXT NOT NULL)"
        )


def _table_ref() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(TABLE_NAME)}"
    return TABLE_NAME


def _with_detail(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.pop("detail_json", "{}")
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else {}
    except json.JSONDecodeError:
        parsed = {}
    row["detail"] = parsed if isinstance(parsed, dict) else {}
    return row
