"""The semantic model's metadata database, read out of a PBIX's `DataModel` part.

A PBIX keeps its model as an Analysis Services backup (ABF) in the zip member
`DataModel`, compressed with XPress9. Inside the backup, one file,
`metadata.sqlitedb`, is a SQLite database holding every table, column, measure,
relationship and Power Query expression. Reading it takes three steps:

1. Decompress the member to a temporary file: a 102-byte UTF-16 signature, then
   chunks of `uint32 uncompressed size, uint32 compressed size, bytes`. The
   multithreaded variant adds a header and lays chunk groups one after another;
   each group is its own XPress9 stream.
2. Read the backup's XML index: a header page at byte 72, then a virtual
   directory and a backup log that say where each file sits in the stream.
3. Open `metadata.sqlitedb` from those bytes with the standard library's sqlite3,
   in memory and in defensive mode, since the file comes from a user.

Fact data (VertiPaq segments) is never decoded. A bounded read can recover a
singleton refresh label saved in the model's text dictionary.
"""

from __future__ import annotations

import contextlib
import io
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from typing import IO, TYPE_CHECKING, Final, Protocol, Self

from defusedxml import ElementTree
from xpress9 import Xpress9

from central_reporting_agent.reports.pbir.archive import check_archive

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

DATA_MODEL_MEMBER: Final[str] = "DataModel"
METADATA_FILE: Final[str] = "metadata.sqlitedb"
_SIGNATURE_BYTES: Final[int] = 102
_SINGLE_THREADED: Final[str] = "This backup was created using XPress9 compression."
_MULTI_THREADED: Final[str] = "This backup was created using multithreaded XPrs9."
_UNCOMPRESSED: Final[bytes] = b"\xff\xfe" + "STREAM_STORAGE_SIGNATURE_)!@#$%^&*(".encode("utf-16le")
_HEADER_OFFSET: Final[int] = 72
_HEADER_END: Final[int] = 0x1000
# One chunk is about 2 MiB; anything far larger is a damaged or hostile stream.
_MAX_CHUNK_BYTES: Final[int] = 64 * 1024 * 1024
# Power BI writes 2 MiB chunks, so a 4 GiB model is 2,048 of them; the cap stops a
# file from making the decoder run millions of times on tiny chunks.
_MAX_CHUNKS: Final[int] = 65_536
# A multithreaded backup has one group per compression thread.
_MAX_GROUPS: Final[int] = 256
_MAX_INDEX_BYTES: Final[int] = 64 * 1024 * 1024
# A 17 MB report's backup lists 1,736 files; the cap stops a crafted directory of tiny
# entries from making the reader build millions of them within the byte cap.
_MAX_BACKUP_FILES: Final[int] = 100_000
# The metadata database is read into memory whole. Real ones run from 2 MiB to
# about 23 MiB (a 366 MB report); this keeps a crafted one from exhausting the pod.
_MAX_METADATA_BYTES: Final[int] = 256 * 1024 * 1024
_COPY_BYTES: Final[int] = 1024 * 1024
_UINT32: Final[int] = 4
# A backup written after an error carries a 4-byte trailer on each file.
_ERROR_TRAILER: Final[int] = 4


class Element(Protocol):
    """The part of a parsed XML element the index reader uses."""

    def findtext(self, path: str) -> str | None:
        """Return the text of the first match of `path`."""
        raise NotImplementedError

    def findall(self, path: str) -> list[Self]:
        """Return every match of `path`."""
        raise NotImplementedError

    def iterfind(self, path: str) -> Iterator[Self]:
        """Yield every match of `path`."""
        raise NotImplementedError


class DataModelError(Exception):
    """The `DataModel` part is missing, damaged or in a form this reader does not read."""


class NoDataModelError(DataModelError):
    """The PBIX has no `DataModel` part: a thin report on a shared or live dataset."""


@dataclass(frozen=True)
class _BackupFile:
    offset: int
    size: int


@dataclass(frozen=True)
class ModelArchive:
    stream: IO[bytes]
    files: dict[str, _BackupFile]

    def read_file(self, name: str, *, limit: int) -> bytes | None:
        found = self.files.get(name)
        if not found or not 0 < found.size <= limit:
            return None
        return _read_at(self.stream, found.offset, found.size)

    def metadata(self) -> bytes:
        found = self.files.get(METADATA_FILE)
        if not found:
            raise DataModelError(f"the DataModel backup has no {METADATA_FILE}")
        if found.size > _MAX_METADATA_BYTES:
            raise DataModelError(f"the model's {METADATA_FILE} is larger than this service reads")
        return _read_at(self.stream, found.offset, found.size)


def _uint(stream: IO[bytes], width: int) -> int:
    raw = stream.read(width)
    if len(raw) != width:
        message = "the DataModel stream ends inside a chunk header"
        raise DataModelError(message)
    return int.from_bytes(raw, "little")


