"""Tests for typo-tolerant table/column search, with introspection stubbed
out (no live DB needed) — same TableInfo/ColumnInfo shapes as pg_bridge_connector.introspection.
"""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core.pg_bridge_connector import introspection

from central_reporting_agent.bridge import fuzzy_search

TABLES = [
    introspection.TableInfo(schema="lims", name="sample", table_type="BASE TABLE"),
    introspection.TableInfo(schema="lims", name="sample_v2", table_type="BASE TABLE"),
    introspection.TableInfo(schema="lims", name="lot", table_type="BASE TABLE"),
    introspection.TableInfo(schema="public", name="unrelated_thing", table_type="BASE TABLE"),
]

COLUMNS = {
    ("lims", "sample"): [
        introspection.ColumnInfo(name="sample_id", data_type="integer", is_nullable=False, ordinal_position=1),
        introspection.ColumnInfo(name="deviation_count", data_type="integer", is_nullable=True, ordinal_position=2),
    ],
}


@pytest.fixture(autouse=True)
def _stub_introspection(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_list_all_tables():
        return TABLES

    async def fake_describe_table(schema: str, table: str):
        columns = COLUMNS.get((schema, table))
        if columns is None:
            raise ValueError(f"table {schema}.{table} was not found")
        return columns

    monkeypatch.setattr(introspection, "list_all_tables", fake_list_all_tables)
    monkeypatch.setattr(introspection, "describe_table", fake_describe_table)


def test_blank_query_returns_nothing() -> None:
    assert asyncio.run(fuzzy_search.search("   ")) == []


def test_exact_table_name_is_the_top_match() -> None:
    matches = asyncio.run(fuzzy_search.search("sample"))

    assert matches[0].schema_name == "lims"
    assert matches[0].table_name == "sample"
    assert matches[0].score == 1.0


def test_typo_in_table_name_still_finds_it() -> None:
    matches = asyncio.run(fuzzy_search.search("samle"))

    assert any(m.table_name == "sample" for m in matches[:3])


def test_schema_qualified_description_matches() -> None:
    matches = asyncio.run(fuzzy_search.search("lims sample"))

    top_tables = {(m.schema_name, m.table_name) for m in matches[:2]}
    assert ("lims", "sample") in top_tables


def test_column_level_description_surfaces_a_column_match() -> None:
    matches = asyncio.run(fuzzy_search.search("deviation count"))

    column_matches = [m for m in matches if m.column_name is not None]
    assert any(m.table_name == "sample" and m.column_name == "deviation_count" for m in column_matches)


def test_unrelated_table_scores_low_and_is_excluded() -> None:
    matches = asyncio.run(fuzzy_search.search("sample"))

    assert all(m.table_name != "unrelated_thing" for m in matches)


def test_results_are_deduplicated_and_capped_at_limit() -> None:
    matches = asyncio.run(fuzzy_search.search("sample", limit=2))

    assert len(matches) <= 2
    keys = [(m.schema_name, m.table_name, m.column_name) for m in matches]
    assert len(keys) == len(set(keys))
