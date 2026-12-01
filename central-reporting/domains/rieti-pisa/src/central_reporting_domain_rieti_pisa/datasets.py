"""Rieti/Pisa sample data as a queryable dataset.

Answers the platform's ``QuerySpec`` from the deterministic rows in ``mock_data`` via
``central_reporting_core.memory_datasets``, so the page, the canvas kinds and the
read-only agent tools all read the same lots. When the ``dev`` warehouse is configured,
the PptG, FracV and ATD process data sheets come from the live DEV tables instead
(``live``); ``ResultSet.meta`` says which one a result is.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

from central_reporting_core import memory_datasets as mem
from central_reporting_core.demo_fixture import DemoFixture

from central_reporting_agent.framework.datasets import Column, DatasetInfo, Filter, QuerySpec, ResultSet

from central_reporting_domain_rieti_pisa import live, mock_data

DOMAIN_ID = "rieti_pisa"
SOURCE = "rieti_pisa_demo (synthetic)"
_LOTS_PREFIX = "process_lots_"

DATASETS: dict[str, str] = {
    "control_chart_points": (
        "START HERE for control-chart questions. One row per lot and parameter for PptG and FracV "
        "(160 lots each): Value, Moving Range, the stage's Stage Mean / UCL / LCL / MR UCL "
        "(limits recalculated for each process change), Tests Broken (Minitab 1 beyond limits, "
        "2 nine in a row on one side, 3 six in a row trending), Out Of Control (Yes/No), Assessed "
        "(No when the lot has no value or its stage has no control limits) and Note. "
        "Filter by Product ('pptg' or 'fracv') and Parameter Key."
    ),
    "control_chart_stage_summary": (
        "One row per product, parameter and process-change stage: Lots, Measured Lots, Mean, Sigma, "
        "UCL, LCL, Out Of Control Lots, Beyond Limits Lots. Use for 'what changed after <process "
        "change>', shifts between stages, and where variation is highest."
    ),
    "process_changes": (
        "The six process-change stages per product, in order, with First Lot, Last Lot and Lots: "
        "3 WFI recirculations, 3 -> 1 WFI recirculation, NWP descent, NWP stabilised at a new value, "
        "Cleaning improvement, Cassette change."
    ),
    "control_chart_parameters": "The three charted parameters per product, with unit and display decimals.",
    "process_lots_pptg": (
        "PptG process data sheet, one row per lot (rec_id). Live from the DEV Mart table "
        "dp_metric_raw_pptg when connected (result meta demo=false); otherwise 60 synthetic lots."
    ),
    "process_lots_fracv": (
        "FracV process data sheet, one row per lot (rec_id). Live from the DEV Mart table "
        "dp_metric_raw_frv when connected (result meta demo=false); otherwise 60 synthetic lots."
    ),
    "process_lots_atd": (
        "Cryo paste Automatic Tear Down (ATD) process data sheet, one row per lot (rec_id), live from "
        "the DEV Mart table dp_metric_raw_cryo_paste_atd. Empty when not connected; ATD has no sample "
        "data and no control charts."
    ),
    "process_columns": (
        "Column catalogue of the process data sheets: Product, Column, Kind (text/number/timestamp) and "
        "Unit. A connected product's rows describe its live sheet."
    ),
}
# ATD exists only live, so the synthetic fixture holds every other dataset.
_SYNTHETIC = tuple(name for name in DATASETS if name != "process_lots_atd")


class RietiPisaDatasets:
    """``DatasetProvider`` over the Rieti/Pisa process sheets: live where connected, else the sample."""

    def __init__(self) -> None:
        # Bump when the generator's data or schema changes.
        self.fixture = DemoFixture(DOMAIN_ID, "1", _SYNTHETIC, mock_data.table)

    def initialize(self) -> None:
        self.fixture.initialize()
        live.warm_in_background()

    async def list_datasets(self) -> list[DatasetInfo]:
        out: list[DatasetInfo] = []
        for name, description in DATASETS.items():
            rows, _ = await self._rows(name, ())
            columns = tuple(
                Column(name=key, type=mem.infer_type(rows, key)) for key in (rows[0].keys() if rows else ())
            )
            out.append(
                DatasetInfo(name=name, label=name.replace("_", " ").title(), description=description, columns=columns)
            )
        return out

    async def _rows(self, name: str, filters: Sequence[Filter]) -> tuple[list[dict[str, Any]], bool]:
        """The dataset's rows and whether any of them are live."""
        product = name.removeprefix(_LOTS_PREFIX) if name.startswith(_LOTS_PREFIX) else None
        if product in live.TABLES and live.available(product):
            lots, _ = await live.sheet(product)
            return lots, True
        if name == "process_columns":
            return await self._columns(_requested_products(filters))
        if name in _SYNTHETIC:
            return list(await asyncio.to_thread(self.fixture.table, name)), False
        return [], False

    async def _columns(self, products: Sequence[str]) -> tuple[list[dict[str, Any]], bool]:
        synthetic = await asyncio.to_thread(self.fixture.table, "process_columns")
        rows: list[dict[str, Any]] = []
        any_live = False
        for product in products:
            if live.available(product):
                _, columns = await live.sheet(product)
                rows += [
                    {"Product": product, "Column": c["key"], "Kind": c["kind"], "Unit": c["unit"]} for c in columns
                ]
                any_live = True
            else:
                rows += [row for row in synthetic if row["Product"] == product]
        return rows, any_live

    async def query(self, spec: QuerySpec) -> ResultSet:
        rows, is_live = await self._rows(spec.dataset, spec.filters)
        if not rows and spec.dataset not in DATASETS:
            raise ValueError(f"unknown dataset {spec.dataset!r}; available: {', '.join(sorted(DATASETS))}")

        rows = [row for row in rows if all(mem.matches(row, f.column, f.op, f.value) for f in spec.filters)]
        aggregating = spec.measures and any(measure.agg != "none" for measure in spec.measures)
        rows = _aggregate(rows, spec) if aggregating else _project(rows, spec)
        rows = mem.order_rows(rows, spec.order)[: spec.limit]
        return ResultSet.from_rows(rows, meta=_meta(spec.dataset, is_live))

    def cache_tables(self, spec: QuerySpec) -> tuple[str, ...]:
        return ()


