"""Tests for supplementary context-document text extraction — real files
written to disk per format (openpyxl/python-docx/pypdf can all write, not
just read), not mocks, so this exercises the actual parser libraries."""

from __future__ import annotations

import openpyxl
import pypdf
import pytest
from docx import Document as DocxDocument

from central_reporting_agent.bridge import context_docs


def test_extract_xlsx_includes_headers_rows_and_formulas(tmp_path) -> None:
    path = tmp_path / "otif.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "OTIF"
    sheet.append(["Requested Date", "Actual Date", "Days Late"])
    sheet.append(["2025-03-26", "2025-03-24", "=B2-A2"])
    workbook.save(path)

    text = context_docs.extract_text(path, "xlsx")

    assert "Sheet: OTIF" in text
    assert "Requested Date" in text
    assert "=B2-A2" in text  # formula text preserved, not just the last-computed value


def test_extract_xlsx_notes_truncated_rows(tmp_path) -> None:
    path = tmp_path / "big.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for i in range(30):
        sheet.append([f"row{i}"])
    workbook.save(path)

    text = context_docs.extract_text(path, "xlsx")

    assert "more rows not shown" in text


def test_extract_docx_includes_paragraphs_and_tables(tmp_path) -> None:
    path = tmp_path / "notes.docx"
    document = DocxDocument()
    document.add_paragraph("Days Late is computed as Actual Date minus Requested Date.")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Column"
    table.rows[0].cells[1].text = "Meaning"
    document.save(path)

    text = context_docs.extract_text(path, "docx")

    assert "Days Late is computed as Actual Date minus Requested Date." in text
    assert "Column | Meaning" in text


def test_extract_pdf_does_not_raise_on_a_blank_page(tmp_path) -> None:
    path = tmp_path / "blank.pdf"
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(path, "wb") as handle:
        writer.write(handle)

    text = context_docs.extract_text(path, "pdf")

    assert text == ""  # no text on a blank page, but extraction itself must not raise


def test_extract_md_and_txt_read_directly(tmp_path) -> None:
    md_path = tmp_path / "readme.md"
    md_path.write_text("# Data Dictionary\n\nDays Late = actual - expected.", encoding="utf-8")

    assert "Days Late = actual - expected." in context_docs.extract_text(md_path, "md")

    txt_path = tmp_path / "notes.txt"
    txt_path.write_text("plain notes", encoding="utf-8")

    assert context_docs.extract_text(txt_path, "txt") == "plain notes"


def test_extract_text_truncates_long_content(tmp_path) -> None:
    path = tmp_path / "long.txt"
    path.write_text("x" * (context_docs.MAX_EXTRACTED_CHARS + 500), encoding="utf-8")

    text = context_docs.extract_text(path, "txt")

    assert len(text) < context_docs.MAX_EXTRACTED_CHARS + 500
    assert "truncated" in text


def test_extract_text_raises_for_unknown_file_kind(tmp_path) -> None:
    path = tmp_path / "mystery.bin"
    path.write_bytes(b"data")

    with pytest.raises(context_docs.ContextDocExtractionError, match="no text extractor"):
        context_docs.extract_text(path, "bin")


def test_extract_text_raises_context_doc_extraction_error_for_a_corrupt_file(tmp_path) -> None:
    path = tmp_path / "corrupt.xlsx"
    path.write_bytes(b"this is not a real xlsx file")

    with pytest.raises(context_docs.ContextDocExtractionError, match="could not extract text"):
        context_docs.extract_text(path, "xlsx")
