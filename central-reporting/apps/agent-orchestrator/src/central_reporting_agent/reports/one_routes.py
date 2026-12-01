"""ONE API entry points. Use Dashboarding for native Dashboard and Space records."""

from __future__ import annotations

import base64
import os
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response

from central_reporting_agent.reports.routes import _call, service

router = APIRouter(prefix="/api/v1")


async def _upstream(request: Request, resource: str) -> Response:
    base = os.getenv("ONE_DASHBOARDING_API_BASE", "").rstrip("/")
    if not base:
        raise HTTPException(503, "ONE Dashboarding service is not configured")
    headers = {key: request.headers[key] for key in ("authorization", "app_auth_token", "content-type")
               if key in request.headers}
    if "authorization" not in headers:
        raise HTTPException(401, "ONE Dashboarding requires viewer authorization")
    try:
        async with httpx.AsyncClient(timeout=35, follow_redirects=False) as client:
            result = await client.request(
                request.method, f"{base}/{resource}", params=request.query_params.multi_items(),
                content=await request.body(), headers=headers,
            )
    except httpx.TimeoutException as error:
        raise HTTPException(504, "ONE Dashboarding timed out") from error
    except httpx.HTTPError as error:
        raise HTTPException(502, "ONE Dashboarding could not be reached") from error
    response_headers = {key: result.headers[key] for key in ("content-type", "etag", "cache-control")
                        if key in result.headers}
    return Response(content=result.content, status_code=result.status_code, headers=response_headers)


@router.api_route("/one-dashboards", methods=["GET", "POST", "PUT", "DELETE"])
async def dashboards(request: Request) -> Response:
    return await _upstream(request, "one-dashboards")


@router.api_route("/one-widget-definitions", methods=["GET", "POST", "PUT"])
async def definitions(request: Request) -> Response:
    return await _upstream(request, "one-widget-definitions")


@router.api_route("/one-widgets", methods=["POST", "PUT", "DELETE"])
async def write_widgets(request: Request) -> Response:
    return await _upstream(request, "one-widgets")


@router.get("/one-widgets", response_model=None)
async def widgets(
    request: Request,
    dashboard_id: UUID,
    widget_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    sort_by: Literal["seq_num", "created_date", "updated_date"] = "seq_num",
    sort_order: Literal["asc", "desc"] = "asc",
    cursor: str | None = None,
) -> dict | Response:
    found = service().store.find_one_page("dashboard_id", str(dashboard_id))
    if found is None:
        return await _upstream(request, "one-widgets")
    _, page = found
    records = [entry["widget"] for entry in page["records"]]
    if widget_id:
        selected = [widget for widget in records if widget["widget_id"] == str(widget_id)]
        if not selected:
            raise HTTPException(404, "widget not found on this dashboard")
        return {"status": "success", "data": {
            "dashboard_id": dashboard_id, "widgets": selected, "limit": 1, "next_cursor": None, "total_count": 1,
        }}
    key = {"seq_num": "seq_num", "created_date": "created_at", "updated_date": "updated_at"}[sort_by]
    records.sort(key=lambda entry: (entry[key], entry["widget_id"]), reverse=sort_order == "desc")
    tokens = [base64.urlsafe_b64encode(f"{sort_by}:{sort_order}:{r['widget_id']}".encode()).decode() for r in records]
    if cursor and cursor not in tokens:
        raise HTTPException(400, "Invalid cursor for this sort order")
    start = tokens.index(cursor) + 1 if cursor else 0
    end = start + limit
    return {"status": "success", "data": {
        "dashboard_id": dashboard_id, "widgets": records[start:end], "limit": limit,
        "next_cursor": tokens[end - 1] if end < len(records) else None, "total_count": len(records),
    }}


@router.get("/one-widget-data", response_model=None)
async def widget_data(request: Request, widget_id: UUID) -> dict | Response:
    report_service = service()
    found = report_service.store.find_one_page("widget_id", str(widget_id))
    if found is None:
        return await _upstream(request, "one-widget-data")
    row, page = found
    record = next(entry for entry in page["records"] if entry["widget"]["widget_id"] == str(widget_id))
    result = await _call(report_service.page_data(row["report_id"], page["page_id"], {
        "version": row["version_num"], "visual_ids": [record["visual_id"]],
    }))
    visual = result["visuals"][record["visual_id"]]
    if visual["status"] == "error":
        raise HTTPException(502, visual["message"])
    widget = record["widget"]
    mapping = widget["config"]["mapping"]
    value_columns = [column["key"] for column in visual["columns"] if column["role"] == "value"]
    rows = [
        {field: item.get(value_columns[0] if field == "value" and value_columns else column)
         for field, column in mapping.items()}
        for item in visual["rows"]
    ]
    return {"status": "success", "data": {
        "dashboard_id": widget["dashboard_id"], "widget_id": widget_id, "widget_kind": widget["widget_kind"],
        "config": {**widget["config"], "options": record["definition"]["template_config"].get("options", {})},
        "chart_data": rows, "row_count": len(rows), "row_limit_applied": visual["truncated"],
    }}
