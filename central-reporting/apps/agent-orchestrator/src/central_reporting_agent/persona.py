"""Per-user persona/memory — one evolving profile per user, personalizing
the homepage, ChatKit's recommended prompts, per-turn agent context,
dashboard/chart suggestions, and BYOP source-matching.

The summary blob is an envelope with two halves plus onboarding state:

- ``declared`` — what the user told us, written by the onboarding interview
  (or the persona API): role, site, team, owned_processes, watchlist (metrics
  with personal thresholds), escalation, working_hours, language,
  detail_level, risk_tolerance, channels, data_sources.
- ``derived`` — recomputed from ``interaction_events``' raw fact log by
  ``derive_persona_from_events`` (top schemas/domains/packs, recent focus);
  never written by a user action, and a recompute never touches ``declared``.
- ``onboarding`` — ``{status, source, completed_at}`` marker.

Mirrors ``gxp_core.txn_user_pref``'s proven "emp_id + one JSON-shaped
preference blob" shape for loosely-structured, evolving-over-time data (see
docs/architecture/persona-memory-data-model.md).

Table lives in ``gxp_gen_ai.txn_user_persona`` (+ ``txn_user_persona_hist``,
SCD2 — same pattern as ``saved_canvases``'s ``txn_canvas_hist``), so every
persona change is kept with full history.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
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
from central_reporting_core.employee_identity import resolve_emp_id

TABLE_NAME = "txn_user_persona"
HIST_TABLE_NAME = "txn_user_persona_hist"

_SELECT_COLUMNS = (
    "own_user_id AS owner_id, emp_id, persona_summary_json_obj AS summary_json, persona_upd_dtz AS updated_at"
)

# How many of a user's top schemas/domains/packs make it into the summary —
# a handful is plenty for "what does this person usually work with"; a long
# tail just adds noise to anything reading the summary for personalization.
_TOP_N = 5

# The only keys the onboarding interview / persona API may write into
# ``declared`` — anything else an agent invents is dropped, not stored.
DECLARED_FIELDS = frozenset(
    {
        "role",
        "site",
        "team",
        "owned_processes",
        "watchlist",
        "escalation",
        "working_hours",
        "language",
        "detail_level",
        "risk_tolerance",
        "channels",
        "data_sources",
    }
)


async def get_persona(owner_id: str) -> dict[str, Any] | None:
    """The current persona, or ``None`` if this user has no persona yet
    (nobody's onboarded or derived one for them — never a row of
    empty/default JSON)."""
    await ensure_table()
    rows = await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} WHERE own_user_id = ?",
        (owner_id,),
    )
    if not rows:
        return None
    return _with_summary(rows[0])


def _normalize_summary(summary: Any) -> dict[str, Any]:
    """Lift any stored blob into the declared/derived envelope.

    Legacy rows predate the split and hold the derived keys flat at the top
    level — those become ``{"derived": {...}}`` so every reader sees one
    shape; already-enveloped blobs pass through unchanged."""
    raw = summary if isinstance(summary, dict) else {}
    if any(key in raw for key in ("declared", "derived", "onboarding")):
        normalized = dict(raw)
        for key, default in (("declared", {}), ("derived", {})):
            if not isinstance(normalized.get(key), dict):
                normalized[key] = default
        return normalized
    return {"declared": {}, "derived": raw}


def is_onboarded(summary: dict[str, Any] | None) -> bool:
    if not isinstance(summary, dict):
        return False
    onboarding = summary.get("onboarding")
    return isinstance(onboarding, dict) and onboarding.get("status") == "completed"


async def merge_declared(owner_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Merge user-declared fields into ``declared``, preserving ``derived``
    and ``onboarding``. Keys outside ``DECLARED_FIELDS`` are dropped."""
    accepted = {k: v for k, v in fields.items() if k in DECLARED_FIELDS}
    current = await get_persona(owner_id)
    summary = _normalize_summary(current["summary"] if current else {})
    summary["declared"] = {**summary["declared"], **accepted}
    return await update_persona_summary(owner_id, summary)


