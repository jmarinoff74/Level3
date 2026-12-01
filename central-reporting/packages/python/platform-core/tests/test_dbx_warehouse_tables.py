"""A table pinned to its own warehouse (the DEV PptG sheet) is allow-listed like any other and
reaches only that warehouse; tables without one keep today's transport and catalog."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from central_reporting_core.dbx_connector import catalog, connection, query_spec

DEV_TABLE = "dp_metric_raw_pptg"
DEFAULT_TABLE = "trkw_glbl_lab_investigation_vw"


@pytest.fixture(autouse=True)
def _no_warehouses(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SERVER_HOSTNAME", "HTTP_PATH", "AUTH_TYPE", "ACCESS_TOKEN"):
        monkeypatch.delenv(f"DBX_{name}", raising=False)
        monkeypatch.delenv(f"DBX_DEV_{name}", raising=False)
    monkeypatch.delenv("DBX_TRANSPORT", raising=False)
    monkeypatch.delenv("DBX_UC_CATALOG", raising=False)


def _spec(raw: dict[str, Any]) -> query_spec.QuerySpec:
    result = query_spec.validate(raw)
    assert result.ok and result.spec is not None, result.reason
    return result.spec


@pytest.mark.parametrize(
    ("name", "columns"),
    [("dp_metric_raw_pptg", 260), ("dp_metric_raw_frv", 165), ("dp_metric_raw_cryo_paste_atd", 62)],
)
def test_dev_tables_are_approved_with_their_own_catalog_and_warehouse(name: str, columns: int) -> None:
    table = catalog.get_table(name)
    assert table is not None
    assert (table.schema, table.uc_catalog, table.warehouse) == ("gms_us_mart", "us_gmsgq_dev", "dev")
    assert len(table.columns) == columns
    assert table.columns[0].name == "rec_id"


def test_default_tables_keep_the_default_workspace() -> None:
    pinned = {t.name for t in catalog.all_tables() if t.warehouse is not None}
    assert pinned == {"dp_metric_raw_pptg", "dp_metric_raw_frv", "dp_metric_raw_cryo_paste_atd"}
    assert catalog.get_table(DEFAULT_TABLE).uc_catalog is None  # type: ignore[union-attr]


def test_dev_table_accepts_its_columns_and_rejects_others() -> None:
    assert query_spec.validate({"table": DEV_TABLE, "columns": ["rec_id", "PPTG_Qty_Kg"]}).ok
    rejected = query_spec.validate({"table": DEV_TABLE, "columns": ["rec_id", "Not_A_Column"]})
    assert not rejected.ok
    assert not query_spec.validate({"table": DEV_TABLE, "filters": [{"column": "x", "operator": "eq", "value": 1}]}).ok


def test_dev_table_stays_out_of_the_nl_prompt() -> None:
    context = catalog.prompt_context()
    assert DEV_TABLE not in context
    assert DEFAULT_TABLE in context


def test_select_uses_the_table_catalog_over_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBX_UC_CATALOG", "us_gmsgq_prd")
    dev_sql, _ = connection._render_select(_spec({"table": DEV_TABLE, "columns": ["rec_id"], "limit": 5}))
    default_sql, _ = connection._render_select(_spec({"table": DEFAULT_TABLE, "columns": ["pr_id"], "limit": 5}))
    assert "FROM `us_gmsgq_dev`.`gms_us_mart`.`dp_metric_raw_pptg`" in dev_sql
    assert "FROM `us_gmsgq_prd`.`gms_us_alyt`.`trkw_glbl_lab_investigation_vw`" in default_sql


def test_fetch_sends_dev_table_to_its_warehouse_and_others_to_the_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str | None]] = []

    async def fake_warehouse(spec: query_spec.QuerySpec, warehouse: str | None = None) -> list[dict[str, Any]]:
        calls.append((spec.table, warehouse))
        return []

    monkeypatch.setattr(connection, "_fetch_via_sql_warehouse", fake_warehouse)
    asyncio.run(connection.fetch(_spec({"table": DEV_TABLE})))
    mock_rows = asyncio.run(connection.fetch(_spec({"table": DEFAULT_TABLE, "limit": 3})))
    assert calls == [(DEV_TABLE, "dev")]
    assert len(mock_rows) == 3


def test_warehouse_configured_reads_the_named_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not connection.warehouse_configured("dev")
    monkeypatch.setenv("DBX_DEV_SERVER_HOSTNAME", "example.cloud.databricks.com")
    assert not connection.warehouse_configured("dev")
    monkeypatch.setenv("DBX_DEV_HTTP_PATH", "/sql/1.0/warehouses/abc")
    assert connection.warehouse_configured("dev")
    assert not connection.warehouse_configured()


def test_unconfigured_warehouse_names_the_missing_settings() -> None:
    with pytest.raises(RuntimeError, match="DBX_DEV_SERVER_HOSTNAME and DBX_DEV_HTTP_PATH"):
        connection._open_warehouse_connection("dev")
