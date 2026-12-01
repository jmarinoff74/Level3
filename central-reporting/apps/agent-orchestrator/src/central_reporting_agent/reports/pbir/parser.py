"""Parse a PBIX file on disk into the `parse_report` payload."""

from __future__ import annotations

import zipfile
from typing import TYPE_CHECKING, Final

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
from central_reporting_agent.reports.pbir.legacy import (
    has_legacy_layout,
    read_legacy_parts,
)
from central_reporting_agent.reports.pbir.model import (
    UNREADABLE_PBIX,
    ModelUnavailableError,
)
from central_reporting_agent.reports.pbir.report import (
    REPORT_FORMAT,
    ReportExtras,
    ReportIdentity,
    build_report,
    unsupported_report,
)

if TYPE_CHECKING:
    from pathlib import Path

    from central_reporting_agent.reports.pbir.model import ModelReader

_LEGACY_FORMAT: Final[str] = "LEGACY_LAYOUT"
_UNKNOWN_FORMAT: Final[str] = "UNKNOWN"


def parse_pbix(
    path: Path,
    *,
    identity: ReportIdentity,
    model_reader: ModelReader,
) -> dict[str, object]:
    """Read the layout with zipfile and the model with `model_reader`; blocking."""
    try:
        check_archive(path)
        with zipfile.ZipFile(path) as archive:
            if has_report_definition(archive):
                report_format, parts = REPORT_FORMAT, read_definition_parts(archive)
            elif has_legacy_layout(archive):
                report_format, parts = _LEGACY_FORMAT, read_legacy_parts(archive)
            else:
                return unsupported_report(identity, reason=UNREADABLE_PBIX, report_format=_UNKNOWN_FORMAT)
            embedded = embedded_custom_visuals(archive)
    except (
        zipfile.BadZipFile,
        LayoutTooLargeError,
        LayoutUnreadableError,
        OSError,
        EOFError,
        RuntimeError,
        KeyError,
    ):
        # A damaged member fails as it is read: CRC and decompression errors are
        # BadZipFile, a cut stream EOFError or OSError, an encrypted one RuntimeError.
        return unsupported_report(identity, reason=UNREADABLE_PBIX, report_format=_UNKNOWN_FORMAT)
    try:
        model = model_reader.read(path)
    except ModelUnavailableError as exc:
        return unsupported_report(identity, reason=exc.reason, report_format=report_format)
    return build_report(
        identity=identity,
        pages=parse_layout(parts),
        model=model,
        extras=ReportExtras(
            report_format=report_format,
            filters=parse_report_filters(parts),
            bookmarks=parse_bookmarks(parts),
            appsource_visuals=appsource_custom_visuals(parts),
            embedded_visuals=embedded,
        ),
    )