async def mark_onboarded(owner_id: str, *, source: str, status: str = "completed") -> dict[str, Any]:
    current = await get_persona(owner_id)
    summary = _normalize_summary(current["summary"] if current else {})
    summary["onboarding"] = {
        "status": status,
        "source": source,
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }
    return await update_persona_summary(owner_id, summary)


async def update_persona_summary(owner_id: str, summary: dict[str, Any]) -> dict[str, Any]:
    """Upsert the summary and append an SCD2 history row — same
    insert-current-plus-append-hist shape as ``saved_canvases._append_hist``."""
    await ensure_table()
    emp_id = await resolve_emp_id(owner_id)
    summary_json = json.dumps(summary, separators=(",", ":"))
    async with connect() as conn:
        if use_postgres_dialect():
            await conn.execute(
                f"INSERT INTO {_table_ref()} (own_user_id, emp_id, persona_summary_json_obj, aud_load_user_id) "
                "VALUES (?, ?, ?, ?) ON CONFLICT (own_user_id) DO UPDATE SET "
                "emp_id = EXCLUDED.emp_id, persona_summary_json_obj = EXCLUDED.persona_summary_json_obj, "
                "persona_upd_dtz = now(), aud_upd_dtz = now()",
                (owner_id, emp_id, summary_json, owner_id),
            )
        else:
            await conn.execute(f"DELETE FROM {_table_ref()} WHERE own_user_id = ?", (owner_id,))
            await conn.execute(
                f"INSERT INTO {_table_ref()} (own_user_id, emp_id, persona_summary_json_obj, aud_load_user_id) "
                "VALUES (?, ?, ?, ?)",
                (owner_id, emp_id, summary_json, owner_id),
            )
        await _append_hist(conn, owner_id=owner_id, emp_id=emp_id, summary_json=summary_json)
    persona = await get_persona(owner_id)
    if persona is None:
        raise RuntimeError("persona upsert failed")
    return persona


async def derive_persona_from_events(owner_id: str) -> dict[str, Any]:
    """Recompute ``derived`` from ``txn_user_interaction_event`` and save.
    Merge-preserving: only the ``derived`` half is replaced — ``declared``
    (the onboarding interview's answers) and ``onboarding`` are never
    touched by a recompute."""
    top_schemas = await interaction_events.top_schemas_for_user(owner_id, limit=_TOP_N)
    top_domains = await interaction_events.top_domains_for_user(owner_id, limit=_TOP_N)
    recent = await interaction_events.list_events_for_user(owner_id, limit=50)
    pack_counts: dict[str, int] = {}
    for event in recent:
        pack = event.get("pack_used")
        if pack:
            pack_counts[pack] = pack_counts.get(pack, 0) + 1
    top_packs = sorted(pack_counts.items(), key=lambda kv: kv[1], reverse=True)[:_TOP_N]

    current = await get_persona(owner_id)
    summary = _normalize_summary(current["summary"] if current else {})
    summary["derived"] = {
        "top_schemas": [r["schema_name"] for r in top_schemas],
        "top_domains": [r["domain_name"] for r in top_domains],
        "top_packs": [p for p, _n in top_packs],
        "interaction_count": len(recent),
        "recent_focus": _recent_focus(recent),
    }
    return await update_persona_summary(owner_id, summary)


def _recent_focus(events: list[dict[str, Any]], *, limit: int = 3) -> list[str]:
    """The user's last few distinct chat questions, truncated — the freshest
    'what are they working on right now' signal the event log carries."""
    focus: list[str] = []
    for event in events:
        if event.get("event_type") != "chat_query":
            continue
        text = str((event.get("detail") or {}).get("text") or "").strip()
        snippet = text[:80]
        if snippet and snippet not in focus:
            focus.append(snippet)
        if len(focus) >= limit:
            break
    return focus


# --- Debounced background re-derivation -----------------------------------
# Fired by interaction_events.record_event after each insert, so the persona
# drifts with real behavior minutes after activity — no scheduler needed.
_REDERIVE_DEBOUNCE_SECONDS = 300.0
_last_derive_monotonic: dict[str, float] = {}
# Strong refs so fire-and-forget tasks aren't GC'd mid-flight (same pattern
# as claude_chat_provider._BACKGROUND_TASKS).
_REDERIVE_TASKS: set[Any] = set()


