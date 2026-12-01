"""Daily, in-process readiness checks for live reporting surfaces.

The agent orchestrator can run in more than one pod.  Every process starts a
small scheduler, but PostgreSQL's advisory lock plus a daily run record makes
one pod the effective worker.  This keeps the proof of concept deployable
without requiring Kubernetes CronJob ownership while retaining an auditable
result in RDS.

The job first collects deterministic evidence by re-running live widget
bindings. When attention is required, a bounded, tool-free agent interprets
that evidence and stores a short operational diagnosis. It never alters a
dashboard.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from central_reporting_agent import saved_canvases, saved_dashboards
from central_reporting_agent.canvas_builder import preflight_canvas_sections
from central_reporting_agent.framework import readiness as framework_readiness
from central_reporting_core.db import (
    GXP_GEN_AI_SCHEMA,
    connect,
    query,
    quote_ident,
    rows,
    use_postgres_dialect,
    use_rds,
)

LOGGER = logging.getLogger(__name__)

TABLE_NAME = "txn_dashboard_readiness_run"
_SELECT_COLUMNS = (
    "run_id AS id, run_dt AS run_date, run_status_cd AS status, run_started_dtz AS started_at, "
    "run_finished_dtz AS finished_at, run_result_json_obj AS result_json, run_error_tx AS error_text"
)
_POSTGRES_LOCK_KEY = 204_100_001
_LOCAL_RUN_LOCK = asyncio.Lock()


@dataclass(frozen=True)
class SchedulerSettings:
    """Environment-controlled scheduler settings.

    Real Postgres (``rds``) deployments are enabled by default. SQLite
    remains a consciously local-only workflow, so it never starts a hidden
    background job unless an operator explicitly opts in.
    """

    enabled: bool
    hour_utc: int
    minute_utc: int
    run_on_startup: bool
    agent_enabled: bool

    @classmethod
    def from_environment(cls) -> "SchedulerSettings":
        # use_postgres_dialect() reads as "is this real Postgres" (currently
        # identical to use_rds()); this gates whether a background job that
        # writes to gxp_gen_ai.txn_dashboard_readiness_run auto-starts at all.
        # SQLite remains opt-in-only via the env var overrides below, since
        # it's a consciously local-only workflow.
        raw_enabled = os.getenv("DASHBOARD_READINESS_SCHEDULER_ENABLED")
        enabled = use_postgres_dialect() if raw_enabled is None else _is_truthy(raw_enabled)
        hour_utc, minute_utc = _parse_utc_time(os.getenv("DASHBOARD_READINESS_SCHEDULE_UTC", "06:00"))
        raw_startup = os.getenv("DASHBOARD_READINESS_RUN_ON_STARTUP")
        run_on_startup = use_postgres_dialect() if raw_startup is None else _is_truthy(raw_startup)
        raw_agent_enabled = os.getenv("DASHBOARD_READINESS_AGENT_ENABLED")
        agent_enabled = enabled if raw_agent_enabled is None else _is_truthy(raw_agent_enabled)
        return cls(
            enabled=enabled,
            hour_utc=hour_utc,
            minute_utc=minute_utc,
            run_on_startup=run_on_startup,
            agent_enabled=agent_enabled,
        )


def _is_truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_utc_time(value: str) -> tuple[int, int]:
    try:
        hour_text, minute_text = value.strip().split(":", 1)
        hour, minute = int(hour_text), int(minute_text)
    except (AttributeError, ValueError) as error:
        raise ValueError("DASHBOARD_READINESS_SCHEDULE_UTC must use HH:MM (for example 06:00).") from error
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("DASHBOARD_READINESS_SCHEDULE_UTC must use a valid UTC time between 00:00 and 23:59.")
    return hour, minute


def seconds_until_next_run(now: datetime, settings: SchedulerSettings) -> float:
    """Calculate the next configured UTC run, always strictly in the future."""
    if now.tzinfo is None:
        raise ValueError("scheduler time must be timezone-aware")
    utc_now = now.astimezone(timezone.utc)
    target = utc_now.replace(hour=settings.hour_utc, minute=settings.minute_utc, second=0, microsecond=0)
    if target <= utc_now:
        target += timedelta(days=1)
    return (target - utc_now).total_seconds()


async def run_scheduler(
    settings: SchedulerSettings,
    stop_event: asyncio.Event,
    diagnose: "ReadinessDiagnoser | None" = None,
) -> None:
    """Run the readiness check at startup (optional) and then once per UTC day."""
    if not settings.enabled:
        return
    if settings.run_on_startup:
        await _run_safely(diagnose if settings.agent_enabled else None)
    while not stop_event.is_set():
        delay = seconds_until_next_run(datetime.now(timezone.utc), settings)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
        except TimeoutError:
            await _run_safely(diagnose if settings.agent_enabled else None)


async def _run_safely(diagnose: "ReadinessDiagnoser | None" = None) -> None:
    try:
        result = await run_daily_readiness(diagnose=diagnose)
        if result is not None:
            LOGGER.info(
                "dashboard readiness completed: %s checked, %s ready, %s no data, %s errors",
                result["checked"],
                result["ready"],
                result["no_data"],
                result["errors"],
            )
    except Exception:
        LOGGER.exception("dashboard readiness run failed")


async def run_daily_readiness(
    now: datetime | None = None,
    *,
    diagnose: "ReadinessDiagnoser | None" = None,
) -> dict[str, Any] | None:
    """Preflight all persisted live dashboard bindings once for the UTC date.

    Returns ``None`` when another pod already owns or has completed today's
    run.  The same function is intentionally callable by a future admin route
    or an external scheduler without changing the readiness semantics.
    """
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    run_date = current.date().isoformat()
    async with _single_runner() as acquired:
        if not acquired:
            LOGGER.info("dashboard readiness skipped; another pod holds the lock")
            return None
        await ensure_table()
        run_id = await _claim_run(run_date, current)
        if run_id is None:
            LOGGER.info("dashboard readiness skipped; already completed for %s", run_date)
            return None
        try:
            result = await _preflight_live_bindings()
        except Exception as error:
            await _finish_run(
                run_id,
                status="error",
                result={"checked": 0, "ready": 0, "no_data": 0, "errors": 1, "details": []},
                error=_safe_error(error),
            )
            raise
        status = "ready" if result["errors"] == 0 and result["no_data"] == 0 else "attention"
        if status == "attention" and diagnose is not None:
            try:
                result["agent_diagnosis"] = await diagnose(_agent_report(run_date, result))
            except Exception as error:
                # The deterministic readiness evidence is still useful even
                # when the optional agent call cannot complete.
                result["agent_diagnosis_error"] = _safe_error(error)
                LOGGER.exception("dashboard readiness agent diagnosis failed")
        await _finish_run(run_id, status=status, result=result)
        return {"id": run_id, "run_date": run_date, "status": status, **result}


async def latest_dashboard_readiness_for_owner(owner_id: str) -> dict[str, Any]:
    """Return the latest daily result scoped to one dashboard owner.

    Scheduler rows are intentionally shared infrastructure records.  The API
    must never expose another user's dashboard ids, binding details, or an
    agent diagnosis generated from those details, so the result is projected
    against the caller's currently saved dashboard ids.
    """
    await ensure_table()
    run_rows = await query(
        f"SELECT {_SELECT_COLUMNS} FROM {_table_ref()} "
        "WHERE run_finished_dtz IS NOT NULL ORDER BY run_started_dtz DESC LIMIT 1"
    )
    if not run_rows:
        return {
            "status": "not_run",
            "run_date": None,
            "finished_at": None,
            "checked": 0,
            "ready": 0,
            "no_data": 0,
            "errors": 0,
            "details": [],
        }

    row = run_rows[0]
    try:
        raw_result = json.loads(row.get("result_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        raw_result = {}
    result = raw_result if isinstance(raw_result, dict) else {}
    dashboards = await saved_dashboards.list_dashboards(owner_id)
    allowed_ids = {str(dashboard["id"]) for dashboard in dashboards}
    details = [
        detail
        for detail in result.get("details", [])
        if isinstance(detail, dict)
        and detail.get("surface") == "dashboard"
        and str(detail.get("surface_id")) in allowed_ids
    ]
    return {
        "status": row.get("status") or "unknown",
        "run_date": row.get("run_date"),
        "finished_at": row.get("finished_at"),
        "checked": len(details),
        "ready": sum(detail.get("status") == "ready" for detail in details),
        "no_data": sum(detail.get("status") == "no_data" for detail in details),
        "errors": sum(detail.get("status") in {"error", "invalid", "unsupported"} for detail in details),
        "details": details,
    }


async def _preflight_live_bindings() -> dict[str, Any]:
    details: list[dict[str, Any]] = []
    canvases, dashboards = await asyncio.gather(
        saved_canvases.list_canvases_for_readiness(),
        saved_dashboards.list_all_dashboards(),
    )

    for canvas in canvases:
        outcomes = await preflight_canvas_sections(canvas.get("sections"))
        details.extend(
            {
                "surface": "canvas",
                "surface_id": canvas["id"],
                "binding": outcome["index"],
                "kind": outcome["kind"],
                "status": outcome["status"],
                **({"detail": outcome["detail"]} if outcome.get("detail") else {}),
            }
            for outcome in outcomes
        )

    for dashboard in dashboards:
        widgets = dashboard.get("dashboard", {}).get("widgets", [])
        for index, widget in enumerate(widgets if isinstance(widgets, list) else []):
            # "note" is narrative-only; "staticSnapshot" is a pre-rendered widget
            # tree ingested as-is (e.g. via Source Bridge) with no live binding to
            # preflight — neither should surface as an "unsupported" readiness gap.
            if not isinstance(widget, dict) or widget.get("kind") in framework_readiness.UNBOUND_WIDGET_KINDS:
                continue
            section = framework_readiness.widget_to_section(widget)
            if section is None:
                details.append(
                    {
                        "surface": "dashboard",
                        "surface_id": dashboard["id"],
                        "binding": str(widget.get("id") or index),
                        "kind": str(widget.get("kind") or "unknown"),
                        "status": "unsupported",
                    }
                )
                continue
            outcome = (await preflight_canvas_sections([section]))[0]
            details.append(
                {
                    "surface": "dashboard",
                    "surface_id": dashboard["id"],
                    "binding": str(widget.get("id") or index),
                    "kind": outcome["kind"],
                    "status": outcome["status"],
                    **({"detail": outcome["detail"]} if outcome.get("detail") else {}),
                }
            )

    return {
        "checked": len(details),
        "ready": sum(detail["status"] == "ready" for detail in details),
        "no_data": sum(detail["status"] == "no_data" for detail in details),
        "errors": sum(detail["status"] in {"error", "invalid", "unsupported"} for detail in details),
        "details": details,
    }


def _agent_report(run_date: str, result: dict[str, Any]) -> dict[str, Any]:
    """Limit the agent to the evidence already collected by the preflight."""
    attention = [
        detail for detail in result["details"] if detail["status"] in {"no_data", "error", "invalid", "unsupported"}
    ]
    return {
        "run_date": run_date,
        "checked": result["checked"],
        "ready": result["ready"],
        "no_data": result["no_data"],
        "errors": result["errors"],
        "attention": attention[:50],
    }


@asynccontextmanager
async def _single_runner():
    # A Postgres advisory lock only coordinates across processes if the
    # acquire/release pair shares one held connection — true for a real rds
    # connection, but not guaranteed under local_dev's stateless Lambda-bridge
    # technique (every execute() there is an independent invoke), so a
    # concurrent local-dev run could fail to actually exclude. Not a concern
    # in a real multi-pod rds deployment, which is the only place this
    # coordination is load-bearing.
    if not use_rds():
        async with _LOCAL_RUN_LOCK:
            yield True
        return

    async with connect() as conn:
        lock_rows = await rows(await conn.execute("SELECT pg_try_advisory_lock(?) AS acquired", (_POSTGRES_LOCK_KEY,)))
        acquired = bool(lock_rows and lock_rows[0].get("acquired"))
        if not acquired:
            yield False
            return
        try:
            yield True
        finally:
            with suppress(Exception):
                await conn.execute("SELECT pg_advisory_unlock(?)", (_POSTGRES_LOCK_KEY,))


async def ensure_table() -> None:
    """No-op under Postgres — ``txn_dashboard_readiness_run`` is provisioned
    by the ``gxp_gen_ai`` migration, never created at request time (see
    ADR-0008). SQLite still creates its disposable local table here."""
    if use_postgres_dialect():
        return
    async with connect() as conn:
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_table_ref()} ("
            "run_id TEXT PRIMARY KEY, run_dt TEXT NOT NULL UNIQUE, run_status_cd TEXT NOT NULL, "
            "run_started_dtz TEXT NOT NULL, run_finished_dtz TEXT, "
            "run_result_json_obj TEXT NOT NULL DEFAULT '{}', run_error_tx TEXT, "
            "aud_load_user_id TEXT, aud_upd_dtz TEXT)"
        )


async def _claim_run(run_date: str, started_at: datetime) -> str | None:
    run_id = "dr_" + uuid.uuid4().hex[:18]
    async with connect() as conn:
        await conn.execute(
            f"INSERT INTO {_table_ref()} (run_id, run_dt, run_status_cd, run_started_dtz, aud_load_user_id) "
            "VALUES (?, ?, 'running', ?, 'SYSTEM') ON CONFLICT (run_dt) DO NOTHING",
            (run_id, run_date, started_at),
        )
    claimed = await query(f"SELECT run_id AS id FROM {_table_ref()} WHERE run_dt = ?", (run_date,))
    return run_id if claimed and claimed[0]["id"] == run_id else None


async def _finish_run(
    run_id: str,
    *,
    status: str,
    result: dict[str, Any],
    error: str | None = None,
) -> None:
    async with connect() as conn:
        await conn.execute(
            f"UPDATE {_table_ref()} SET run_status_cd = ?, run_finished_dtz = CURRENT_TIMESTAMP, "
            "run_result_json_obj = ?, run_error_tx = ?, aud_upd_dtz = CURRENT_TIMESTAMP WHERE run_id = ?",
            (status, json.dumps(result, separators=(",", ":")), error, run_id),
        )


def _table_ref() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(TABLE_NAME)}"
    return TABLE_NAME


def _safe_error(error: Exception) -> str:
    return " ".join(str(error).split())[:500] or type(error).__name__


SchedulerRunner = Callable[[SchedulerSettings, asyncio.Event], Awaitable[None]]
ReadinessDiagnoser = Callable[[dict[str, Any]], Awaitable[str]]
