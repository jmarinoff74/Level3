"""Chat attachment storage: direct-upload save/load/delete round-trip,
validation, and the model-facing text stubs."""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent import chat_attachments
from central_reporting_agent.db_chat_store import DbChatStore

OWNER = "user-1"
CONTEXT = {"x-takgen-user": OWNER}


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "chat_attachments_test.db")
    monkeypatch.setattr(chat_attachments, "ATTACHMENT_ROOT", tmp_path / "chat_attachments")


def test_save_load_delete_round_trip() -> None:
    async def run() -> None:
        store = DbChatStore()
        attachment = await chat_attachments.save_chat_attachment(
            owner_id=OWNER,
            filename="Pred Overview.pbix",
            content=b"pbix-bytes",
            mime_type=None,
            store=store,
            context=CONTEXT,
        )
        assert attachment.id.startswith("atc_")
        assert attachment.upload_descriptor is None
        path = chat_attachments.attachment_storage_path(attachment)
        assert path.read_bytes() == b"pbix-bytes"
        assert chat_attachments.attachment_owner(attachment) == OWNER

        loaded = await store.load_attachment(attachment.id, CONTEXT)
        assert loaded.name == "Pred Overview.pbix"
        assert (loaded.metadata or {}).get("storage_path") == str(path)

        await chat_attachments.ChatAttachmentStore(store).delete_attachment(attachment.id, CONTEXT)
        assert not path.exists()
        from chatkit.store import NotFoundError

        with pytest.raises(NotFoundError):
            await store.load_attachment(attachment.id, CONTEXT)

    asyncio.run(run())


def test_rejects_bad_uploads() -> None:
    async def run() -> None:
        store = DbChatStore()
        for filename, content in (
            ("evil.exe", b"x"),
            ("", b"x"),
            ("empty.pbix", b""),
        ):
            with pytest.raises(chat_attachments.AttachmentRejected):
                await chat_attachments.save_chat_attachment(
                    owner_id=OWNER,
                    filename=filename,
                    content=content,
                    mime_type=None,
                    store=store,
                    context=CONTEXT,
                )

    asyncio.run(run())


def test_rejects_oversize_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setattr(chat_attachments, "MAX_UPLOAD_BYTES", 4)
        with pytest.raises(chat_attachments.AttachmentRejected):
            await chat_attachments.save_chat_attachment(
                owner_id=OWNER,
                filename="big.pbix",
                content=b"12345",
                mime_type=None,
                store=DbChatStore(),
                context=CONTEXT,
            )

    asyncio.run(run())


def test_metadata_is_excluded_from_client_serialization() -> None:
    async def run() -> None:
        attachment = await chat_attachments.save_chat_attachment(
            owner_id=OWNER,
            filename="notes.md",
            content=b"# hi",
            mime_type="text/markdown",
            store=DbChatStore(),
            context=CONTEXT,
        )
        public = attachment.model_dump(mode="json", context={"exclude_metadata": True})
        assert "metadata" not in public
        assert public["name"] == "notes.md"

    asyncio.run(run())


def test_describe_for_model_stubs() -> None:
    async def run() -> None:
        store = DbChatStore()
        report = await chat_attachments.save_chat_attachment(
            owner_id=OWNER,
            filename="Pred Overview.pbix",
            content=b"x" * (2 * 1024 * 1024),
            mime_type=None,
            store=store,
            context=CONTEXT,
        )
        stub = chat_attachments.describe_for_model(report)
        assert "start_byop_session" in stub
        assert report.id in stub
        assert "2.0 MB" in stub

        doc = await chat_attachments.save_chat_attachment(
            owner_id=OWNER,
            filename="dictionary.xlsx",
            content=b"x",
            mime_type=None,
            store=store,
            context=CONTEXT,
        )
        doc_stub = chat_attachments.describe_for_model(doc)
        assert "context document" in doc_stub
        assert "start_byop_session" not in doc_stub

    asyncio.run(run())


def test_openai_converter_renders_attachment_stub() -> None:
    async def run() -> None:
        from central_reporting_agent.provider import TakGenItemConverter

        attachment = await chat_attachments.save_chat_attachment(
            owner_id=OWNER,
            filename="r.pbix",
            content=b"x",
            mime_type=None,
            store=DbChatStore(),
            context=CONTEXT,
        )
        content = await TakGenItemConverter().attachment_to_message_content(attachment)
        assert content["type"] == "input_text"
        assert attachment.id in content["text"]

    asyncio.run(run())
