"""Canvas metric SQL stays inside the METRIQ_HUB reporting dataset."""

from __future__ import annotations

import asyncio
from typing import Any

from central_reporting_agent.framework import runtime
from central_reporting_domain_metriqhub import canvas as canvas_builder


def test_slice_filters_use_metriq_hub_json_scope(monkeypatch) -> None:
    monkeypatch.setattr(canvas_builder, "use_postgres_dialect", lambda: True)

    where, params = canvas_builder._resolve_slice_filters({"metricName": "Inventory DIO"})

    assert "r.group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'" in where
    assert "LOWER(r.metric_nm) LIKE ?" in where
    assert params == ["%inventory dio%"]


def test_heatmap_is_scoped_and_bounded_to_recent_periods(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_query(sql: str, params=()) -> list[dict[str, Any]]:
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(canvas_builder, "use_postgres_dialect", lambda: True)
    monkeypatch.setattr(canvas_builder, "_query_metric_rows", fake_query)

    asyncio.run(canvas_builder._heatmap_data({"rowKind": "metric_nm", "periods": 12}))

    sql = captured["sql"]
    assert "r.group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'" in sql
    assert "WITH scoped AS" in sql
    assert "recent_periods AS" in sql
    assert "ORDER BY period DESC LIMIT ?" in sql
    assert captured["params"] == [12]


def test_posture_excludes_groups_without_current_actuals(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_query(sql: str, params=()) -> list[dict[str, Any]]:
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(canvas_builder, "use_postgres_dialect", lambda: True)
    monkeypatch.setattr(canvas_builder, "_query_metric_rows", fake_query)

    asyncio.run(canvas_builder._posture_rows({"limit": 12}))

    sql = captured["sql"]
    assert "r.group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'" in sql
    assert "HAVING SUM(CASE WHEN latest.metric_actl_num IS NOT NULL" in sql
    assert "LIMIT 12" in sql
    assert captured["params"] == []


def test_entities_catalogue_is_scoped(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_query(sql: str, params=()) -> list[dict[str, Any]]:
        captured["sql"] = sql
        return []

    monkeypatch.setattr(canvas_builder, "use_postgres_dialect", lambda: True)
    monkeypatch.setattr(canvas_builder, "_query_metric_rows", fake_query)

    asyncio.run(canvas_builder._entities_rows({"entityKind": "site"}))

    assert "r.group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'" in captured["sql"]


def test_latest_value_bounds_by_report_date_range(monkeypatch) -> None:
    """kpi/gauge/compare all resolve through _latest_value — bounding it by
    startDate/endDate gives the report generator's "state as of till-date"
    behavior instead of always picking the true-latest row."""
    captured: dict[str, Any] = {}

    async def fake_query(sql: str, params=()) -> list[dict[str, Any]]:
        captured["sql"] = sql
        captured["params"] = params
        return [{"period": "2026-03-31", "actual": 10.0, "target": 9.0, "metric_nm": "Inventory DIO"}]

    monkeypatch.setattr(canvas_builder, "use_postgres_dialect", lambda: True)
    monkeypatch.setattr(canvas_builder, "_query_metric_rows", fake_query)

    asyncio.run(
        canvas_builder._latest_value(
            {"metricName": "Inventory DIO", "startDate": "2026-01-01", "endDate": "2026-03-31"}
        )
    )

    sql = captured["sql"]
    assert "t.metric_range_end_dt >= ?" in sql
    assert "t.metric_range_end_dt <= ?" in sql
    assert sql.index(">= ?") < sql.index("<= ?")
    assert captured["params"][-2:] == ["2026-01-01", "2026-03-31"]


def test_latest_value_without_date_range_is_unchanged(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_query(sql: str, params=()) -> list[dict[str, Any]]:
        captured["sql"] = sql
        return []

    monkeypatch.setattr(canvas_builder, "use_postgres_dialect", lambda: True)
    monkeypatch.setattr(canvas_builder, "_query_metric_rows", fake_query)

    asyncio.run(canvas_builder._latest_value({"metricName": "Inventory DIO"}))

    assert "metric_range_end_dt >= ?" not in captured["sql"]
    assert "metric_range_end_dt <= ?" not in captured["sql"]


def test_compare_data_forwards_date_range_to_latest_value(monkeypatch) -> None:
    seen: list[dict[str, Any]] = []

    async def fake_latest_value(spec: dict[str, Any]):
        seen.append(spec)
        return {"metric_nm": spec.get("metricName"), "actual": 5.0, "target": 4.0, "period": "2026-03-31"}

    monkeypatch.setattr(canvas_builder, "_latest_value", fake_latest_value)

    asyncio.run(
        canvas_builder._compare_data(
            {"metricNames": ["Inventory DIO"], "startDate": "2026-01-01", "endDate": "2026-03-31"}
        )
    )

    assert seen[0]["startDate"] == "2026-01-01"
    assert seen[0]["endDate"] == "2026-03-31"


def test_heatmap_direct_sql_bounds_recent_periods_by_date_range(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_query(sql: str, params=()) -> list[dict[str, Any]]:
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(canvas_builder, "use_postgres_dialect", lambda: True)
    monkeypatch.setattr(canvas_builder, "_query_metric_rows", fake_query)
    monkeypatch.setattr(runtime, "_caller", None)

    asyncio.run(
        canvas_builder._heatmap_data(
            {"rowKind": "metric_nm", "periods": 12, "startDate": "2026-01-01", "endDate": "2026-03-31"}
        )
    )

    sql = captured["sql"]
    assert "recent_periods AS" in sql
    assert sql.index("t.metric_range_end_dt >= ?") < sql.index("ORDER BY period DESC LIMIT ?")
    assert captured["params"][-3:] == ["2026-01-01", "2026-03-31", 12]


def test_posture_bounds_latest_lateral_by_date_range(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_query(sql: str, params=()) -> list[dict[str, Any]]:
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(canvas_builder, "use_postgres_dialect", lambda: True)
    monkeypatch.setattr(canvas_builder, "_query_metric_rows", fake_query)
    monkeypatch.setattr(runtime, "_caller", None)

    asyncio.run(canvas_builder._posture_rows({"startDate": "2026-01-01", "endDate": "2026-03-31"}))

    sql = captured["sql"]
    assert "LEFT JOIN LATERAL" in sql
    lateral_start = sql.index("LEFT JOIN LATERAL")
    lateral_end = sql.index(") latest ON TRUE")
    lateral_clause = sql[lateral_start:lateral_end]
    assert "t.metric_range_end_dt >= ?" in lateral_clause
    assert "t.metric_range_end_dt <= ?" in lateral_clause
    assert captured["params"][:2] == ["2026-01-01", "2026-03-31"]


def test_heatmap_uses_live_catalogue_and_targeted_trends() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        if name == "inspect_metric_catalog":
            return {
                "status": "ready",
                "dimensions": {
                    "metric_name": [
                        {"value": "Inventory DIO", "slices": 10, "live_slices": 8},
                        {"value": "No Data", "slices": 10, "live_slices": 0},
                    ]
                },
            }
        assert name == "get_metric_trend"
        return {
            "rows": [
                {
                    "metric_nm": "Inventory DIO",
                    "category": "Operations",
                    "opu": "Live OPU",
                    "period": "2026-06-30",
                    "actual": 20,
                    "target": 18,
                }
            ]
        }

    runtime.configure_mcp_tool_caller(lambda _domain, tool, args: fake_tool(tool, args))
    try:
        rows = asyncio.run(canvas_builder._heatmap_data({"rowKind": "metric_nm", "periods": 12}))
    finally:
        runtime.configure_mcp_tool_caller(None)

    assert rows == [
        {
            "name": "Inventory DIO",
            "period": "2026-06-30",
            "value": 20.0,
            "target": 18.0,
        }
    ]
    assert [name for name, _ in calls] == ["inspect_metric_catalog", "get_metric_trend"]
    assert calls[1][1]["filters"]["metric_name"] == "Inventory DIO"


def test_posture_uses_only_catalogue_metrics_with_live_slices() -> None:
    searched: list[str] = []

    async def fake_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "inspect_metric_catalog":
            return {
                "status": "ready",
                "dimensions": {
                    "metric_name": [
                        {"value": "Inventory DIO", "slices": 10, "live_slices": 8},
                        {"value": "Forecast Accuracy", "slices": 20, "live_slices": 0},
                    ]
                },
            }
        searched.append(arguments["filters"]["dimensions"]["metric_name"])
        return {
            "rows": [
                {
                    "metric_range_cd": "RM",
                    "category": "Operations",
                    "period": "2026-06-30",
                    "actual": 20,
                    "target": 18,
                    "opu": "Live OPU",
                    "site": "Live Site",
                    "entity": "Live Site",
                    "entity_type": "Site",
                }
            ]
        }

    runtime.configure_mcp_tool_caller(lambda _domain, tool, args: fake_tool(tool, args))
    try:
        rows = asyncio.run(canvas_builder._posture_rows({"limit": 12}))
    finally:
        runtime.configure_mcp_tool_caller(None)

    assert searched == ["Inventory DIO"]
    assert len(rows) == 1
    assert rows[0]["metric"] == "Inventory DIO"
    assert rows[0]["actual_coverage"] == "8/10"
    assert rows[0]["avg_gap"] == 2.0
