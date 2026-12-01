"""Order Adherence MCP service — the PO-adherence domain's question-answering
tools and resources, offloaded from the agent-orchestrator into a standalone
MCP server the same way the metric warehouse lives in ``metric_server.py``
(and mirroring the org's ``pic-ai-po-adh-mcp-services`` package shape:
domain tools + a schema/domain reference + a live entity-lookup resource).

Two kinds of query semantics live here, both from platform-core so this
server, the dashboard/canvas widget renderer, and anything else on this
schema all share ONE implementation each:
- ``central_reporting_core.po_adherence`` — general batch/status/coverage
  Q&A (this server supplies the execution path,
  ``central_reporting_core.db.query`` — the same read path the metric MCP
  uses).
- ``central_reporting_core.po_adherence_packs`` — the curated Days-Late/
  On-Time% measure packs (client-verified measuring-leg logic: which plant
  leg counts as "delivered" for an External vs Internal batch). These
  execute their fixed, server-authored SQL through platform-core's ordinary
  database read path. Dashboard callers inject their Source Bridge executor;
  this MCP never imports or exposes the lineage agent's arbitrary-SQL connector.

Every query is fixed, code-authored SQL — the model picks parameters, never
SQL.

Runs on MCP_PO_ADH_PORT (default 8002), path /mcp, HTTP transport —
registered with the chat agent in ``agent_definition.build_agent`` as
``order-adherence-mcp``.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from dotenv import load_dotenv
from fastmcp import FastMCP

load_dotenv()

from central_reporting_core import po_adherence as core  # noqa: E402
from central_reporting_core import po_adherence_packs as packs  # noqa: E402
from central_reporting_core.db import ensure_database_available, po_adh_query as db_query  # noqa: E402

LOGGER = logging.getLogger(__name__)

mcp = FastMCP(
    name="order-adherence-mcp",
    instructions=(
        "Read-only access to the PO / Order Adherence domain (schema po_adh): "
        "batch listings, status counts, date-lateness, delivered-awaiting-QA, "
        "stock coverage, and batch lookups, each encoding the verified business "
        "semantics (primary PO line, finished-goods scope, current-ISO-week "
        "coverage, requested-date COALESCE rule). Call po_adh_entity_lookup to "
        "classify any entity the user names — a brand name is NEVER a reason to "
        "ask for a site. Read adherence://domain-reference before free-form "
        "reasoning about this schema. For any NUMERIC Days-Late / On-Time% "
        "question, use po_adh_measure_pack instead of ad-hoc reasoning over "
        "event dates — it's the only implementation of the client-verified "
        "measuring-leg logic (which plant leg counts as 'delivered' differs "
        "for External vs Internal batches). Call po_adh_measure_pack_catalog "
        "first to see available packs."
    ),
)


async def _executor(sql: str, *, intent: str) -> core.ExecResult:
    try:
        rows = await db_query(sql, ())
    except Exception as error:  # noqa: BLE001 — surfaced as a structured failure, never a crash
        LOGGER.warning("order-adherence query failed (%s): %s", intent, error)
        return core.ExecResult(ok=False, reason=str(error))
    return core.ExecResult(
        ok=True,
        columns=list(rows[0].keys()) if rows else [],
        rows=rows,
        row_count=len(rows),
        truncated=False,
    )


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, separators=(",", ":"), default=str)


@mcp.tool(
    name="po_adh_list_batches",
    description=(
        "PO Adherence batch listing scoped by brand/status/stage/plant. Views: batches (row detail), "
        "markets, market_materials, count (with internal/external split). Urgent finished-goods "
        "escalations = batch_statuses ['urgent'] + stage_codes ['S']. Stage codes: 1=API, B=Bulk, "
        "S=Finished Goods. The status word 'late' maps to 'urgent'; for date-lateness use "
        "po_adh_currently_late_batches."
    ),
)
async def po_adh_list_batches(
    brand_name: str | None = None,
    batch_statuses: list[str] | None = None,
    stage_codes: list[str] | None = None,
    plant_name: str | None = None,
    view: str = "batches",
    limit: int | None = None,
) -> str:
    return _json(
        await core.list_batches(
            executor=_executor,
            brand_name=brand_name,
            batch_statuses=batch_statuses,
            stage_codes=stage_codes,
            plant_name=plant_name,
            view=view,
            limit=limit,
        )
    )


@mcp.tool(
    name="po_adh_batch_status_counts",
    description="PO Adherence batch counts per status (urgent vs priority vs in_progress...), optionally scoped by brand/plant/stage.",
)
async def po_adh_batch_status_counts(
    brand_name: str | None = None,
    plant_name: str | None = None,
    stage_codes: list[str] | None = None,
) -> str:
    return _json(
        await core.batch_status_counts(
            executor=_executor,
            brand_name=brand_name,
            plant_name=plant_name,
            stage_codes=stage_codes,
        )
    )


@mcp.tool(
    name="po_adh_currently_late_batches",
    description=(
        "PO Adherence batches DATE-late right now: past their requested delivery date "
        "(COALESCE(updated, original)) with no material_delivered actual date yet. Distinct from status 'urgent'."
    ),
)
async def po_adh_currently_late_batches(
    brand_name: str,
    stage_codes: list[str] | None = None,
    plant_name: str | None = None,
    limit: int | None = None,
) -> str:
    return _json(
        await core.currently_late_batches(
            executor=_executor,
            brand_name=brand_name,
            stage_codes=stage_codes,
            plant_name=plant_name,
            limit=limit,
        )
    )


@mcp.tool(
    name="po_adh_usage_decision_waiting",
    description=(
        "PO Adherence batches delivered but still missing their QA usage decision. status_scope "
        "'benchmark' = urgent finished goods; 'active_workflow' = in_progress/priority/urgent. "
        "overdue_only restricts to past-due decisions; stale (>180 days past due) rows are excluded "
        "unless include_stale_usage_decisions."
    ),
)
async def po_adh_usage_decision_waiting(
    brand_name: str,
    plant_name: str | None = None,
    overdue_only: bool = False,
    include_stale_usage_decisions: bool = False,
    finished_goods_only: bool = False,
    status_scope: str | None = None,
    limit: int | None = None,
) -> str:
    return _json(
        await core.usage_decision_waiting(
            executor=_executor,
            brand_name=brand_name,
            plant_name=plant_name,
            overdue_only=overdue_only,
            include_stale_usage_decisions=include_stale_usage_decisions,
            finished_goods_only=finished_goods_only,
            status_scope=status_scope,
            limit=limit,
        )
    )


@mcp.tool(
    name="po_adh_stock_coverage",
    description=(
        "PO Adherence finished-goods weeks-of-coverage at the last-ranked (delivery-to-LOC) plant for "
        "the CURRENT ISO week. Modes: stocked_out (coverage = 0), at_risk (0 < coverage < planned "
        "safety stock, urgent excluded), projected_stockout (0 < coverage < threshold_weeks, default 8)."
    ),
)
async def po_adh_stock_coverage(
    brand_name: str,
    mode: str,
    threshold_weeks: float | None = None,
    plant_name: str | None = None,
    limit: int | None = None,
) -> str:
    return _json(
        await core.stock_coverage(
            executor=_executor,
            brand_name=brand_name,
            mode=mode,
            threshold_weeks=threshold_weeks,
            plant_name=plant_name,
            limit=limit,
        )
    )


@mcp.tool(
    name="po_adh_batch_lookup",
    description=(
        "Look up specific PO Adherence batches by batch number (up to 50) — brand/material/status/stage "
        "plus the latest event and expected/actual LOC delivery dates. Not brand-scoped."
    ),
)
async def po_adh_batch_lookup(batch_numbers: list[str], limit: int | None = None) -> str:
    return _json(await core.batch_lookup(executor=_executor, batch_numbers=batch_numbers, limit=limit))


@mcp.tool(
    name="po_adh_entity_lookup",
    description=(
        "The live PO Adherence vocabulary: real brand names (with curated aliases like "
        "BRIGATINIB↔Alunbrig), plants (+ids), batch statuses, stages, markets, site types, and event "
        "names. Call this to classify WHAT KIND of entity the user named — a brand name is NEVER a "
        "reason to ask for a site — and to get the exact stored spelling before filtering. Cached."
    ),
)
async def po_adh_entity_lookup() -> str:
    return _json(await core.entity_lookup(executor=_executor))


@mcp.tool(
    name="po_adh_domain_reference",
    description=(
        "PO Adherence schema glossary and domain semantics: tables/columns, stage codes, status "
        "vocabulary, brand aliases, the po_actl_flg dummy-PO caveat, and how lateness/coverage are "
        "defined. Read before free-form reasoning about the po_adh schema. For an actual NUMERIC "
        "Days-Late or On-Time% figure, use po_adh_measure_pack instead — this reference's lateness "
        "definition is a simplification, not the client-verified measuring-leg logic those packs use."
    ),
)
async def po_adh_domain_reference() -> str:
    return _json({"domain_reference": core.DOMAIN_REFERENCE})


@mcp.resource("adherence://domain-reference", mime_type="text/markdown")
def domain_reference_resource() -> str:
    return core.DOMAIN_REFERENCE


@mcp.resource("adherence://entity-lookup", mime_type="application/json")
async def entity_lookup_resource() -> str:
    return _json(await core.entity_lookup(executor=_executor))


@mcp.tool(
    name="po_adh_measure_pack_catalog",
    description=(
        "List every curated PO Adherence measure pack (id, title, description, and which of "
        "basis/tolerance it honors) — call this before po_adh_measure_pack to pick the right pack id."
    ),
)
async def po_adh_measure_pack_catalog() -> str:
    return _json({"packs": packs.pack_catalog()})


@mcp.resource("adherence://measure-packs", mime_type="application/json")
async def measure_pack_catalog_resource() -> str:
    return _json({"packs": packs.pack_catalog()})


@mcp.tool(
    name="po_adh_measure_pack",
    description=(
        "Run one CURATED, code-verified PO Adherence measure pack — the ONLY implementation of the "
        "client-verified Days-Late / On-Time% logic (measuring leg: External batches measure at their "
        "FIRST plant leg, Internal at their LAST, never rank-1-everywhere; delivery lateness is "
        "calendar days, QA-release lateness is workdays). Call po_adh_measure_pack_catalog first for "
        "available pack ids. basis ('orig'/'upd') and tolerance (0-30 calendar days) only apply to "
        "Material Delivered packs; months_back (1-36) overrides the ~18-month report-fidelity default "
        "window; date_start/date_end (YYYY-MM-DD) bound the time axis of date-aware packs (pred_signals "
        "monthly cohorts; pred_signals_sdn_weekly's ISO-week series, default the trailing 26 weeks) and take "
        "precedence over months_back; the remaining params narrow which rows a pack sees without changing "
        "its SQL."
    ),
)
async def po_adh_measure_pack(
    pack: str,
    basis: str = "orig",
    tolerance: int = 0,
    months_back: int | None = None,
    batch_number: str | None = None,
    brand: str | None = None,
    stage_code: str | None = None,
    plant_name: str | None = None,
    plant_id: str | None = None,
    status: str | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
) -> str:
    try:
        flt = packs.build_filters(
            batch=batch_number,
            brand=brand,
            stage=stage_code,
            plant_nm=plant_name,
            plant_id=plant_id,
            status=status,
            months_back=months_back,
        )
        if date_start or date_end:
            flt = packs.with_date_range(flt, date_start, date_end)
        result = await packs.run_pack_cached(pack, basis=basis, tolerance=tolerance, filters=flt)
    except packs.UnknownPackError as error:
        return _json({"error": str(error)})
    except RuntimeError as error:
        LOGGER.warning("measure pack %s failed: %s", pack, error)
        return _json({"error": str(error)})
    return _json(result)


def main() -> None:
    import os

    host = os.getenv("MCP_PO_ADH_HOST") or os.getenv("MCP_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_PO_ADH_PORT", "8002"))
    path = os.getenv("MCP_PO_ADH_PATH", "/mcp")
    ensure_database_available()
    mcp.run(transport="http", host=host, port=port, path=path)


if __name__ == "__main__":
    main()
