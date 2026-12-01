"""Persistence tests for bridge_lineage_candidate / bridge_mapping, run
against the explicit local SQLite fallback (never RDS)."""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent.bridge import mappings

SESSION_ID = "sess_test"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    # See test_sessions.py's _sqlite_db fixture for why the module attribute,
    # not the env var, must be patched per test.
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_mappings_test.db")


def test_create_candidates_rejects_unknown_source_kind() -> None:
    async def run() -> None:
        with pytest.raises(ValueError, match="source_kind"):
            await mappings.create_candidates(
                SESSION_ID,
                "field_x",
                dax_expression=None,
                candidates=[{"source_kind": "not_a_real_kind"}],
            )

    asyncio.run(run())


def test_create_candidates_rejects_named_candidate_missing_schema_or_table() -> None:
    """A 'postgres_table'/'ambiguous' candidate with no schema/table produces
    exactly the contradictory UI state the bridge page showed: an "here's
    what I found, pick one below" prompt with zero pills to pick from.
    'unsupported_source' is the only kind allowed to omit them."""

    async def run() -> None:
        with pytest.raises(ValueError, match="schema_name and table_name"):
            await mappings.create_candidates(
                SESSION_ID,
                "field_x",
                dax_expression=None,
                candidates=[{"source_kind": "ambiguous", "confidence": 0.4}],
            )
        with pytest.raises(ValueError, match="schema_name and table_name"):
            await mappings.create_candidates(
                SESSION_ID,
                "field_y",
                dax_expression=None,
                candidates=[{"source_kind": "postgres_table", "schema_name": "lims"}],
            )

    asyncio.run(run())


def test_create_candidates_allows_unsupported_source_without_schema_or_table() -> None:
    async def run() -> None:
        created = await mappings.create_candidates(
            SESSION_ID,
            "field_z",
            dax_expression=None,
            candidates=[{"source_kind": "unsupported_source"}],
        )

        assert created[0].get("schema_name") is None

    asyncio.run(run())


def test_create_and_list_candidates_are_ranked_in_insertion_order() -> None:
    async def run() -> None:
        created = await mappings.create_candidates(
            SESSION_ID,
            "field_deviation_count",
            dax_expression="SUM(Sample[Value])",
            candidates=[
                {
                    "source_kind": "postgres_table",
                    "schema_name": "lims",
                    "table_name": "sample",
                    "column_name": "value",
                    "confidence": 0.8,
                },
                {
                    "source_kind": "postgres_table",
                    "schema_name": "lims",
                    "table_name": "sample_v2",
                    "column_name": "value",
                    "confidence": 0.4,
                },
            ],
        )
        listed = await mappings.list_candidates(SESSION_ID)

        assert len(created) == 2
        assert [c["candidate_rank"] for c in listed] == [0, 1]
        assert listed[0]["table_name"] == "sample"
        assert all(c["status"] == "proposed" for c in listed)

    asyncio.run(run())


def test_unresolved_field_count_before_and_after_resolution() -> None:
    async def run() -> None:
        created = await mappings.create_candidates(
            SESSION_ID,
            "field_deviation_count",
            dax_expression=None,
            candidates=[{"source_kind": "postgres_table", "schema_name": "lims", "table_name": "sample"}],
        )

        assert await mappings.unresolved_field_count(SESSION_ID) == 1

        await mappings.resolve_field(
            session_id=SESSION_ID,
            field_id="field_deviation_count",
            resolved_schema="lims",
            resolved_table="sample",
            resolved_column="value",
            confirmed_by="user-1",
            candidate_id=created[0]["id"],
        )

        assert await mappings.unresolved_field_count(SESSION_ID) == 0

    asyncio.run(run())


