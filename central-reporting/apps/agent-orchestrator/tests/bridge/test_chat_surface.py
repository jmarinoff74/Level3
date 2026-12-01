"""Tests for bridge/chat_surface.py — the one sanctioned gateway between the
main chat agent and pg_bridge_connector. The SQL-construction shapes it
shares with the widget live-refresh route are covered end-to-end in
test_main.py's bridge_dashboard_fetch tests (which now run through this
module); here we cover the chat-agent-specific surface: dataset discovery
from saved dashboards, the describe/fetch error contract, and the governed
input validation the model's tool calls rely on."""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module
from central_reporting_core.pg_bridge_connector import AgentSqlResult, introspection, scope

from central_reporting_agent import saved_dashboards
from central_reporting_agent.bridge import chat_surface


@pytest.mark.parametrize("table", ["ref_batch_dtl_glbl", "ref_po_dtl_glbl", "txn_event_dtl_glbl"])
def test_po_fetch_excludes_incomplete_before_limit(table, monkeypatch):
    captured = []

    async def execute(sql, *, session_id):
        captured.append(sql)
        return AgentSqlResult(ok=True, columns=["batch_num"], rows=[])

    monkeypatch.setattr(chat_surface, "execute_agent_sql", execute)
    asyncio.run(chat_surface.run_dataset_fetch(schema_name="po_adh", table=table, columns=["batch_num"]))
    sql = captured[0]
    assert "'incomplete'" in sql
    assert sql.index("'incomplete'") < sql.index("LIMIT")
    if table != "ref_batch_dtl_glbl":
        assert "batch_num IS NOT NULL" in sql


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "chat_surface_test.db")


def test_list_bridge_datasets_collects_schema_tables_from_bridge_widgets() -> None:
    async def run() -> None:
        await saved_dashboards.create_dashboard(
            owner_id="user-a",
            title="Pred Overview.pbix",
            subtitle=None,
            dashboard={
                "widgets": [
                    {"id": "w1", "kind": "note", "pos": {}, "markdown": "hi"},
                    {
                        "id": "w2",
                        "kind": "bridgeTable",
                        "pos": {},
                        "schema_name": "po_adh",
                        "table": "txn_event_dtl_glbl",
                        "columns": ["batch_num"],
                    },
                    {
                        "id": "w3",
                        "kind": "bridgeChart",
                        "pos": {},
                        "schema_name": "po_adh",
                        "table": "txn_event_dtl_glbl",
                        "chartType": "column",
                        "valueExpr": "MAX(x)",
                    },
                    {
                        "id": "w4",
                        "kind": "bridgeCard",
                        "pos": {},
                        "schema_name": "po_adh",
                        "table": "ref_batch_dtl_glbl",
                        "valueExpr": "COUNT(batch_num)",
                    },
                ]
            },
        )
        await saved_dashboards.create_dashboard(
            owner_id="user-b",
            title="Other metric board",
            subtitle=None,
            dashboard={"widgets": [{"id": "w5", "kind": "kpi", "pos": {}, "metricName": "Yield"}]},
        )

        datasets = await chat_surface.list_bridge_datasets()

        assert [(d["schema_name"], d["table"]) for d in datasets] == [
            ("po_adh", "ref_batch_dtl_glbl"),
            ("po_adh", "txn_event_dtl_glbl"),
        ]
        event_entry = next(d for d in datasets if d["table"] == "txn_event_dtl_glbl")
        assert event_entry["widget_count"] == 2
        assert event_entry["dashboards"] == ["Pred Overview.pbix"]

    asyncio.run(run())


def test_list_bridge_datasets_is_empty_when_no_bridge_dashboards_exist() -> None:
    async def run() -> None:
        assert await chat_surface.list_bridge_datasets() == []

    asyncio.run(run())


def test_describe_dataset_rejects_a_schema_outside_the_allow_list() -> None:
    async def run() -> None:
        with pytest.raises(chat_surface.BridgeChatSurfaceError, match="allow-list"):
            await chat_surface.describe_dataset("takgen_app", "saved_dashboard")

    asyncio.run(run())


def test_run_dataset_fetch_rejects_a_schema_outside_the_allow_list() -> None:
    async def run() -> None:
        with pytest.raises(chat_surface.BridgeChatSurfaceError, match="allow-list"):
            await chat_surface.run_dataset_fetch(schema_name="gxp_gen_ai", table="txn_dashboard_poc", columns=["x"])

    asyncio.run(run())


def test_run_dataset_fetch_requires_some_shape() -> None:
    async def run() -> None:
        with pytest.raises(chat_surface.BridgeChatSurfaceError, match="one of columns"):
            await chat_surface.run_dataset_fetch(schema_name="po_adh", table="txn_event_dtl_glbl")

    asyncio.run(run())


