"""PBIX in, the report's pages, visuals, fields, filters and data model out.

Read with the reporting MCP's ``parse_report`` parser, ported in ``reports.pbir``:
the PBIR layout (what Power BI Desktop saves today) or the legacy
``Report/Layout`` rewritten as PBIR parts, and the semantic model (tables,
columns with calculated columns' DAX, measures, relationships) from the
XPress9-compressed ``DataModel``. A file without a readable model, such as a thin
report on a shared semantic model, keeps its layout and has no tables or
measures. Blocking: call through ``asyncio.to_thread``.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

from central_reporting_agent.reports.pbir.archive import check_archive
from central_reporting_agent.reports.pbir.bookmarks import parse_bookmarks
from central_reporting_agent.reports.pbir.layout import (
    LayoutTooLargeError,
    LayoutUnreadableError,
    appsource_custom_visuals,
    embedded_custom_visuals,
    has_report_definition,
    parse_layout,
    parse_report_filters,
    read_definition_parts,
)
from central_reporting_agent.reports.pbir.legacy import has_legacy_layout, read_legacy_parts
from central_reporting_agent.reports.pbir.model import (
    MetadataModelReader,
    ModelUnavailableError,
    SemanticModel,
)
from central_reporting_agent.reports.pbir.report import ReportExtras, ReportIdentity, build_report

PBIR = "PBIR"
LEGACY = "LEGACY_LAYOUT"


class ExtractionError(ValueError):
    """The file is not a PBIX this service can read."""


_MAX_QUERY_CHARS = 8000
# The decompressed model of a large report is a few hundred MB at most.
MAX_MODEL_BYTES = 1024 * 1024 * 1024


def extract_pbix(path: Path, file_name: str = "report.pbix") -> dict[str, Any]:
    try:
        check_archive(path)
        with zipfile.ZipFile(path) as archive:
            if has_report_definition(archive):
                report_format, parts = PBIR, read_definition_parts(archive)
            elif has_legacy_layout(archive):
                report_format, parts = LEGACY, read_legacy_parts(archive)
            else:
                raise ExtractionError("the file has no report layout")
            embedded = embedded_custom_visuals(archive)
    except (
        zipfile.BadZipFile,
        LayoutTooLargeError,
        LayoutUnreadableError,
        OSError,
        EOFError,
        RuntimeError,
        KeyError,
    ) as error:
        raise ExtractionError(f"could not read the report layout: {error}") from error
    pages = parse_layout(parts)
    extras = ReportExtras(
        report_format=report_format,
        filters=parse_report_filters(parts),
        bookmarks=parse_bookmarks(parts),
        appsource_visuals=appsource_custom_visuals(parts),
        embedded_visuals=embedded,
    )
    identity = ReportIdentity(file_name=file_name, upload_id="local", file_id="local")
    try:
        model = MetadataModelReader(max_model_bytes=MAX_MODEL_BYTES).read(path)
        status = "READ"
    except ModelUnavailableError as error:
        # parse_report stops here; the layout is still worth showing, with no tables to map.
        model, status = SemanticModel(tables=()), error.reason
    payload: dict[str, Any] = build_report(identity=identity, pages=pages, model=model, extras=extras)
    return {
        "format": report_format,
        "model": status,
        "fingerprint": payload["report"]["fingerprint"],
        "filters": payload["filters"],
        "pages": [_renamed_page(p) for p in payload["pages"]],
        "bookmarks": payload.get("bookmarks", []),
        "tables": payload["tables"],
        "measures": payload["measures"],
        "relationships": payload["relationships"],
        **({"snapshot_refresh": model.snapshot_refresh} if model.snapshot_refresh else {}),
        # Each table's Power Query (its Databricks view, renames, row filters): what the resolver reads
        # when match_report_to_l3 finds no L3 table. Capped, since a query can be long.
        "queries": {name: str(expression)[:_MAX_QUERY_CHARS] for name, expression in model.queries.items()},
        # Columns Power BI computes with DAX: L3 has them only when it stores the same value.
        "calculated_columns": {
            table["name"]: {
                column["name"]: str(column.get("expression") or "")[:_MAX_QUERY_CHARS]
                for column in table["columns"]
                if column.get("kind") == "CALCULATED"
            }
            for table in payload["tables"]
            if any(column.get("kind") == "CALCULATED" for column in table["columns"])
        },
    }


def _renamed_page(page: dict[str, Any]) -> dict[str, Any]:
    """``parse_report`` names ids ``page_id``/``visual_id``; the binding step reads ``id``."""
    visuals = [
        {**{k: v for k, v in visual.items() if k != "visual_id"}, "id": visual["visual_id"]}
        for visual in page["visuals"]
    ]
    rest = {k: v for k, v in page.items() if k not in ("page_id", "visuals")}
    return {**rest, "id": page["page_id"], "visuals": visuals}