def test_resolve_field_marks_the_chosen_candidate_confirmed_and_others_rejected() -> None:
    async def run() -> None:
        created = await mappings.create_candidates(
            SESSION_ID,
            "field_deviation_count",
            dax_expression=None,
            candidates=[
                {"source_kind": "postgres_table", "schema_name": "lims", "table_name": "sample"},
                {"source_kind": "postgres_table", "schema_name": "lims", "table_name": "sample_v2"},
            ],
        )

        await mappings.resolve_field(
            session_id=SESSION_ID,
            field_id="field_deviation_count",
            resolved_schema="lims",
            resolved_table="sample",
            resolved_column="value",
            confirmed_by="user-1",
            candidate_id=created[0]["id"],
        )

        listed = await mappings.list_candidates(SESSION_ID)
        by_id = {c["id"]: c for c in listed}
        assert by_id[created[0]["id"]]["status"] == "confirmed"
        assert by_id[created[1]["id"]]["status"] == "rejected"

    asyncio.run(run())


def test_resolve_field_is_idempotent_on_conflict() -> None:
    """Re-resolving the same field (e.g. a user changes their mind) updates
    the mapping in place rather than erroring on the unique constraint."""

    async def run() -> None:
        created = await mappings.create_candidates(
            SESSION_ID,
            "field_deviation_count",
            dax_expression=None,
            candidates=[
                {"source_kind": "postgres_table", "schema_name": "lims", "table_name": "sample"},
                {"source_kind": "postgres_table", "schema_name": "lims", "table_name": "sample_v2"},
            ],
        )

        await mappings.resolve_field(
            session_id=SESSION_ID,
            field_id="field_deviation_count",
            resolved_schema="lims",
            resolved_table="sample",
            resolved_column="value",
            confirmed_by="user-1",
            candidate_id=created[0]["id"],
        )
        second = await mappings.resolve_field(
            session_id=SESSION_ID,
            field_id="field_deviation_count",
            resolved_schema="lims",
            resolved_table="sample_v2",
            resolved_column="value",
            confirmed_by="user-1",
            candidate_id=created[1]["id"],
        )

        all_mappings = await mappings.list_mappings(SESSION_ID)
        assert len(all_mappings) == 1
        assert second["resolved_table"] == "sample_v2"

    asyncio.run(run())


def test_manual_override_without_a_candidate_id_is_allowed() -> None:
    async def run() -> None:
        mapping = await mappings.resolve_field(
            session_id=SESSION_ID,
            field_id="field_never_proposed",
            resolved_schema="lims",
            resolved_table="other_table",
            resolved_column=None,
            confirmed_by="user-1",
            candidate_id=None,
            notes="Manually mapped by the user",
        )

        assert mapping["candidate_id"] is None
        assert mapping["notes"] == "Manually mapped by the user"

    asyncio.run(run())


def test_resolve_measure_requires_the_field_to_already_be_mapped() -> None:
    async def run() -> None:
        with pytest.raises(ValueError, match="no confirmed table mapping"):
            await mappings.resolve_measure(
                session_id=SESSION_ID,
                field_id="field_never_mapped",
                measure_name="Days Late",
                resolved_column="days_late",
                sql_expression="MAX(days_late)",
                confirmed_by="user-1",
            )

    asyncio.run(run())


def test_resolve_measure_inherits_schema_and_table_from_the_confirmed_field() -> None:
    async def run() -> None:
        await mappings.resolve_field(
            session_id=SESSION_ID,
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_event_dtl_glbl",
            resolved_column=None,
            confirmed_by="user-1",
        )

        measure_mapping = await mappings.resolve_measure(
            session_id=SESSION_ID,
            field_id="On Time",
            measure_name="Days Late Measure v3",
            resolved_column="days_late_power_bi",
            sql_expression="MAX(days_late_power_bi::numeric)",
            confirmed_by="user-1",
        )

        assert measure_mapping["resolved_schema"] == "po_adh"
        assert measure_mapping["resolved_table"] == "txn_event_dtl_glbl"
        assert measure_mapping["measure_name"] == "Days Late Measure v3"
        assert measure_mapping["sql_expression"] == "MAX(days_late_power_bi::numeric)"

    asyncio.run(run())


