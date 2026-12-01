"""Filesystem handling for uploaded PowerBI source files.

Pure I/O — this module never touches the database. ``sessions.py`` persists
the resulting ``StoredUpload`` metadata as a ``bridge_upload`` row.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from pathlib import Path

import aiofiles

from central_reporting_agent.bridge.app_config import (
    ALLOWED_CONTEXT_DOC_EXTENSIONS,
    ALLOWED_UPLOAD_EXTENSIONS,
    MAX_UPLOAD_BYTES,
    UPLOAD_ROOT,
)


class UploadRejected(Exception):
    pass


@dataclass(frozen=True)
class StoredUpload:
    upload_id: str
    original_filename: str
    file_kind: str
    storage_path: Path
    sha256: str
    size_bytes: int


def _file_kind(filename: str, *, allowed_extensions: frozenset[str], kind_label: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in allowed_extensions:
        allowed = ", ".join(sorted(allowed_extensions))
        raise UploadRejected(f"Unsupported {kind_label} file type {suffix!r}. Accepted: {allowed}.")
    return suffix.removeprefix(".")


async def _save(*, filename: str, content: bytes, allowed_extensions: frozenset[str], kind_label: str) -> StoredUpload:
    if not filename or not filename.strip():
        raise UploadRejected("A filename is required.")
    file_kind = _file_kind(filename, allowed_extensions=allowed_extensions, kind_label=kind_label)
    if len(content) == 0:
        raise UploadRejected("The uploaded file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise UploadRejected(f"The uploaded file exceeds the {MAX_UPLOAD_BYTES} byte limit.")

    upload_id = "up_" + uuid.uuid4().hex[:20]
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    storage_path = UPLOAD_ROOT / f"{upload_id}.{file_kind}"

    async with aiofiles.open(storage_path, "wb") as handle:
        await handle.write(content)

    return StoredUpload(
        upload_id=upload_id,
        original_filename=Path(filename).name,
        file_kind=file_kind,
        storage_path=storage_path,
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
    )


async def save_upload(*, filename: str, content: bytes) -> StoredUpload:
    return await _save(
        filename=filename, content=content, allowed_extensions=ALLOWED_UPLOAD_EXTENSIONS, kind_label="report"
    )


async def save_context_doc(*, filename: str, content: bytes) -> StoredUpload:
    """Same storage path as ``save_upload``, scoped to the separate
    supplementary-document allow-list (Excel/Word/Markdown/PDF/text) —
    these are never parsed as a report, only read for their text."""
    return await _save(
        filename=filename,
        content=content,
        allowed_extensions=ALLOWED_CONTEXT_DOC_EXTENSIONS,
        kind_label="context document",
    )


def delete_upload(storage_path: Path) -> None:
    """Best-effort cleanup once a session no longer needs the raw file on disk."""
    storage_path.unlink(missing_ok=True)
