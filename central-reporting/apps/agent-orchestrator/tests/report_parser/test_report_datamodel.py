"""The model's metadata database, read out of real ABF streams in each format."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from typing import TYPE_CHECKING

import pytest

from central_reporting_agent.reports.pbir import (
    MetadataModelReader,
    ModelUnavailableError,
    datamodel,
    model,
)
from central_reporting_agent.reports.pbir.datamodel import (
    DataModelError,
    NoDataModelError,
    open_metadata_database,
    read_metadata_database,
)
from central_reporting_agent.reports.pbir.model import (
    CalculationGroup,
    CalculationItem,
    ParameterField,
)

from .datamodel_helpers import (
    backup,
    metadata_database,
    metadata_database_with_parameters,
    xpress9_multi,
    xpress9_single,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

LIMIT = 64 * 1024 * 1024


def expect(condition: object, message: str) -> None:
    """Fail with `message` unless `condition` holds."""
    if not condition:
        raise AssertionError(message)


def pbix(tmp_path: Path, data_model: bytes | None) -> Path:
    """Write a PBIX holding `data_model` as its DataModel part, or none."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Report/definition/version.json", "{}")
        if data_model is not None:
            archive.writestr("DataModel", data_model)
    path = tmp_path / "report.pbix"
    path.write_bytes(buffer.getvalue())
    return path


def stream() -> bytes:
    """Return an ABF backup with a filler file and the metadata database."""
    return backup({"other.file": b"x" * 5000, "metadata.sqlitedb": metadata_database()})


@pytest.mark.parametrize(
    "encode",
    [lambda s: s, xpress9_single, xpress9_multi],
    ids=["plain", "xpress9", "multithreaded"],
)
def test_every_format_yields_the_same_database(tmp_path: Path, encode: Callable[[bytes], bytes]) -> None:
    """Uncompressed, XPress9 and multithreaded XPress9 parts all give the metadata file."""
    data = read_metadata_database(pbix(tmp_path, encode(stream())), max_model_bytes=LIMIT)
    expect(data == metadata_database(), "the metadata database comes back byte for byte")


def test_the_model_is_read_as_the_parser_needs_it(tmp_path: Path) -> None:
    """Tables in order, each column once with its type, measures, relationships, queries."""
    model = MetadataModelReader(max_model_bytes=LIMIT).read(pbix(tmp_path, xpress9_single(stream())))
    expect(
        model.tables == ("Calc", "sales", "Measures"),
        f"a table with only measures is listed after the stored ones: {model.tables}",
    )
    columns = [(c.table, c.name, c.data_type) for c in model.columns]
    expect(
        columns
        == [
            ("Calc", "value", "Int64"),
            ("sales", "region", "string"),
            ("sales", "amount", "decimal.Decimal"),
        ],
        f"columns in storage order, row number left out: {columns}",
    )
    expect(
        [(m.table, m.name) for m in model.measures] == [("sales", "Total"), ("Measures", "Average")],
        "measures",
    )
    ends = [(r.from_table, r.from_column, r.to_table, r.to_column) for r in model.relationships]
    expect(
        ends == [("sales", "amount", "Calc", "value"), ("Calc", "value", "sales", "region")],
        f"a relationship to a system table is left out; inferred names are kept: {ends}",
    )
    expect(model.relationships[0].active is False, "IsActive 0 is inactive")
    expect(model.calculated_tables == frozenset({"Calc"}), "calculated tables")
    expect(
        model.queries == {"shared": "", "sales": 'Csv.Document(File.Contents("s.csv"))'},
        str(model.queries),
    )
    # An older schema has no calculation group or extended property tables.
    expect(model.calculation_groups == (), "no calculation groups")
    expect(model.field_parameters == {}, "no field parameters")


