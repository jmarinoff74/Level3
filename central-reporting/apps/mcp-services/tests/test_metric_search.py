"""Tests for the PR #328-inspired METRIQ_HUB MCP search contract."""

from __future__ import annotations

from central_reporting_mcp import metric_server


def test_metric_only_search_is_scoped_and_does_not_join_transactions(monkeypatch) -> None:
    monkeypatch.setattr(metric_server, "use_postgres_dialect", lambda: True)
    filters = metric_server.SearchMetricTransactionsFilters(query="deviation closure")

    sql, params, count_sql, count_params = metric_server._build_metric_search_sql(filters)

    assert "app_desc' = 'METRIQ_HUB'" in sql
    assert "trace_rpt_collab.similarity" in sql
    assert "to_tsvector('simple'" in sql
    assert "JOIN txn_metric_dtl" not in sql
    assert "EXISTS" not in sql
    assert params == [
        "deviation closure",
        "deviation closure",
        "%deviation closure%",
    ]
    assert count_sql.startswith("SELECT COUNT(*)")
    assert count_params == params


def test_has_value_uses_correlated_exists_instead_of_transaction_join(monkeypatch) -> None:
    monkeypatch.setattr(metric_server, "use_postgres_dialect", lambda: True)
    filters = metric_server.SearchMetricTransactionsFilters(
        dimensions=metric_server.MetricSearchDimensions(site="Rieti"),
        has_value=True,
    )

    sql, params, _, _ = metric_server._build_metric_search_sql(filters)

    assert "EXISTS (SELECT 1 FROM gxp_metric.txn_metric_dtl value_txn" in sql
    assert "value_txn.metric_id = r.metric_id" in sql
    assert "r.site_nm ILIKE ?" in sql
    assert params == ["%rieti%"]


def test_search_cursor_round_trips() -> None:
    encoded = metric_server._encode_search_cursor({"metric_id": 42, "search_score": 1.25})

    assert metric_server._decode_search_cursor(encoded) == {
        "v": 1,
        "metric_id": 42,
        "search_score": 1.25,
    }


def test_catalog_resource_is_available_while_background_refresh_warms() -> None:
    payload = metric_server.catalog_resource()

    assert '"status"' in payload
    assert '"refresh_seconds"' in payload
