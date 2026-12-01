"""Build real `DataModel` parts for tests: an ABF backup around a SQLite metadata database."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from xpress9 import Xpress9

if TYPE_CHECKING:
    from collections.abc import Sequence

_UNCOMPRESSED = b"\xff\xfe" + "STREAM_STORAGE_SIGNATURE_)!@#$%^&*(".encode("utf-16le")
_SINGLE = "This backup was created using XPress9 compression."
_MULTI = "This backup was created using multithreaded XPrs9."
_HEADER_END = 0x1000

# The slice of the Analysis Services metadata schema the reader queries.
_SCHEMA = """
CREATE TABLE [Table] (ID INTEGER, Name TEXT, SystemFlags INTEGER);
CREATE TABLE [Column] (ID INTEGER, TableID INTEGER, ExplicitName TEXT, InferredName TEXT,
    ExplicitDataType INTEGER, InferredDataType INTEGER, Type INTEGER, ColumnStorageID INTEGER);
CREATE TABLE ColumnStorage (ID INTEGER, StoragePosition INTEGER);
CREATE TABLE AttributeHierarchy (ID INTEGER, ColumnID INTEGER, AttributeHierarchyStorageID INTEGER);
CREATE TABLE AttributeHierarchyStorage (ID INTEGER);
CREATE TABLE ColumnPartitionStorage (ID INTEGER, ColumnStorageID INTEGER,
    StorageFileID INTEGER, PartitionStorageID INTEGER);
CREATE TABLE StorageFile (ID INTEGER);
CREATE TABLE PartitionStorage (ID INTEGER, StoragePosition INTEGER);
CREATE TABLE [Partition] (ID INTEGER, TableID INTEGER, Type INTEGER, QueryDefinition TEXT);
CREATE TABLE Expression (ID INTEGER, Name TEXT, Expression TEXT);
CREATE TABLE Measure (ID INTEGER, TableID INTEGER, Name TEXT, Expression TEXT);
CREATE TABLE Relationship (ID INTEGER, FromTableID INTEGER, FromColumnID INTEGER,
    ToTableID INTEGER, ToColumnID INTEGER, IsActive INTEGER);
"""


def metadata_database() -> bytes:
    """Return a serialized metadata database: two tables, a measure, a relationship."""
    db = sqlite3.connect(":memory:")
    db.executescript(_SCHEMA)
    db.executemany(
        "INSERT INTO [Table] VALUES (?, ?, ?)",
        # A calculated table carries SystemFlags 2, like a measures or an auto date table.
        [
            (1, "sales", 0),
            (2, "Calc", 2),
            (3, "H$hidden", 1),
            (4, "Measures", 0),
            (5, "LocalDateTable_0f", 2),
        ],
    )
    # sales.amount is a decimal; sales.region (Automatic) takes its inferred string type;
    # the row-number column (type 3) is internal and never listed.
    db.executemany(
        "INSERT INTO [Column] VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (10, 1, "amount", None, 10, 10, 1, 100),
            (11, 1, None, "region", 1, 2, 2, 101),
            (12, 1, "RowNumber", None, 6, 6, 3, 102),
            (13, 2, "value", None, 6, 6, 4, 103),
            # A stored column of an internal (system) table: never listed.
            (14, 3, "internal", None, 6, 6, 1, 104),
        ],
    )
    for column_id, storage_id, position in (
        (10, 100, 1),
        (11, 101, 0),
        (12, 102, 2),
        (13, 103, 0),
        (14, 104, 0),
    ):
        db.execute("INSERT INTO ColumnStorage VALUES (?, ?)", (storage_id, position))
        db.execute("INSERT INTO AttributeHierarchy VALUES (?, ?, ?)", (column_id, column_id, column_id))
        db.execute("INSERT INTO AttributeHierarchyStorage VALUES (?)", (column_id,))
        # Two partitions of each column: the reader keeps the column once.
        for partition in (1, 2):
            db.execute(
                "INSERT INTO ColumnPartitionStorage VALUES (?, ?, ?, ?)",
                (column_id * 10 + partition, storage_id, column_id * 10 + partition, partition),
            )
            db.execute("INSERT INTO StorageFile VALUES (?)", (column_id * 10 + partition,))
    db.executemany("INSERT INTO PartitionStorage VALUES (?, ?)", [(1, 0), (2, 1)])
    db.executemany(
        "INSERT INTO [Partition] VALUES (?, ?, ?, ?)",
        [(1, 1, 4, 'Csv.Document(File.Contents("s.csv"))'), (2, 2, 2, "ROW(1)")],
    )
    db.execute("INSERT INTO Expression VALUES (1, 'shared', NULL)")
    db.execute("INSERT INTO Measure VALUES (1, 1, 'Total', 'SUM(sales[amount])')")
    # A table that holds only measures and stores no column of its own.
    db.execute("INSERT INTO Measure VALUES (2, 4, 'Average', 'AVERAGE(sales[amount])')")
    db.executemany(
        "INSERT INTO Relationship VALUES (?, ?, ?, ?, ?, ?)",
        # The third ends on sales.region, a column with only an inferred name.
        # The fourth ends on an auto date table and is left out.
        [(1, 1, 10, 2, 13, 0), (2, 3, 12, 1, 10, 1), (3, 2, 13, 1, 11, 1), (4, 1, 11, 5, 11, 1)],
    )
    db.commit()
    data = db.serialize()
    db.close()
    return data


_PARAMETER_SCHEMA = """
CREATE TABLE ExtendedProperty (ID INTEGER, ObjectID INTEGER, ObjectType INTEGER, Name TEXT,
    Type INTEGER, Value TEXT);
