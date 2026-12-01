"""Postgres-backed ChatKit ``Store`` — real persistence in
``gxp_gen_ai.txn_chat_thread`` / ``txn_chat_thread_item`` / ``txn_chat_attachment``,
replacing the previous in-memory store's three plain dicts (nothing survived
a restart there).

Column shape mirrors this platform's own existing
``gxp_byox_chat.chat_threads``/``chat_thread_items``/``chat_attachments`` — a
working reference for this exact ``Store`` contract already proven elsewhere
on this schema — kept inside ``gxp_gen_ai`` per this app's own ADR-0008
ownership rather than writing into another app's schema.

Wired in as ``TakGenServer``'s store (``chat_server.py``) — every request
through the ``/chatkit`` route survives a restart and is visible from any
replica, not just the process that first created it. See
docs/architecture/persona-memory-data-model.md for the full design.
"""

from __future__ import annotations

import json
import time
from typing import Any

from chatkit.store import NotFoundError, Store
from chatkit.types import Attachment, Page, ThreadItem, ThreadMetadata
from pydantic import TypeAdapter

from central_reporting_core.db import GXP_GEN_AI_SCHEMA, connect, query, quote_ident, use_postgres_dialect
from central_reporting_core.employee_identity import resolve_emp_id

# ThreadItem/Attachment are discriminated-union type aliases (e.g.
# UserMessageItem | AssistantMessageItem | ...), not classes with their own
# .model_validate — a TypeAdapter is pydantic's way to validate/parse against
# a union alias directly.
_THREAD_ITEM_ADAPTER: TypeAdapter[Any] = TypeAdapter(ThreadItem)
_ATTACHMENT_ADAPTER: TypeAdapter[Any] = TypeAdapter(Attachment)

THREAD_TABLE = "txn_chat_thread"
ITEM_TABLE = "txn_chat_thread_item"
ATTACHMENT_TABLE = "txn_chat_attachment"

# main.py's /chatkit route seeds this key into a plain dict context; this
# module only knows how to scope rows for that plain-dict shape.
_CONTEXT_USER_KEY = "x-takgen-user"


def _owner_from_context(context: Any) -> str:
    if isinstance(context, dict):
        owner = context.get(_CONTEXT_USER_KEY)
        if isinstance(owner, str) and owner.strip():
            return owner.strip()
    raise ValueError(f"DbChatStore requires {_CONTEXT_USER_KEY!r} in context")


def _thread_table() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(THREAD_TABLE)}"
    return THREAD_TABLE


def _item_table() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(ITEM_TABLE)}"
    return ITEM_TABLE


def _attachment_table() -> str:
    if use_postgres_dialect():
        return f"{quote_ident(GXP_GEN_AI_SCHEMA)}.{quote_ident(ATTACHMENT_TABLE)}"
    return ATTACHMENT_TABLE


async def ensure_table() -> None:
    """No-op under Postgres — the tables are provisioned by the
    ``gxp_gen_ai`` migration. SQLite still creates its disposable local
    tables here, using the same column names as the real schema."""
    if use_postgres_dialect():
        return
    async with connect() as conn:
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_thread_table()} ("
            "thread_own_user_id TEXT NOT NULL, thread_id TEXT NOT NULL, "
            "thread_title_nm TEXT NOT NULL DEFAULT '', "
            "thread_crt_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "thread_last_item_epoch_num INTEGER NOT NULL DEFAULT 0, "
            "thread_data_json_obj TEXT, thread_client_id TEXT, "
            "aud_load_user_id TEXT NOT NULL, "
            "PRIMARY KEY (thread_own_user_id, thread_id))"
        )
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_item_table()} ("
            "thread_own_user_id TEXT NOT NULL, thread_id TEXT NOT NULL, item_id TEXT NOT NULL, "
            "item_type_cd TEXT, item_crt_dtz TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "item_crt_epoch_num INTEGER NOT NULL, item_data_json_obj TEXT NOT NULL, "
            "aud_load_user_id TEXT NOT NULL, "
            "PRIMARY KEY (thread_own_user_id, thread_id, item_id))"
        )
        await conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_attachment_table()} ("
            "attachment_id TEXT PRIMARY KEY, attachment_own_user_id TEXT NOT NULL, "
            "attachment_data_json_obj TEXT NOT NULL, aud_load_user_id TEXT NOT NULL)"
        )