@pytest.mark.parametrize("requested,expected", [(400, 400), (2000, 2000), (99999, 2000)])
def test_multi_group_chart_honors_bounded_limit_above_connector_default(monkeypatch, requested, expected):
    from central_reporting_core.pg_bridge_connector import validate

    async def describe(*args):
        return [introspection.ColumnInfo(name=c, data_type="text", is_nullable=True, ordinal_position=i)
                for i, c in enumerate(["batch_num", "mat_mrkt", "batch_stat_desc"])]

    async def execute(sql, *, session_id, row_cap):
        assert row_cap == expected
        checked = validate(sql, allowed_schemas={"po_adh"}, row_cap=row_cap)
        assert checked.ok
        assert f"LIMIT {expected}" in checked.sql
        rows = [{"mat_mrkt": f"Market {i}", "batch_stat_desc": "urgent", "value": 1} for i in range(250)]
        return AgentSqlResult(ok=True, columns=list(rows[0]), rows=rows, row_count=len(rows))

    monkeypatch.setattr(introspection, "describe_table", describe)
    monkeypatch.setattr(chat_surface, "execute_agent_sql", execute)
    result = asyncio.run(chat_surface.run_dataset_fetch(
        schema_name="po_adh", table="ref_batch_dtl_glbl", group_by_columns=["mat_mrkt", "batch_stat_desc"],
        value_exprs=[{"alias": "value", "expr": "COUNT(DISTINCT batch_num)"}], limit=requested,
    ))
    assert len(result.rows) == 250


def test_run_dataset_fetch_rejects_a_value_exprs_entry_without_an_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [introspection.ColumnInfo(name="batch_num", data_type="text", is_nullable=True, ordinal_position=0)]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        with pytest.raises(chat_surface.BridgeChatSurfaceError, match="non-empty alias"):
            await chat_surface.run_dataset_fetch(
                schema_name="po_adh",
                table="txn_event_dtl_glbl",
                value_exprs=[{"expr": "COUNT(batch_num)"}],
            )

    asyncio.run(run())


def test_run_dataset_fetch_rejects_a_disallowed_expression(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scalar-aggregate validator is the gate — a raw subquery smuggled
    into value_expr must be rejected before any SQL is built."""

    async def run() -> None:
        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [introspection.ColumnInfo(name="batch_num", data_type="text", is_nullable=True, ordinal_position=0)]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        with pytest.raises(chat_surface.BridgeChatSurfaceError, match="value_expr rejected"):
            await chat_surface.run_dataset_fetch(
                schema_name="po_adh",
                table="txn_event_dtl_glbl",
                value_expr="MAX((SELECT secret FROM other_table))",
            )

    asyncio.run(run())


def test_run_dataset_fetch_builds_and_runs_a_grouped_query(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="batch_num", data_type="text", is_nullable=True, ordinal_position=0),
                introspection.ColumnInfo(name="days_late", data_type="numeric", is_nullable=True, ordinal_position=1),
            ]

        captured: list[str] = []

        async def _fake_execute(sql: str, *, session_id: str) -> AgentSqlResult:
            captured.append(sql)
            return AgentSqlResult(
                ok=True, columns=["batch_num", "value"], rows=[{"batch_num": "b1", "value": 3}], row_count=1
            )

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        monkeypatch.setattr(chat_surface, "execute_agent_sql", _fake_execute)

        result = await chat_surface.run_dataset_fetch(
            schema_name="po_adh",
            table="txn_event_dtl_glbl",
            group_by="batch_num",
            value_expr="MAX(days_late)",
            limit=10,
        )

        assert result.rows == [{"batch_num": "b1", "value": 3}]
        assert len(captured) == 1
        assert 'GROUP BY _bridge_row."batch_num"' in captured[0]
        assert "LIMIT 10" in captured[0]

    asyncio.run(run())


def test_run_dataset_fetch_order_accepts_a_direction_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    """`order: "value desc"` is how a chart widget asks for "top N by the
    aggregated value" — quote_ident alone would swallow the direction into
    one bogus quoted identifier. Only a trailing asc/desc token is treated
    as a direction; anything else stays inside the quoted identifier and
    fails at the database as an unknown column, never as injected SQL."""

    async def run() -> None:
        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="batch_num", data_type="text", is_nullable=True, ordinal_position=0),
                introspection.ColumnInfo(name="days_late", data_type="numeric", is_nullable=True, ordinal_position=1),
            ]

        captured: list[str] = []

        async def _fake_execute(sql: str, *, session_id: str) -> AgentSqlResult:
            captured.append(sql)
            return AgentSqlResult(ok=True, columns=["batch_num", "value"], rows=[], row_count=0)

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        monkeypatch.setattr(chat_surface, "execute_agent_sql", _fake_execute)

        await chat_surface.run_dataset_fetch(
            schema_name="po_adh",
            table="txn_event_dtl_glbl",
            group_by="batch_num",
            value_expr="MAX(days_late)",
            order="value desc",
            limit=10,
        )
        assert 'ORDER BY "value" DESC' in captured[0]

        captured.clear()
        await chat_surface.run_dataset_fetch(
            schema_name="po_adh",
            table="txn_event_dtl_glbl",
            group_by="batch_num",
            value_expr="MAX(days_late)",
            order="value; drop table x",
            limit=10,
        )
        # not a direction — the whole thing stays one quoted identifier
        assert 'ORDER BY "value; drop table x"' in captured[0]
        assert "DESC" not in captured[0]

    asyncio.run(run())
