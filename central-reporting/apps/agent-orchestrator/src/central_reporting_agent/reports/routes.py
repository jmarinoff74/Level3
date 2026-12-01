"""REST routes for My Reports (``/api/reports``) and BYOP (``/api/report-ingestions``).

My Reports
  GET  /api/reports?domain=                      catalog rows
  GET  /api/reports/{id}                         definition, ETag; 304 on If-None-Match
  POST /api/reports/{id}/pages/{page}/data       {version, filter_state, cross_filter?, visual_ids?}
  POST /api/reports/{id}/dispatch                {page_id, version, filter_state, cross_filter?, visual_ids?}
  POST /api/reports/{id}/filters/{filter}/options {version, filter_state, search?}

BYOP
  GET  /api/report-ingestions?domain=            the caller's uploads
  POST /api/report-ingestions                    multipart file + domain (+ context note): extract and map
  GET  /api/report-ingestions/{id}               extraction review
  PATCH /api/report-ingestions/{id}/mapping      {tables?, columns?, measures?}
  POST /api/report-ingestions/{id}/publish       {title?, description?}
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from central_reporting_core.auth import request_identity

from central_reporting_agent.framework import registry
from central_reporting_agent.reports.service import ReportError, ReportService
from central_reporting_agent.reports.store import ReportStore

router = APIRouter()
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
_service: ReportService | None = None


def service() -> ReportService:
    global _service
    if _service is None:
        _service = ReportService(ReportStore(), registry.dataset_provider)
    return _service


def _owner(request: Request) -> str:
    return request_identity(request).username


async def _call(awaitable: Any) -> Any:
    try:
        return await awaitable
    except ReportError as error:
        raise HTTPException(error.status, str(error)) from error


class PageDataRequest(BaseModel):
    version: int | None = None
    filter_state: dict[str, Any] = Field(default_factory=dict)
    cross_filter: dict[str, Any] | None = None
    visual_ids: list[str] | None = None


class RowDrillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action_id: str = Field(min_length=1)
    value: str | int | float | bool


class ReportDispatchRequest(PageDataRequest):
    model_config = ConfigDict(extra="forbid")

    page_id: str = Field(min_length=1)
    widget_id: str | None = Field(default=None, min_length=1)
    previous_page_id: str | None = Field(default=None, min_length=1)
    drill: RowDrillRequest | None = None
    destination_filter_state: dict[str, Any] = Field(default_factory=dict)


class FilterOptionsRequest(BaseModel):
    version: int | None = None
    filter_state: dict[str, Any] = Field(default_factory=dict)
    search: str | None = None


class MappingRequest(BaseModel):
    tables: dict[str, str | None] | None = None
    columns: dict[str, str | None] | None = None
    measures: dict[str, str | None] | None = None


class PublishRequest(BaseModel):
    title: str | None = None
    description: str | None = None


@router.get("/api/reports")
async def list_reports(domain: str) -> list[dict[str, Any]]:
    return await _call(service().list_reports(domain))


@router.get("/api/reports/{report_id}")
async def get_report(report_id: str, request: Request, response: Response) -> Any:
    definition, etag = await _call(service().definition(report_id))
    if etag is None:
        response.headers["Cache-Control"] = "private, no-store"
        return definition
    quoted = f'"{etag}"'
    if request.headers.get("if-none-match") == quoted:
        return Response(status_code=304, headers={"ETag": quoted})
    response.headers["ETag"] = quoted
    response.headers["Cache-Control"] = "private, no-cache"
    return definition


@router.post("/api/reports/{report_id}/pages/{page_id}/data")
async def page_data(report_id: str, page_id: str, payload: PageDataRequest) -> dict[str, Any]:
    return await _call(service().page_data(report_id, page_id, payload.model_dump()))


@router.post("/api/reports/{report_id}/dispatch")
async def dispatch(report_id: str, payload: ReportDispatchRequest) -> dict[str, Any]:
    return await _call(service().dispatch(report_id, payload.page_id, payload.model_dump(exclude={"page_id"})))


@router.post("/api/reports/{report_id}/filters/{filter_id}/options")
async def filter_options(report_id: str, filter_id: str, payload: FilterOptionsRequest) -> dict[str, Any]:
    return await _call(service().filter_options(report_id, filter_id, payload.model_dump()))


@router.get("/api/report-ingestions")
async def list_ingestions(domain: str, request: Request) -> list[dict[str, Any]]:
    return await _call(service().list_ingestions(_owner(request), domain))


@router.post("/api/report-ingestions")
async def create_ingestion(
    request: Request, file: UploadFile = File(...), domain: str = Form(...), context: str | None = Form(None)
) -> dict[str, Any]:
    name = file.filename or "report.pbix"
    if not name.lower().endswith(".pbix"):
        raise HTTPException(415, "upload a .pbix file")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "the file is larger than 200 MB")
    return await _call(service().ingest(_owner(request), domain, name, data, context=context))


@router.get("/api/report-ingestions/{ingestion_id}")
async def get_ingestion(ingestion_id: str, request: Request) -> dict[str, Any]:
    return await _call(service().ingestion(_owner(request), ingestion_id))


@router.patch("/api/report-ingestions/{ingestion_id}/mapping")
async def update_mapping(ingestion_id: str, payload: MappingRequest, request: Request) -> dict[str, Any]:
    return await _call(service().remap(_owner(request), ingestion_id, payload.model_dump(exclude_none=True)))


@router.post("/api/report-ingestions/{ingestion_id}/publish")
async def publish_ingestion(ingestion_id: str, payload: PublishRequest, request: Request) -> dict[str, Any]:
    return await _call(
        service().publish(_owner(request), ingestion_id, title=payload.title, description=payload.description)
    )
