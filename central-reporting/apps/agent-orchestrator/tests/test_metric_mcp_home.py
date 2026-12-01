"""Home dashboard selection backed by the hourly metric MCP catalogue."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from central_reporting_agent import main


def _catalog() -> dict[str, Any]:
    return {
        "status": "ready",
        "summary": {
            "distinct_metrics": 3,
            "metric_slices": 150,
            "live_metric_slices": 60,
            "dimension_value_counts": {"brand": 7, "site": 12},
        },
        "dimensions": {
            "metric_name": [
                {"value": "Inventory DIO", "slices": 100, "live_slices": 50},
                {"value": "Inspection Success", "slices": 20, "live_slices": 10},
                {"value": "Forecast Accuracy", "slices": 30, "live_slices": 0},
            ],
            "category": [
                {"value": "Operations", "slices": 100, "live_slices": 50},
                {"value": "Unused", "slices": 30, "live_slices": 0},
            ],
        },
    }


def test_summary_is_derived_from_background_catalogue() -> None:
    summary = main._summary_from_catalog(_catalog())

    assert summary == {
        "metric_slices": 150,
        "distinct_metrics": 3,
        "brands": 7,
        "sites": 12,
        "observations": 60,
        "latest_period": None,
        "categories": [{"value": "Operations", "frequency": 100}],
    }


def test_home_metrics_query_only_catalogue_proven_live_names(monkeypatch) -> None:
    requested: list[str] = []

    async def fake_call(
        _server: Any,
        _domain_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        assert tool_name == "search_metric_transactions"
        metric_name = arguments["filters"]["dimensions"]["metric_name"]  # type: ignore[index]
        requested.append(metric_name)
        return {
            "rows": [
                {
                    "metric_id": len(requested),
                    "metric_nm": metric_name,
                    "metric_range_cd": "LM",
                    "brand": None,
                    "opu": "Live OPU",
                    "site": "Live Site",
                    "category": "Operations",
                    "period": "2026-06-30",
                    "actual": 1.0,
                    "target": 2.0,
                    "delta_to_prev": 0.1,
                }
            ]
        }

    monkeypatch.setattr(main, "_call_domain_mcp", fake_call)

    rows = asyncio.run(main._home_metrics_from_catalog(SimpleNamespace(), _catalog(), limit=20))

    assert set(requested) == {"Inventory DIO", "Inspection Success"}
    assert "Forecast Accuracy" not in requested
    assert {row["metric"] for row in rows} == {"Inventory DIO", "Inspection Success"}
    assert all(row["latest_actual"] is not None for row in rows)


def test_metric_trend_aggregates_mcp_slices_by_period(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_call(
        _server: Any,
        _domain_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        captured["tool"] = tool_name
        captured["arguments"] = arguments
        return {
            "rows": [
                {"period": "2026-05-31", "actual": 10, "target": 12},
                {"period": "2026-05-31", "actual": 20, "target": 14},
                {"period": "2026-06-30", "actual": 30, "target": None},
            ]
        }

    monkeypatch.setattr(main, "_call_domain_mcp", fake_call)

    result = asyncio.run(
        main._metric_trend_from_mcp(
            SimpleNamespace(),
            "Inventory DIO",
            "Live OPU",
        )
    )

    assert captured["tool"] == "get_metric_trend"
    assert captured["arguments"]["filters"]["range_cd"] == "RM"
    assert result["rows"] == [
        {"period": "2026-05-31", "actual": 15.0, "target": 13.0},
        {"period": "2026-06-30", "actual": 30.0, "target": None},
    ]
