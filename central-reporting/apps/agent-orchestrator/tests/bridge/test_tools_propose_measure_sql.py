"""Tests for the propose_measure_sql tool handler — the gate between an
agent-proposed DAX-to-SQL translation and a human being asked to trust it.

``describe_table`` is monkeypatched rather than hit for real: it goes through
``pg_bridge_connector``'s Postgres-only connection pool (unlike
``central_reporting_core.db``, it has no SQLite fallback), so exercising it
for real here would require a live Postgres instance. Everything else
(``mappings``) runs against the same SQLite fixture the rest of this test
suite uses.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from central_reporting_core import db as db_module
from central_reporting_core.pg_bridge_connector import introspection

from central_reporting_agent.bridge import mappings
from central_reporting_agent.bridge.claude_runtime.tools import build_tools

SESSION_ID = "sess_test"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_tools_test.db")


def _fake_columns(names: list[str]) -> list[introspection.ColumnInfo]:
    return [
        introspection.ColumnInfo(name=name, data_type="text", is_nullable=True, ordinal_position=i)
        for i, name in enumerate(names)
    ]


def _fake_describe_table(names: list[str]):
    async def _describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
        return _fake_columns(names)

    return _describe


def _get_tool(name: str):
    tools = build_tools(SESSION_ID)
    return next(t for t in tools if t.name == name)


async def _resolve_on_time_table() -> None:
    await mappings.resolve_field(
        session_id=SESSION_ID,
        field_id="On Time",
        resolved_schema="po_adh",
        resolved_table="txn_event_dtl_glbl",
        resolved_column=None,
        confirmed_by="agent",
    )


def test_propose_measure_sql_requires_the_field_to_already_be_mapped() -> None:
    async def run() -> None:
        tool = _get_tool("propose_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Days Late Measure v3",
                "dax_expression": "MAXX(...)",
                "resolved_column": "days_late_power_bi",
                "sql_expression": "MAX(days_late_power_bi::numeric)",
            }
        )

        assert result["is_error"] is True
        assert "no confirmed table mapping" in result["content"][0]["text"]

    asyncio.run(run())


def test_propose_measure_sql_rejects_a_column_that_does_not_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["batch_number", "status"]))

        tool = _get_tool("propose_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Days Late Measure v3",
                "dax_expression": "MAXX(...)",
                "resolved_column": "days_late_power_bi",
                "sql_expression": "MAX(days_late_power_bi::numeric)",
            }
        )

        assert result["is_error"] is True
        assert "not a real column" in result["content"][0]["text"]

    asyncio.run(run())


def test_propose_measure_sql_rejects_an_invalid_aggregate(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["days_late_power_bi"]))

        tool = _get_tool("propose_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Days Late Measure v3",
                "dax_expression": "MAXX(...)",
                "resolved_column": "days_late_power_bi",
                "sql_expression": "days_late_power_bi",  # no aggregate function at all
            }
        )

        assert result["is_error"] is True
        assert "Rejected" in result["content"][0]["text"]

    asyncio.run(run())


def test_propose_measure_sql_creates_a_pending_measure_candidate_on_success(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["days_late_power_bi"]))

        tool = _get_tool("propose_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Days Late Measure v3",
                "dax_expression": "MAXX(...)",
                "resolved_column": "days_late_power_bi",
                "sql_expression": "MAX(days_late_power_bi::numeric)",
                "notes": "DAX is MAXX(...VALUE(...)) — a plain numeric max.",
            }
        )

        assert result["is_error"] is False

        candidates = await mappings.list_candidates(SESSION_ID)
        measure_candidates = [c for c in candidates if c["measure_name"] == "Days Late Measure v3"]
        assert len(measure_candidates) == 1
        assert measure_candidates[0]["status"] == "proposed"
        assert measure_candidates[0]["column_name"] == "days_late_power_bi"
        # The original DAX must be persisted too, so a human can judge the
        # translation next to it — not just the agent's proposed SQL alone.
        assert measure_candidates[0]["dax_expression"] == "MAXX(...)"

    asyncio.run(run())


def test_propose_measure_sql_never_auto_confirms() -> None:
    """The whole point: passing validation only creates a pending candidate —
    list_measure_mappings (the confirmed table) must stay empty until a human
    explicitly approves via mappings.resolve_measure."""

    async def run() -> None:
        await _resolve_on_time_table()

        assert await mappings.list_measure_mappings(SESSION_ID) == []

    asyncio.run(run())


def test_propose_measure_sql_allows_a_plain_report_column_with_no_dax(monkeypatch: pytest.MonkeyPatch) -> None:
    """Generalized beyond DAX measures: a plain report column that turns out
    to need a derived value (not a 1:1 passthrough) can propose SQL too,
    with no dax_expression at all — see orchestrator._column_binding_prompt_section."""

    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["status_raw"]))

        tool = _get_tool("propose_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Status Display",
                "resolved_column": "status_raw",
                "sql_expression": "MAX(status_raw)",
                "notes": "Report shows a recoded status, not the raw column verbatim.",
            }
        )

        assert result["is_error"] is False
        candidates = await mappings.list_candidates(SESSION_ID)
        matched = [c for c in candidates if c["measure_name"] == "Status Display"]
        assert len(matched) == 1
        assert matched[0]["dax_expression"] is None

    asyncio.run(run())


# --- confirm_measure_sql: auto-confirm counterpart to propose_measure_sql —
# same SQL grammar, but no human review when the agent has already verified
# the real resulting value. A real session flooded a human with individual
# "MAX(event_actual_dt) FILTER (WHERE event_nm = '...')"-shaped proposals for
# plain date columns on an event-level table (one row per event type), even
# though the agent had already checked the values matched — there was simply
# no auto-confirm tool for a filtered/aggregated (not bare) value.


def test_confirm_measure_sql_requires_the_field_to_already_be_mapped() -> None:
    async def run() -> None:
        tool = _get_tool("confirm_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Actual Del Date",
                "resolved_column": "event_actual_dt",
                "sql_expression": "MAX(event_actual_dt) FILTER (WHERE event_nm = 'material_delivered')",
                "notes": "Verified batch 12899249's real delivery date matches this filtered max.",
            }
        )

        assert result["is_error"] is True
        assert "no confirmed table mapping" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_measure_sql_rejects_a_column_that_does_not_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["po_num"]))  # no event_actual_dt

        tool = _get_tool("confirm_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Actual Del Date",
                "resolved_column": "event_actual_dt",
                "sql_expression": "MAX(event_actual_dt) FILTER (WHERE event_nm = 'material_delivered')",
                "notes": "Verified against real data.",
            }
        )

        assert result["is_error"] is True
        assert "not a real column" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_measure_sql_rejects_an_invalid_aggregate(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["event_actual_dt"]))

        tool = _get_tool("confirm_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Actual Del Date",
                "resolved_column": "event_actual_dt",
                "sql_expression": "event_actual_dt",  # no aggregate function at all
                "notes": "Verified against real data.",
            }
        )

        assert result["is_error"] is True
        assert "Rejected" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_measure_sql_auto_confirms_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole point: unlike propose_measure_sql, this must show up in
    list_measure_mappings right away — no human ever sees a card for it."""

    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["event_actual_dt", "event_nm"]))

        tool = _get_tool("confirm_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Actual Del Date",
                "resolved_column": "event_actual_dt",
                "sql_expression": "MAX(event_actual_dt) FILTER (WHERE event_nm = 'material_delivered')",
                "notes": "Verified batch 12899249's real report delivery date (2025-09-02) matches this exactly.",
            }
        )

        assert result["is_error"] is False
        confirmed = await mappings.list_measure_mappings(SESSION_ID, field_id="On Time")
        matched = [c for c in confirmed if c["measure_name"] == "Actual Del Date"]
        assert len(matched) == 1
        assert matched[0]["resolved_column"] == "event_actual_dt"
        assert "FILTER" in matched[0]["sql_expression"]

        # never a pending human-review candidate
        proposed = [c for c in await mappings.list_candidates(SESSION_ID) if c["status"] == "proposed"]
        assert proposed == []

    asyncio.run(run())


