"""Tests for dynamic note bindings — the mechanism that lets a canvas `note`
section embed a live, allow-listed value instead of a static number, so a
number stated in prose stays accurate on every reopen instead of freezing at
whatever it was when the note was written.

Async functions are driven via asyncio.run() directly (no pytest-asyncio
dependency) to stay consistent with this repo's minimal test footprint.
"""

from __future__ import annotations

import asyncio

from central_reporting_agent import canvas_builder
from central_reporting_core.dbx_connector import connection, note_bindings, query_spec

INVESTIGATION_TABLE = "trkw_glbl_lab_investigation_vw"
MART_TABLE = "gmsgq_moda_ripa_rpt_sample_mart_t"


def _fetch(table: str, *, filters=None, columns=None) -> list[dict]:
    result = query_spec.validate(
        {"table": table, "filters": filters, "columns": columns, "limit": query_spec.MAX_LIMIT}
    )
    assert result.ok, result.reason
    return asyncio.run(connection.fetch(result.spec))


def test_count_aggregate_matches_independently_filtered_rows() -> None:
    filters = [{"column": "Status_Name", "operator": "neq", "value": "Closed"}]
    expected = len(_fetch(INVESTIGATION_TABLE, filters=filters))

    result = asyncio.run(
        note_bindings.resolve_binding({"table": INVESTIGATION_TABLE, "filters": filters, "aggregate": "count"})
    )
    assert result.ok
    assert result.value == expected
    assert expected > 0  # sanity: the mock fixture actually has open rows


def test_count_not_null_condition_matches_out_of_limit_readings() -> None:
    filters = [{"column": "most_severe_deviation", "operator": "is", "value": "not.null"}]
    expected = len(_fetch(MART_TABLE, filters=filters))

    result = asyncio.run(note_bindings.resolve_binding({"table": MART_TABLE, "filters": filters, "aggregate": "count"}))
    assert result.ok
    assert result.value == expected
    assert expected > 0


def test_avg_aggregate_matches_manual_average() -> None:
    rows = _fetch(MART_TABLE, columns=["test_result_number_value"])
    numeric = [r["test_result_number_value"] for r in rows if r["test_result_number_value"] is not None]
    expected = sum(numeric) / len(numeric)

    result = asyncio.run(
        note_bindings.resolve_binding({"table": MART_TABLE, "aggregate": "avg", "column": "test_result_number_value"})
    )
    assert result.ok
    assert result.value == expected


def test_latest_aggregate_returns_most_recent_row_value() -> None:
    rows = _fetch(MART_TABLE, columns=["start_date", "test_result_number_value"])
    latest_row = max(rows, key=lambda r: r["start_date"])

    result = asyncio.run(
        note_bindings.resolve_binding(
            {
                "table": MART_TABLE,
                "aggregate": "latest",
                "column": "test_result_number_value",
                "order": "start_date.desc",
            }
        )
    )
    assert result.ok
    assert result.value == latest_row["test_result_number_value"]


def test_unapproved_table_is_rejected() -> None:
    result = asyncio.run(note_bindings.resolve_binding({"table": "secret_admin_table", "aggregate": "count"}))
    assert not result.ok
    assert result.value is None


def test_unapproved_column_is_rejected() -> None:
    result = asyncio.run(
        note_bindings.resolve_binding({"table": MART_TABLE, "aggregate": "sum", "column": "drop_table_students"})
    )
    assert not result.ok


def test_invalid_aggregate_is_rejected() -> None:
    result = asyncio.run(note_bindings.resolve_binding({"table": MART_TABLE, "aggregate": "delete"}))
    assert not result.ok


def test_missing_column_for_non_count_aggregate_is_rejected() -> None:
    result = asyncio.run(note_bindings.resolve_binding({"table": MART_TABLE, "aggregate": "sum"}))
    assert not result.ok


def test_build_note_substitutes_live_values_into_template() -> None:
    filters = [{"column": "Status_Name", "operator": "neq", "value": "Closed"}]
    expected = len(_fetch(INVESTIGATION_TABLE, filters=filters))

    spec = {
        "kind": "note",
        "template": "There are {open} open investigations.",
        "bindings": {
            "open": {"table": INVESTIGATION_TABLE, "filters": filters, "aggregate": "count"},
        },
    }
    node = asyncio.run(canvas_builder._build_note(spec))
    assert node is not None
    assert node["type"] == "Markdown"
    assert node["value"] == f"There are {expected} open investigations."


def test_build_note_falls_back_gracefully_on_bad_binding() -> None:
    spec = {
        "kind": "note",
        "template": "Count: {bad}.",
        "bindings": {"bad": {"table": "not_a_real_table", "aggregate": "count"}},
    }
    node = asyncio.run(canvas_builder._build_note(spec))
    assert node is not None
    assert node["value"] == "Count: —."


def test_build_note_still_supports_static_markdown() -> None:
    node = asyncio.run(canvas_builder._build_note({"kind": "note", "markdown": "Plain static text."}))
    assert node == {"type": "Markdown", "value": "Plain static text."}
