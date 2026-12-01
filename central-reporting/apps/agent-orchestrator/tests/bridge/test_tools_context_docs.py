"""Tests for the list_context_docs / read_context_doc tool handlers — the
agent's way to consult supplementary documentation (e.g. the source Excel
extract) instead of guessing at a business rule the PBIX itself can't
explain (see context_docs.py's module docstring)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent.bridge import sessions
from central_reporting_agent.bridge.claude_runtime.tools import build_tools
from central_reporting_agent.bridge.uploads import StoredUpload

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_context_doc_tools_test.db")


def _get_tool(session_id: str, name: str):
    tools = build_tools(session_id)
    return next(t for t in tools if t.name == name)


async def _seed_session() -> dict:
    upload = await sessions.create_upload(
        OWNER,
        StoredUpload(
            upload_id="up_test",
            original_filename="report.pbix",
            file_kind="pbix",
            storage_path=Path("/tmp/fake.pbix"),
            sha256="abc",
            size_bytes=10,
        ),
    )
    return await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])


def test_list_context_docs_reports_none_attached() -> None:
    async def run() -> None:
        session = await _seed_session()

        result = await _get_tool(session["id"], "list_context_docs").handler({})

        assert "no supplementary documents" in result["content"][0]["text"]

    asyncio.run(run())


def test_list_context_docs_lists_attached_filenames() -> None:
    async def run() -> None:
        session = await _seed_session()
        await sessions.create_context_doc(
            owner_id=OWNER,
            session_id=session["id"],
            stored=StoredUpload(
                upload_id="up_ctx",
                original_filename="otif.xlsx",
                file_kind="xlsx",
                storage_path=Path("/tmp/fake.xlsx"),
                sha256="def",
                size_bytes=10,
            ),
            extracted_text="Sheet: OTIF\nDays Late",
            extraction_error=None,
        )

        result = await _get_tool(session["id"], "list_context_docs").handler({})

        assert "otif.xlsx (xlsx)" in result["content"][0]["text"]

    asyncio.run(run())


def test_read_context_doc_returns_the_extracted_text() -> None:
    async def run() -> None:
        session = await _seed_session()
        await sessions.create_context_doc(
            owner_id=OWNER,
            session_id=session["id"],
            stored=StoredUpload(
                upload_id="up_ctx",
                original_filename="otif.xlsx",
                file_kind="xlsx",
                storage_path=Path("/tmp/fake.xlsx"),
                sha256="def",
                size_bytes=10,
            ),
            extracted_text="Days Late = Actual Date - Requested Date",
            extraction_error=None,
        )

        result = await _get_tool(session["id"], "read_context_doc").handler({"filename": "otif.xlsx"})

        assert result["is_error"] is False
        assert result["content"][0]["text"] == "Days Late = Actual Date - Requested Date"

    asyncio.run(run())


def test_read_context_doc_errors_for_an_unknown_filename() -> None:
    async def run() -> None:
        session = await _seed_session()

        result = await _get_tool(session["id"], "read_context_doc").handler({"filename": "does-not-exist.xlsx"})

        assert result["is_error"] is True
        assert "No attached document named" in result["content"][0]["text"]

    asyncio.run(run())


def test_read_context_doc_surfaces_an_extraction_error_instead_of_the_missing_text() -> None:
    async def run() -> None:
        session = await _seed_session()
        await sessions.create_context_doc(
            owner_id=OWNER,
            session_id=session["id"],
            stored=StoredUpload(
                upload_id="up_ctx",
                original_filename="scan.pdf",
                file_kind="pdf",
                storage_path=Path("/tmp/fake.pdf"),
                sha256="def",
                size_bytes=10,
            ),
            extracted_text=None,
            extraction_error="could not extract text from scan.pdf: corrupt file",
        )

        result = await _get_tool(session["id"], "read_context_doc").handler({"filename": "scan.pdf"})

        assert result["is_error"] is True
        assert "corrupt file" in result["content"][0]["text"]

    asyncio.run(run())
