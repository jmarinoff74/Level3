"""Bound a PBIX's central directory before `zipfile` reads it.

`zipfile.ZipFile` builds an entry object for every record in the central
directory as it opens the file, and it reads records until it has consumed the
directory's declared byte size, whatever entry count the file claims. So the
size the end record declares is the real bound: a small upload could otherwise
list millions of tiny members. A 17 MB report has 300 members in about 30 KB.
"""

from __future__ import annotations

import io
import zipfile
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from pathlib import Path

_MAX_DIRECTORY_BYTES: Final[int] = 4 * 1024 * 1024
_MAX_ENTRIES: Final[int] = 20_000
_END = b"PK\x05\x06"
_END_BYTES: Final[int] = 22
_MAX_COMMENT_BYTES: Final[int] = 0xFFFF
_ZIP64_LOCATOR = b"PK\x06\x07"
_ZIP64_LOCATOR_BYTES: Final[int] = 20
_ZIP64_END = b"PK\x06\x06"
_ZIP64_END_BYTES: Final[int] = 56


def _uint(data: bytes, start: int, width: int) -> int:
    return int.from_bytes(data[start : start + width], "little")


def _directory(archive: io.BufferedReader) -> tuple[int, int]:
    """Return the entry count and byte size the end of central directory declares."""
    size = archive.seek(0, io.SEEK_END)
    tail_start = max(0, size - _END_BYTES - _MAX_COMMENT_BYTES)
    archive.seek(tail_start)
    tail = archive.read()
    at = tail.rfind(_END)
    if at < 0 or len(tail) - at < _END_BYTES:
        message = "the file has no ZIP end of central directory"
        raise zipfile.BadZipFile(message)
    entries, directory = _uint(tail, at + 10, 2), _uint(tail, at + 12, 4)
    locator_at = tail_start + at - _ZIP64_LOCATOR_BYTES
    if locator_at < 0:
        return entries, directory
    archive.seek(locator_at)
    locator = archive.read(_ZIP64_LOCATOR_BYTES)
    if locator[:4] != _ZIP64_LOCATOR:
        return entries, directory
    archive.seek(_uint(locator, 8, 8))
    record = archive.read(_ZIP64_END_BYTES)
    if len(record) != _ZIP64_END_BYTES or record[:4] != _ZIP64_END:
        message = "the file's ZIP64 end of central directory is damaged"
        raise zipfile.BadZipFile(message)
    return _uint(record, 32, 8), _uint(record, 40, 8)


def check_archive(path: Path) -> None:
    """Raise BadZipFile when the archive's central directory is larger than this reads."""
    with path.open("rb") as archive:
        entries, directory = _directory(archive)
    if directory > _MAX_DIRECTORY_BYTES or entries > _MAX_ENTRIES:
        message = "the file lists more members than this service reads"
        raise zipfile.BadZipFile(message)
