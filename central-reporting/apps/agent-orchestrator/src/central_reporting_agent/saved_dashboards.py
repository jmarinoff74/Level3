"""Persistence for Sandbox dashboard definitions.

Saved dashboards store live query definitions and layout metadata only. Widget
renderers re-run the stored bindings against the current metric APIs whenever a
dashboard opens, so no metric result rows are persisted here.

Table lives in ``gxp_gen_ai.txn_dashboard_poc`` — see
ADR-0008/``docs/architecture/gxp-gen-ai-data-model.md``. No ``_hist``
companion: a dashboard's full definition (widgets/filters/mode/watch) is
replaced wholesale on every save, unlike ``txn_canvas``'s incremental
title/section/report-param edits. Under Postgres dialects the table is
assumed to already exist, provisioned once via
``platform-core/migrations/gxp_gen_ai/``; this module never issues
``CREATE SCHEMA``/``CREATE TABLE`` against real Postgres. SQLite remains a
disposable local fallback that still creates its table on-the-fly, using the
same column names so every query below is dialect-agnostic.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from central_reporting_agent import interaction_events
from central_reporting_core.db import (
    GXP_GEN_AI_SCHEMA,
    connect,
    query,
    quote_ident,
    rows as fetch_rows,
    use_postgres_dialect,
)
from central_reporting_core.demo_retention import retention_cutoff

TABLE_NAME = "txn_dashboard_poc"

_SELECT_COLUMNS = (
    "dashboard_id AS id, dashboard_own_user_id AS owner_id, dashboard_title_nm AS title, "
    "dashboard_subtitle_nm AS subtitle, dashboard_def_json_obj AS dashboard_json, "
    "dashboard_crt_dtz AS created_at, dashboard_upd_dtz AS updated_at, "
    "dashboard_last_opened_dtz AS last_opened_at"
)


async def list_dashboards(owner_id: str) -> list[dict[str, Any]]:
    await ensure_table()
    cutoff = retention_cutoff(owner_id)
    rows = await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} "
        "WHERE dashboard_own_user_id = ? AND dashboard_del_dtz IS NULL "
        + ("AND dashboard_upd_dtz >= ? " if cutoff else "")
        + "ORDER BY dashboard_upd_dtz DESC",
        (owner_id, cutoff) if cutoff else (owner_id,),
    )
    return [_with_dashboard(row) for row in rows]


async def list_all_dashboards() -> list[dict[str, Any]]:
    """Return persisted live dashboard definitions for scheduler preflight."""
    await ensure_table()
    rows = await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} WHERE dashboard_del_dtz IS NULL ORDER BY dashboard_upd_dtz DESC"
    )
    return [_with_dashboard(row) for row in rows]


async def create_dashboard(
    *,
    owner_id: str,
    title: str | None,
    subtitle: str | None,
    dashboard: dict[str, Any],
    dashboard_id: str | None = None,
) -> dict[str, Any]:
    await ensure_table()
    dash = _clean_dashboard(dashboard, title=title, subtitle=subtitle, dashboard_id=dashboard_id)
    dash_id = dash["id"]
    dashboard_json = json.dumps(dash, separators=(",", ":"), default=str)
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref()} "
            "(dashboard_id, dashboard_own_user_id, dashboard_title_nm, dashboard_subtitle_nm, "
            "dashboard_def_json_obj, aud_load_user_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (dash_id, owner_id, dash["title"], dash.get("subtitle"), dashboard_json, owner_id),
        )
    row = await get_dashboard(owner_id, dash_id)
    if row is None:
        raise RuntimeError("saved dashboard insert failed")
    await interaction_events.record_widget_tree_event(
        owner_id=owner_id,
        event_type="dashboard_created",
        entity_id=dash_id,
        widgets=dash.get("widgets", []),
    )
    return row


async def get_dashboard(owner_id: str, dashboard_id: str) -> dict[str, Any] | None:
    await ensure_table()
    cutoff = retention_cutoff(owner_id)
    rows = await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} "
        "WHERE dashboard_own_user_id = ? AND dashboard_id = ? AND dashboard_del_dtz IS NULL"
        + (" AND dashboard_upd_dtz >= ?" if cutoff else ""),
        (owner_id, dashboard_id, cutoff) if cutoff else (owner_id, dashboard_id),
    )
    if not rows:
        return None
    return _with_dashboard(rows[0])


async def update_dashboard(
    *,
    owner_id: str,
    dashboard_id: str,
    title: str | None = None,
    subtitle: str | None = None,
    dashboard: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    await ensure_table()
    current = await get_dashboard(owner_id, dashboard_id)
    if current is None:
        return None

    current_dash = current["dashboard"]
    next_title = _clean_title(title) if title is not None else current["title"]
    next_subtitle = _clean_subtitle(subtitle) if subtitle is not None else current.get("subtitle")
    next_dash = _clean_dashboard(
        dashboard if dashboard is not None else current_dash,
        title=next_title,
        subtitle=next_subtitle,
        dashboard_id=dashboard_id,
    )
    dashboard_json = json.dumps(next_dash, separators=(",", ":"), default=str)

    async with connect() as conn:
        await conn.execute(
            f"UPDATE {_table_ref()} "
            "SET dashboard_title_nm = ?, dashboard_subtitle_nm = ?, dashboard_def_json_obj = ?, "
            "dashboard_upd_dtz = CURRENT_TIMESTAMP, aud_upd_dtz = CURRENT_TIMESTAMP "
            "WHERE dashboard_own_user_id = ? AND dashboard_id = ?",
            (next_dash["title"], next_dash.get("subtitle"), dashboard_json, owner_id, dashboard_id),
        )
    await interaction_events.record_widget_tree_event(
        owner_id=owner_id,
        event_type="dashboard_updated",
        entity_id=dashboard_id,
        widgets=next_dash.get("widgets", []),
    )
    return await get_dashboard(owner_id, dashboard_id)


async def open_dashboard(owner_id: str, dashboard_id: str) -> dict[str, Any] | None:
    current = await get_dashboard(owner_id, dashboard_id)
    if current is None:
        return None
    async with connect() as conn:
        await conn.execute(
            f"UPDATE {_table_ref()} SET dashboard_last_opened_dtz = CURRENT_TIMESTAMP "
            "WHERE dashboard_own_user_id = ? AND dashboard_id = ?",
            (owner_id, dashboard_id),
        )
    return await get_dashboard(owner_id, dashboard_id)


async def delete_dashboard(owner_id: str, dashboard_id: str) -> bool:
    await ensure_table()
    # Single UPDATE..RETURNING instead of a prior existence SELECT — under
    # the local-dev Lambda-bridge technique each statement is its own
    # ~1.5-4s gateway round trip, so the SELECT doubled every delete's
    # latency. RETURNING tells us
    # whether anything matched (the previous get_dashboard check), and the
    # del_dtz IS NULL guard keeps a repeat delete reporting False the same
    # way the soft-deleted-filtering get_dashboard did.
    async with connect() as conn:
        cursor = await conn.execute(
            f"UPDATE {_table_ref()} SET dashboard_del_dtz = CURRENT_TIMESTAMP, aud_upd_dtz = CURRENT_TIMESTAMP "
            "WHERE dashboard_own_user_id = ? AND dashboard_id = ? AND dashboard_del_dtz IS NULL "
            "RETURNING dashboard_id",
            (owner_id, dashboard_id),
        )
        deleted = await fetch_rows(cursor)
    return bool(deleted)


async def ensure_table() -> None:
    """No-op under Postgres — ``txn_dashboard_poc`` is provisioned by the
    ``gxp_gen_ai`` migration, never created at request time (see module
    docstring). SQLite still creates its disposable local table here."""
    if use_postgres_dialect():
        return
    async with connect() as conn:
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref()} ("
            "dashboard_id TEXT PRIMARY KEY, dashboard_own_user_id TEXT NOT NULL, dashboard_title_nm TEXT NOT NULL, "
            "dashboard_subtitle_nm TEXT, dashboard_def_json_obj TEXT NOT NULL, "
            "dashboard_crt_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "dashboard_upd_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, dashboard_last_opened_dtz TEXT, "
            "dashboard_del_dtz TEXT, aud_load_user_id TEXT NOT NULL, aud_upd_dtz TEXT)"
        )


def _table_ref() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(TABLE_NAME)}"
    return TABLE_NAME


def _with_dashboard(row: dict[str, Any]) -> dict[str, Any]:
    dashboard = _loads_dashboard(row.pop("dashboard_json", "{}"))
    if not dashboard:
        dashboard = _clean_dashboard({}, title=row.get("title"), subtitle=row.get("subtitle"), dashboard_id=row["id"])
    row["dashboard"] = dashboard
    return row


def _clean_dashboard(
    dashboard: dict[str, Any] | None,
    *,
    title: str | None,
    subtitle: str | None,
    dashboard_id: str | None,
) -> dict[str, Any]:
    raw = dashboard if isinstance(dashboard, dict) else {}
    dash_id = _clean_id(dashboard_id or raw.get("id"))
    safe_title = _clean_title(title if title is not None else raw.get("title"))
    safe_subtitle = _clean_subtitle(subtitle if subtitle is not None else raw.get("subtitle"))
    widgets = raw.get("widgets")
    filters = raw.get("filters")
    mode = raw.get("mode")
    watch = raw.get("watch")
    updated_at = raw.get("updatedAt")
    accent_color = raw.get("accentColor")
    custom_filters = raw.get("customFilters")
    days_late_basis = raw.get("daysLateBasis")
    late_tolerance = raw.get("lateToleranceDays")
    return {
        "id": dash_id,
        "title": safe_title,
        **({"subtitle": safe_subtitle} if safe_subtitle else {}),
        "widgets": widgets if isinstance(widgets, list) else [],
        "filters": filters if isinstance(filters, dict) else {},
        # Pass-through presentation/filter config the frontend owns — this
        # whitelist was silently stripping accentColor from the SERVER copy
        # (localStorage masked it) and would have stripped customFilters too.
        **({"accentColor": accent_color} if isinstance(accent_color, str) and accent_color else {}),
        **({"customFilters": custom_filters} if isinstance(custom_filters, list) and custom_filters else {}),
        **({"daysLateBasis": days_late_basis} if days_late_basis in ("orig", "upd") else {}),
        **(
            {"lateToleranceDays": late_tolerance}
            if isinstance(late_tolerance, int) and not isinstance(late_tolerance, bool) and 1 <= late_tolerance <= 30
            else {}
        ),
        "mode": "view" if mode == "view" else "edit",
        "watch": {
            "enabled": bool(watch.get("enabled")) if isinstance(watch, dict) else False,
            "onNoData": watch.get("onNoData") is not False if isinstance(watch, dict) else True,
        },
        "updatedAt": updated_at if isinstance(updated_at, (int, float)) else 0,
    }


def _loads_dashboard(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _clean_id(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("dash_") and all(ch.isalnum() or ch in "_-" for ch in text):
        return text[:80]
    return "dash_" + uuid.uuid4().hex[:18]


def _clean_title(title: Any) -> str:
    cleaned = " ".join(str(title or "Untitled dashboard").strip().split())
    return cleaned[:140] or "Untitled dashboard"


def _clean_subtitle(subtitle: Any) -> str | None:
    if subtitle is None:
        return None
    cleaned = " ".join(str(subtitle).strip().split())
    return cleaned[:280] or None
