"""Tests for metric-aware entity discovery used by dashboard slicers."""

from __future__ import annotations

import asyncio

from central_reporting_agent import main


def test_entities_with_actuals_only_returns_values_from_matching_live_slices(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_query(sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
        captured["sql"] = sql
        captured["params"] = params
        return [{"value": "Plasma Operating Unit", "frequency": 12}]

    monkeypatch.setattr(main, "query", fake_query)
    rows = asyncio.run(
        main._entities_uncached(
            "opu",
            metric_name="Inventory DIO",
            site="Plasma MFG",
            range_cd="RM",
            has_actual=True,
        )
    )

    assert rows == [{"value": "Plasma Operating Unit", "frequency": 12}]
    # An EXISTS probe, not a JOIN — joining 10M+ txn rows just for "has at
    # least one actual" full-scanned txn_metric_dtl and blew the lambda
    # gateway's 30s cap (every has_actual=true picker 504'd).
    assert "EXISTS (SELECT 1 FROM gxp_metric.txn_metric_dtl t WHERE t.metric_id = r.metric_id" in str(captured["sql"])
    assert "t.metric_actl_num IS NOT NULL" in str(captured["sql"])
    assert "LOWER(r.metric_nm) LIKE ?" in str(captured["sql"])
    assert "LOWER(r.site_nm) LIKE ?" in str(captured["sql"])
    assert "r.metric_range_cd = ?" in str(captured["sql"])
    assert captured["params"] == ("%inventory dio%", "%plasma mfg%", "RM", 200)


def test_period_filter_joins_observations_even_without_has_actual(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_query(sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(main, "query", fake_query)
    asyncio.run(main._entities_uncached("category", period="2026-06-30"))

    # Same EXISTS-not-JOIN shape as the has_actual case above; the period
    # constraint lives inside the probe.
    assert "EXISTS (SELECT 1 FROM gxp_metric.txn_metric_dtl t WHERE t.metric_id = r.metric_id" in str(captured["sql"])
    assert "t.metric_range_end_dt = ?" in str(captured["sql"])
    assert captured["params"] == ("2026-06-30", 200)