def test_field_parameters_and_calculation_groups_are_read(tmp_path: Path) -> None:
    """A field parameter lists its fields; a calculation group its items, in order."""
    data = backup({"metadata.sqlitedb": metadata_database_with_parameters()})
    model = MetadataModelReader(max_model_bytes=LIMIT).read(pbix(tmp_path, xpress9_single(data)))
    expect(
        model.field_parameters
        == {
            "Pick": (
                ParameterField("Amount", "sales", "amount", 0),
                ParameterField("Total", "", "Total", 1),
            )
        },
        f"only the kind 2 parameter is a field parameter: {model.field_parameters}",
    )
    expect(
        model.calculation_groups
        == (
            CalculationGroup(
                "Time",
                10,
                (
                    CalculationItem("Current", "SELECTEDMEASURE()", 0),
                    CalculationItem(
                        "YTD",
                        "CALCULATE(SELECTEDMEASURE(), DATESYTD(sales[amount]))",
                        1,
                        '"0.0%"',
                    ),
                ),
            ),
        ),
        f"items in ordinal order, with their format strings: {model.calculation_groups}",
    )
    expect(
        {"Pick", "Rate", "Time"} <= set(model.tables),
        f"a calculation group storing no column is still a table: {model.tables}",
    )


def test_a_backup_written_after_an_error_drops_its_trailers(tmp_path: Path) -> None:
    """With ErrorCode set, each file and the log end in 4 extra bytes that are not data."""
    part = backup({"metadata.sqlitedb": metadata_database()}, error_code=True)
    data = read_metadata_database(pbix(tmp_path, part), max_model_bytes=LIMIT)
    expect(data == metadata_database(), "trailer removed")


def test_the_model_member_is_looked_up_without_listing_every_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archive's names are never copied into a list, however many members it has."""

    def no_listing(_self: zipfile.ZipFile) -> list[str]:
        message = "namelist() must not be called"
        raise AssertionError(message)

    monkeypatch.setattr(zipfile.ZipFile, "namelist", no_listing)
    data = read_metadata_database(pbix(tmp_path, stream()), max_model_bytes=LIMIT)
    expect(data == metadata_database(), "the model is still read")
    with pytest.raises(NoDataModelError):
        read_metadata_database(pbix(tmp_path, None), max_model_bytes=LIMIT)


def test_no_data_model_part_is_a_thin_report(tmp_path: Path) -> None:
    """No DataModel part means the report reads a shared or live dataset."""
    with pytest.raises(NoDataModelError):
        read_metadata_database(pbix(tmp_path, None), max_model_bytes=LIMIT)
    with pytest.raises(ModelUnavailableError) as caught:
        MetadataModelReader(max_model_bytes=LIMIT).read(pbix(tmp_path, None))
    expect(caught.value.reason == "NO_EMBEDDED_MODEL", caught.value.reason)


def _corrupt_chunk(part: bytes) -> bytes:
    """Overwrite the first chunk's compressed bytes, keeping every declared size."""
    damaged = bytearray(part)
    # The signature, then the chunk's uncompressed and compressed sizes (4 bytes each).
    start = 102 + 8
    damaged[start : start + 16] = b"\xa5" * 16
    return bytes(damaged)


def test_a_chunk_the_decoder_rejects_is_unreadable(tmp_path: Path) -> None:
    """A chunk of the declared size but corrupt bytes is UNREADABLE_PBIX, not a crash."""
    part = _corrupt_chunk(xpress9_single(stream()))
    with pytest.raises(ModelUnavailableError) as caught:
        MetadataModelReader(max_model_bytes=LIMIT).read(pbix(tmp_path, part))
    expect(caught.value.reason == "UNREADABLE_PBIX", caught.value.reason)


@pytest.mark.parametrize(
    "part",
    [
        b"garbage" * 20,
        xpress9_single(stream())[:-10],
        backup({"metadata.sqlitedb": metadata_database()}, apply_compression=True),
        backup({"other.file": b"x"}),
        backup({"metadata.sqlitedb": b"not a database at all, not even close"}),
    ],
    ids=["unknown format", "truncated", "per-file compression", "no metadata file", "not sqlite"],
)
def test_a_damaged_or_foreign_model_is_unreadable(tmp_path: Path, part: bytes) -> None:
    """Anything the reader cannot follow answers UNREADABLE_PBIX."""
    with pytest.raises(ModelUnavailableError) as caught:
        MetadataModelReader(max_model_bytes=LIMIT).read(pbix(tmp_path, part))
    expect(caught.value.reason == "UNREADABLE_PBIX", caught.value.reason)