def test_measure_mappings_do_not_leak_into_list_mappings() -> None:
    """canvas.widget_mapper builds one Card+Table per list_mappings() row —
    a measure-level row leaking in would double-render the same field."""

    async def run() -> None:
        await mappings.resolve_field(
            session_id=SESSION_ID,
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_event_dtl_glbl",
            resolved_column=None,
            confirmed_by="user-1",
        )
        await mappings.resolve_measure(
            session_id=SESSION_ID,
            field_id="On Time",
            measure_name="Days Late Measure v3",
            resolved_column="days_late_power_bi",
            sql_expression="MAX(days_late_power_bi::numeric)",
            confirmed_by="user-1",
        )

        field_level = await mappings.list_mappings(SESSION_ID)
        assert len(field_level) == 1
        assert field_level[0]["field_id"] == "On Time"

        measure_level = await mappings.list_measure_mappings(SESSION_ID)
        assert len(measure_level) == 1
        assert measure_level[0]["measure_name"] == "Days Late Measure v3"

    asyncio.run(run())


def test_pending_measure_candidate_does_not_affect_unresolved_field_count() -> None:
    """Measure-level confirmation is a strictly additive layer — it must
    never block or affect the table-level resolved/awaiting_human gate."""

    async def run() -> None:
        table_candidates = await mappings.create_candidates(
            SESSION_ID,
            "On Time",
            dax_expression=None,
            candidates=[{"source_kind": "postgres_table", "schema_name": "po_adh", "table_name": "txn_event_dtl_glbl"}],
        )
        await mappings.resolve_field(
            session_id=SESSION_ID,
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_event_dtl_glbl",
            resolved_column=None,
            confirmed_by="user-1",
            candidate_id=table_candidates[0]["id"],
        )
        assert await mappings.unresolved_field_count(SESSION_ID) == 0

        await mappings.create_candidates(
            SESSION_ID,
            "On Time",
            dax_expression="MAXX(...)",
            candidates=[
                {
                    "source_kind": "postgres_table",
                    "schema_name": "po_adh",
                    "table_name": "txn_event_dtl_glbl",
                    "column_name": "days_late_power_bi",
                    "evidence": {"sql_expression": "MAX(days_late_power_bi::numeric)"},
                }
            ],
            measure_name="Days Late Measure v3",
        )

        # A pending, unconfirmed measure candidate must not re-open the field.
        assert await mappings.unresolved_field_count(SESSION_ID) == 0

    asyncio.run(run())


def test_measure_candidates_are_scoped_by_measure_name() -> None:
    async def run() -> None:
        await mappings.resolve_field(
            session_id=SESSION_ID,
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_event_dtl_glbl",
            resolved_column=None,
            confirmed_by="user-1",
        )
        created = await mappings.create_candidates(
            SESSION_ID,
            "On Time",
            dax_expression="MAXX(...)",
            candidates=[
                {
                    "source_kind": "postgres_table",
                    "schema_name": "po_adh",
                    "table_name": "txn_event_dtl_glbl",
                    "column_name": "days_late_power_bi",
                }
            ],
            measure_name="Days Late Measure v3",
        )

        listed = await mappings.list_candidates(SESSION_ID)
        measure_candidates = [c for c in listed if c["measure_name"] == "Days Late Measure v3"]
        table_candidates = [c for c in listed if c["measure_name"] is None]
        assert len(measure_candidates) == 1
        assert len(table_candidates) == 0  # resolve_field above already confirmed it with no candidate_id

        await mappings.resolve_measure(
            session_id=SESSION_ID,
            field_id="On Time",
            measure_name="Days Late Measure v3",
            resolved_column="days_late_power_bi",
            sql_expression="MAX(days_late_power_bi::numeric)",
            confirmed_by="user-1",
            candidate_id=created[0]["id"],
        )

        listed_after = await mappings.list_candidates(SESSION_ID)
        confirmed = next(c for c in listed_after if c["id"] == created[0]["id"])
        assert confirmed["status"] == "confirmed"

    asyncio.run(run())