def _requested_products(filters: Sequence[Filter]) -> list[str]:
    """Products a ``Product eq/in`` filter asks for, so only those live sheets are read."""
    for f in filters:
        if f.column == "Product" and f.op == "eq":
            return [str(f.value)]
        if f.column == "Product" and f.op == "in" and isinstance(f.value, (list, tuple)):
            return [str(value) for value in f.value]
    return list(live.TABLES)


def _meta(dataset: str, is_live: bool) -> dict[str, Any]:
    product = dataset.removeprefix(_LOTS_PREFIX) if dataset.startswith(_LOTS_PREFIX) else None
    if is_live:
        return {
            "domain": DOMAIN_ID,
            "dataset": dataset,
            "source": live.source(product) if product else "us_gmsgq_dev.gms_us_mart (DEV)",
            "demo": False,
            "note": (
                "Live process data from the DEV workspace."
                if product
                else "Connected products describe their live DEV sheets; any others are synthetic."
            ),
        }
    if dataset == "process_lots_atd":
        return {
            "domain": DOMAIN_ID,
            "dataset": dataset,
            "source": live.source("atd"),
            "demo": True,
            "note": "Live ATD data is not connected, and ATD has no sample data.",
        }
    return {
        "domain": DOMAIN_ID,
        "dataset": dataset,
        "source": SOURCE,
        "demo": True,
        "note": "Synthetic sample data, identical to the takOS Data Office Rieti/Pisa sample; not real process data.",
    }


def _project(rows: list[dict[str, Any]], spec: QuerySpec) -> list[dict[str, Any]]:
    columns = [*spec.dimensions, *[m.column for m in spec.measures if m.agg == "none"]]
    if not columns:
        return rows
    return [{key: row.get(key) for key in columns} for row in rows]


def _aggregate(rows: list[dict[str, Any]], spec: QuerySpec) -> list[dict[str, Any]]:
    measures = [measure for measure in spec.measures if measure.agg != "none"]
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(tuple(row.get(dim) for dim in spec.dimensions), []).append(row)

    out: list[dict[str, Any]] = []
    for key, bucket in groups.items():
        entry: dict[str, Any] = dict(zip(spec.dimensions, key, strict=True))
        for measure in measures:
            label = measure.label or (
                f"{measure.agg}_{measure.column}" if spec.dimensions or len(measures) > 1 else measure.column
            )
            entry[label] = mem.apply_aggregate(measure.agg, [row.get(measure.column) for row in bucket])
        out.append(entry)
    return out