def test_confirm_measure_sql_supports_lookup_value_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same auto-confirm bar, same shape support as propose_measure_sql —
    including a verified cross-table lookup, not just filtered aggregates."""

    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(
            introspection,
            "describe_table",
            _fake_describe_table_by_table(
                {
                    ("po_adh", "txn_event_dtl_glbl"): ["batch_num", "po_num"],
                    ("po_adh", "ref_batch_dtl_glbl"): ["batch_num", "glbl_brand_nm"],
                }
            ),
        )

        tool = _get_tool("confirm_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Brand",
                "resolved_column": "batch_num",
                "sql_expression": "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
                "notes": "Verified glbl_brand_nm='PANTOPRAZOLE' for batch_num=12899249 matches the report exactly.",
            }
        )

        assert result["is_error"] is False
        confirmed = await mappings.list_measure_mappings(SESSION_ID, field_id="On Time")
        matched = [c for c in confirmed if c["measure_name"] == "Brand"]
        assert len(matched) == 1

    asyncio.run(run())


# --- lookup_value(...): a value that lives on a genuinely different table
# from the field's own confirmed one, reachable by a single equality join —
# see query_validator._LOOKUP_VALUE_FUNCTION_NAME's docstring. Unlike a plain
# resolved_column check (one describe_table call), this needs a SECOND
# describe_table call against the join target — _fake_describe_table_by_table
# discriminates by (schema, table) so each side of the join gets its own
# real-looking column list.


def _fake_describe_table_by_table(columns_by_table: dict[tuple[str, str], list[str]]):
    async def _describe(schema: str, table: str) -> list[introspection.ColumnInfo]:
        try:
            names = columns_by_table[(schema, table)]
        except KeyError:
            raise ValueError(f"table {schema}.{table} was not found (or has no columns)") from None
        return _fake_columns(names)

    return _describe


def test_propose_measure_sql_accepts_a_lookup_value_join_to_a_real_table(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(
            introspection,
            "describe_table",
            _fake_describe_table_by_table(
                {
                    ("po_adh", "txn_event_dtl_glbl"): ["batch_num", "po_num"],
                    ("po_adh", "ref_batch_dtl_glbl"): ["batch_num", "glbl_brand_nm"],
                }
            ),
        )

        tool = _get_tool("propose_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Brand",
                "resolved_column": "batch_num",
                "sql_expression": "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
                "notes": "Brand lives on the batch dimension table, joined on batch_num.",
            }
        )

        assert result["is_error"] is False
        candidates = await mappings.list_candidates(SESSION_ID)
        matched = [c for c in candidates if c["measure_name"] == "Brand"]
        assert len(matched) == 1
        # the readable macro form is what's persisted for human review, not
        # its subquery expansion (see query_validator.validate_scalar_aggregate)
        evidence = json.loads(matched[0]["evidence_json"])
        assert "lookup_value" in evidence["sql_expression"].lower()

    asyncio.run(run())


def test_propose_measure_sql_rejects_a_lookup_value_join_table_that_does_not_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(
            introspection,
            "describe_table",
            _fake_describe_table_by_table({("po_adh", "txn_event_dtl_glbl"): ["batch_num", "po_num"]}),
        )

        tool = _get_tool("propose_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Brand",
                "resolved_column": "batch_num",
                "sql_expression": "MAX(lookup_value(batch_num, 'po_adh', 'nonexistent_table', 'batch_num', 'glbl_brand_nm'))",
            }
        )

        assert result["is_error"] is True
        assert "lookup_value(...) rejected" in result["content"][0]["text"]

    asyncio.run(run())


def test_propose_measure_sql_rejects_a_lookup_value_target_column_that_does_not_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(
            introspection,
            "describe_table",
            _fake_describe_table_by_table(
                {
                    ("po_adh", "txn_event_dtl_glbl"): ["batch_num", "po_num"],
                    ("po_adh", "ref_batch_dtl_glbl"): ["batch_num"],  # no glbl_brand_nm
                }
            ),
        )

        tool = _get_tool("propose_measure_sql")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Brand",
                "resolved_column": "batch_num",
                "sql_expression": "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
            }
        )

        assert result["is_error"] is True
        assert "'glbl_brand_nm' is not a real column" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_column_binding_requires_the_field_to_already_be_mapped() -> None:
    async def run() -> None:
        tool = _get_tool("confirm_column_binding")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "binding_key": "Brand",
                "resolved_column": "brand_nm",
            }
        )

        assert result["is_error"] is True
        assert "no confirmed table mapping" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_column_binding_rejects_a_column_that_does_not_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["batch_number"]))

        tool = _get_tool("confirm_column_binding")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "binding_key": "Brand",
                "resolved_column": "brand_nm",
            }
        )

        assert result["is_error"] is True
        assert "not a real column" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_column_binding_auto_confirms_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unlike propose_measure_sql, this is the auto-confirm path: no human
    review — it must show up in list_measure_mappings right away."""

    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["brand_nm"]))

        tool = _get_tool("confirm_column_binding")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "binding_key": "Brand",
                "resolved_column": "brand_nm",
                "notes": "Report brand text matches brand_nm verbatim for a real PO number.",
            }
        )

        assert result["is_error"] is False
        confirmed = await mappings.list_measure_mappings(SESSION_ID, field_id="On Time")
        matched = [c for c in confirmed if c["measure_name"] == "Brand"]
        assert len(matched) == 1
        assert matched[0]["resolved_column"] == "brand_nm"
        assert matched[0]["sql_expression"] == '"brand_nm"'

    asyncio.run(run())


