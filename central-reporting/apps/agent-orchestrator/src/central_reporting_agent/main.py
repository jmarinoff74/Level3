"""FastAPI app for the TakGen demo.

Exposes:
  * REST /api/metrics, /api/metric-trend, /api/metric-forecast,
    /api/metric-heatmap, /api/entities, /api/summary, /api/leaderboard
                                                     → metric warehouse data
  * REST /api/dbx/*                                 → lab-investigation /
                                                       microbiology-QC data
  * POST /chatkit                                   → ChatKit transport
  * POST /api/voice/live-session                   → GPT-Live voice session
                                                       from the browser's SDP
                                                       offer (client delegation)
  * /api/bridge/*                                    → Source Bridge (see
                                                       central_reporting_agent.bridge.routes)

Run:
    uv run uvicorn chat_backend.main:app --reload
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from typing import Any

from chatkit.server import StreamingResult
from dotenv import load_dotenv

load_dotenv()

# Default to the regional OpenAI hostname unless the operator has explicitly
# overridden it. Must run before the OpenAI/Agents SDKs are imported so every
# client picks up the right `base_url`.
DEFAULT_OPENAI_BASE_URL = "https://us.api.openai.com/v1"
if not (os.environ.get("OPENAI_BASE_URL") or "").strip():
    os.environ["OPENAI_BASE_URL"] = DEFAULT_OPENAI_BASE_URL

from fastapi import Depends, FastAPI, HTTPException, Request, Response, UploadFile  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from central_reporting_agent.activity import hub as activity_hub  # noqa: E402
from central_reporting_agent.app_config import (  # noqa: E402
    assistant_label,
    get_app_config,
    lower_is_better,
    public_app_config,
)
from central_reporting_agent.chat_server import TakGenServer  # noqa: E402
from central_reporting_agent import canvas_builder, dashboard_readiness  # noqa: E402
from central_reporting_agent.framework import flags, inprocess_mcp, registry, runtime  # noqa: E402
from central_reporting_agent.framework.datasets import QuerySpec, QuerySpecError  # noqa: E402
from central_reporting_agent.dashboard_readiness import SchedulerSettings, run_scheduler  # noqa: E402
from central_reporting_core.auth import (  # noqa: E402
    EntraAuthenticationMiddleware,
    EntraSettings,
    EntraTokenValidator,
    request_identity,
)
from central_reporting_core.db import query as db_query, source_label, use_postgres_dialect  # noqa: E402
from central_reporting_core.db import METRIQHUB_SCHEMA  # noqa: E402
from central_reporting_core import modeling  # noqa: E402
from central_reporting_core.openai_secrets import resolve_openai_api_key  # noqa: E402
from central_reporting_core.query_cache import consume_invalidation_events, query_cache  # noqa: E402
from central_reporting_agent import chat_attachments, interaction_events, live_voice, persona, persona_context  # noqa: E402
from central_reporting_agent import saved_canvases, saved_dashboards  # noqa: E402
from central_reporting_core.dbx_connector import analytics, catalog, connection, nl_to_query, query_spec  # noqa: E402
from central_reporting_agent import bridge  # noqa: E402
from central_reporting_agent.bridge.canvas import adherence_packs  # noqa: E402
from central_reporting_agent.bridge.routes import router as bridge_router  # noqa: E402
from central_reporting_agent.reports.routes import router as reports_router  # noqa: E402
from central_reporting_agent.reports.one_routes import router as one_reports_router  # noqa: E402

# Schema-qualified on purpose: the local-dev Lambda-bridge technique (see
# the parent takeda/CLAUDE.md's "Local DB Access" recipe) has no
# session-level search_path, so an unqualified `ref_metric`/`txn_metric_dtl`
# would silently resolve against whatever same-named table happens to sit in
# the connecting role's default schema instead of the real warehouse tables.
# Every FROM/JOIN below must use these, not bare names.
REF_METRIC = f"{METRIQHUB_SCHEMA}.ref_metric"
TXN_METRIC_DTL = f"{METRIQHUB_SCHEMA}.txn_metric_dtl"
METRIC_CACHE_TABLES = (REF_METRIC, TXN_METRIC_DTL)
METRIC_QUERY_TIMEOUT_SECONDS = max(1.0, float(os.getenv("METRIC_QUERY_TIMEOUT_SECONDS", "12")))
METRIC_BACKGROUND_QUERY_TIMEOUT_SECONDS = max(
    METRIC_QUERY_TIMEOUT_SECONDS,
    float(os.getenv("METRIC_BACKGROUND_QUERY_TIMEOUT_SECONDS", "300")),
)
METRIC_MCP_TOOL_TIMEOUT_SECONDS = max(1.0, float(os.getenv("METRIC_MCP_TOOL_TIMEOUT_SECONDS", "15")))
_BACKGROUND_CACHE_WARM = ContextVar("background_cache_warm", default=False)

# ---------------------------------------------------------------------------
# Lifespan — start/stop the agent (and the RDS pool, if configured) alongside the app
# ---------------------------------------------------------------------------


async def _reattach_byop_mirrors() -> None:
    """Best-effort: restore in-process BYOP thread mirrors after a restart."""
    from central_reporting_agent import byop_thread_mirror
    from central_reporting_agent.bridge import sessions as bridge_sessions

    try:
        rows = await bridge_sessions.list_active_chat_linked_sessions()
    except Exception:  # noqa: BLE001 — startup nicety, never blocks boot
        logging.getLogger(__name__).warning("could not scan for chat-linked bridge sessions", exc_info=True)
        return
    for row in rows:
        thread_id = (row.get("state") or {}).get("chat_thread_id")
        if thread_id:
            byop_thread_mirror.register_mirror(owner_id=row["owner_id"], session_id=row["id"], thread_id=str(thread_id))
    if rows:
        logging.getLogger(__name__).info("re-attached %d BYOP thread mirror(s)", len(rows))


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Resolve OPENAI_API_KEY (env first, else AWS Secrets Manager) before any
    # OpenAI client is constructed below, so the SDK's implicit env pickup
    # sees a real key either way.
    await asyncio.to_thread(resolve_openai_api_key)
    # Before any domain surface is built, so the first request already sees the
    # live domain kill switches. A no-op without CONFIGCAT_SDK_KEY.
    await asyncio.to_thread(flags.configure)
    # Fail closed by default. AUTH_MODE=disabled is an explicit, ignored local
    # demo escape hatch; Entra is the normal runtime boundary.
    app.state.entra_validator = EntraTokenValidator(EntraSettings.from_environment())
    # Prepare opted-in demo fixtures before connections/background tasks start.
    await asyncio.to_thread(registry.initialize_datasets)
    # Domain MCP servers run inside this process; their own lifespans carry the
    # background work (metadata refresh, cache invalidation) they used to do in
    # their standalone containers.
    domain_servers = inprocess_mcp.running_servers()
    await domain_servers.__aenter__()
    server = TakGenServer()
    await server.aconnect()
    app.state.chat = server
    runtime.configure_mcp_tool_caller(
        lambda domain_id, tool_name, arguments: _call_domain_mcp(server, domain_id, tool_name, arguments)
    )
    cache_stop = asyncio.Event()
    cache_task = (
        asyncio.create_task(
            consume_invalidation_events(query_cache, cache_stop, consumer_name="agent-orchestrator"),
            name="query-cache-invalidator",
        )
        if query_cache.kafka_enabled
        else None
    )
    warm_task = asyncio.create_task(_warm_home_cache(server), name="home-cache-warmer")
    # Re-attach BYOP thread mirrors for chat-linked sessions that were still
    # in flight when the process last stopped (mirrors are in-process tasks).
    asyncio.create_task(_reattach_byop_mirrors(), name="byop-mirror-reattach")
    pack_warm_stop = asyncio.Event()
    pack_warm_task = asyncio.create_task(
        adherence_packs.warm_packs_forever(pack_warm_stop), name="adherence-pack-warmer"
    )
    scheduler_stop = asyncio.Event()
    scheduler_settings = SchedulerSettings.from_environment()
    scheduler_task = (
        asyncio.create_task(
            run_scheduler(
                scheduler_settings,
                scheduler_stop,
                diagnose=server.diagnose_dashboard_readiness,
            ),
            name="dashboard-readiness-scheduler",
        )
        if scheduler_settings.enabled
        else None
    )
    app.state.dashboard_readiness_scheduler_enabled = scheduler_settings.enabled
    try:
        yield
    finally:
        runtime.configure_mcp_tool_caller(None)
        await asyncio.to_thread(flags.close)
        cache_stop.set()
        warm_task.cancel()
        with suppress(asyncio.CancelledError):
            await warm_task
        pack_warm_stop.set()
        pack_warm_task.cancel()
        with suppress(asyncio.CancelledError):
            await pack_warm_task
        if cache_task is not None:
            cache_task.cancel()
            with suppress(asyncio.CancelledError):
                await cache_task
        await query_cache.close()
        scheduler_stop.set()
        if scheduler_task is not None:
            scheduler_task.cancel()
            with suppress(asyncio.CancelledError):
                await scheduler_task
        await server.aclose()
        await domain_servers.__aexit__(None, None, None)
        from central_reporting_core.db import close_pg_pool

        await close_pg_pool()
        await bridge.close_pool()


# ROOT_PATH is the prefix the API gateway serves us under ("/cr-poc" in dev2),
# already stripped from the request path by the gateway's overwrite:path rule.
# Routing works either way, but without it FastAPI generates root-relative URLs
# — /docs would fetch /openapi.json instead of /cr-poc/openapi.json, and the
# schema would carry no servers entry for generated clients. Empty locally.
app = FastAPI(
    title="TakGen Pharma demo backend",
    lifespan=lifespan,
    root_path=os.getenv("ROOT_PATH", "").rstrip("/"),
)
app.add_middleware(EntraAuthenticationMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "https://cr-poc.ic-dev.man.aws.takeda.io"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(bridge_router)
app.include_router(reports_router)
app.include_router(one_reports_router)


def get_chat(request: Request) -> TakGenServer:
    return request.app.state.chat


async def _cached_value(namespace: str, payload: Any, build: Any, ttl_seconds: int | None = None) -> Any:
    """Cache metric SQL templates by their source tables; DBX stays uncached by events."""
    tables = METRIC_CACHE_TABLES if not namespace.startswith("api:dbx_") else ()
    return await query_cache.get_or_set(namespace, payload, build, tables=tables, ttl_seconds=ttl_seconds)


async def _call_domain_mcp(
    server: TakGenServer,
    domain_id: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call a domain's MCP tool in-process and return its result payload. The
    ``server`` argument is unused — kept so every REST call site keeps the same
    shape whichever chat provider is running."""
    del server
    if registry.get(domain_id) is None:
        raise HTTPException(503, f"The {domain_id!r} data domain is not enabled in this deployment")
    try:
        return await asyncio.wait_for(
            inprocess_mcp.call_tool(domain_id, tool_name, arguments),
            timeout=METRIC_MCP_TOOL_TIMEOUT_SECONDS,
        )
    except inprocess_mcp.DomainUnavailableError as error:
        raise HTTPException(503, str(error)) from error