def _chunk(stream: IO[bytes], *, at_end_ok: bool) -> tuple[int, bytes] | None:
    """One chunk, or None at a clean end of stream when `at_end_ok`."""
    first = stream.read(_UINT32)
    if not first and at_end_ok:
        return None
    if len(first) != _UINT32:
        message = "the DataModel stream ends inside a chunk header"
        raise DataModelError(message)
    uncompressed = int.from_bytes(first, "little")
    compressed = _uint(stream, _UINT32)
    if uncompressed > _MAX_CHUNK_BYTES or compressed > _MAX_CHUNK_BYTES:
        message = "a DataModel chunk is larger than any Power BI writes"
        raise DataModelError(message)
    if not uncompressed or not compressed:
        message = "a DataModel chunk is empty, which Power BI never writes"
        raise DataModelError(message)
    data = stream.read(compressed)
    if len(data) != compressed:
        message = "the DataModel stream ends inside a chunk"
        raise DataModelError(message)
    return uncompressed, data


class _Output:
    """The decompressed stream, written to a temporary file under a size cap."""

    def __init__(self, sink: IO[bytes], max_bytes: int) -> None:
        self._sink = sink
        self._left = max_bytes
        self._chunks_left = _MAX_CHUNKS

    def count_chunk(self) -> None:
        """Count one chunk against the cap, so tiny chunks cannot run the decoder forever."""
        self._chunks_left -= 1
        if self._chunks_left < 0:
            message = "the DataModel part has more chunks than any Power BI writes"
            raise DataModelError(message)

    def write(self, data: bytes) -> None:
        self._left -= len(data)
        if self._left < 0:
            message = "the decompressed model is larger than this service reads"
            raise DataModelError(message)
        self._sink.write(data)


def _inflate_chunks(stream: IO[bytes], out: _Output, count: int | None) -> None:
    """Decompress `count` chunks, or every chunk left, as one XPress9 stream."""
    decoder = Xpress9()
    done = 0
    while count is None or done < count:
        found = _chunk(stream, at_end_ok=count is None)
        if found is None:
            return
        out.count_chunk()
        uncompressed, data = found
        # The decoder raises ValueError on bytes that are not an XPress9 stream.
        try:
            chunk = decoder.decompress(data, uncompressed)
        except ValueError as exc:
            message = "a DataModel chunk is not a readable XPress9 stream"
            raise DataModelError(message) from exc
        if len(chunk) != uncompressed:
            message = "a DataModel chunk did not decompress to its declared size"
            raise DataModelError(message)
        out.write(chunk)
        done += 1


def _inflate(stream: IO[bytes], out: _Output) -> None:
    """Write the decompressed `DataModel` member to `out`."""
    head = stream.read(_SIGNATURE_BYTES)
    if _UNCOMPRESSED in head[:_HEADER_OFFSET]:
        out.write(head)
        while block := stream.read(_COPY_BYTES):
            out.write(block)
        return
    signature = head.decode("utf-16le", errors="ignore")
    if _SINGLE_THREADED in signature:
        _inflate_chunks(stream, out, None)
        return
    if _MULTI_THREADED in signature:
        main_chunks = _uint(stream, 8)
        prefix_chunks = _uint(stream, 8)
        prefix_groups = _uint(stream, 8)
        main_groups = _uint(stream, 8)
        _uint(stream, 8)  # the uncompressed chunk size, implied by each chunk
        # The counts come from the file: check them before decoding anything.
        if prefix_groups > _MAX_GROUPS or main_groups > _MAX_GROUPS:
            message = "the DataModel part has more groups than any Power BI writes"
            raise DataModelError(message)
        if prefix_groups * prefix_chunks + main_groups * main_chunks > _MAX_CHUNKS:
            message = "the DataModel part has more chunks than any Power BI writes"
            raise DataModelError(message)
        # Prefix groups come first in the stream, then the main groups.
        for groups, chunks in ((prefix_groups, prefix_chunks), (main_groups, main_chunks)):
            for _ in range(groups if chunks > 0 else 0):
                _inflate_chunks(stream, out, chunks)
        return
    message = "the DataModel part uses a compression this reader does not know"
    raise DataModelError(message)


def _xml(raw: bytes, *, utf16: bool) -> Element:
    # Decoding is inside the guard: the bytes come from the user's file, and
    # UnicodeDecodeError is a ValueError.
    try:
        text = raw.decode("utf-16").rstrip("\x00") if utf16 else raw
        return ElementTree.fromstring(text)
    except (ElementTree.ParseError, ValueError) as exc:
        message = "the DataModel backup index is not readable XML"
        raise DataModelError(message) from exc


def _number(element: Element | None, name: str) -> int:
    text = element.findtext(name) if element is not None else None
    try:
        return int(text or "")
    except ValueError as exc:
        message = f"the DataModel backup index has no number for {name}"
        raise DataModelError(message) from exc