class DbChatStore(Store[Any]):
    # ---- threads ---------------------------------------------------------

    async def load_thread(self, thread_id: str, context: Any) -> ThreadMetadata:
        await ensure_table()
        owner_id = _owner_from_context(context)
        rows = await query(
            f"SELECT thread_data_json_obj FROM {_thread_table()} WHERE thread_own_user_id = ? AND thread_id = ?",
            (owner_id, thread_id),
        )
        if not rows or not rows[0].get("thread_data_json_obj"):
            raise NotFoundError(f"thread {thread_id} not found")
        return ThreadMetadata.model_validate(_loads(rows[0]["thread_data_json_obj"]))

    async def save_thread(self, thread: ThreadMetadata, context: Any) -> None:
        await ensure_table()
        owner_id = _owner_from_context(context)
        metadata = _metadata_only(thread)
        emp_id = await resolve_emp_id(owner_id)
        data_json = json.dumps(metadata.model_dump(mode="json"), separators=(",", ":"))
        title = getattr(metadata, "title", None) or ""
        async with connect() as conn:
            if use_postgres_dialect():
                await conn.execute(
                    f"INSERT INTO {_thread_table()} "
                    "(thread_own_user_id, thread_id, emp_id, thread_title_nm, thread_data_json_obj, aud_load_user_id) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (thread_own_user_id, thread_id) DO UPDATE SET "
                    "thread_title_nm = EXCLUDED.thread_title_nm, "
                    "thread_data_json_obj = EXCLUDED.thread_data_json_obj, "
                    "aud_upd_dtz = now()",
                    (owner_id, metadata.id, emp_id, title, data_json, owner_id),
                )
            else:
                await conn.execute(
                    f"DELETE FROM {_thread_table()} WHERE thread_own_user_id = ? AND thread_id = ?",
                    (owner_id, metadata.id),
                )
                await conn.execute(
                    f"INSERT INTO {_thread_table()} "
                    "(thread_own_user_id, thread_id, thread_title_nm, thread_data_json_obj, aud_load_user_id) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (owner_id, metadata.id, title, data_json, owner_id),
                )

    async def load_threads(self, limit: int, after: str | None, order: str, context: Any) -> Page[ThreadMetadata]:
        await ensure_table()
        owner_id = _owner_from_context(context)
        direction = "ASC" if order == "asc" else "DESC"
        rows = await query(
            f"SELECT thread_id, thread_data_json_obj FROM {_thread_table()} "
            f"WHERE thread_own_user_id = ? ORDER BY thread_crt_dtz {direction}, thread_id {direction}",
            (owner_id,),
        )
        threads = [
            ThreadMetadata.model_validate(_loads(r["thread_data_json_obj"]))
            for r in rows
            if r.get("thread_data_json_obj")
        ]
        return _paginate(threads, after, limit, key=lambda t: t.id)

    async def delete_thread(self, thread_id: str, context: Any) -> None:
        await ensure_table()
        owner_id = _owner_from_context(context)
        async with connect() as conn:
            await conn.execute(
                f"DELETE FROM {_item_table()} WHERE thread_own_user_id = ? AND thread_id = ?",
                (owner_id, thread_id),
            )
            await conn.execute(
                f"DELETE FROM {_thread_table()} WHERE thread_own_user_id = ? AND thread_id = ?",
                (owner_id, thread_id),
            )

    # ---- items -------------------------------------------------------------

    async def add_thread_item(self, thread_id: str, item: ThreadItem, context: Any) -> None:
        await self.save_item(thread_id, item, context)

    async def save_item(self, thread_id: str, item: ThreadItem, context: Any) -> None:
        await ensure_table()
        owner_id = _owner_from_context(context)
        data_json = json.dumps(item.model_dump(mode="json"), separators=(",", ":"))
        item_type = getattr(item, "type", None)
        epoch = int(time.time() * 1000)
        async with connect() as conn:
            if use_postgres_dialect():
                await conn.execute(
                    f"INSERT INTO {_item_table()} "
                    "(thread_own_user_id, thread_id, item_id, item_type_cd, item_crt_epoch_num, "
                    "item_data_json_obj, aud_load_user_id) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (thread_own_user_id, thread_id, item_id) DO UPDATE SET "
                    "item_data_json_obj = EXCLUDED.item_data_json_obj, aud_upd_dtz = now()",
                    (owner_id, thread_id, item.id, item_type, epoch, data_json, owner_id),
                )
            else:
                await conn.execute(
                    f"DELETE FROM {_item_table()} WHERE thread_own_user_id = ? AND thread_id = ? AND item_id = ?",
                    (owner_id, thread_id, item.id),
                )
                await conn.execute(
                    f"INSERT INTO {_item_table()} "
                    "(thread_own_user_id, thread_id, item_id, item_type_cd, item_crt_epoch_num, "
                    "item_data_json_obj, aud_load_user_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (owner_id, thread_id, item.id, item_type, epoch, data_json, owner_id),
                )
            await conn.execute(
                f"UPDATE {_thread_table()} SET thread_last_item_epoch_num = ? "
                "WHERE thread_own_user_id = ? AND thread_id = ?",
                (epoch, owner_id, thread_id),
            )

    async def load_item(self, thread_id: str, item_id: str, context: Any) -> ThreadItem:
        await ensure_table()
        owner_id = _owner_from_context(context)
        rows = await query(
            f"SELECT item_data_json_obj FROM {_item_table()} "
            "WHERE thread_own_user_id = ? AND thread_id = ? AND item_id = ?",
            (owner_id, thread_id, item_id),
        )
        if not rows:
            raise NotFoundError(f"item {item_id} not found in {thread_id}")
        return _THREAD_ITEM_ADAPTER.validate_python(_loads(rows[0]["item_data_json_obj"]))

    async def load_thread_items(
        self, thread_id: str, after: str | None, limit: int, order: str, context: Any
    ) -> Page[ThreadItem]:
        await ensure_table()
        owner_id = _owner_from_context(context)
        direction = "ASC" if order == "asc" else "DESC"
        rows = await query(
            f"SELECT item_id, item_data_json_obj FROM {_item_table()} "
            f"WHERE thread_own_user_id = ? AND thread_id = ? ORDER BY item_crt_epoch_num {direction}, item_id {direction}",
            (owner_id, thread_id),
        )
        items = [_THREAD_ITEM_ADAPTER.validate_python(_loads(r["item_data_json_obj"])) for r in rows]
        return _paginate(items, after, limit, key=lambda i: i.id)

    async def delete_thread_item(self, thread_id: str, item_id: str, context: Any) -> None:
        await ensure_table()
        owner_id = _owner_from_context(context)
        async with connect() as conn:
            await conn.execute(
                f"DELETE FROM {_item_table()} WHERE thread_own_user_id = ? AND thread_id = ? AND item_id = ?",
                (owner_id, thread_id, item_id),
            )

    # ---- attachments ---------------------------------------------------------

    async def save_attachment(self, attachment: Attachment, context: Any) -> None:
        await ensure_table()
        owner_id = _owner_from_context(context)
        data_json = json.dumps(attachment.model_dump(mode="json"), separators=(",", ":"))
        async with connect() as conn:
            if use_postgres_dialect():
                await conn.execute(
                    f"INSERT INTO {_attachment_table()} "
                    "(attachment_id, attachment_own_user_id, attachment_data_json_obj, aud_load_user_id) "
                    "VALUES (?, ?, ?, ?) ON CONFLICT (attachment_id) DO UPDATE SET "
                    "attachment_data_json_obj = EXCLUDED.attachment_data_json_obj, aud_upd_dtz = now()",
                    (attachment.id, owner_id, data_json, owner_id),
                )
            else:
                await conn.execute(f"DELETE FROM {_attachment_table()} WHERE attachment_id = ?", (attachment.id,))
                await conn.execute(
                    f"INSERT INTO {_attachment_table()} "
                    "(attachment_id, attachment_own_user_id, attachment_data_json_obj, aud_load_user_id) "
                    "VALUES (?, ?, ?, ?)",
                    (attachment.id, owner_id, data_json, owner_id),
                )

    async def load_attachment(self, attachment_id: str, context: Any) -> Attachment:
        await ensure_table()
        rows = await query(
            f"SELECT attachment_data_json_obj FROM {_attachment_table()} WHERE attachment_id = ?",
            (attachment_id,),
        )
        if not rows:
            raise NotFoundError(f"attachment {attachment_id} not found")
        return _ATTACHMENT_ADAPTER.validate_python(_loads(rows[0]["attachment_data_json_obj"]))

    async def delete_attachment(self, attachment_id: str, context: Any) -> None:
        await ensure_table()
        async with connect() as conn:
            await conn.execute(f"DELETE FROM {_attachment_table()} WHERE attachment_id = ?", (attachment_id,))


def _loads(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _paginate(items: list[Any], after: str | None, limit: int, *, key: Any) -> Page[Any]:
    if after is not None:
        for i, it in enumerate(items):
            if key(it) == after:
                items = items[i + 1 :]
                break
    page = items[: max(limit, 0)]
    has_more = len(items) > len(page)
    next_after = key(page[-1]) if (has_more and page) else None
    return Page(data=page, has_more=has_more, after=next_after)


def _metadata_only(thread: ThreadMetadata) -> ThreadMetadata:
    """Persist only metadata even if ChatKit hands us a full Thread — its
    model_dump includes ``items``, which would otherwise be double-passed
    when ChatKitServer._load_full_thread reconstructs the Thread later."""
    data = thread.model_dump()
    data.pop("items", None)
    return ThreadMetadata(**data)