CREATE TABLE CalculationGroup (ID INTEGER, TableID INTEGER, Precedence INTEGER);
CREATE TABLE CalculationItem (ID INTEGER, CalculationGroupID INTEGER,
    FormatStringDefinitionID INTEGER, Name TEXT, Expression TEXT, Ordinal INTEGER);
CREATE TABLE FormatStringDefinition (ID INTEGER, ObjectID INTEGER, ObjectType INTEGER,
    Expression TEXT);
"""


def metadata_database_with_parameters() -> bytes:
    """Return `metadata_database()` with a field parameter, a what-if parameter and a calc group.

    The added tables follow the schema a recent Power BI Desktop writes.
    """
    db = sqlite3.connect(":memory:")
    db.deserialize(metadata_database())
    db.executescript(_PARAMETER_SCHEMA)
    db.executemany(
        "INSERT INTO [Table] VALUES (?, ?, ?)",
        [(6, "Pick", 0), (7, "Rate", 0), (8, "Time", 0)],
    )
    db.executemany(
        "INSERT INTO [Column] VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(15, 6, "Pick Fields", None, 2, 2, 4, 105), (16, 7, "Rate", None, 8, 8, 4, 106)],
    )
    db.executemany(
        "INSERT INTO [Partition] VALUES (?, ?, ?, ?)",
        [
            (
                3,
                6,
                2,
                '{\n    ("Amount", NAMEOF(\'sales\'[amount]), 0),\n    ("Total", NAMEOF([Total]), 1)\n}',
            ),
            (4, 7, 2, "GENERATESERIES(0, 1, 0.1)"),
            # Partition.Type 7 is a calculation group.
            (5, 8, 7, None),
        ],
    )
    db.executemany(
        "INSERT INTO ExtendedProperty VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, 15, 4, "ParameterMetadata", 0, '{"version":3,"kind":2}'),
            # A what-if parameter: not a field parameter.
            (2, 16, 4, "ParameterMetadata", 0, '{"version":0}'),
        ],
    )
    db.execute("INSERT INTO CalculationGroup VALUES (1, 8, 10)")
    db.executemany(
        "INSERT INTO CalculationItem VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, 1, 1, "YTD", "CALCULATE(SELECTEDMEASURE(), DATESYTD(sales[amount]))", 1),
            (2, 1, None, "Current", "SELECTEDMEASURE()", 0),
        ],
    )
    db.execute("INSERT INTO FormatStringDefinition VALUES (1, 1, 30, '\"0.0%\"')")
    db.commit()
    data = db.serialize()
    db.close()
    return data


def _utf16(text: str) -> bytes:
    return text.encode("utf-16")


def backup(
    files: dict[str, bytes],
    *,
    error_code: bool = False,
    apply_compression: bool = False,
    directory_prefix: str = "",
    log_offset_in_index: int | None = None,
) -> bytes:
    """Return an uncompressed ABF backup holding `files` (log path to bytes).

    `log_offset_in_index` replaces the backup log's offset in the index, to write a
    damaged one.
    """
    trailer = b"\0\0\0\0" if error_code else b""
    body = bytearray()
    stored: list[tuple[str, int, int]] = []
    for index, data in enumerate(files.values()):
        stored.append((f"store{index}", _HEADER_END + len(body), len(data) + len(trailer)))
        body += data + trailer
    log_files = "".join(
        f"<BackupFile><Path>Root\\db\\{path}</Path><StoragePath>{storage}</StoragePath>"
        f"<LastWriteTime>0</LastWriteTime><Size>{size}</Size></BackupFile>"
        for path, (storage, _, size) in zip(files, stored, strict=True)
    )
    log = (
        _utf16(
            "<BackupLog><FileGroups>"
            "<FileGroup><PersistLocationPath>Root</PersistLocationPath><FileList /></FileGroup>"
            f"<FileGroup><PersistLocationPath>Root\\db</PersistLocationPath><FileList>{log_files}</FileList></FileGroup>"
            "</FileGroups></BackupLog>"
        )
        + trailer
    )
    log_offset = _HEADER_END + len(body)
    body += log
    indexed = log_offset if log_offset_in_index is None else log_offset_in_index
    directory_entries = [*stored, ("log", indexed, len(log))]
    directory = (
        directory_prefix
        + "<VirtualDirectory>"
        + "".join(
            f"<BackupFile><Path>{path}</Path><Size>{size}</Size>"
            f"<m_cbOffsetHeader>{offset}</m_cbOffsetHeader></BackupFile>"
            for path, offset, size in directory_entries
        )
        + "</VirtualDirectory>"
    ).encode()
    directory_offset = _HEADER_END + len(body)
    body += directory
    header = _utf16(
        "<BackupLogHeader>"
        f"<ErrorCode>{str(error_code).lower()}</ErrorCode>"
        f"<ApplyCompression>{str(apply_compression).lower()}</ApplyCompression>"
        f"<m_cbOffsetHeader>{directory_offset}</m_cbOffsetHeader>"
        f"<DataSize>{len(directory)}</DataSize>"
        "</BackupLogHeader>"
    )
    head = _UNCOMPRESSED + header
    return head + b"\0" * (_HEADER_END - len(head)) + bytes(body)


def _signature(text: str) -> bytes:
    raw = text.encode("utf-16le")
    return raw + b"\0" * (102 - len(raw))


def _chunks(data: bytes, size: int) -> list[bytes]:
    return [data[i : i + size] for i in range(0, len(data), size)]


def _compressed(chunks: Sequence[bytes]) -> bytes:
    encoder = Xpress9()
    out = bytearray()
    for chunk in chunks:
        packed = encoder.compress(chunk, len(chunk))
        out += len(chunk).to_bytes(4, "little") + len(packed).to_bytes(4, "little") + packed
    return bytes(out)


def xpress9_single(stream: bytes, chunk: int = 4096) -> bytes:
    """Return `stream` as a single-threaded XPress9 DataModel part."""
    return _signature(_SINGLE) + _compressed(_chunks(stream, chunk))


def xpress9_multi(stream: bytes, chunk: int = 4096) -> bytes:
    """Return `stream` as a multithreaded part: one prefix group, then one group per chunk."""
    first, *rest = _chunks(stream, chunk)
    header = b"".join(
        value.to_bytes(8, "little")
        # main chunks per group, prefix chunks per group, prefix groups, main groups, chunk size
        for value in (1, 1, 1, len(rest), chunk)
    )
    groups = b"".join(_compressed([piece]) for piece in rest)
    return _signature(_MULTI) + header + _compressed([first]) + groups


# The properties a recent Power BI Desktop writes, on top of `_SCHEMA`'s older slice.
_PROPERTY_SCHEMA = """
ALTER TABLE [Table] ADD COLUMN IsHidden INTEGER;
ALTER TABLE [Table] ADD COLUMN Description TEXT;
ALTER TABLE [Table] ADD COLUMN DataCategory TEXT;
ALTER TABLE [Column] ADD COLUMN Expression TEXT;
ALTER TABLE [Column] ADD COLUMN IsHidden INTEGER;
ALTER TABLE [Column] ADD COLUMN Description TEXT;
ALTER TABLE [Column] ADD COLUMN DisplayFolder TEXT;
ALTER TABLE [Column] ADD COLUMN FormatString TEXT;
ALTER TABLE [Column] ADD COLUMN DataCategory TEXT;
ALTER TABLE [Column] ADD COLUMN SummarizeBy INTEGER;
ALTER TABLE [Column] ADD COLUMN SortByColumnID INTEGER;
ALTER TABLE [Column] ADD COLUMN SourceColumn TEXT;
ALTER TABLE Measure ADD COLUMN IsHidden INTEGER;
ALTER TABLE Measure ADD COLUMN Description TEXT;
ALTER TABLE Measure ADD COLUMN DisplayFolder TEXT;
ALTER TABLE Measure ADD COLUMN FormatString TEXT;
ALTER TABLE Measure ADD COLUMN FormatStringDefinitionID INTEGER;
ALTER TABLE Measure ADD COLUMN DataCategory TEXT;
ALTER TABLE Relationship ADD COLUMN FromCardinality INTEGER;
ALTER TABLE Relationship ADD COLUMN ToCardinality INTEGER;
ALTER TABLE Relationship ADD COLUMN CrossFilteringBehavior INTEGER;
ALTER TABLE Relationship ADD COLUMN SecurityFilteringBehavior INTEGER;
CREATE TABLE FormatStringDefinition (ID INTEGER, ObjectID INTEGER, ObjectType INTEGER,
    Expression TEXT);