async def _metric_catalog(server: TakGenServer) -> dict[str, Any]:
    catalog = await _call_domain_mcp(server, "metriqhub", "inspect_metric_catalog")
    if catalog.get("status") != "ready":
        raise RuntimeError("The metric catalogue is not ready")
    return catalog


async def _optional_metric_catalog(server: TakGenServer) -> dict[str, Any] | None:
    """The metric catalogue when it is installed and ready, else None."""
    try:
        return await _metric_catalog(server)
    except Exception:
        return None


def _live_catalog_values(catalog: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    dimensions = catalog.get("dimensions")
    values = dimensions.get(kind, []) if isinstance(dimensions, dict) else []
    return [
        item
        for item in values
        if isinstance(item, dict) and isinstance(item.get("value"), str) and int(item.get("live_slices") or 0) > 0
    ]


def _summary_from_catalog(catalog: dict[str, Any]) -> dict[str, Any]:
    summary_value = catalog.get("summary")
    summary: dict[str, Any] = summary_value if isinstance(summary_value, dict) else {}
    counts_value = summary.get("dimension_value_counts")
    counts: dict[str, Any] = counts_value if isinstance(counts_value, dict) else {}
    categories = [
        {"value": item["value"], "frequency": int(item.get("slices") or 0)}
        for item in _live_catalog_values(catalog, "category")
    ]
    return {
        "metric_slices": int(summary.get("metric_slices") or 0),
        "distinct_metrics": int(summary.get("distinct_metrics") or 0),
        "brands": int(counts.get("brand") or 0),
        "sites": int(counts.get("site") or 0),
        "observations": int(summary.get("live_metric_slices") or 0),
        "latest_period": None,
        "categories": categories,
    }


def _metric_slice_from_search(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "metric_id": row.get("metric_id"),
        "metric": row.get("metric_nm"),
        "range_cd": row.get("metric_range_cd"),
        "brand": row.get("brand"),
        "opu": row.get("opu"),
        "site": row.get("site"),
        "category": row.get("category"),
        "latest_period": row.get("period"),
        "latest_actual": row.get("actual"),
        "latest_target": row.get("target"),
        "latest_delta": row.get("delta_to_prev"),
    }


async def _home_metrics_from_catalog(
    server: TakGenServer,
    catalog: dict[str, Any],
    *,
    limit: int,
) -> list[dict[str, Any]]:
    """Fetch a balanced set of latest rows only for catalogue-proven live metrics."""
    metric_names = [item["value"] for item in _live_catalog_values(catalog, "metric_name")]
    if not metric_names:
        return []
    bounded_limit = max(1, min(int(limit), 500))
    per_metric = max(4, min(50, (bounded_limit + len(metric_names) - 1) // len(metric_names)))

    async def fetch_metric(metric_name: str) -> list[dict[str, Any]]:
        payload = await _call_domain_mcp(
            server,
            "metriqhub",
            "search_metric_transactions",
            {
                "filters": {
                    "dimensions": {"metric_name": metric_name},
                    "has_value": True,
                    "include_latest_transaction": True,
                    "limit": per_metric,
                }
            },
        )
        rows = payload.get("rows")
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    results = await asyncio.gather(
        *(fetch_metric(metric_name) for metric_name in metric_names),
        return_exceptions=True,
    )
    successful = [rows for rows in results if isinstance(rows, list)]
    if not successful:
        raise RuntimeError("No live metric query completed successfully")

    # Round-robin keeps a large metric from crowding every other live KPI out.
    balanced: list[dict[str, Any]] = []
    max_rows = max((len(rows) for rows in successful), default=0)
    for index in range(max_rows):
        for rows in successful:
            if index < len(rows):
                balanced.append(_metric_slice_from_search(rows[index]))
                if len(balanced) >= bounded_limit:
                    return balanced
    return balanced


async def _warm_home_cache(server: TakGenServer) -> None:
    """Precompute the expensive home reads without delaying API startup."""
    warm_token = _BACKGROUND_CACHE_WARM.set(True)
    metrics_payload = {
        "source": "mcp-catalog-v1",
        "metric_name": None,
        "opu": None,
        "site": None,
        "brand": None,
        "category": None,
        "range_cd": None,
        "has_actual": True,
        "limit": 200,
    }
    try:
        catalog = await _metric_catalog(server)
    except Exception:
        _BACKGROUND_CACHE_WARM.reset(warm_token)
        return
    builders = [
        _cached_value(
            "api:summary",
            {"source": "mcp-catalog-v1"},
            lambda: asyncio.sleep(0, result=_summary_from_catalog(catalog)),
        ),
        _cached_value(
            "api:metrics",
            metrics_payload,
            lambda: _home_metrics_from_catalog(server, catalog, limit=200),
        ),
        _cached_value(
            "api:app_config",
            {"source": "mcp-catalog-v1"},
            lambda: public_app_config(catalog),
        ),
    ]
    try:
        results = await asyncio.gather(*builders, return_exceptions=True)
        home_rows = results[1] if len(results) > 1 and isinstance(results[1], list) else []
        site_metrics = list(
            dict.fromkeys(
                row["metric"]
                for row in home_rows
                if isinstance(row, dict)
                and isinstance(row.get("metric"), str)
                and row.get("site")
                and row.get("latest_actual") is not None
            )
        )
        configured = [metric for metric in get_app_config().leaderboard_metrics if metric in site_metrics]
        panel_metrics = list(dict.fromkeys([*configured, *site_metrics]))[:3]
        leaderboard_builders = []
        for metric in panel_metrics:
            payload = {
                "metric": metric,
                "dimension": "site",
                "period": None,
                "direction": "best",
                "limit": 8,
            }
            leaderboard_builders.append(
                _cached_value(
                    "api:leaderboard",
                    payload,
                    lambda metric_name=metric: _leaderboard_uncached(metric_name),
                )
            )
        await asyncio.gather(*leaderboard_builders, return_exceptions=True)
        # The dashboard editor's entity dropdowns (has_actual=true, no other
        # dims — the shape PropertiesPanel/FiltersBar fire on first widget
        # selection) each cost a cold EXISTS-probe aggregation; fired
        # concurrently on a cold cache they raced the query budget into a
        # 504 burst after every restart. Warm exactly those keys.
        entity_builders = []
        for entity_kind in ("opu", "site", "brand", "category", "metric", "range_cd", "period"):
            entity_payload = {
                "kind": entity_kind,
                "q": None,
                "limit": 200,
                "metric_name": None,
                "opu": None,
                "site": None,
                "brand": None,
                "category": None,
                "range_cd": None,
                "period": None,
                "has_actual": True,
            }
            entity_builders.append(
                _cached_value(
                    "api:entities",
                    entity_payload,
                    lambda k=entity_kind: _entities_uncached(k, limit=200, has_actual=True),
                )
            )
        await asyncio.gather(*entity_builders, return_exceptions=True)
        # Prime the exact data routes used by the KPI-posture starter prompt.
        # These targeted MCP reads run after startup and make the first agent
        # canvas request a cache hit instead of a cold RDS aggregation.
        for section in (
            {"kind": "posture", "limit": 12},
            {"kind": "heatmap", "rowKind": "metric_nm"},
        ):
            try:
                await canvas_builder._build_section(section)
            except Exception:
                continue
    finally:
        _BACKGROUND_CACHE_WARM.reset(warm_token)


# ---------------------------------------------------------------------------
# DB helper — metric warehouse
# ---------------------------------------------------------------------------


async def query(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    timeout_seconds = (
        METRIC_BACKGROUND_QUERY_TIMEOUT_SECONDS if _BACKGROUND_CACHE_WARM.get() else METRIC_QUERY_TIMEOUT_SECONDS
    )
    try:
        async with asyncio.timeout(timeout_seconds):
            return await db_query(sql, params)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail=(f"Metric Warehouse query exceeded {timeout_seconds:g} seconds. Retry after the cache warms."),
        ) from exc


def canvas_owner(request: Request) -> str:
    # Entra username (UPN/email), not oid — see ADR-0008: the gxp_gen_ai
    # ownership column convention (txn_threads.user_id et al.) is already
    # populated with this shape of value, not a numeric emp_id or oid.
    return request_identity(request).username


class CanvasCreateRequest(BaseModel):
    title: str | None = None
    sections: list[dict[str, Any]] = Field(default_factory=list)
    thread_id: str | None = None


class CanvasPatchRequest(BaseModel):
    title: str | None = None
    sections: list[dict[str, Any]] | None = None
    append_sections: list[dict[str, Any]] | None = None
    report_params: dict[str, Any] | None = None


class CanvasRenderRequest(BaseModel):
    """Optional one-off report-generator parameters for this render only —
    omit to use whatever's saved on the canvas (see saved_canvases.render_canvas)."""

    report_params: dict[str, Any] | None = None


class DashboardCreateRequest(BaseModel):
    id: str | None = None
    title: str | None = None
    subtitle: str | None = None
    dashboard: dict[str, Any] = Field(default_factory=dict)


class DashboardPatchRequest(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    dashboard: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# REST: leaderboards & live feed — metric warehouse
# ---------------------------------------------------------------------------

_DIMENSION_COLUMN = {
    "site": "site_nm",
    "brand": "prod_brand_nm",
    "opu": "opu_desc",
}


@app.get("/api/leaderboard")
async def leaderboard(
    metric: str,
    dimension: str = "site",
    period: str | None = None,
    direction: str = "best",
    limit: int = 8,
) -> dict[str, Any]:
    return await _cached_value(
        "api:leaderboard",
        {
            "metric": metric,
            "dimension": dimension,
            "period": period,
            "direction": direction,
            "limit": limit,
        },
        lambda: _leaderboard_uncached(metric, dimension, period, direction, limit),
    )


async def _leaderboard_uncached(
    metric: str,
    dimension: str = "site",
    period: str | None = None,
    direction: str = "best",
    limit: int = 8,
) -> dict[str, Any]:
    """Ranked dimensional view for one metric.

    Args:
        metric: substring on ref_metric.metric_nm.
        dimension: which axis to rank by — site / brand / opu.
        period: ISO month-end date. Omit to use the metric's most recent.
        direction: ``"best"`` (leaders) or ``"worst"`` (laggards).
            Orientation is metric-aware: for configured lower-is-better metrics
            ``"best"`` returns the smallest values.
        limit: how many rows to return.
    """
    col = _DIMENSION_COLUMN.get(dimension)
    if col is None:
        raise HTTPException(400, f"unknown dimension {dimension!r}")
    scope = _metric_scope("r")
    metric_match = _metric_name_match("r")

    # Resolve the period — most recent month with actuals for this metric.
    if period is None:
        row = await query(
            "SELECT MAX(t.metric_range_end_dt) AS p "
            f"FROM   {REF_METRIC} r JOIN {TXN_METRIC_DTL} t ON t.metric_id=r.metric_id "
            f"WHERE  {scope} AND {metric_match} AND t.metric_actl_num IS NOT NULL",
            (f"%{metric.lower()}%",),
        )
        period = row[0]["p"] if row and row[0]["p"] else None
    if period is None:
        return {"metric": metric, "dimension": dimension, "period": None, "rows": []}

    lower_better = lower_is_better(metric)
    order = "ASC" if (lower_better == (direction == "best")) else "DESC"

    sql = (
        f"SELECT r.{col} AS name, "
        f"       MAX(r.opu_desc) AS opu, "
        f"       AVG(t.metric_actl_num) AS value, "
        f"       AVG(t.metric_tgt_val)  AS target, "
        f"       MAX(r.metric_area_desc) AS category "
        f"FROM   {REF_METRIC} r JOIN {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id "
        f"WHERE  {scope} "
        f"  AND  {metric_match} "
        f"  AND  t.metric_range_end_dt = ? "
        f"  AND  t.metric_actl_num IS NOT NULL "
        f"  AND  r.{col} IS NOT NULL "
        f"GROUP  BY r.{col} "
        f"ORDER  BY value {order} "
        f"LIMIT  ?"
    )
    rows = await query(sql, (f"%{metric.lower()}%", period, int(limit)))
    return {
        "metric": metric,
        "dimension": dimension,
        "period": period,
        "direction": direction,
        "lower_is_better": lower_better,
        "rows": rows,
    }


@app.get("/api/feed/stream")
async def feed_stream() -> StreamingResponse:
    """SSE stream of recent metric observations — drives the login ticker.

    Cycles through a fixed window of the most-recent rows that carry an
    actual value, emitting one row every ~1.4s. No agent / no MCP — this
    is purely a visual heartbeat so the login screen feels alive.
    """

    async def gen():
        import asyncio
        import itertools
        import json as jsonlib

        sql = (
            "SELECT r.metric_nm AS metric, r.opu_desc AS opu, r.site_nm AS site, "
            "       r.prod_brand_nm AS brand, r.metric_area_desc AS category, "
            "       t.metric_range_end_dt AS period, "
            "       t.metric_actl_num AS actual, t.metric_tgt_val AS target "
            f"FROM   {REF_METRIC} r JOIN {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id "
            f"WHERE  {_metric_scope('r')} AND t.metric_actl_num IS NOT NULL "
            "ORDER BY t.metric_range_end_dt DESC, r.metric_nm "
            "LIMIT 240"
        )
        rows = await query(sql)
        if not rows:
            yield b"event: empty\ndata: {}\n\n"
            return
        for row in itertools.cycle(rows):
            payload = jsonlib.dumps(row, default=str)
            yield f"data: {payload}\n\n".encode("utf-8")
            try:
                await asyncio.sleep(1.4)
            except asyncio.CancelledError:
                break

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# REST: dashboard data — metric warehouse
# ---------------------------------------------------------------------------


@app.get("/api/metrics")
async def metrics(
    metric_name: str | None = None,
    opu: str | None = None,
    site: str | None = None,
    brand: str | None = None,
    category: str | None = None,
    range_cd: str | None = None,
    has_actual: bool = False,
    limit: int = 200,
    server: TakGenServer = Depends(get_chat),
) -> list[dict[str, Any]]:
    use_catalog = has_actual and not any((metric_name, opu, site, brand, category, range_cd))

    async def build() -> list[dict[str, Any]]:
        if use_catalog:
            catalog = await _metric_catalog(server)
            return await _home_metrics_from_catalog(server, catalog, limit=limit)
        return await _metrics_uncached(
            metric_name,
            opu,
            site,
            brand,
            category,
            range_cd,
            has_actual,
            limit,
        )

    return await _cached_value(
        "api:metrics",
        {
            "source": "mcp-catalog-v1" if use_catalog else "direct-sql-v1",
            "metric_name": metric_name,
            "opu": opu,
            "site": site,
            "brand": brand,
            "category": category,
            "range_cd": range_cd,
            "has_actual": has_actual,
            "limit": limit,
        },
        build,
    )


async def _metrics_uncached(
    metric_name: str | None = None,
    opu: str | None = None,
    site: str | None = None,
    brand: str | None = None,
    category: str | None = None,
    range_cd: str | None = None,
    has_actual: bool = False,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Catalogue of metric slices joined with their latest observation.

    ``has_actual=true`` filters out slices that have no recorded actual at
    all, which is useful when the caller wants to show only live metrics on a
    dashboard.
    """
    materialized = "MATERIALIZED " if use_postgres_dialect() else ""
    candidates = (
        f"WITH ranked_candidates AS {materialized}("
        "SELECT r.metric_id, r.metric_nm, r.metric_range_cd, "
        "       r.prod_brand_nm, r.opu_desc, r.site_nm, r.metric_area_desc, "
        "       ROW_NUMBER() OVER (PARTITION BY r.metric_nm ORDER BY r.metric_id) AS metric_rank "
        f"FROM {REF_METRIC} r "
        f"WHERE {_metric_scope('r')}"
    )
    params: list[Any] = []
    if metric_name:
        candidates += f" AND {_metric_contains_match('r.metric_nm')}"
        params.append(f"%{metric_name.lower()}%")
    if opu:
        candidates += f" AND {_metric_contains_match('r.opu_desc')}"
        params.append(f"%{opu.lower()}%")
    if site:
        candidates += f" AND {_metric_contains_match('r.site_nm')}"
        params.append(f"%{site.lower()}%")
    if brand:
        candidates += f" AND {_metric_contains_match('r.prod_brand_nm')}"
        params.append(f"%{brand.lower()}%")
    if category:
        candidates += f" AND {_metric_contains_match('r.metric_area_desc')}"
        params.append(f"%{category.lower()}%")
    if range_cd:
        candidates += " AND r.metric_range_cd = ?"
        params.append(range_cd.upper())
    if has_actual:
        candidates += (
            " AND EXISTS ("
            f"SELECT 1 FROM {TXN_METRIC_DTL} actual_txn "
            "WHERE actual_txn.metric_id = r.metric_id "
            "AND actual_txn.metric_actl_num IS NOT NULL)"
        )
    candidates += (
        "), candidates AS ("
        "SELECT metric_id, metric_nm, metric_range_cd, prod_brand_nm, "
        "       opu_desc, site_nm, metric_area_desc "
        "FROM ranked_candidates "
        "ORDER BY metric_rank, metric_nm, metric_id LIMIT ?) "
    )
    params.append(int(limit))
    sql = candidates + (
        "SELECT r.metric_id, r.metric_nm AS metric, r.metric_range_cd AS range_cd, "
        "       r.prod_brand_nm AS brand, r.opu_desc AS opu, r.site_nm AS site, "
        "       r.metric_area_desc AS category, latest.metric_range_end_dt AS latest_period, "
        "       latest.metric_actl_num AS latest_actual, "
        "       latest.metric_tgt_val AS latest_target, "
        "       latest.diff_metric_actl_to_prev AS latest_delta "
        "FROM candidates r "
        "LEFT JOIN LATERAL ("
        "    SELECT t.metric_range_end_dt, t.metric_actl_num, t.metric_tgt_val, "
        "           t.diff_metric_actl_to_prev "
        f"    FROM {TXN_METRIC_DTL} t "
        "    WHERE t.metric_id = r.metric_id AND t.metric_actl_num IS NOT NULL "
        "    ORDER BY t.metric_range_end_dt DESC LIMIT 1"
        ") latest ON TRUE "
        " ORDER BY latest.metric_range_end_dt IS NULL, "
        "latest.metric_range_end_dt DESC, r.metric_nm, r.opu_desc, r.site_nm LIMIT ?"
    )
    params.append(int(limit))
    return await query(sql, tuple(params))


@app.get("/api/metric-trend")
async def metric_trend(
    metric_name: str,
    opu: str | None = None,
    site: str | None = None,
    range_cd: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 240,
    server: TakGenServer = Depends(get_chat),
) -> dict[str, Any]:
    return await _cached_value(
        "api:metric_trend",
        {
            "source": "metric-mcp-v1",
            "metric_name": metric_name,
            "opu": opu,
            "site": site,
            "range_cd": range_cd,
            "start_date": start_date,
            "end_date": end_date,
            "limit": limit,
        },
        lambda: _metric_trend_from_mcp(
            server,
            metric_name,
            opu,
            site,
            range_cd,
            start_date,
            end_date,
            limit,
        ),
    )


async def _metric_trend_from_mcp(
    server: TakGenServer,
    metric_name: str,
    opu: str | None = None,
    site: str | None = None,
    range_cd: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 240,
) -> dict[str, Any]:
    """Use the optimized MCP read, then aggregate matched slices by period."""
    selected_range = (range_cd or "RM").upper()
    filters: dict[str, Any] = {
        "metric_name": metric_name,
        "range_cd": selected_range,
        # The MCP row cap is across slices and periods. Use its bounded maximum
        # so a broad OPU still yields a complete period series to aggregate.
        "limit": 2000,
    }
    if opu:
        filters["opu"] = opu
    if site:
        filters["site"] = site
    if start_date:
        filters["start_date"] = start_date
    if end_date:
        filters["end_date"] = end_date

    try:
        payload = await _call_domain_mcp(server, "metriqhub", "get_metric_trend", {"filters": filters})
    except RuntimeError as error:
        # A slice the MCP tool refuses (an OPU/metric combination with no rows
        # under the selected range) is a data condition, not a server fault —
        # fall back to the direct SQL trend so the widget renders NO DATA (or
        # the LIKE-matched series) instead of a 500 storm.
        logging.getLogger(__name__).warning(
            "get_metric_trend MCP failed for metric=%r opu=%r site=%r (%s); using SQL fallback",
            metric_name,
            opu,
            site,
            error,
        )
        return await _metric_trend_uncached(metric_name, opu, site, selected_range, start_date, end_date, limit)
    raw_rows = payload.get("rows")
    groups: dict[str, dict[str, list[float]]] = {}
    if isinstance(raw_rows, list):
        for row in raw_rows:
            if not isinstance(row, dict) or row.get("actual") is None or row.get("period") is None:
                continue
            period = str(row["period"])
            group = groups.setdefault(period, {"actual": [], "target": []})
            group["actual"].append(float(row["actual"]))
            if row.get("target") is not None:
                group["target"].append(float(row["target"]))

    bounded_limit = max(1, min(int(limit), 240))
    rows = [
        {
            "period": period,
            "actual": sum(values["actual"]) / len(values["actual"]),
            "target": (sum(values["target"]) / len(values["target"]) if values["target"] else None),
        }
        for period, values in sorted(groups.items())
    ][-bounded_limit:]
    trend_line = modeling.lowess_trend(
        [row["period"] for row in rows],
        [row["actual"] for row in rows],
    )
    return {
        "metric": metric_name,
        "opu": opu,
        "site": site,
        "rows": rows,
        "trend": trend_line,
    }


async def _metric_trend_uncached(
    metric_name: str,
    opu: str | None = None,
    site: str | None = None,
    range_cd: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 240,
) -> dict[str, Any]:
    """Time series for one metric slice (averages across matched metric_ids).

    Defaults to the RM (rolling month) range when the caller doesn't specify
    one — without it, LM/PM/RM/RYTD readings for the same periods get pooled
    into a single series, which is a blend of different aggregation windows,
    not repeat observations of one thing. Matches the production
    trending/forecasting tools' own `metric_range_cd` default.
    """
    range_cd = range_cd or "RM"
    sql = (
        "SELECT t.metric_range_end_dt AS period, "
        "       AVG(t.metric_actl_num) AS actual, "
        "       AVG(t.metric_tgt_val)  AS target "
        f"FROM   {REF_METRIC} r JOIN {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id "
        f"WHERE  {_metric_scope('r')} "
        "AND LOWER(r.metric_nm) LIKE ? AND t.metric_actl_num IS NOT NULL"
    )
    params: list[Any] = [f"%{metric_name.lower()}%"]
    if opu:
        sql += " AND LOWER(r.opu_desc) LIKE ?"
        params.append(f"%{opu.lower()}%")
    if site:
        sql += " AND LOWER(r.site_nm) LIKE ?"
        params.append(f"%{site.lower()}%")
    if range_cd:
        sql += " AND r.metric_range_cd = ?"
        params.append(range_cd.upper())
    if start_date:
        sql += " AND t.metric_range_end_dt >= ?"
        params.append(start_date)
    if end_date:
        sql += " AND t.metric_range_end_dt <= ?"
        params.append(end_date)
    sql += " GROUP BY t.metric_range_end_dt ORDER BY t.metric_range_end_dt LIMIT ?"
    params.append(int(limit))
    rows = await query(sql, tuple(params))
    trend_line = modeling.lowess_trend(
        [r["period"] for r in rows],
        [r["actual"] for r in rows],
    )
    return {"metric": metric_name, "opu": opu, "site": site, "rows": rows, "trend": trend_line}


@app.get("/api/metric-forecast")
async def metric_forecast(
    metric_name: str,
    opu: str | None = None,
    site: str | None = None,
    range_cd: str | None = None,
    horizon: int = modeling.DEFAULT_HORIZON,
) -> dict[str, Any]:
    return await _cached_value(
        "api:metric_forecast",
        {
            "metric_name": metric_name,
            "opu": opu,
            "site": site,
            "range_cd": range_cd,
            "horizon": horizon,
        },
        lambda: _metric_forecast_uncached(metric_name, opu, site, range_cd, horizon),
    )


async def _metric_forecast_uncached(
    metric_name: str,
    opu: str | None = None,
    site: str | None = None,
    range_cd: str | None = None,
    horizon: int = modeling.DEFAULT_HORIZON,
) -> dict[str, Any]:
    """Actual history (regularized to monthly) plus a projected forecast.

    Used by the live Sandbox dashboard forecast widget. No trend line here —
    that's what the `trend` widget/section is for; this endpoint is
    deliberately just original data + forecasted points. Defaults to RM for
    the same reason as `/api/metric-trend` — see that docstring.
    """
    range_cd = range_cd or "RM"
    sql = (
        "SELECT t.metric_range_end_dt AS period, "
        "       AVG(t.metric_actl_num) AS actual "
        f"FROM   {REF_METRIC} r JOIN {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id "
        f"WHERE  {_metric_scope('r')} "
        "AND LOWER(r.metric_nm) LIKE ? AND t.metric_actl_num IS NOT NULL"
    )
    params: list[Any] = [f"%{metric_name.lower()}%"]
    if opu:
        sql += " AND LOWER(r.opu_desc) LIKE ?"
        params.append(f"%{opu.lower()}%")
    if site:
        sql += " AND LOWER(r.site_nm) LIKE ?"
        params.append(f"%{site.lower()}%")
    if range_cd:
        sql += " AND r.metric_range_cd = ?"
        params.append(range_cd.upper())
    sql += " GROUP BY t.metric_range_end_dt ORDER BY t.metric_range_end_dt"
    rows = await query(sql, tuple(params))

    horizon = max(1, min(int(horizon or modeling.DEFAULT_HORIZON), modeling.MAX_HORIZON))
    raw_periods = [r["period"] for r in rows if r.get("actual") is not None]
    raw_values = [r["actual"] for r in rows if r.get("actual") is not None]
    if len(raw_values) < 2:
        return {
            "metric": metric_name,
            "opu": opu,
            "site": site,
            "history": {"periods": [], "values": []},
            "forecast": {"periods": [], "values": [], "lower": [], "upper": []},
            "model": None,
            "modelReason": "Not enough history to forecast.",
        }

    periods, values = modeling.regularize_monthly(raw_periods, raw_values)
    result = modeling.forecast_series(values, horizon=horizon)
    future = modeling.future_periods(periods, horizon)
    return {
        "metric": metric_name,
        "opu": opu,
        "site": site,
        "history": {"periods": periods, "values": values},
        "forecast": {
            "periods": future,
            "values": result.values,
            "lower": result.lower,
            "upper": result.upper,
        },
        "model": result.model,
        "modelReason": result.reason,
    }


@app.get("/api/metric-heatmap")
async def metric_heatmap(
    row_kind: str = "metric_nm",
    metric_name: str | None = None,
    opu: str | None = None,
    site: str | None = None,
    brand: str | None = None,
    category: str | None = None,
    range_cd: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    periods: int = 18,
) -> dict[str, Any]:
    return await _cached_value(
        "api:metric_heatmap",
        {
            "row_kind": row_kind,
            "metric_name": metric_name,
            "opu": opu,
            "site": site,
            "brand": brand,
            "category": category,
            "range_cd": range_cd,
            "start_date": start_date,
            "end_date": end_date,
            "periods": periods,
        },
        lambda: _metric_heatmap_uncached(
            row_kind,
            metric_name,
            opu,
            site,
            brand,
            category,
            range_cd,
            start_date,
            end_date,
            periods,
        ),
    )


async def _metric_heatmap_uncached(
    row_kind: str = "metric_nm",
    metric_name: str | None = None,
    opu: str | None = None,
    site: str | None = None,
    brand: str | None = None,
    category: str | None = None,
    range_cd: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    periods: int = 18,
) -> dict[str, Any]:
    """Transaction-level heatmap data used by live dashboard widgets.

    This intentionally mirrors the canvas heatmap grain: rows are grouped by a
    chosen metric dimension and columns are metric_range_end_dt periods. The
    dashboard stores only this semantic binding, so reopening a dashboard
    re-runs the aggregation against current RDS data or the explicit local
    SQLite fallback.
    """
    row_columns = {
        "metric_nm": "metric_nm",
        "kpi_category": "metric_area_desc",
        "opu_desc": "opu_desc",
    }
    row_column = row_columns.get(row_kind)
    if row_column is None:
        raise HTTPException(400, f"unknown row_kind {row_kind!r}")

    # Default to the RM (rolling month) range for the same reason
    # _metric_trend_uncached does: pooling LM/PM/RM/RYTD readings of the same
    # periods averages DIFFERENT aggregation windows into one cell — a blend,
    # not repeat observations. It is also what makes the unfiltered Matrix
    # default computable at all under local_dev's Lambda-bridge technique:
    # the RM scope prunes the
    # ref side enough for the planner to nested-loop the (metric_id,
    # metric_range_end_dt) composite index (verified live: >30s pooled →
    # ~0.5s RM-scoped). An explicit range_cd still wins.
    selected_range = (range_cd or "RM").upper()

    sql = (
        f"SELECT r.{row_column} AS name, "
        "       t.metric_range_end_dt AS period, "
        "       AVG(t.metric_actl_num) AS value, "
        "       AVG(t.metric_tgt_val) AS target "
        f"FROM   {REF_METRIC} r JOIN {TXN_METRIC_DTL} t ON t.metric_id = r.metric_id "
        f"WHERE  {_metric_scope('r')} "
        f"AND t.metric_actl_num IS NOT NULL AND r.{row_column} IS NOT NULL"
    )
    params: list[Any] = []
    if metric_name:
        sql += " AND LOWER(r.metric_nm) LIKE ?"
        params.append(f"%{metric_name.lower()}%")
    if opu:
        sql += " AND LOWER(r.opu_desc) LIKE ?"
        params.append(f"%{opu.lower()}%")
    if site:
        sql += " AND LOWER(r.site_nm) LIKE ?"
        params.append(f"%{site.lower()}%")
    if brand:
        sql += " AND LOWER(r.prod_brand_nm) LIKE ?"
        params.append(f"%{brand.lower()}%")
    if category:
        sql += " AND LOWER(r.metric_area_desc) LIKE ?"
        params.append(f"%{category.lower()}%")
    sql += " AND r.metric_range_cd = ?"
    params.append(selected_range)
    if start_date:
        sql += " AND t.metric_range_end_dt >= ?"
        params.append(start_date)
    if end_date:
        sql += " AND t.metric_range_end_dt <= ?"
        params.append(end_date)

    # Bound the period window IN SQL, not after the fact: trimming to the
    # latest N periods in Python still made the database aggregate EVERY
    # period of the full transaction table first — fine on warm cache, a
    # repeatable 504 on the unfiltered Matrix default under local_dev's
    # Lambda-bridge technique.
    # The window itself must come from a SAMPLE of metric_ids walked through
    # the (metric_id, metric_range_end_dt DESC) composite index — periods are
    # shared across metrics by the ETL, and txn_metric_dtl has NO standalone
    # metric_range_end_dt index, so a plain `SELECT DISTINCT period ... ORDER
    # BY DESC` is itself a full-table sort (verified live: it made every
    # slice time out). Same sampled-subquery shape as /api/entities' period
    # path. An explicit start_date already bounds the scan.
    if periods > 0 and not start_date:
        sql += (
            " AND t.metric_range_end_dt IN ("
            "SELECT DISTINCT s.metric_range_end_dt "
            f"FROM {TXN_METRIC_DTL} s "
            f"WHERE s.metric_id IN (SELECT r2.metric_id FROM {REF_METRIC} r2 WHERE {_metric_scope('r2')} LIMIT 25) "
            "AND s.metric_actl_num IS NOT NULL "
            "ORDER BY s.metric_range_end_dt DESC LIMIT ?)"
        )
        params.append(int(periods))

    sql += f" GROUP BY r.{row_column}, t.metric_range_end_dt ORDER BY r.{row_column}, t.metric_range_end_dt"
    rows = await query(sql, tuple(params))

    if periods > 0:
        # Safety trim only — the SQL window above already bounds the scan.
        latest_periods = sorted({row["period"] for row in rows if row.get("period")})[-int(periods) :]
        keep = set(latest_periods)
        rows = [row for row in rows if row.get("period") in keep]

    return {"row_kind": row_kind, "rows": rows}


@app.get("/api/entities")
async def entities(
    kind: str,
    q: str | None = None,
    limit: int = 200,
    metric_name: str | None = None,
    opu: str | None = None,
    site: str | None = None,
    brand: str | None = None,
    category: str | None = None,
    range_cd: str | None = None,
    period: str | None = None,
    has_actual: bool = False,
) -> list[dict[str, Any]]:
    return await _cached_value(
        "api:entities",
        {
            "kind": kind,
            "q": q,
            "limit": limit,
            "metric_name": metric_name,
            "opu": opu,
            "site": site,
            "brand": brand,
            "category": category,
            "range_cd": range_cd,
            "period": period,
            "has_actual": has_actual,
        },
        lambda: _entities_uncached(
            kind, q, limit, metric_name, opu, site, brand, category, range_cd, period, has_actual
        ),
    )


async def _entities_uncached(
    kind: str,
    q: str | None = None,
    limit: int = 200,
    metric_name: str | None = None,
    opu: str | None = None,
    site: str | None = None,
    brand: str | None = None,
    category: str | None = None,
    range_cd: str | None = None,
    period: str | None = None,
    has_actual: bool = False,
) -> list[dict[str, Any]]:
    """Distinct dimension values, optionally constrained to live metric slices.

    Dashboard editors use ``has_actual=true`` with the other selected
    dimensions so a user is only offered combinations that can render data.
    The unfiltered behaviour remains available for generic catalogue views.
    """
    mapping = {
        "brand": "r.prod_brand_nm",
        "site": "r.site_nm",
        "opu": "r.opu_desc",
        "category": "r.metric_area_desc",
        "entity_type": "r.metric_class_ind_desc",
        "metric": "r.metric_nm",
        "range_cd": "r.metric_range_cd",
        "period": "t.metric_range_end_dt",
    }
    column = mapping.get(kind)
    if column is None:
        raise HTTPException(400, f"unknown kind {kind!r}")

    if kind == "period":
        # The generic ref×txn GROUP BY below full-scans txn_metric_dtl
        # (10M+ rows, no index leading on metric_range_end_dt) — over
        # local_dev's Lambda-bridge technique that exceeds even the
        # gateway's 30s hard cap, so this endpoint 504'd on every home-page
        # load there. Periods are a shared reporting grid across metrics, so
        # sampling a bounded set of in-scope metric_ids and walking the
        # (metric_id, metric_range_end_dt DESC) index per id yields the
        # same period list at a tiny fraction of the cost. `frequency`
        # then counts only the sampled slice — it is used purely for
        # ordering.
        ref_filters = ""
        params = []
        for value, db_column in (
            (metric_name, "r.metric_nm"),
            (opu, "r.opu_desc"),
            (site, "r.site_nm"),
            (brand, "r.prod_brand_nm"),
            (category, "r.metric_area_desc"),
        ):
            if value:
                ref_filters += f" AND LOWER({db_column}) LIKE ?"
                params.append(f"%{value.lower()}%")
        if range_cd:
            ref_filters += " AND r.metric_range_cd = ?"
            params.append(range_cd.upper())
        sql = (
            "SELECT t.metric_range_end_dt AS value, COUNT(*) AS frequency "
            f"FROM (SELECT r.metric_id FROM {REF_METRIC} r "
            f"WHERE {_metric_scope('r')}{ref_filters} LIMIT 100) m "
            f"JOIN {TXN_METRIC_DTL} t ON t.metric_id = m.metric_id "
            "WHERE t.metric_range_end_dt IS NOT NULL"
        )
        if has_actual:
            sql += " AND t.metric_actl_num IS NOT NULL"
        if q:
            sql += " AND LOWER(CAST(t.metric_range_end_dt AS TEXT)) LIKE ?"
            params.append(f"%{q.lower()}%")
        if period:
            sql += " AND t.metric_range_end_dt = ?"
            params.append(period)
        sql += " GROUP BY t.metric_range_end_dt ORDER BY frequency DESC, value LIMIT ?"
        params.append(max(1, min(int(limit), 1000)))
        return await query(sql, tuple(params))

    live_only = has_actual or bool(period)
    sql = "SELECT " + column + f" AS value, COUNT(*) AS frequency FROM {REF_METRIC} r"
    sql += f" WHERE {_metric_scope('r')} AND " + column + " IS NOT NULL"
    params: list[Any] = []
    if live_only:
        # EXISTS probe instead of the previous JOIN + whole-table GROUP BY:
        # joining 10M+ txn rows just to know "has at least one actual" full-
        # scanned txn_metric_dtl and (over the lambda bridge) blew the
        # gateway's 30s cap — every has_actual=true picker on the dashboard
        # editor 504'd. The probe walks the (metric_id, ...) index once per
        # ref slice (thousands, not millions). `frequency` now counts
        # qualifying metric SLICES per value rather than txn rows — it only
        # ever ordered the dropdown, and slice-count is the saner popularity
        # proxy anyway.
        sql += (
            f" AND EXISTS (SELECT 1 FROM {TXN_METRIC_DTL} t "
            "WHERE t.metric_id = r.metric_id AND t.metric_actl_num IS NOT NULL"
        )
        if period:
            sql += " AND t.metric_range_end_dt = ?"
            params.append(period)
        sql += ")"
    if q:
        sql += f" AND LOWER({column}) LIKE ?"
        params.append(f"%{q.lower()}%")
    for value, db_column in (
        (metric_name, "r.metric_nm"),
        (opu, "r.opu_desc"),
        (site, "r.site_nm"),
        (brand, "r.prod_brand_nm"),
        (category, "r.metric_area_desc"),
    ):
        if value:
            sql += f" AND LOWER({db_column}) LIKE ?"
            params.append(f"%{value.lower()}%")
    if range_cd:
        sql += " AND r.metric_range_cd = ?"
        params.append(range_cd.upper())
    sql += f" GROUP BY {column} ORDER BY frequency DESC, value LIMIT ?"
    params.append(max(1, min(int(limit), 1000)))
    return await query(sql, tuple(params))


@app.get("/api/summary")
async def summary(server: TakGenServer = Depends(get_chat)) -> dict[str, Any]:
    async def build() -> dict[str, Any]:
        return _summary_from_catalog(await _metric_catalog(server))

    return await _cached_value(
        "api:summary",
        {"source": "mcp-catalog-v1"},
        build,
    )


def _metric_scope(alias: str) -> str:
    if use_postgres_dialect():
        return f"{alias}.group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'"
    return "1=1"


def _metric_name_match(alias: str) -> str:
    """Use the RDS trigram index while preserving SQLite compatibility."""
    return _metric_contains_match(f"{alias}.metric_nm")


def _metric_contains_match(column: str) -> str:
    if use_postgres_dialect():
        return f"{column} ILIKE ?"
    return f"LOWER({column}) LIKE ?"


# ---------------------------------------------------------------------------
# REST: DBX (Databricks/EDB) data — lab investigations & microbiology QC
# ---------------------------------------------------------------------------
#
# Curated, hand-written queries (not LLM-generated) back every endpoint here
# deliberately, so the Home page stays fast/predictable regardless of what
# the chat agent's NL layer is doing. `/api/dbx/query` is the one exception —
# it's the ad hoc "ask your data" passthrough, and goes through the same
# read-only validator (central_reporting_core.dbx_connector.query_spec) either way.


@app.get("/api/dbx/summary")
async def dbx_summary() -> dict[str, Any]:
    return await _cached_value("api:dbx_summary", {}, _dbx_summary_uncached)


async def _dbx_summary_uncached() -> dict[str, Any]:
    """Headline counters for the home page."""
    investigations = await analytics.investigation_summary()
    microbiology = await analytics.microbiology_out_of_limit_counts()
    return {**investigations, **microbiology}


@app.get("/api/dbx/investigations")
async def dbx_investigations(
    status: str | None = None,
    owning_group: str | None = None,
    result_classification: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    return await _cached_value(
        "api:dbx_investigations",
        {
            "status": status,
            "owning_group": owning_group,
            "result_classification": result_classification,
            "limit": limit,
        },
        lambda: _dbx_investigations_uncached(status, owning_group, result_classification, limit),
    )


async def _dbx_investigations_uncached(
    status: str | None,
    owning_group: str | None,
    result_classification: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    filters: list[dict[str, Any]] = []
    if status:
        filters.append({"column": "Status_Name", "operator": "eq", "value": status})
    if owning_group:
        filters.append({"column": "Owning Group", "operator": "ilike", "value": f"*{owning_group}*"})
    if result_classification:
        filters.append({"column": "Result Classification", "operator": "eq", "value": result_classification})
    result = query_spec.validate(
        {
            "table": "trkw_glbl_lab_investigation_vw",
            "filters": filters,
            "order": "opened_dt.desc",
            "limit": limit,
        }
    )
    if not result.ok or result.spec is None:
        raise HTTPException(400, result.reason)
    return await connection.fetch(result.spec)


@app.get("/api/dbx/investigations/trend")
async def dbx_investigations_trend(owning_group: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    return await _cached_value(
        "api:dbx_investigations_trend",
        {"owning_group": owning_group, "status": status},
        lambda: analytics.investigation_monthly_trend(owning_group=owning_group, status=status),
    )


@app.get("/api/dbx/microbiology/trend")
async def dbx_microbiology_trend(
    test_type: str | None = None, site: str | None = None, limit: int = 500
) -> list[dict[str, Any]]:
    return await _cached_value(
        "api:dbx_microbiology_trend",
        {"test_type": test_type, "site": site, "limit": limit},
        lambda: analytics.microbiology_trend(test_type=test_type, site=site, limit=limit),
    )


# ---------------------------------------------------------------- domain datasets
# Generic, registry-backed reads for any domain that offers a DatasetProvider.
# Capabilities never name a domain (ADR-0010), so a new domain gets these two
# routes for free instead of another bespoke endpoint pair.


class DomainQueryRequest(BaseModel):
    dataset: str
    dimensions: list[str] | None = None
    measures: list[dict[str, Any]] | None = None
    filters: list[dict[str, Any]] | None = None
    order: list[str] | None = None
    limit: int | None = None


def _dataset_provider_or_404(domain_id: str) -> Any:
    provider = registry.dataset_provider(domain_id)
    if provider is None:
        raise HTTPException(404, f"domain {domain_id!r} is not installed or offers no datasets")
    return provider


@app.get("/api/domain/{domain_id}/datasets")
async def domain_datasets(domain_id: str) -> list[dict[str, Any]]:
    """What this domain offers to query, for a data picker or the agent."""
    provider = _dataset_provider_or_404(domain_id)
    infos = await provider.list_datasets()
    return [
        {
            "name": info.name,
            "label": info.label,
            "description": info.description,
            "columns": [{"name": c.name, "type": c.type, "label": c.label} for c in info.columns],
        }
        for info in infos
    ]


@app.post("/api/domain/{domain_id}/query")
async def domain_query(domain_id: str, payload: DomainQueryRequest) -> dict[str, Any]:
    """One QuerySpec in, one ResultSet out — the same contract canvas, saved
    dashboards and note bindings use, exposed to the frontend."""
    provider = _dataset_provider_or_404(domain_id)
    try:
        spec = QuerySpec.from_dict(payload.model_dump(exclude_none=True))
    except QuerySpecError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        result = await provider.query(spec)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "columns": [{"name": c.name, "type": c.type, "label": c.label} for c in result.columns],
        "rows": [dict(row) for row in result.rows],
        "meta": dict(result.meta),
    }


@app.get("/api/dbx/tables")
async def dbx_tables() -> list[dict[str, str]]:
    """The approved table catalogue — powers the frontend's data-picker UI."""
    return [{"table": t.name, "schema": t.schema, "description": t.description} for t in catalog.all_tables()]


@app.get("/api/dbx/entities")
async def dbx_entities(kind: str, limit: int = 200) -> list[str]:
    """Distinct values for one dimension — sites/test types/owning groups."""
    mapping = {
        "site": ("gmsgq_moda_ripa_rpt_sample_mart_t", "site_name"),
        "test_type": ("gmsgq_moda_ripa_rpt_sample_mart_t", "test_type_desc"),
        "owning_group": ("trkw_glbl_lab_investigation_vw", "Owning Group"),
        "result_classification": ("trkw_glbl_lab_investigation_vw", "Result Classification"),
        "status": ("trkw_glbl_lab_investigation_vw", "Status_Name"),
    }
    pair = mapping.get(kind)
    if pair is None:
        raise HTTPException(400, f"unknown kind {kind!r}")
    table, column = pair
    return await _cached_value(
        "api:dbx_entities",
        {"kind": kind, "limit": limit},
        lambda: analytics.distinct_values(table, column, limit=limit),
    )


class DbxQueryRequest(BaseModel):
    question: str


@app.post("/api/dbx/query")
async def dbx_query(payload: DbxQueryRequest) -> dict[str, Any]:
    """Ad hoc natural-language question against the approved DBX tables."""
    result = await nl_to_query.ask(payload.question)
    if not result.ok or result.spec is None:
        raise HTTPException(400, result.reason or "Could not build a safe query for that question.")
    return {"table": result.spec.table, "rows": result.rows}


class DbxFetchRequest(BaseModel):
    table: str
    columns: list[str] | None = None
    filters: list[dict[str, Any]] | None = None
    order: str | None = None
    limit: int | None = None


@app.post("/api/dbx/fetch")
async def dbx_fetch(payload: DbxFetchRequest) -> dict[str, Any]:
    """Structured (non-NL) fetch for a caller that already has a query spec —
    e.g. a Sandbox dbxChart/dbxTable widget replaying its stored binding."""
    result = query_spec.validate(payload.model_dump(exclude_none=True))
    if not result.ok or result.spec is None:
        raise HTTPException(400, result.reason)
    rows = await connection.fetch(result.spec)
    return {"table": result.spec.table, "rows": rows}


@app.get("/api/dbx/feed/stream")
async def dbx_feed_stream() -> StreamingResponse:
    """SSE stream of recent microbiology readings — drives the login ticker.

    Cycles through a fixed window of the most-recent readings, emitting one
    row every ~1.4s. No agent involved — this is purely a visual heartbeat so
    the login screen feels alive.
    """

    async def gen():
        import asyncio
        import itertools
        import json as jsonlib

        rows = await analytics.microbiology_trend(limit=240)
        if not rows:
            yield b"event: empty\ndata: {}\n\n"
            return
        for row in itertools.cycle(rows):
            payload = jsonlib.dumps(row, default=str)
            yield f"data: {payload}\n\n".encode("utf-8")
            try:
                await asyncio.sleep(1.4)
            except asyncio.CancelledError:
                break

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@app.get("/api/app-config")
async def app_config(server: TakGenServer = Depends(get_chat)) -> dict[str, Any]:
    async def build() -> dict[str, Any]:
        # The whole frontend boots off this payload, including the app rail, so
        # it must survive a disabled or not-yet-warm metric warehouse.
        return await public_app_config(await _optional_metric_catalog(server))

    return await _cached_value(
        "api:app_config",
        {"source": "mcp-catalog-v1"},
        build,
        # This payload carries the app rail, so a live flag flip must not sit
        # behind the default multi-hour TTL. Without ConfigCat the enabled set
        # is fixed for the process and the normal TTL applies.
        ttl_seconds=flags.poll_interval_seconds() if flags.is_configured() else None,
    )


# ---------------------------------------------------------------------------
# REST: saved Studio canvases
# ---------------------------------------------------------------------------


@app.get("/api/canvases")
async def list_saved_canvases(request: Request) -> list[dict[str, Any]]:
    return await saved_canvases.list_canvases(canvas_owner(request))


@app.post("/api/canvases")
async def create_saved_canvas(payload: CanvasCreateRequest, request: Request) -> dict[str, Any]:
    return await saved_canvases.create_canvas(
        owner_id=canvas_owner(request),
        title=payload.title,
        sections=payload.sections,
        thread_id=payload.thread_id,
    )


@app.patch("/api/canvases/{canvas_id}")
async def update_saved_canvas(
    canvas_id: str,
    payload: CanvasPatchRequest,
    request: Request,
) -> dict[str, Any]:
    updated = await saved_canvases.update_canvas(
        owner_id=canvas_owner(request),
        canvas_id=canvas_id,
        title=payload.title,
        sections=payload.sections,
        append_sections=payload.append_sections,
        report_params=payload.report_params,
    )
    if updated is None:
        raise HTTPException(404, "saved canvas not found")
    return updated


class CanvasSectionRenderRequest(BaseModel):
    """One canvas section spec, rendered on its own."""

    section: dict[str, Any]
    report_params: dict[str, Any] | None = None


@app.post("/api/canvases/render-section")
async def render_canvas_section(payload: CanvasSectionRenderRequest) -> dict[str, Any]:
    """Render a single section spec to a widget tree, without saving anything.

    Lets a caller snapshot one section — the dashboard's pin flow needs the
    rendered tree for a section kind that has no live dashboard-widget
    equivalent yet. Thin wrapper over the same builder the canvas uses, so a
    snapshot can never diverge from what the canvas showed.
    """
    from central_reporting_agent import canvas_builder

    tree = await canvas_builder.build_canvas([payload.section], payload.report_params)
    children = tree.get("children") if isinstance(tree, dict) else None
    if not children:
        raise HTTPException(400, "that section did not render to anything")
    # build_canvas wraps sections in a Card root; a single section needs no wrapper.
    return {"widgetTree": children[0] if len(children) == 1 else tree}


@app.post("/api/canvases/{canvas_id}/render")
async def render_saved_canvas(
    canvas_id: str, request: Request, payload: CanvasRenderRequest | None = None
) -> dict[str, Any]:
    rendered = await saved_canvases.render_canvas(
        canvas_owner(request), canvas_id, report_params=payload.report_params if payload else None
    )
    if rendered is None:
        raise HTTPException(404, "saved canvas not found")
    return rendered


@app.delete("/api/canvases/{canvas_id}")
async def delete_saved_canvas(canvas_id: str, request: Request) -> dict[str, bool]:
    deleted = await saved_canvases.delete_canvas(canvas_owner(request), canvas_id)
    if not deleted:
        raise HTTPException(404, "saved canvas not found")
    return {"ok": True}


# ---------------------------------------------------------------------------
# REST: saved Sandbox dashboards
# ---------------------------------------------------------------------------


@app.get("/api/dashboards")
async def list_saved_dashboards(request: Request) -> list[dict[str, Any]]:
    return await saved_dashboards.list_dashboards(canvas_owner(request))


@app.get("/api/dashboards/readiness")
async def latest_dashboard_readiness(request: Request) -> dict[str, Any]:
    """Latest daily readiness evidence, constrained to the signed-in owner."""
    return await dashboard_readiness.latest_dashboard_readiness_for_owner(canvas_owner(request))


@app.post("/api/dashboards")
async def create_saved_dashboard(payload: DashboardCreateRequest, request: Request) -> dict[str, Any]:
    return await saved_dashboards.create_dashboard(
        owner_id=canvas_owner(request),
        dashboard_id=payload.id,
        title=payload.title,
        subtitle=payload.subtitle,
        dashboard=payload.dashboard,
    )


@app.patch("/api/dashboards/{dashboard_id}")
async def update_saved_dashboard(
    dashboard_id: str,
    payload: DashboardPatchRequest,
    request: Request,
) -> dict[str, Any]:
    updated = await saved_dashboards.update_dashboard(
        owner_id=canvas_owner(request),
        dashboard_id=dashboard_id,
        title=payload.title,
        subtitle=payload.subtitle,
        dashboard=payload.dashboard,
    )
    if updated is None:
        raise HTTPException(404, "saved dashboard not found")
    return updated


@app.post("/api/dashboards/{dashboard_id}/open")
async def open_saved_dashboard(dashboard_id: str, request: Request) -> dict[str, Any]:
    opened = await saved_dashboards.open_dashboard(canvas_owner(request), dashboard_id)
    if opened is None:
        raise HTTPException(404, "saved dashboard not found")
    return opened


@app.delete("/api/dashboards/{dashboard_id}")
async def delete_saved_dashboard(dashboard_id: str, request: Request) -> dict[str, bool]:
    deleted = await saved_dashboards.delete_dashboard(canvas_owner(request), dashboard_id)
    if not deleted:
        raise HTTPException(404, "saved dashboard not found")
    return {"ok": True}


# ---------------------------------------------------------------------------
# REST: per-user persona (onboarding + personalization)
# ---------------------------------------------------------------------------
# Deliberately NOT behind _cached_value — that cache is global/keyless and a
# per-user payload through it would leak one user's persona to another.


class PersonaDeclaredRequest(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict)


class PersonaOnboardingRequest(BaseModel):
    status: str = "completed"
    source: str = "api"


@app.get("/api/persona")
async def get_user_persona(request: Request) -> dict[str, Any]:
    owner = canvas_owner(request)
    row = await persona.get_persona(owner)
    return {
        "onboarded": persona.is_onboarded(row["summary"]) if row else False,
        "persona": row,
        "suggestedPrompts": persona_context.suggested_prompts(row),
    }


@app.post("/api/persona/declared")
async def merge_user_persona_declared(payload: PersonaDeclaredRequest, request: Request) -> dict[str, Any]:
    owner = canvas_owner(request)
    if not payload.fields:
        raise HTTPException(400, "fields required")
    row = await persona.merge_declared(owner, payload.fields)
    persona_context.clear_cache(owner)
    try:
        await interaction_events.record_event(owner_id=owner, event_type="persona_updated")
    except Exception:  # noqa: BLE001 — telemetry must never break the save
        pass
    return {
        "onboarded": persona.is_onboarded(row["summary"]),
        "persona": row,
        "suggestedPrompts": persona_context.suggested_prompts(row),
    }


@app.post("/api/persona/onboarding")
async def set_user_persona_onboarding(payload: PersonaOnboardingRequest, request: Request) -> dict[str, Any]:
    owner = canvas_owner(request)
    if payload.status not in ("completed", "skipped"):
        raise HTTPException(400, "status must be 'completed' or 'skipped'")
    row = await persona.mark_onboarded(owner, source=payload.source, status=payload.status)
    persona_context.clear_cache(owner)
    if payload.status == "completed":
        try:
            await interaction_events.record_event(owner_id=owner, event_type="onboarding_completed")
        except Exception:  # noqa: BLE001 — telemetry must never break the save
            pass
    return {
        "onboarded": persona.is_onboarded(row["summary"]),
        "persona": row,
        "suggestedPrompts": persona_context.suggested_prompts(row),
    }


# ---------------------------------------------------------------------------
# ChatKit transport — single endpoint, ChatKit handles routing internally
# ---------------------------------------------------------------------------


@app.post("/chatkit")
async def chatkit(request: Request, server: TakGenServer = Depends(get_chat)):
    """ChatKit transport endpoint.

    The wire format is a single POST that returns either:
      • SSE-streamed bytes (when respond() yields events)  — StreamingResult is
        itself AsyncIterable[bytes].
      • A JSON blob (for non-streaming actions) — NonStreamingResult.json holds
        the already-serialized bytes.
    """
    body = await request.body()
    context = dict(request.headers)
    # Username (UPN), not oid — chat threads/events must share the same owner
    # key as canvases/dashboards/BYOP so one human is one persona.
    context["x-takgen-user"] = request_identity(request).username
    result = await server.process(body, context)
    if isinstance(result, StreamingResult):
        return StreamingResponse(result, media_type="text/event-stream")
    return Response(content=result.json, media_type="application/json")


@app.post("/chatkit/attachments")
async def chatkit_attachment_upload(
    request: Request, file: UploadFile, server: TakGenServer = Depends(get_chat)
) -> Response:
    """ChatKit "direct" upload target (api.uploadStrategy.uploadUrl).

    Stores the bytes + attachment record and returns the serialized
    Attachment WITHOUT integration metadata (storage_path stays server-side).
    """
    owner = request_identity(request).username
    context: dict[str, Any] = {"x-takgen-user": owner}
    content = await file.read()
    try:
        attachment = await chat_attachments.save_chat_attachment(
            owner_id=owner,
            filename=file.filename or "",
            content=content,
            mime_type=file.content_type,
            store=server.store,
            context=context,
        )
    except chat_attachments.AttachmentRejected as error:
        raise HTTPException(400, str(error)) from error
    return Response(
        content=json.dumps(attachment.model_dump(mode="json", context={"exclude_metadata": True})),
        media_type="application/json",
    )


# ---------------------------------------------------------------------------
# Voice: GPT-Live session; the API key and session config stay server-side
# ---------------------------------------------------------------------------


class LiveSessionRequest(BaseModel):
    sdp: str = Field(min_length=1, max_length=200_000)
    assistant_id: str | None = None


@app.post("/api/voice/live-session")
async def voice_live_session(body: LiveSessionRequest) -> dict[str, Any]:
    """Create a GPT-Live WebRTC session and return OpenAI's SDP answer."""
    api_key = await asyncio.to_thread(resolve_openai_api_key)
    if not api_key:
        raise HTTPException(500, "OPENAI_API_KEY missing")
    try:
        return await live_voice.create_live_session(
            api_key=api_key,
            sdp=body.sdp,
            app_name=get_app_config().app_name,
            assistant_label=assistant_label(body.assistant_id),
        )
    except live_voice.LiveSessionError as error:
        logging.getLogger(__name__).warning("Live voice session failed: %s %s", error.status, error)
        raise HTTPException(502 if error.status >= 500 else 400, f"Voice session failed: {error}") from error


@app.get("/api/health")
def health() -> dict[str, str]:
    """Liveness — deliberately shallow: is this process up and serving?

    This must NOT check the database. Liveness failures restart the container,
    so a dependency check here would let one brief database outage restart
    every pod at once and turn a blip into an outage. ``db`` reports the
    configured backend, not a probe of it — see ``/api/ready`` for that.
    """
    return {"status": "ok", "db": source_label()}


@app.get("/api/ready")
async def ready() -> JSONResponse:
    """Readiness — can this pod actually serve a request right now?

    Round-trips the database, because a pod that cannot reach Postgres serves
    errors for everything except this probe. Readiness failures only remove the
    pod from the load balancer, so checking dependencies here is safe.
    """
    try:
        await db_query("select 1")
    except Exception:
        logging.getLogger(__name__).warning("readiness probe failed", exc_info=True)
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "db": source_label()},
        )
    return JSONResponse(status_code=200, content={"status": "ready", "db": source_label()})


# ---------------------------------------------------------------------------
# Activity stream — live MCP / RAG / tool-call telemetry, server-sent events.
#
# The frontend opens an EventSource to this URL and renders a floating panel
# that shows the agent's tool calls and vector-store searches in real time.
# ---------------------------------------------------------------------------


@app.get("/api/activity/stream")
async def activity_stream() -> StreamingResponse:
    return StreamingResponse(
        activity_hub.subscribe(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",  # disable nginx-style buffering
        },
    )


@app.post("/api/activity/push")
async def activity_push(request: Request) -> dict[str, str]:
    """Browser-side tools (navigate / dashboard mutations) post here so they
    appear inline with the server-emitted MCP events."""
    body = await request.json()
    kind = body.get("kind", "tool_call")
    payload = {k: v for k, v in body.items() if k != "kind"}
    await activity_hub.publish(kind, **payload)
    return {"ok": "true"}


@app.get("/api/mcp/manifest")
async def mcp_manifest() -> dict[str, Any]:
    """Return a JSON manifest of each installed domain's MCP surface area.

    The servers run in this process, so their own registries are the source of
    truth rather than a re-implemented introspection.
    """
    return {"servers": await inprocess_mcp.manifest()}
