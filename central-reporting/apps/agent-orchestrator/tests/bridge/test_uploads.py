"""Tests for the pure-filesystem upload handling in central_reporting_agent.bridge.uploads."""

from __future__ import annotations

import asyncio

import pytest

from central_reporting_agent.bridge import uploads


@pytest.fixture(autouse=True)
def _upload_root(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(uploads, "UPLOAD_ROOT", tmp_path / "bridge_uploads")


def test_save_upload_accepts_pbix() -> None:
    async def run() -> None:
        stored = await uploads.save_upload(filename="Lab Investigation.pbix", content=b"fake pbix bytes")

        assert stored.file_kind == "pbix"
        assert stored.storage_path.exists()
        assert stored.storage_path.read_bytes() == b"fake pbix bytes"
        assert stored.size_bytes == len(b"fake pbix bytes")
        assert len(stored.sha256) == 64

    asyncio.run(run())


def test_save_upload_accepts_dax() -> None:
    async def run() -> None:
        stored = await uploads.save_upload(filename="query.dax", content=b"EVALUATE Sample")

        assert stored.file_kind == "dax"

    asyncio.run(run())


def test_save_upload_rejects_unsupported_extension() -> None:
    async def run() -> None:
        with pytest.raises(uploads.UploadRejected, match="Unsupported report file type"):
            await uploads.save_upload(filename="report.xlsx", content=b"data")

    asyncio.run(run())


def test_save_upload_rejects_empty_content() -> None:
    async def run() -> None:
        with pytest.raises(uploads.UploadRejected, match="empty"):
            await uploads.save_upload(filename="empty.pbix", content=b"")

    asyncio.run(run())


def test_save_upload_rejects_oversized_content(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uploads, "MAX_UPLOAD_BYTES", 10)

    async def run() -> None:
        with pytest.raises(uploads.UploadRejected, match="byte limit"):
            await uploads.save_upload(filename="big.pbix", content=b"x" * 11)

    asyncio.run(run())


def test_save_upload_rejects_blank_filename() -> None:
    async def run() -> None:
        with pytest.raises(uploads.UploadRejected, match="filename is required"):
            await uploads.save_upload(filename="   ", content=b"data")

    asyncio.run(run())


def test_each_upload_gets_a_distinct_storage_path() -> None:
    async def run() -> None:
        first = await uploads.save_upload(filename="a.pbix", content=b"one")
        second = await uploads.save_upload(filename="b.pbix", content=b"two")

        assert first.storage_path != second.storage_path
        assert first.upload_id != second.upload_id

    asyncio.run(run())


def test_save_context_doc_accepts_xlsx() -> None:
    async def run() -> None:
        stored = await uploads.save_context_doc(filename="data-dictionary.xlsx", content=b"fake xlsx bytes")

        assert stored.file_kind == "xlsx"
        assert stored.storage_path.read_bytes() == b"fake xlsx bytes"

    asyncio.run(run())


def test_save_context_doc_rejects_pbix() -> None:
    """The context-doc slot is for supplementary documentation, not another
    report — .pbix belongs in the main upload field, not here."""

    async def run() -> None:
        with pytest.raises(uploads.UploadRejected, match="Unsupported context document file type"):
            await uploads.save_context_doc(filename="report.pbix", content=b"data")

    asyncio.run(run())


def test_save_context_doc_accepts_docx_md_txt_and_pdf() -> None:
    async def run() -> None:
        for filename, kind in [("readme.md", "md"), ("notes.txt", "txt"), ("spec.docx", "docx"), ("scan.pdf", "pdf")]:
            stored = await uploads.save_context_doc(filename=filename, content=b"data")
            assert stored.file_kind == kind

    asyncio.run(run())