CREATE TABLE Hierarchy (ID INTEGER, TableID INTEGER, Name TEXT, Description TEXT,
    IsHidden INTEGER, DisplayFolder TEXT);
CREATE TABLE Level (ID INTEGER, HierarchyID INTEGER, Ordinal INTEGER, Name TEXT,
    ColumnID INTEGER);
CREATE TABLE Role (ID INTEGER, ModelID INTEGER, Name TEXT, Description TEXT,
    ModelPermission INTEGER);
CREATE TABLE TablePermission (ID INTEGER, RoleID INTEGER, TableID INTEGER,
    FilterExpression TEXT);
"""


def metadata_database_with_properties() -> bytes:
    """Return `metadata_database()` with every property, hierarchy and role the reader reads."""
    db = sqlite3.connect(":memory:")
    db.deserialize(metadata_database())
    db.executescript(_PROPERTY_SCHEMA)
    db.execute("UPDATE [Table] SET IsHidden = 1, Description = 'Order lines', DataCategory = 'Time' WHERE ID = 1")
    # amount: formatted, in a folder, summed; region: a calculated column sorted by amount.
    db.execute(
        "UPDATE [Column] SET IsHidden = 1, Description = 'Net', DisplayFolder = 'Money',"
        " FormatString = '#,0.00', SummarizeBy = 3, SourceColumn = 'amt' WHERE ID = 10"
    )
    db.execute(
        "UPDATE [Column] SET Expression = 'UPPER([amount])', SummarizeBy = 2,"
        " SortByColumnID = 10, DataCategory = 'Country', SourceColumn = 'ignored' WHERE ID = 11"
    )
    db.execute(
        "UPDATE Measure SET IsHidden = 1, Description = 'All sales', DisplayFolder = 'KPIs',"
        " FormatString = '0', FormatStringDefinitionID = 1 WHERE ID = 1"
    )
    db.execute('INSERT INTO FormatStringDefinition VALUES (1, 1, 8, \'"#,0" & " units"\')')
    # Many sales to one Calc, both ways; the rest leave the codes unset.
    db.execute(
        "UPDATE Relationship SET FromCardinality = 2, ToCardinality = 1,"
        " CrossFilteringBehavior = 2, SecurityFilteringBehavior = 1 WHERE ID = 1"
    )
    db.executemany(
        "INSERT INTO Hierarchy VALUES (?, ?, ?, ?, ?, ?)",
        [(1, 1, "Geography", "Where", 0, "Places"), (2, 5, "Date Hierarchy", None, 0, None)],
    )
    db.executemany(
        "INSERT INTO Level VALUES (?, ?, ?, ?, ?)",
        # Stored out of order: the reader orders levels by ordinal.
        [(1, 1, 1, "Amount", 10), (2, 1, 0, "Region", 11), (3, 2, 0, "Year", 11)],
    )
    db.executemany(
        "INSERT INTO Role VALUES (?, ?, ?, ?, ?)",
        [(1, 1, "EMEA", "Europe only", 2), (2, 1, "Everyone", None, 2)],
    )
    db.executemany(
        "INSERT INTO TablePermission VALUES (?, ?, ?, ?)",
        # The second only hides the table from the role: object-level security, not a filter.
        [(1, 1, 1, '[region] = "EMEA"'), (2, 1, 2, None)],
    )
    db.commit()
    data = db.serialize()
    db.close()
    return data
