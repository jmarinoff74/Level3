"""The live process sheets: typed from the DEV tables' text values and served only when connected."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from central_reporting_agent.framework.datasets import Filter, QuerySpec
from central_reporting_core.dbx_connector import catalog, connection
from central_reporting_domain_rieti_pisa import live
from central_reporting_domain_rieti_pisa.datasets import RietiPisaDatasets


def _keys(product: str) -> list[str]:
    return [column.name for column in catalog.get_table(live.TABLES[product]).columns]  # type: ignore[union-attr]


def _raw(product: str, **values: Any) -> dict[str, Any]:
    return {key: values.get(key) for key in _keys(product)}


PPTG = [
    _raw(
        "pptg",
        rec_id="RI24VC002",
        Step4_EtOHAddStart="12-02-2026 10:06",
        PPTG_Qty_Kg="41.25",
        Business_Yield="Infinity",
        Extr23_pHAftBuf="n/a",
        Tween80_InternalLot="123456789012",
        Unit_Vol="ab,cd,efghij",
    ),
    _raw(
        "pptg",
        rec_id="RI24VC001",
        Step4_EtOHAddStart="15-07-2026 08:30",
        PPTG_Qty_Kg="39",
        Business_Yield="0.97",
        Extr23_pHAftBuf="4.85",
        Tween80_InternalLot="123456789013",
        Unit_Vol=" ",
    ),
]
RAW = {
    "dp_metric_raw_pptg": PPTG,
    "dp_metric_raw_frv": [_raw("fracv", rec_id="RI24FV001")],
    "dp_metric_raw_cryo_paste_atd": [_raw("atd", rec_id="RI24AT002"), _raw("atd", rec_id="RI24AT001")],
}
PRODUCT_FILTER = "Product"


@pytest.fixture
def connected(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setenv("DBX_DEV_SERVER_HOSTNAME", "example.cloud.databricks.com")
    monkeypatch.setenv("DBX_DEV_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setattr(live, "_cache", {})
    reads: list[str] = []

    def fake_fetch(spec, warehouse=None):
        assert warehouse == "dev"
        reads.append(spec.table)
        return [dict(row) for row in RAW[spec.table]]

    monkeypatch.setattr(connection, "fetch_from_warehouse", fake_fetch)
    return reads


def _query(dataset: str, product: str | None = None):
    filters = (Filter(column=PRODUCT_FILTER, op="eq", value=product),) if product else ()
    return asyncio.run(RietiPisaDatasets().query(QuerySpec(dataset=dataset, filters=filters, limit=5000)))


def test_convert_types_each_column_from_its_values() -> None:
    lots, columns = live.convert("pptg", PPTG)
    kinds = {column["key"]: column["kind"] for column in columns}
    assert [column["key"] for column in columns] == _keys("pptg")
    assert kinds["rec_id"] == "text"
    assert kinds["Step4_EtOHAddStart"] == "timestamp"
    assert kinds["PPTG_Qty_Kg"] == "number"
    assert kinds["Business_Yield"] == "number"
    assert kinds["Extr23_pHAftBuf"] == "number"
    assert kinds["Tween80_InternalLot"] == "text"
    assert kinds["Unit_Vol"] == "text"
    assert kinds["Comments_deviations"] == "text"

    first, second = lots
    assert first["rec_id"] == "RI24VC001"  # sorted by lot
    # Site time (Europe/Rome) to UTC: CEST in July, CET in February.
    assert first["Step4_EtOHAddStart"] == "2026-07-15T06:30:00.000Z"
    assert second["Step4_EtOHAddStart"] == "2026-02-12T09:06:00.000Z"
    assert (first["PPTG_Qty_Kg"], second["PPTG_Qty_Kg"]) == (39.0, 41.25)
    assert (first["Business_Yield"], second["Business_Yield"]) == (0.97, None)
    assert second["Extr23_pHAftBuf"] is None
    assert second["Tween80_InternalLot"] == "123456789012"
    assert first["Unit_Vol"] is None


def test_unconnected_domain_stays_synthetic_and_atd_is_empty() -> None:
    assert not any(live.available(product) for product in live.TABLES)
    pptg = _query("process_lots_pptg")
    assert pptg.meta["demo"] is True
    assert len(pptg.rows) == 60
    atd = _query("process_lots_atd")
    assert atd.meta["demo"] is True
    assert len(atd.rows) == 0


def test_connected_domain_serves_each_live_sheet(connected: list[str]) -> None:
    for product, expected in (
        ("pptg", ["RI24VC001", "RI24VC002"]),
        ("fracv", ["RI24FV001"]),
        ("atd", ["RI24AT001", "RI24AT002"]),
    ):
        result = _query(f"process_lots_{product}")
        assert result.meta["demo"] is False
        assert result.meta["source"] == live.source(product)
        assert [row["rec_id"] for row in result.rows] == expected


def test_column_catalogue_reads_only_the_requested_sheet(connected: list[str]) -> None:
    result = _query("process_columns", "fracv")
    assert result.meta["demo"] is False
    assert [row["Column"] for row in result.rows] == _keys("fracv")
    assert connected == ["dp_metric_raw_frv"]


def test_control_charts_stay_synthetic_when_connected(connected: list[str]) -> None:
    assert _query("control_chart_points", "pptg").meta["demo"] is True
    assert connected == []


def test_a_sheet_is_read_once_then_served_from_memory(connected: list[str]) -> None:
    _query("process_lots_pptg")
    _query("process_lots_pptg")
    assert connected == ["dp_metric_raw_pptg"]


def test_a_stale_sheet_is_served_while_it_refreshes(connected: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _query("process_lots_atd")
    stale_at = time.monotonic() - 3600
    monkeypatch.setitem(live._cache, "atd", (stale_at, live._cache["atd"][1]))
    started: list[str] = []
    monkeypatch.setattr(live, "_refresh_in_background", started.append)
    assert [row["rec_id"] for row in _query("process_lots_atd").rows] == ["RI24AT001", "RI24AT002"]
    assert started == ["atd"]


def test_warm_up_reads_every_connected_sheet(connected: list[str]) -> None:
    live._warm(list(live.TABLES))
    assert sorted(connected) == sorted(live.TABLES.values())