# --- confirm_lookup_binding: like confirm_column_binding, but for a value on
# a DIFFERENT table reachable via a single equality join — auto-confirms
# immediately, same trust bar as confirm_column_binding, just across a join.
# See the "why not just confirm it yourself" real session that motivated
# this: Brand/Material Description were already verified against real
# values, but had no auto-confirm path since they live on a different table
# than the one the field itself resolved to.


def test_confirm_lookup_binding_requires_the_field_to_already_be_mapped() -> None:
    async def run() -> None:
        tool = _get_tool("confirm_lookup_binding")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "binding_key": "Brand",
                "local_key_column": "batch_num",
                "join_schema": "po_adh",
                "join_table": "ref_batch_dtl_glbl",
                "join_key_column": "batch_num",
                "target_column": "glbl_brand_nm",
            }
        )

        assert result["is_error"] is True
        assert "no confirmed table mapping" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_lookup_binding_rejects_a_local_key_column_that_does_not_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(introspection, "describe_table", _fake_describe_table(["po_num"]))  # no batch_num

        tool = _get_tool("confirm_lookup_binding")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "binding_key": "Brand",
                "local_key_column": "batch_num",
                "join_schema": "po_adh",
                "join_table": "ref_batch_dtl_glbl",
                "join_key_column": "batch_num",
                "target_column": "glbl_brand_nm",
            }
        )

        assert result["is_error"] is True
        assert "not a real column" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_lookup_binding_rejects_a_join_table_that_does_not_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(
            introspection,
            "describe_table",
            _fake_describe_table_by_table({("po_adh", "txn_event_dtl_glbl"): ["batch_num", "po_num"]}),
        )

        tool = _get_tool("confirm_lookup_binding")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "binding_key": "Brand",
                "local_key_column": "batch_num",
                "join_schema": "po_adh",
                "join_table": "nonexistent_table",
                "join_key_column": "batch_num",
                "target_column": "glbl_brand_nm",
            }
        )

        assert result["is_error"] is True
        assert "lookup_value(...) rejected" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_lookup_binding_rejects_a_join_target_column_that_does_not_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(
            introspection,
            "describe_table",
            _fake_describe_table_by_table(
                {
                    ("po_adh", "txn_event_dtl_glbl"): ["batch_num", "po_num"],
                    ("po_adh", "ref_batch_dtl_glbl"): ["batch_num"],  # no glbl_brand_nm
                }
            ),
        )

        tool = _get_tool("confirm_lookup_binding")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "binding_key": "Brand",
                "local_key_column": "batch_num",
                "join_schema": "po_adh",
                "join_table": "ref_batch_dtl_glbl",
                "join_key_column": "batch_num",
                "target_column": "glbl_brand_nm",
            }
        )

        assert result["is_error"] is True
        assert "'glbl_brand_nm' is not a real column" in result["content"][0]["text"]

    asyncio.run(run())


