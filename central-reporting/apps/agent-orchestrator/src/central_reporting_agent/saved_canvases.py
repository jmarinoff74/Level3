"""Persistence for Studio canvas definitions.

The stored source of truth is the agent-authored section spec list. The
widget tree is always rebuilt live from current data when a canvas opens or
is refreshed — never a stored snapshot. A canvas can persist a small
``report_params`` dict (a from/till date range plus enterprise filters like
brand/opu/site/category, see ``canvas_builder.REPORT_PARAM_KEYS``) so
reopening it reproduces "state as of that date" without re-querying with
default (today's) params — this replaced an earlier ``auto_update`` on/off
toggle that froze the *entire* widget tree into a stored JSON blob when off;
that stored a growing amount of stale, unbounded snapshot data for no benefit
over just re-running the (cheap, cached) live query with the same
parameters.

Table lives in ``gxp_gen_ai.txn_canvas`` (+ ``txn_canvas_hist``) — see
ADR-0008/``docs/architecture/gxp-gen-ai-data-model.md``. Under Postgres
dialects the tables are assumed to already exist, provisioned once via
``platform-core/migrations/gxp_gen_ai/``; this module never issues
``CREATE SCHEMA``/``CREATE TABLE`` against real Postgres. SQLite remains a
disposable local fallback that still creates its own tables on-the-fly,
using the same column names so every query below is dialect-agnostic.

Every insert/update/soft-delete also appends a row to ``txn_canvas_hist``
(SCD2: ``rec_ver_num``, ``rec_eff_start_dtz``/``rec_eff_end_dtz``,
``scd_curr_ind_flg``) — an audit trail of every title/section/report-param
change, populated at the application layer rather than a DB trigger (the
``gxp_gen_ai`` role's ``CREATE TRIGGER`` privilege is unverified).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from central_reporting_agent import interaction_events
from central_reporting_agent.canvas_builder import REPORT_PARAM_KEYS, build_canvas
from central_reporting_core.db import (
    GXP_GEN_AI_SCHEMA,
    connect,
    query,
    quote_ident,
    rows as fetch_rows,
    use_postgres_dialect,
)
from central_reporting_core.demo_retention import retention_cutoff

TABLE_NAME = "txn_canvas"
HIST_TABLE_NAME = "txn_canvas_hist"

_SELECT_COLUMNS = (
    "canvas_id AS id, canvas_own_user_id AS owner_id, canvas_title_nm AS title, "
    "canvas_sections_json_obj AS sections_json, canvas_report_params_json_obj AS report_params_json, "
    "thread_id, canvas_crt_dtz AS created_at, canvas_upd_dtz AS updated_at, "
    "canvas_last_opened_dtz AS last_opened_at"
)


async def list_canvases(owner_id: str) -> list[dict[str, Any]]:
    await ensure_table()
    cutoff = retention_cutoff(owner_id)
    rows = await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} "
        "WHERE canvas_own_user_id = ? AND canvas_del_dtz IS NULL "
        + ("AND canvas_upd_dtz >= ? " if cutoff else "")
        + "ORDER BY canvas_upd_dtz DESC",
        (owner_id, cutoff) if cutoff else (owner_id,),
    )
    return [_with_report_params(row) for row in rows]


async def list_canvases_for_readiness() -> list[dict[str, Any]]:
    """Return every canvas for the server-side readiness preflight.

    Every canvas is live now (see module docstring) — there's no longer a
    frozen-snapshot exemption to filter out.
    """
    await ensure_table()
    rows = await query(
        f"SELECT {_SELECT_COLUMNS}, canvas_sections_json_obj AS sections_json FROM {_table_ref()} "
        "WHERE canvas_del_dtz IS NULL ORDER BY canvas_upd_dtz DESC"
    )
    canvases: list[dict[str, Any]] = []
    for row in rows:
        canvas = _with_report_params(row)
        canvas["sections"] = _loads_sections(canvas.pop("sections_json", "[]"))
        canvases.append(canvas)
    return canvases


async def create_canvas(
    *,
    owner_id: str,
    title: str | None,
    sections: list[dict[str, Any]],
    thread_id: str | None = None,
) -> dict[str, Any]:
    await ensure_table()
    canvas_id = "can_" + uuid.uuid4().hex[:18]
    safe_title = _clean_title(title)
    sections_json = json.dumps(_clean_sections(sections), separators=(",", ":"))
    report_params_json = json.dumps({}, separators=(",", ":"))
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref()} "
            "(canvas_id, canvas_own_user_id, canvas_title_nm, canvas_sections_json_obj, "
            "canvas_report_params_json_obj, thread_id, aud_load_user_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (canvas_id, owner_id, safe_title, sections_json, report_params_json, thread_id, owner_id),
        )
        await _append_hist(
            conn,
            canvas_id=canvas_id,
            owner_id=owner_id,
            title=safe_title,
            sections_json=sections_json,
            report_params_json=report_params_json,
            thread_id=thread_id,
            action="INSERT",
        )
    row = await get_canvas(owner_id, canvas_id, include_sections=True)
    if row is None:
        raise RuntimeError("saved canvas insert failed")
    await interaction_events.record_widget_tree_event(
        owner_id=owner_id,
        event_type="canvas_created",
        entity_id=canvas_id,
        widgets=row["sections"],
    )
    return row


async def get_canvas(
    owner_id: str,
    canvas_id: str,
    *,
    include_sections: bool = False,
) -> dict[str, Any] | None:
    await ensure_table()
    cols = f"{_SELECT_COLUMNS}, canvas_sections_json_obj AS sections_json" if include_sections else _SELECT_COLUMNS
    cutoff = retention_cutoff(owner_id)
    rows = await query(
        f"SELECT {cols} FROM {_table_ref()} "
        "WHERE canvas_own_user_id = ? AND canvas_id = ? AND canvas_del_dtz IS NULL"
        + (" AND canvas_upd_dtz >= ?" if cutoff else ""),
        (owner_id, canvas_id, cutoff) if cutoff else (owner_id, canvas_id),
    )
    if not rows:
        return None
    row = _with_report_params(rows[0])
    if include_sections:
        row["sections"] = _loads_sections(row.pop("sections_json", "[]"))
    return row


async def update_canvas(
    *,
    owner_id: str,
    canvas_id: str,
    title: str | None = None,
    sections: list[dict[str, Any]] | None = None,
    append_sections: list[dict[str, Any]] | None = None,
    report_params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    await ensure_table()
    current = await get_canvas(owner_id, canvas_id, include_sections=True)
    if current is None:
        return None

    next_title = _clean_title(title) if title is not None else current["title"]
    next_sections = current["sections"]
    if sections is not None:
        next_sections = _clean_sections(sections)
    if append_sections:
        next_sections = [*next_sections, *_clean_sections(append_sections)]
    sections_json = json.dumps(next_sections, separators=(",", ":"))
    next_report_params = _clean_report_params(report_params) if report_params is not None else current["report_params"]
    report_params_json = json.dumps(next_report_params, separators=(",", ":"))

    async with connect() as conn:
        await conn.execute(
            f"UPDATE {_table_ref()} "
            "SET canvas_title_nm = ?, canvas_sections_json_obj = ?, canvas_report_params_json_obj = ?, "
            "canvas_upd_dtz = CURRENT_TIMESTAMP, aud_upd_dtz = CURRENT_TIMESTAMP "
            "WHERE canvas_own_user_id = ? AND canvas_id = ?",
            (next_title, sections_json, report_params_json, owner_id, canvas_id),
        )
        await _append_hist(
            conn,
            canvas_id=canvas_id,
            owner_id=owner_id,
            title=next_title,
            sections_json=sections_json,
            report_params_json=report_params_json,
            thread_id=current.get("thread_id"),
            action="UPDATE",
        )
    await interaction_events.record_widget_tree_event(
        owner_id=owner_id,
        event_type="canvas_updated",
        entity_id=canvas_id,
        widgets=next_sections,
    )
    return await get_canvas(owner_id, canvas_id, include_sections=True)


async def render_canvas(
    owner_id: str,
    canvas_id: str,
    *,
    report_params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Always rebuilds the widget tree live. ``report_params`` overrides the
    canvas's persisted report parameters for this render only (a one-off
    preview) — pass ``None`` to use whatever's saved on the canvas."""
    current = await get_canvas(owner_id, canvas_id, include_sections=True)
    if current is None:
        return None
    effective_params = report_params if report_params is not None else current.get("report_params")
    widget = await build_canvas(current["sections"], effective_params)
    async with connect() as conn:
        await conn.execute(
            f"UPDATE {_table_ref()} SET canvas_last_opened_dtz = CURRENT_TIMESTAMP "
            "WHERE canvas_own_user_id = ? AND canvas_id = ?",
            (owner_id, canvas_id),
        )
    current["widget"] = widget
    return current


