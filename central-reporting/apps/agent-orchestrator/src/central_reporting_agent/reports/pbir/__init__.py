"""The PBIX parser, ported from the reporting MCP's ``parse_report``.

Source: ``pic_ai_reporting_mcp_services.services.report_parser`` in
insight-center-dev-ai-mcp-services (as of its complete model, report, filter and
legacy-layout metadata change): the PBIR and legacy layouts, filters, bookmarks and
fields, and the semantic model read from the XPress9-compressed ``DataModel``. Its
S3 upload store and Entra checks belong to that deployment and are not ported;
``reports.extract`` calls it on a local file.
"""

from __future__ import annotations

from .model import (
    MetadataModelReader,
    ModelReader,
    ModelUnavailableError,
    SemanticModel,
)
from .parser import UNREADABLE_PBIX, parse_pbix
from .report import ReportIdentity

__all__ = [
    "UNREADABLE_PBIX",
    "MetadataModelReader",
    "ModelReader",
    "ModelUnavailableError",
    "ReportIdentity",
    "SemanticModel",
    "parse_pbix",
]