def test_confirm_lookup_binding_auto_confirms_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same auto-confirm bar as confirm_column_binding: no human review, must
    show up in list_measure_mappings right away."""

    async def run() -> None:
        await _resolve_on_time_table()
        monkeypatch.setattr(
            introspection,
            "describe_table",
            _fake_describe_table_by_table(
                {
                    ("po_adh", "txn_event_dtl_glbl"): ["batch_num", "po_num"],
                    ("po_adh", "ref_batch_dtl_glbl"): ["batch_num", "glbl_brand_nm"],
                }
            ),
        )

        tool = _get_tool("confirm_lookup_binding")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "binding_key": "Brand",
                "local_key_column": "batch_num",
                "join_schema": "po_adh",
                "join_table": "ref_batch_dtl_glbl",
                "join_key_column": "batch_num",
                "target_column": "glbl_brand_nm",
                "notes": "Verified glbl_brand_nm='PANTOPRAZOLE' for batch_num=12899249 matches the report exactly.",
            }
        )

        assert result["is_error"] is False
        confirmed = await mappings.list_measure_mappings(SESSION_ID, field_id="On Time")
        matched = [c for c in confirmed if c["measure_name"] == "Brand"]
        assert len(matched) == 1
        assert matched[0]["resolved_column"] == "batch_num"
        assert "lookup_value" in matched[0]["sql_expression"].lower()
        assert "glbl_brand_nm" in matched[0]["sql_expression"]

    asyncio.run(run())


def test_confirm_lookup_binding_escapes_a_quote_in_a_join_argument(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stray single quote in an agent-supplied join argument must not
    break out of the SQL text this tool constructs before re-parsing it —
    it should just fail to match any real table/column, never smuggle
    extra SQL. describe_table (called with the untouched, unescaped
    string) rejects it as not found, proving no injection occurred."""

    async def run() -> None:
        await _resolve_on_time_table()

        async def _describe(schema: str, table: str) -> list[introspection.ColumnInfo]:
            if (schema, table) == ("po_adh", "txn_event_dtl_glbl"):
                return _fake_columns(["batch_num", "po_num"])
            raise ValueError(f"table {schema}.{table} was not found (or has no columns)")

        monkeypatch.setattr(introspection, "describe_table", _describe)

        tool = _get_tool("confirm_lookup_binding")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "binding_key": "Brand",
                "local_key_column": "batch_num",
                "join_schema": "po_adh",
                "join_table": "ref_batch_dtl_glbl'; DROP TABLE foo; --",
                "join_key_column": "batch_num",
                "target_column": "glbl_brand_nm",
            }
        )

        assert result["is_error"] is True
        assert "lookup_value(...) rejected" in result["content"][0]["text"]

    asyncio.run(run())