def _directory(raw: bytes) -> tuple[dict[str, _BackupFile], _BackupFile]:
    """Index the backup's files by stored path, one entry at a time; the last is the log."""
    stored: dict[str, _BackupFile] = {}
    last: _BackupFile | None = None
    count = 0
    depth = 0
    try:
        for event, element in ElementTree.iterparse(io.BytesIO(raw), events=("start", "end")):
            depth += 1 if event == "start" else -1
            # Only the root's own BackupFile children are entries.
            if event == "start" or depth != 1 or element.tag != "BackupFile":
                continue
            count += 1
            if count > _MAX_BACKUP_FILES:
                message = "the DataModel backup lists more files than this service reads"
                raise DataModelError(message)
            last = _BackupFile(offset=_number(element, "m_cbOffsetHeader"), size=_number(element, "Size"))
            stored[element.findtext("Path") or ""] = last
            element.clear()
    except (ElementTree.ParseError, ValueError) as exc:
        message = "the DataModel backup index is not readable XML"
        raise DataModelError(message) from exc
    if last is None:
        message = "the DataModel backup lists no files"
        raise DataModelError(message)
    return stored, last


def _read_at(model: IO[bytes], offset: int, size: int) -> bytes:
    # The index comes from the file: check it against the stream's length first, since
    # seeking to an offset past what a file position can hold raises ValueError.
    end = model.seek(0, io.SEEK_END)
    if offset < 0 or size < 0 or offset + size > end:
        message = "the DataModel backup index points outside the stream"
        raise DataModelError(message)
    model.seek(offset)
    data = model.read(size)
    if len(data) != size:
        message = "the DataModel backup index points outside the stream"
        raise DataModelError(message)
    return data


def _backup_files(model: IO[bytes]) -> dict[str, _BackupFile]:
    """Resolve metadata and dictionary members through the backup's XML index."""
    header = _xml(_read_at(model, _HEADER_OFFSET, _HEADER_END - _HEADER_OFFSET), utf16=True)
    error_code = header.findtext("ErrorCode") == "true"
    if header.findtext("ApplyCompression") == "true":
        # Per-file XPress8 compression appears in raw Analysis Services backups,
        # not in the models Power BI Desktop saves.
        message = "the model's files are compressed individually, which a PBIX never does"
        raise DataModelError(message)
    directory_size = _number(header, "DataSize")
    if directory_size > _MAX_INDEX_BYTES:
        message = "the DataModel backup index is too large"
        raise DataModelError(message)
    stored, log_file = _directory(_read_at(model, _number(header, "m_cbOffsetHeader"), directory_size))
    if log_file.size > _MAX_INDEX_BYTES:
        message = "the DataModel backup log is too large"
        raise DataModelError(message)
    log_raw = _read_at(model, log_file.offset, log_file.size)
    log = _xml(log_raw[:-_ERROR_TRAILER] if error_code else log_raw, utf16=True)
    files: dict[str, _BackupFile] = {}
    duplicates: set[str] = set()
    for backup_file in log.iterfind("FileGroups/FileGroup/FileList/BackupFile"):
        path = backup_file.findtext("Path") or ""
        name = path.rsplit("\\", 1)[-1]
        if name != METADATA_FILE and not name.endswith(".dictionary"):
            continue
        found = stored.get(backup_file.findtext("StoragePath") or "")
        if found is None:
            continue
        size = found.size - _ERROR_TRAILER if error_code else found.size
        if name in files:
            duplicates.add(name)
        files[name] = _BackupFile(found.offset, size)
    return {name: entry for name, entry in files.items() if name not in duplicates}


def read_metadata_database(pbix: Path, *, max_model_bytes: int) -> bytes:
    """Return the serialized `metadata.sqlitedb` of the PBIX at `pbix`.

    The decompressed model goes to a temporary file beside `pbix`, never into
    memory whole, and is deleted before this returns.
    """
    with open_model_archive(pbix, max_model_bytes=max_model_bytes) as model:
        return model.metadata()


@contextlib.contextmanager
def open_model_archive(pbix: Path, *, max_model_bytes: int) -> Iterator[ModelArchive]:
    """Open the bounded, temporary copy of a PBIX semantic model."""
    try:
        check_archive(pbix)
        archive = zipfile.ZipFile(pbix)
    except (OSError, zipfile.BadZipFile) as exc:
        message = "the file is not a readable PBIX"
        raise DataModelError(message) from exc
    with archive:
        # A lookup, not a scan: the member names are never copied into a new list.
        try:
            archive.getinfo(DATA_MODEL_MEMBER)
        except KeyError:
            message = "the report has no embedded model"
            raise NoDataModelError(message) from None
        with (
            archive.open(DATA_MODEL_MEMBER) as member,
            tempfile.TemporaryFile(dir=pbix.parent) as spill,
        ):
            try:
                _inflate(member, _Output(spill, max_model_bytes))
            except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
                message = "the DataModel part could not be decompressed"
                raise DataModelError(message) from exc
            spill.flush()
            yield ModelArchive(spill, _backup_files(spill))


@contextlib.contextmanager
def open_metadata_database(data: bytes) -> Iterator[sqlite3.Connection]:
    """Open `data` as an in-memory, read-only, defensive SQLite database."""
    connection = sqlite3.connect(":memory:")
    try:
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE)
        connection.execute("PRAGMA trusted_schema = OFF")
        connection.deserialize(data)
        connection.execute("PRAGMA query_only = ON")
        yield connection
    except sqlite3.DatabaseError as exc:
        message = f"the model's {METADATA_FILE} is not a readable SQLite database"
        raise DataModelError(message) from exc
    finally:
        connection.close()