async def delete_canvas(owner_id: str, canvas_id: str) -> bool:
    await ensure_table()
    existing = await get_canvas(owner_id, canvas_id, include_sections=True)
    if existing is None:
        return False
    async with connect() as conn:
        await conn.execute(
            f"UPDATE {_table_ref()} SET canvas_del_dtz = CURRENT_TIMESTAMP, aud_upd_dtz = CURRENT_TIMESTAMP "
            "WHERE canvas_own_user_id = ? AND canvas_id = ?",
            (owner_id, canvas_id),
        )
        await _append_hist(
            conn,
            canvas_id=canvas_id,
            owner_id=owner_id,
            title=existing["title"],
            sections_json=json.dumps(existing["sections"], separators=(",", ":")),
            report_params_json=json.dumps(existing["report_params"], separators=(",", ":")),
            thread_id=existing.get("thread_id"),
            action="DELETE",
        )
    return True


async def ensure_table() -> None:
    """No-op under Postgres — ``txn_canvas``/``txn_canvas_hist`` are
    provisioned by the ``gxp_gen_ai`` migration, never created at request
    time (see module docstring). SQLite still creates its disposable local
    tables here, using the same column names as the real schema."""
    if use_postgres_dialect():
        return
    async with connect() as conn:
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref()} ("
            "canvas_id TEXT PRIMARY KEY, canvas_own_user_id TEXT NOT NULL, canvas_title_nm TEXT NOT NULL, "
            "canvas_sections_json_obj TEXT NOT NULL, canvas_report_params_json_obj TEXT NOT NULL DEFAULT '{}', "
            "thread_id TEXT, canvas_crt_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "canvas_upd_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, canvas_last_opened_dtz TEXT, "
            "canvas_del_dtz TEXT, aud_load_user_id TEXT NOT NULL, aud_upd_dtz TEXT)"
        )
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_hist_table_ref()} ("
            "canvas_id TEXT NOT NULL, canvas_own_user_id TEXT NOT NULL, canvas_title_nm TEXT NOT NULL, "
            "canvas_sections_json_obj TEXT NOT NULL, canvas_report_params_json_obj TEXT NOT NULL, "
            "thread_id TEXT, canvas_crt_dtz TEXT NOT NULL, canvas_upd_dtz TEXT NOT NULL, "
            "canvas_last_opened_dtz TEXT, canvas_del_dtz TEXT, rec_ver_num INTEGER NOT NULL, "
            "rec_eff_start_dtz TEXT NOT NULL, rec_eff_end_dtz TEXT, scd_curr_ind_flg INTEGER NOT NULL, "
            "actv_type_cd TEXT NOT NULL, aud_load_user_id TEXT NOT NULL, "
            "PRIMARY KEY (canvas_id, rec_ver_num))"
        )