def test_a_backup_index_that_is_not_utf16_is_unreadable(tmp_path: Path) -> None:
    """Corrupt index bytes are UNREADABLE_PBIX, never an uncaught decode error."""
    part = bytearray(stream())
    # A lone low surrogate right after the signature cannot be decoded as UTF-16.
    part[72:76] = b"\x00\xdc\x00\xdc"
    with pytest.raises(ModelUnavailableError) as caught:
        MetadataModelReader(max_model_bytes=LIMIT).read(pbix(tmp_path, bytes(part)))
    expect(caught.value.reason == "UNREADABLE_PBIX", caught.value.reason)


def test_an_xml_bomb_in_the_index_is_unreadable(tmp_path: Path) -> None:
    """Defusedxml refuses entity expansion; that refusal is UNREADABLE_PBIX, not a crash."""
    bomb = '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
    part = backup({"metadata.sqlitedb": metadata_database()}, directory_prefix=bomb)
    with pytest.raises(ModelUnavailableError) as caught:
        MetadataModelReader(max_model_bytes=LIMIT).read(pbix(tmp_path, part))
    expect(caught.value.reason == "UNREADABLE_PBIX", caught.value.reason)


def test_a_file_that_is_not_a_zip_is_unreadable(tmp_path: Path) -> None:
    """Bytes that are not an archive are refused."""
    path = tmp_path / "x.pbix"
    path.write_bytes(b"not a zip")
    with pytest.raises(DataModelError):
        read_metadata_database(path, max_model_bytes=LIMIT)


def test_the_decompressed_size_is_capped(tmp_path: Path) -> None:
    """A model that inflates past the cap is refused before it fills the disk."""
    with pytest.raises(DataModelError, match="larger than this service reads"):
        read_metadata_database(pbix(tmp_path, xpress9_single(stream())), max_model_bytes=1000)


def test_an_oversized_metadata_database_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The metadata database is read into memory, so its size is capped before the read."""
    monkeypatch.setattr(datamodel, "_MAX_METADATA_BYTES", 1000)
    with pytest.raises(DataModelError, match=r"metadata\.sqlitedb is larger"):
        read_metadata_database(pbix(tmp_path, stream()), max_model_bytes=LIMIT)


def test_an_oversized_chunk_header_is_refused(tmp_path: Path) -> None:
    """A chunk claiming gigabytes is refused before anything is allocated for it."""
    part = xpress9_single(b"")[:102] + (1 << 31).to_bytes(4, "little") + (10).to_bytes(4, "little")
    with pytest.raises(DataModelError, match="larger than any Power BI writes"):
        read_metadata_database(pbix(tmp_path, part), max_model_bytes=LIMIT)


def test_a_backup_listing_too_many_files_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The directory is read entry by entry and refused once it lists more than the cap."""
    files = {"other.file": b"x" * 5000, "metadata.sqlitedb": metadata_database()}
    # Two stored files and the log make three entries.
    monkeypatch.setattr(datamodel, "_MAX_BACKUP_FILES", 3)
    expect(read_metadata_database(pbix(tmp_path, backup(files)), max_model_bytes=LIMIT) != b"", "")
    monkeypatch.setattr(datamodel, "_MAX_BACKUP_FILES", 2)
    with pytest.raises(DataModelError, match="lists more files than this service reads"):
        read_metadata_database(pbix(tmp_path, backup(files)), max_model_bytes=LIMIT)


@pytest.mark.parametrize("offset", [10**30, 10**7, -1], ids=["past-any-position", "past-end", "negative"])
def test_an_index_pointing_outside_the_stream_is_unreadable(tmp_path: Path, offset: int) -> None:
    """Offsets come from the file; one no file position can hold is refused, not a ValueError."""
    files = {"other.file": b"x" * 5000, "metadata.sqlitedb": metadata_database()}
    part = backup(files, log_offset_in_index=offset)
    with pytest.raises(DataModelError, match="points outside the stream"):
        read_metadata_database(pbix(tmp_path, part), max_model_bytes=LIMIT)


