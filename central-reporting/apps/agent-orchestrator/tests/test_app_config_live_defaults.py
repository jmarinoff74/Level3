"""Live-data validation for home-page defaults and leaderboard metrics."""

from __future__ import annotations

import asyncio

from central_reporting_agent import app_config


def test_public_config_replaces_configured_metrics_without_live_data(monkeypatch) -> None:
    config = app_config.AppConfig(
        {
            **app_config.DEFAULT_CONFIG,
            "defaultFeaturedMetric": "Alert Excursion Rate",
            "defaultOpu": "Unavailable OPU",
            "leaderboardMetrics": ["Forecast Accuracy", "Inspection Success"],
        }
    )

    async def fake_metric_names() -> list[dict[str, object]]:
        return [
            {"value": "Inventory DIO", "frequency": 792},
            {"value": "Inspection Success", "frequency": 60},
        ]

    async def fake_entities(column: str) -> list[dict[str, object]]:
        if column == "opu_desc":
            return [{"value": "Biologics Operating Unit", "frequency": 10}]
        return [{"value": "Operations", "frequency": 10}]

    monkeypatch.setattr(app_config, "get_app_config", lambda: config)
    monkeypatch.setattr(app_config, "_metric_names", fake_metric_names)
    monkeypatch.setattr(app_config, "_entities", fake_entities)

    public = asyncio.run(app_config.public_app_config())

    assert public["defaultFeaturedMetric"] == "Inventory DIO"
    assert public["defaultOpu"] == "Biologics Operating Unit"
    assert public["leaderboardMetrics"] == ["Inspection Success", "Inventory DIO"]


def test_metric_name_discovery_requires_an_actual_value(monkeypatch) -> None:
    captured: dict[str, str] = {}

    async def fake_query(sql: str) -> list[dict[str, object]]:
        captured["sql"] = sql
        return []

    monkeypatch.setattr(app_config, "query", fake_query)
    asyncio.run(app_config._metric_names())

    assert "app_desc' = 'METRIQ_HUB'" in captured["sql"]
    assert "EXISTS (" in captured["sql"]
    assert "actual_txn.metric_actl_num IS NOT NULL" in captured["sql"]


def test_public_config_uses_only_live_catalogue_values(monkeypatch) -> None:
    config = app_config.AppConfig(
        {
            **app_config.DEFAULT_CONFIG,
            "defaultFeaturedMetric": "Forecast Accuracy",
            "defaultOpu": "Unavailable OPU",
            "leaderboardMetrics": ["Forecast Accuracy", "Inspection Success"],
        }
    )
    catalog = {
        "status": "ready",
        "dimensions": {
            "metric_name": [
                {"value": "Inventory DIO", "slices": 100, "live_slices": 50},
                {"value": "Inspection Success", "slices": 20, "live_slices": 10},
                {"value": "Forecast Accuracy", "slices": 30, "live_slices": 0},
            ],
            "opu": [
                {"value": "Biologics Operating Unit", "slices": 20, "live_slices": 5},
            ],
            "category": [
                {"value": "Quality", "slices": 20, "live_slices": 5},
            ],
        },
    }
    monkeypatch.setattr(app_config, "get_app_config", lambda: config)

    public = asyncio.run(app_config.public_app_config(catalog))

    assert public["metricNames"] == ["Inventory DIO", "Inspection Success"]
    assert public["defaultFeaturedMetric"] == "Inventory DIO"
    assert public["defaultOpu"] == "Biologics Operating Unit"
    assert public["leaderboardMetrics"] == ["Inspection Success", "Inventory DIO"]