async def _append_hist(
    conn: Any,
    *,
    canvas_id: str,
    owner_id: str,
    title: str,
    sections_json: str,
    report_params_json: str,
    thread_id: str | None,
    action: str,
) -> None:
    version_rows = await fetch_rows(
        await conn.execute(
            f"SELECT COALESCE(MAX(rec_ver_num), 0) + 1 AS next_ver FROM {_hist_table_ref()} WHERE canvas_id = ?",
            (canvas_id,),
        )
    )
    next_ver = int(version_rows[0]["next_ver"]) if version_rows else 1
    await conn.execute(
        f"UPDATE {_hist_table_ref()} SET rec_eff_end_dtz = CURRENT_TIMESTAMP, scd_curr_ind_flg = ? "
        "WHERE canvas_id = ? AND scd_curr_ind_flg = ?",
        (False, canvas_id, True),
    )
    await conn.execute(
        f"INSERT INTO {_hist_table_ref()} "
        "(canvas_id, canvas_own_user_id, canvas_title_nm, canvas_sections_json_obj, "
        "canvas_report_params_json_obj, thread_id, canvas_crt_dtz, canvas_upd_dtz, canvas_last_opened_dtz, "
        "canvas_del_dtz, rec_ver_num, rec_eff_start_dtz, scd_curr_ind_flg, actv_type_cd, aud_load_user_id) "
        "VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, NULL, "
        "(CASE WHEN ? = 'DELETE' THEN CURRENT_TIMESTAMP ELSE NULL END), ?, CURRENT_TIMESTAMP, ?, ?, ?)",
        (
            canvas_id,
            owner_id,
            title,
            sections_json,
            report_params_json,
            thread_id,
            action,
            next_ver,
            True,
            action,
            owner_id,
        ),
    )


def _table_ref() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(TABLE_NAME)}"
    return TABLE_NAME


def _hist_table_ref() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(HIST_TABLE_NAME)}"
    return HIST_TABLE_NAME


def _clean_title(title: str | None) -> str:
    cleaned = " ".join((title or "Untitled canvas").strip().split())
    return cleaned[:140] or "Untitled canvas"


def _clean_sections(sections: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not isinstance(sections, list):
        return []
    return [s for s in sections if isinstance(s, dict)]


def _loads_sections(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, str):
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return _clean_sections(parsed)


def _clean_report_params(raw: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {k: raw[k] for k in REPORT_PARAM_KEYS if isinstance(raw.get(k), str) and raw[k].strip()}


def _with_report_params(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.pop("report_params_json", "{}")
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else {}
    except json.JSONDecodeError:
        parsed = {}
    row["report_params"] = _clean_report_params(parsed if isinstance(parsed, dict) else {})
    return row
