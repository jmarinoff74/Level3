"""Real persistence coverage for DbChatStore against sqlite (the same
dialect-agnostic column names as the real gxp_gen_ai tables)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from central_reporting_core import db as db_module
from chatkit.store import NotFoundError
from chatkit.types import (
    ActiveStatus,
    FileAttachment,
    InferenceOptions,
    ThreadMetadata,
    UserMessageItem,
    UserMessageTextContent,
)

from central_reporting_agent.db_chat_store import DbChatStore

OWNER = "user-1"
CONTEXT = {"x-takgen-user": OWNER}


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "chat_store_test.db")


def _thread(thread_id: str = "thr_1") -> ThreadMetadata:
    return ThreadMetadata(
        id=thread_id,
        created_at=datetime.now(timezone.utc),
        title="Test thread",
        status=ActiveStatus(),
        metadata={},
    )


def _item(thread_id: str = "thr_1", item_id: str = "msg_1") -> UserMessageItem:
    return UserMessageItem(
        id=item_id,
        thread_id=thread_id,
        created_at=datetime.now(timezone.utc),
        content=[UserMessageTextContent(text="hello")],
        inference_options=InferenceOptions(),
    )


def test_save_and_load_thread_round_trips() -> None:
    async def run() -> None:
        store = DbChatStore()
        await store.save_thread(_thread(), CONTEXT)

        loaded = await store.load_thread("thr_1", CONTEXT)

        assert loaded.id == "thr_1"
        assert loaded.title == "Test thread"

    asyncio.run(run())


def test_load_thread_raises_not_found_for_unknown_id() -> None:
    async def run() -> None:
        store = DbChatStore()
        with pytest.raises(NotFoundError):
            await store.load_thread("thr_missing", CONTEXT)

    asyncio.run(run())


def test_threads_are_scoped_to_their_owner() -> None:
    async def run() -> None:
        store = DbChatStore()
        await store.save_thread(_thread(), {"x-takgen-user": "user-a"})
        await store.save_thread(_thread(), {"x-takgen-user": "user-b"})

        page_a = await store.load_threads(10, None, "desc", {"x-takgen-user": "user-a"})

        assert len(page_a.data) == 1

        with pytest.raises(NotFoundError):
            await store.load_thread("thr_1", {"x-takgen-user": "user-c"})

    asyncio.run(run())


def test_add_thread_item_then_load_thread_items() -> None:
    async def run() -> None:
        store = DbChatStore()
        await store.save_thread(_thread(), CONTEXT)
        await store.add_thread_item("thr_1", _item(item_id="msg_1"), CONTEXT)
        await store.add_thread_item("thr_1", _item(item_id="msg_2"), CONTEXT)

        page = await store.load_thread_items("thr_1", None, 10, "asc", CONTEXT)

        assert [i.id for i in page.data] == ["msg_1", "msg_2"]

    asyncio.run(run())


def test_save_item_upserts_an_existing_item_in_place() -> None:
    async def run() -> None:
        store = DbChatStore()
        await store.save_thread(_thread(), CONTEXT)
        await store.save_item("thr_1", _item(item_id="msg_1"), CONTEXT)
        await store.save_item("thr_1", _item(item_id="msg_1"), CONTEXT)

        page = await store.load_thread_items("thr_1", None, 10, "asc", CONTEXT)

        assert len(page.data) == 1

    asyncio.run(run())


def test_delete_thread_item_removes_only_that_item() -> None:
    async def run() -> None:
        store = DbChatStore()
        await store.save_thread(_thread(), CONTEXT)
        await store.add_thread_item("thr_1", _item(item_id="msg_1"), CONTEXT)
        await store.add_thread_item("thr_1", _item(item_id="msg_2"), CONTEXT)

        await store.delete_thread_item("thr_1", "msg_1", CONTEXT)

        page = await store.load_thread_items("thr_1", None, 10, "asc", CONTEXT)
        assert [i.id for i in page.data] == ["msg_2"]

    asyncio.run(run())


def test_delete_thread_removes_thread_and_its_items() -> None:
    async def run() -> None:
        store = DbChatStore()
        await store.save_thread(_thread(), CONTEXT)
        await store.add_thread_item("thr_1", _item(), CONTEXT)

        await store.delete_thread("thr_1", CONTEXT)

        with pytest.raises(NotFoundError):
            await store.load_thread("thr_1", CONTEXT)
        page = await store.load_thread_items("thr_1", None, 10, "asc", CONTEXT)
        assert page.data == []

    asyncio.run(run())


def test_save_and_load_attachment_round_trips() -> None:
    async def run() -> None:
        store = DbChatStore()
        attachment = FileAttachment(id="att_1", name="doc.pdf", mime_type="application/pdf")

        await store.save_attachment(attachment, CONTEXT)
        loaded = await store.load_attachment("att_1", CONTEXT)

        assert loaded.id == "att_1"
        assert loaded.name == "doc.pdf"

    asyncio.run(run())


def test_delete_attachment_removes_it() -> None:
    async def run() -> None:
        store = DbChatStore()
        attachment = FileAttachment(id="att_1", name="doc.pdf", mime_type="application/pdf")
        await store.save_attachment(attachment, CONTEXT)

        await store.delete_attachment("att_1", CONTEXT)

        with pytest.raises(NotFoundError):
            await store.load_attachment("att_1", CONTEXT)

    asyncio.run(run())


def test_missing_owner_in_context_raises() -> None:
    async def run() -> None:
        store = DbChatStore()
        with pytest.raises(ValueError, match="x-takgen-user"):
            await store.save_thread(_thread(), {})

    asyncio.run(run())
