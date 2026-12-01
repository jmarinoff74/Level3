"""Regression tests for bounded, METRIQ_HUB-scoped dashboard reads."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from central_reporting_agent import main


def test_leaderboard_scopes_period_and_ranking_to_metriq_hub(monkeypatch) -> None:
    calls: list[tuple[str, tuple[object, ...]]] = []

    async def fake_query(sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
        calls.append((sql, params))
        if "MAX(t.metric_range_end_dt)" in sql:
            return [{"p": "2026-06-30"}]
        return [{"name": "Rieti", "value": 99.0, "target": 98.0}]

    monkeypatch.setattr(main, "query", fake_query)
    monkeypatch.setattr(main, "use_postgres_dialect", lambda: True)

    result = asyncio.run(main._leaderboard_uncached("Yield", limit=8))

    assert result["period"] == "2026-06-30"
    assert len(calls) == 2
    assert all("app_desc' = 'METRIQ_HUB'" in sql for sql, _ in calls)
    assert all("r.metric_nm ILIKE ?" in sql for sql, _ in calls)
    assert calls[0][1] == ("%yield%",)
    assert calls[1][1] == ("%yield%", "2026-06-30", 8)


def test_metric_query_timeout_returns_gateway_timeout(monkeypatch) -> None:
    async def slow_query(sql: str, params: tuple[object, ...]) -> list[dict[str, object]]:
        del sql, params
        await asyncio.sleep(0.05)
        return []

    monkeypatch.setattr(main, "db_query", slow_query)
    monkeypatch.setattr(main, "METRIC_QUERY_TIMEOUT_SECONDS", 0.001)

    with pytest.raises(HTTPException) as raised:
        asyncio.run(main.query("SELECT 1"))

    assert raised.value.status_code == 504
    assert "exceeded" in str(raised.value.detail)


def test_metrics_limits_candidates_before_latest_transaction_lookup(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_query(sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(main, "query", fake_query)
    monkeypatch.setattr(main, "use_postgres_dialect", lambda: True)

    asyncio.run(main._metrics_uncached(has_actual=True, limit=200))

    sql = str(captured["sql"])
    assert "WITH ranked_candidates AS MATERIALIZED" in sql
    assert "ROW_NUMBER() OVER (PARTITION BY r.metric_nm" in sql
    assert "ORDER BY metric_rank, metric_nm, metric_id LIMIT ?" in sql
    assert "EXISTS (SELECT 1 FROM gxp_metric.txn_metric_dtl actual_txn" in sql
    assert sql.index("LIMIT ?") < sql.index("LEFT JOIN LATERAL")
    assert captured["params"] == (200, 200)


def test_heatmap_rest_query_is_scoped_to_metriq_hub(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_query(sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(main, "query", fake_query)
    monkeypatch.setattr(main, "use_postgres_dialect", lambda: True)

    asyncio.run(main._metric_heatmap_uncached(periods=18))

    assert "r.group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'" in str(captured["sql"])


def test_entity_rest_query_is_scoped_to_metriq_hub(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_query(sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(main, "query", fake_query)
    monkeypatch.setattr(main, "use_postgres_dialect", lambda: True)

    asyncio.run(main._entities_uncached("site"))

    assert "r.group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'" in str(captured["sql"])
