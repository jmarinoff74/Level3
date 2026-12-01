"""Best-effort text extraction for supplementary context documents attached
alongside a PBIX upload (Excel/Word/Markdown/text/PDF).

A PBIX's DAX measures and Power Query M-code only describe what Power BI
itself computes. Many real reports load a column that was already
pre-computed upstream by a human (e.g. in an Excel workbook, with a formula
that never enters the PBIX at all) — there is no artifact inside the PBIX
that can ever explain a value like that. Rather than guessing, Source Bridge
lets the human attach whatever documentation already exists (the source
spreadsheet, a data dictionary, a README) and gives the agent a tool to read
it (see ``claude_runtime/tools.py``'s ``read_context_doc``).

Extraction here is deliberately shallow and bounded — headers, a handful of
sample rows, and (for Excel) cell formulas where present, not a full data
dump. The goal is enough context for the agent to explain a business rule in
its own words, never a substitute for the human confirming the actual
mapping.
"""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pypdf
from docx import Document as DocxDocument

MAX_EXTRACTED_CHARS = 20_000
_MAX_ROWS_PER_SHEET = 15
_MAX_COLS_PER_SHEET = 40


class ContextDocExtractionError(Exception):
    pass


def _truncate(text: str) -> str:
    if len(text) <= MAX_EXTRACTED_CHARS:
        return text
    return text[:MAX_EXTRACTED_CHARS] + f"\n\n[...truncated, {len(text) - MAX_EXTRACTED_CHARS} more characters]"


def _extract_xlsx(path: Path) -> str:
    # data_only=False keeps formula text (e.g. "=B2-A2") where a cell has
    # one — the single most useful signal for explaining a precomputed
    # column's business rule, when it exists.
    workbook = openpyxl.load_workbook(path, data_only=False, read_only=True)
    sections: list[str] = []
    for sheet in workbook.worksheets:
        lines = [f"### Sheet: {sheet.title}"]
        for row_idx, row in enumerate(sheet.iter_rows(max_row=_MAX_ROWS_PER_SHEET, max_col=_MAX_COLS_PER_SHEET)):
            values = ["" if cell.value is None else str(cell.value) for cell in row]
            lines.append(" | ".join(values))
            if row_idx == 0:
                lines.append("-" * min(80, sum(len(v) + 3 for v in values)))
        if sheet.max_row and sheet.max_row > _MAX_ROWS_PER_SHEET:
            lines.append(f"... ({sheet.max_row - _MAX_ROWS_PER_SHEET} more rows not shown)")
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def _extract_docx(path: Path) -> str:
    document = DocxDocument(str(path))
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def _extract_pdf(path: Path) -> str:
    reader = pypdf.PdfReader(str(path))
    return "\n\n".join(page.extract_text() or "" for page in reader.pages)


def _extract_plain_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


_EXTRACTORS = {
    "xlsx": _extract_xlsx,
    "xls": _extract_xlsx,
    "docx": _extract_docx,
    "pdf": _extract_pdf,
    "md": _extract_plain_text,
    "txt": _extract_plain_text,
}


def extract_text(path: Path, file_kind: str) -> str:
    """Best-effort text extraction, bounded to ``MAX_EXTRACTED_CHARS``.

    Raises ``ContextDocExtractionError`` on a genuinely unreadable file
    (corrupt/password-protected) — the caller stores the doc either way and
    surfaces the failure as a note rather than blocking the upload; a human
    still attached something real, even if this couldn't read it."""
    extractor = _EXTRACTORS.get(file_kind)
    if extractor is None:
        raise ContextDocExtractionError(f"no text extractor for file kind {file_kind!r}")
    try:
        return _truncate(extractor(path))
    except Exception as error:  # noqa: BLE001 - any parser library's own exception type
        raise ContextDocExtractionError(f"could not extract text from {path.name}: {error}") from error
