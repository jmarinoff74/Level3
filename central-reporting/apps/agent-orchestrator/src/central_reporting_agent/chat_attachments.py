"""ChatKit attachment storage for the chat composer's file uploads.

Uses ChatKit's "direct" upload strategy: the browser POSTs the file (one
authed multipart request, ``POST /chatkit/attachments`` in ``main.py``) and
this module writes the bytes to local runtime storage and persists the
``Attachment`` record via ``DbChatStore`` (``gxp_gen_ai.txn_chat_attachment``).
The two-phase ``create_attachment`` flow is deliberately unimplemented — it
needs the same self-hosted bytes endpoint plus an extra descriptor handshake
for no benefit here.

The attachment's ``metadata`` (``storage_path``/``byte_size``/``owner_id``)
is integration-only: ChatKit ignores it, and the upload route serializes with
``context={"exclude_metadata": True}`` so it never reaches the browser.
Size/extension limits are imported from the Source Bridge's own constants so
"what the chat accepts" can never drift from "what BYOP accepts".
"""

from __future__ import annotations

import mimetypes
import uuid
from pathlib import Path
from typing import Any

import aiofiles
from chatkit.store import AttachmentStore
from chatkit.types import Attachment, FileAttachment

from central_reporting_agent.bridge.app_config import (
    ALLOWED_CONTEXT_DOC_EXTENSIONS,
    ALLOWED_UPLOAD_EXTENSIONS,
    MAX_UPLOAD_BYTES,
    ROOT,
)
from central_reporting_agent.db_chat_store import DbChatStore

ATTACHMENT_ROOT = (ROOT / "data" / "runtime" / "chat_attachments").resolve()

# Everything the BYOP flow can consume: reports plus context documents.
ALLOWED_ATTACHMENT_EXTENSIONS = frozenset(ALLOWED_UPLOAD_EXTENSIONS | ALLOWED_CONTEXT_DOC_EXTENSIONS)


class AttachmentRejected(ValueError):
    """Upload failed validation — safe to surface to the user as HTTP 400."""


def _extension(filename: str) -> str:
    return Path(filename or "").suffix.lower()


async def save_chat_attachment(
    *,
    owner_id: str,
    filename: str,
    content: bytes,
    mime_type: str | None = None,
    store: DbChatStore,
    context: dict[str, Any],
) -> FileAttachment:
    """Validate, write bytes to runtime storage, persist the record."""
    name = (filename or "").strip()
    if not name:
        raise AttachmentRejected("The upload is missing a filename.")
    extension = _extension(name)
    if extension not in ALLOWED_ATTACHMENT_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_ATTACHMENT_EXTENSIONS))
        raise AttachmentRejected(f"Unsupported file type {extension or '(none)'}. Allowed: {allowed}.")
    if not content:
        raise AttachmentRejected("The uploaded file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise AttachmentRejected(f"The uploaded file exceeds the {MAX_UPLOAD_BYTES} byte limit.")

    attachment_id = "atc_" + uuid.uuid4().hex[:18]
    ATTACHMENT_ROOT.mkdir(parents=True, exist_ok=True)
    storage_path = ATTACHMENT_ROOT / f"{attachment_id}{extension}"
    async with aiofiles.open(storage_path, "wb") as handle:
        await handle.write(content)

    attachment = FileAttachment(
        id=attachment_id,
        name=name,
        mime_type=mime_type or mimetypes.guess_type(name)[0] or "application/octet-stream",
        upload_descriptor=None,
        metadata={
            "storage_path": str(storage_path),
            "byte_size": len(content),
            "owner_id": owner_id,
        },
    )
    await store.save_attachment(attachment, context)
    return attachment


def attachment_storage_path(attachment: Attachment) -> Path:
    """Where this attachment's bytes live on disk."""
    metadata = attachment.metadata or {}
    raw = str(metadata.get("storage_path") or "")
    if not raw:
        raise AttachmentRejected(f"attachment {attachment.id} has no stored file")
    return Path(raw)


def attachment_owner(attachment: Attachment) -> str | None:
    return (attachment.metadata or {}).get("owner_id")


def describe_for_model(attachment: Attachment) -> str:
    """The text stub the model sees for an attachment — never the bytes."""
    metadata = attachment.metadata or {}
    size = metadata.get("byte_size")
    size_text = f", {int(size) / (1024 * 1024):.1f} MB" if isinstance(size, (int, float)) and size else ""
    extension = _extension(attachment.name)
    if extension in ALLOWED_UPLOAD_EXTENSIONS:
        hint = (
            "This is a PowerBI report file — offer to migrate it onto the governed "
            f"platform with start_byop_session(attachment_id='{attachment.id}')."
        )
    else:
        hint = (
            "This file type can be attached to an active BYOP report-migration "
            "session as a supporting context document."
        )
    return f"[User attached file '{attachment.name}' (attachment_id {attachment.id}{size_text}). {hint}]"


class ChatAttachmentStore(AttachmentStore[dict[str, Any]]):
    """Direct-strategy store: uploads happen on the route, so only deletion
    is needed here (ChatKit's ``attachments.delete`` request)."""

    def __init__(self, store: DbChatStore) -> None:
        self._store = store

    async def delete_attachment(self, attachment_id: str, context: dict[str, Any]) -> None:
        try:
            attachment = await self._store.load_attachment(attachment_id, context)
        except Exception:  # noqa: BLE001 — already gone; deletion is idempotent
            return
        try:
            attachment_storage_path(attachment).unlink(missing_ok=True)
        except (AttachmentRejected, OSError):
            pass
        await self._store.delete_attachment(attachment_id, context)