def test_a_metadata_query_past_the_row_cap_is_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Row counts come from the file, so a query stops at the cap instead of loading them all."""
    monkeypatch.setattr(model, "_MAX_QUERY_ROWS", 1)
    reader = MetadataModelReader(max_model_bytes=LIMIT)
    with pytest.raises(ModelUnavailableError) as refused:
        reader.read(pbix(tmp_path, stream()))
    expect(refused.value.reason == "UNREADABLE_PBIX", f"reason: {refused.value.reason}")


def test_an_empty_chunk_is_refused(tmp_path: Path) -> None:
    """A zero-size chunk costs a decoder run and adds nothing; Power BI never writes one."""
    part = xpress9_single(b"")[:102] + (0).to_bytes(4, "little") + (0).to_bytes(4, "little")
    with pytest.raises(DataModelError, match="chunk is empty"):
        read_metadata_database(pbix(tmp_path, part), max_model_bytes=LIMIT)


def test_multithreaded_counts_are_checked_before_decoding(tmp_path: Path) -> None:
    """Group and chunk counts come from the file, so impossible ones are refused up front."""
    multi = xpress9_multi(stream())
    header_end = 102 + 5 * 8

    def with_counts(*counts: int) -> bytes:
        header = b"".join(value.to_bytes(8, "little") for value in counts)
        return multi[:102] + header + multi[header_end:]

    # main chunks, prefix chunks, prefix groups, main groups, chunk size
    for part, reason in (
        (with_counts(1, 1, 1, 10**9, 4096), "more groups"),
        (with_counts(10**6, 1, 1, 200, 4096), "more chunks"),
    ):
        with pytest.raises(DataModelError, match=reason):
            read_metadata_database(pbix(tmp_path, part), max_model_bytes=LIMIT)


def test_the_number_of_chunks_is_capped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Many small chunks stop at the cap, whatever their total size."""
    monkeypatch.setattr(datamodel, "_MAX_CHUNKS", 3)
    with pytest.raises(DataModelError, match="more chunks"):
        read_metadata_database(pbix(tmp_path, xpress9_single(stream())), max_model_bytes=LIMIT)


def test_the_database_is_opened_read_only() -> None:
    """A statement that writes is refused: the database is only ever read."""
    with (
        open_metadata_database(metadata_database()) as db,
        pytest.raises(sqlite3.OperationalError),
    ):
        db.execute("DELETE FROM Measure")


def test_an_ordinal_past_the_digit_limit_reads_as_zero() -> None:
    """A crafted ordinal never makes the parse fail: the field is kept with ordinal 0."""
    huge = "9" * 5000
    fields = model.parameter_fields(f'{{ ("Big", NAMEOF(sales[amount]), {huge}) }}')
    expect(fields == (ParameterField("Big", "sales", "amount", 0),), f"fields: {fields}")


def test_a_field_parameter_row_commented_out_is_not_a_field() -> None:
    """Power BI keeps the rows an author comments out; they are not offered to the reader."""
    expression = """{
    ("Overview", NAMEOF('sales'[comment]), 0),
    ("By region", NAMEOF('sales'[region]), 1)
    // ("By product", NAMEOF('sales'[product]), 2),
    -- ("By store", NAMEOF('sales'[store]), 3),
    /* ("By year", NAMEOF('sales'[year]), 4), */
}"""
    fields = model.parameter_fields(expression)
    expect(
        [f.label for f in fields] == ["Overview", "By region"],
        f"only the rows that are not commented out: {fields}",
    )
    # A label may itself hold the characters that start a comment.
    kept = model.parameter_fields('{ ("Web // shop", NAMEOF(sales[amount]), 0) }')
    expect(kept == (ParameterField("Web // shop", "sales", "amount", 0),), f"label kept: {kept}")