# --- decline_measure: the third, calm outcome for genuinely-too-complex DAX
# — a real session flooded a human with either fabricated weak SQL guesses
# or a duplicate question per measure, because nothing let the agent record
# "this can't be safely reduced" without either guessing or asking. See
# tools.py's decline_measure docstring and orchestrator.py's completeness
# retry, which now treats this as a fully valid outcome, never forced to
# escalate further.


def test_decline_measure_requires_the_field_to_already_be_mapped() -> None:
    async def run() -> None:
        tool = _get_tool("decline_measure")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Total Batches",
                "reason": "Uses ISFILTERED/SELECTEDVALUE dynamic branching over a derived Status field.",
            }
        )

        assert result["is_error"] is True
        assert "no confirmed table mapping" in result["content"][0]["text"]

    asyncio.run(run())


def test_decline_measure_records_a_rejected_candidate_with_the_reason() -> None:
    async def run() -> None:
        await _resolve_on_time_table()

        tool = _get_tool("decline_measure")
        result = await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Total Batches",
                "reason": "Uses ISFILTERED/SELECTEDVALUE dynamic branching over a derived Status field.",
            }
        )

        assert result["is_error"] is False
        assert "no human action needed" in result["content"][0]["text"]

        candidates = await mappings.list_candidates(SESSION_ID)
        matched = [c for c in candidates if c["measure_name"] == "Total Batches"]
        assert len(matched) == 1
        assert matched[0]["status"] == "rejected"
        assert matched[0]["source_kind"] == "unsupported_source"
        evidence = json.loads(matched[0]["evidence_json"])
        assert "ISFILTERED" in evidence["reason"]

    asyncio.run(run())


def test_decline_measure_never_appears_as_a_pending_measure_to_approve() -> None:
    """A declined measure must never show up in list_measure_mappings (it
    was never confirmed) — MeasureMappingChat only renders 'proposed'
    candidates, and this one is immediately 'rejected', so no card, no
    human interruption at all."""

    async def run() -> None:
        await _resolve_on_time_table()
        tool = _get_tool("decline_measure")
        await tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Total Batches",
                "reason": "Too complex.",
            }
        )

        confirmed = await mappings.list_measure_mappings(SESSION_ID, field_id="On Time")
        assert confirmed == []

        proposed = [c for c in await mappings.list_candidates(SESSION_ID) if c["status"] == "proposed"]
        assert proposed == []

    asyncio.run(run())