async def rederive_after_event(owner_id: str) -> None:
    """Best-effort, debounced recompute of ``derived``. Never raises —
    persona upkeep must not be able to break the interaction that triggered
    it. Backgrounded under Postgres so it never slows the caller; inline
    under SQLite, where a fire-and-forget task can outlive a short-lived
    event loop (pytest's asyncio.run) and segfault sqlite's cross-thread
    ``check_same_thread=False`` connections during loop teardown."""
    import asyncio
    import time

    try:
        now = time.monotonic()
        last = _last_derive_monotonic.get(owner_id)
        if last is not None and now - last < _REDERIVE_DEBOUNCE_SECONDS:
            return
        _last_derive_monotonic[owner_id] = now
        from central_reporting_core.db import use_postgres_dialect as _pg

        if _pg():
            task = asyncio.get_running_loop().create_task(_safe_derive(owner_id))
            _REDERIVE_TASKS.add(task)
            task.add_done_callback(_REDERIVE_TASKS.discard)
        else:
            await _safe_derive(owner_id)
    except Exception:  # noqa: BLE001 — upkeep must never break the caller
        pass


async def _safe_derive(owner_id: str) -> None:
    try:
        await derive_persona_from_events(owner_id)
    except Exception:  # noqa: BLE001 — see schedule_rederive
        pass


async def ensure_table() -> None:
    """No-op under Postgres — provisioned by the ``gxp_gen_ai`` migration.
    SQLite still creates its disposable local tables here."""
    if use_postgres_dialect():
        return
    async with connect() as conn:
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref()} ("
            "own_user_id TEXT PRIMARY KEY, emp_id INTEGER, "
            "persona_summary_json_obj TEXT NOT NULL DEFAULT '{}', "
            "persona_upd_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, aud_load_user_id TEXT NOT NULL)"
        )
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_hist_table_ref()} ("
            "own_user_id TEXT NOT NULL, emp_id INTEGER, persona_summary_json_obj TEXT NOT NULL, "
            "persona_upd_dtz TEXT NOT NULL, rec_ver_num INTEGER NOT NULL, "
            "rec_eff_start_dtz TEXT NOT NULL, rec_eff_end_dtz TEXT, scd_curr_ind_flg INTEGER NOT NULL, "
            "actv_type_cd TEXT NOT NULL, aud_load_user_id TEXT NOT NULL, "
            "PRIMARY KEY (own_user_id, rec_ver_num))"
        )


async def _append_hist(conn: Any, *, owner_id: str, emp_id: int | None, summary_json: str) -> None:
    version_rows = await fetch_rows(
        await conn.execute(
            f"SELECT COALESCE(MAX(rec_ver_num), 0) + 1 AS next_ver FROM {_hist_table_ref()} WHERE own_user_id = ?",
            (owner_id,),
        )
    )
    next_ver = int(version_rows[0]["next_ver"]) if version_rows else 1
    action = "INSERT" if next_ver == 1 else "UPDATE"
    await conn.execute(
        f"UPDATE {_hist_table_ref()} SET rec_eff_end_dtz = CURRENT_TIMESTAMP, scd_curr_ind_flg = ? "
        "WHERE own_user_id = ? AND scd_curr_ind_flg = ?",
        (False, owner_id, True),
    )
    await conn.execute(
        f"INSERT INTO {_hist_table_ref()} "
        "(own_user_id, emp_id, persona_summary_json_obj, persona_upd_dtz, rec_ver_num, "
        "rec_eff_start_dtz, scd_curr_ind_flg, actv_type_cd, aud_load_user_id) "
        "VALUES (?, ?, ?, CURRENT_TIMESTAMP, ?, CURRENT_TIMESTAMP, ?, ?, ?)",
        (owner_id, emp_id, summary_json, next_ver, True, action, owner_id),
    )


def _table_ref() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(TABLE_NAME)}"
    return TABLE_NAME


def _hist_table_ref() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(HIST_TABLE_NAME)}"
    return HIST_TABLE_NAME


def _with_summary(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.pop("summary_json", "{}")
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else {}
    except json.JSONDecodeError:
        parsed = {}
    row["summary"] = _normalize_summary(parsed)
    return row
