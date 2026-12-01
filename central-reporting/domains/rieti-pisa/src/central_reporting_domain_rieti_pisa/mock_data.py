"""Deterministic Rieti/Pisa sample data, ported value for value from the takOS app.

The generators mirror ``process-data.mock-data.ts`` and ``control-chart.mock-data.ts``
in takOS ``apps/web/insights-center/do-ripi``: the same LCG, seeds, Box-Muller
draws and JavaScript ``Math.round`` semantics, so the assistant, this app's page
and the takOS page all show the same lots and values. None of it is real data.
"""

from __future__ import annotations

import math
import sys
from datetime import UTC, datetime
from functools import cache
from typing import Any

from central_reporting_domain_rieti_pisa import spc

Row = dict[str, Any]

PRODUCTS: dict[str, str] = {"pptg": "Precipitate G (PptG)", "fracv": "Fraction V (FracV)"}
LOT_PREFIX: dict[str, str] = {"pptg": "PG", "fracv": "FV"}


def _sequence(seed: int):
    state = seed

    def draw() -> float:
        nonlocal state
        state = (state * 1_664_525 + 1_013_904_223) % 4_294_967_296
        return state / 4_294_967_296

    return draw


def _js_round(value: float) -> float:
    # JavaScript Math.round rounds halves up; Python's round() rounds halves to even.
    return float(math.floor(value + 0.5))


# --- Process data sheets (the takOS "Data" tab) ---------------------------------------------

_COLUMN_COUNT = {"pptg": 240, "fracv": 158}
_ROW_COUNT = 60
_MINUTE_MS = 60_000
_SAMPLE_START_MS = int(datetime(2026, 1, 5, 6, 0, tzinfo=UTC).timestamp() * 1000)

_NAMED_COLUMNS: dict[str, list[Row]] = {
    "pptg": [
        {"key": "Step4_EtOHAddStart", "kind": "timestamp", "unit": None},
        {"key": "Step4_EtOHAddEnd", "kind": "timestamp", "unit": None},
        {"key": "Step4_EtOHAdded_kg", "kind": "number", "unit": "kg"},
    ],
    "fracv": [
        {"key": "Step6_Bufferph4End", "kind": "timestamp", "unit": None},
        {"key": "Step6_SlowMixingStart", "kind": "timestamp", "unit": None},
        {"key": "Time_fromEndSupernatant23Collection_toBufferAdditionEnd_h", "kind": "number", "unit": "h"},
    ],
}


def process_columns(product: str) -> list[Row]:
    named = _NAMED_COLUMNS[product]
    generated: list[Row] = []
    for index in range(_COLUMN_COUNT[product] - 1 - len(named)):
        key = f"Param_{index + 1:03d}"
        if index % 5 == 4:
            generated.append({"key": key, "kind": "text", "unit": None})
        else:
            generated.append({"key": key, "kind": "number", "unit": "kg" if index % 2 == 0 else None})
    return [{"key": "rec_id", "kind": "text", "unit": None}, *named, *generated]


def _iso_timestamp(epoch_ms: float) -> str:
    rounded = _js_round(epoch_ms / _MINUTE_MS) * _MINUTE_MS
    return datetime.fromtimestamp(rounded / 1000, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _process_value(column: Row, row_index: int, draw) -> str | float | None:
    if draw() < 1 / 12:
        return None
    kind = column["kind"]
    if kind == "timestamp":
        return _iso_timestamp(_SAMPLE_START_MS + row_index * 36 * 60 * _MINUTE_MS + draw() * 600 * _MINUTE_MS)
    if kind == "number":
        return _js_round(draw() * 100_000) / 1000
    return "OK" if draw() < 0.5 else "Check"


@cache
def _process_rows(product: str) -> tuple[Row, ...]:
    columns = process_columns(product)
    draw = _sequence(7 if product == "pptg" else 13)
    rows: list[Row] = []
    for row_index in range(_ROW_COUNT):
        row: Row = {}
        for column in columns:
            row[column["key"]] = (
                f"{LOT_PREFIX[product]}-{row_index + 1:04d}"
                if column["key"] == "rec_id"
                else _process_value(column, row_index, draw)
            )
        rows.append(row)
    return tuple(rows)


# --- Control-chart series (the takOS "Control charts" tab) ------------------------------------

STAGES: list[Row] = [
    {"label": "3 WFI recirculations", "length": 36, "shift": 0, "drift": 0, "spread": 1},
    {"label": "3 → 1 WFI recirculation", "length": 30, "shift": 0.3, "drift": 0, "spread": 1},
    {"label": "NWP descent", "length": 6, "shift": -1, "drift": -0.35, "spread": 1.2},
    {"label": "NWP stabilised at a new value", "length": 48, "shift": -2.2, "drift": 0, "spread": 1.1},
    {"label": "Cleaning improvement", "length": 30, "shift": 1.6, "drift": 0, "spread": 0.9},
    {"label": "Cassette change", "length": 10, "shift": 0.4, "drift": 0.25, "spread": 1},
]
_ANNUAL_MAINTENANCE_INDEX = 80
_FIRST_LOT_NUMBER = 1001
_SPIKE_PROBABILITY = 0.05
_MISSING_PROBABILITY = 0.01
_SEED = {"pptg": 101, "fracv": 211}

PARAMETERS: dict[str, list[Row]] = {
    "pptg": [
        {
            "key": "Step4_EtOHAdded_kg",
            "label": "Ethanol added",
            "unit": "kg",
            "decimals": 2,
            "base": 65.8,
            "sigma": 0.42,
        },
        {
            "key": "Step4_PrecipitationTemp_C",
            "label": "Precipitation temperature",
            "unit": "°C",
            "decimals": 2,
            "base": -5.2,
            "sigma": 0.09,
        },
        {"key": "Step4_Yield_pct", "label": "Step yield", "unit": "%", "decimals": 1, "base": 92.5, "sigma": 0.6},
    ],
    "fracv": [
        {
            "key": "Time_fromEndSupernatant23Collection_toBufferAdditionEnd_h",
            "label": "Supernatant collection to buffer addition",
            "unit": "h",
            "decimals": 3,
            "base": 3.125,
            "sigma": 0.032,
        },
        {
            "key": "Step6_BufferEnd_pH",
            "label": "Buffer pH at end",
            "unit": "pH",
            "decimals": 2,
            "base": 4.05,
            "sigma": 0.03,
        },
        {
            "key": "Step6_SlowMixing_min",
            "label": "Slow mixing time",
            "unit": "min",
            "decimals": 1,
            "base": 45,
            "sigma": 1.4,
        },
    ],
}


def _gaussian(draw) -> float:
    u = max(draw(), sys.float_info.epsilon)
    return math.sqrt(-2 * math.log(u)) * math.cos(2 * math.pi * draw())


def _round(value: float, decimals: int) -> float:
    factor = 10**decimals
    return _js_round(value * factor) / factor


def _spike_sigmas(draw) -> float:
    if draw() >= _SPIKE_PROBABILITY:
        return 0
    direction = -1 if draw() < 0.5 else 1
    return direction * (4 + draw())


def _chart_value(parameter: Row, stage: Row, position: int, draw) -> float | None:
    if draw() < _MISSING_PROBABILITY:
        return None
    spike = _spike_sigmas(draw)
    sigmas = stage["shift"] + stage["drift"] * position + stage["spread"] * _gaussian(draw) + spike
    return _round(parameter["base"] + sigmas * parameter["sigma"], parameter["decimals"])


def stage_starts() -> list[int]:
    starts, start = [], 0
    for stage in STAGES:
        starts.append(start)
        start += stage["length"]
    return starts


@cache
def chart_lots(product: str) -> tuple[Row, ...]:
    draw = _sequence(_SEED[product])
    lots: list[Row] = []
    for stage in STAGES:
        for position in range(stage["length"]):
            index = len(lots)
            values = {p["key"]: _chart_value(p, stage, position, draw) for p in PARAMETERS[product]}
            lots.append(
                {
                    "lot_id": f"{LOT_PREFIX[product]}-{_FIRST_LOT_NUMBER + index}",
                    "values": values,
                    "note": "Annual maintenance" if index == _ANNUAL_MAINTENANCE_INDEX else None,
                }
            )
    return tuple(lots)


# --- Tables served to the platform ------------------------------------------------------------


def _process_changes() -> list[Row]:
    rows: list[Row] = []
    starts = stage_starts()
    for product in PRODUCTS:
        lots = chart_lots(product)
        for number, (stage, start) in enumerate(zip(STAGES, starts, strict=True), start=1):
            end = start + stage["length"]
            rows.append(
                {
                    "Product": product,
                    "Stage": number,
                    "Process Change": stage["label"],
                    "Start Index": start,
                    "First Lot": lots[start]["lot_id"],
                    "Last Lot": lots[end - 1]["lot_id"],
                    "Lots": stage["length"],
                }
            )
    return rows


def _parameters() -> list[Row]:
    return [
        {
            "Product": product,
            "Parameter Key": p["key"],
            "Parameter": p["label"],
            "Unit": p["unit"],
            "Decimals": p["decimals"],
        }
        for product in PRODUCTS
        for p in PARAMETERS[product]
    ]


def _points() -> list[Row]:
    rows: list[Row] = []
    starts = stage_starts()
    for product in PRODUCTS:
        lots = chart_lots(product)
        for parameter in PARAMETERS[product]:
            values = [lot["values"][parameter["key"]] for lot in lots]
            analysis = spc.analyze(values, starts)
            for index, (lot, point) in enumerate(zip(lots, analysis.points, strict=True)):
                stage = analysis.stages[point.stage_index]
                rows.append(
                    {
                        "Product": product,
                        "Parameter Key": parameter["key"],
                        "Parameter": parameter["label"],
                        "Unit": parameter["unit"],
                        "Lot Index": index,
                        "Lot": lot["lot_id"],
                        "Stage": point.stage_index + 1,
                        "Process Change": STAGES[point.stage_index]["label"],
                        "Value": point.value,
                        "Moving Range": _clean(point.moving_range, parameter["decimals"]),
                        "Stage Mean": _clean(stage.mean, parameter["decimals"] + 2),
                        "UCL": _clean(stage.ucl, parameter["decimals"] + 2),
                        "LCL": _clean(stage.lcl, parameter["decimals"] + 2),
                        "MR UCL": _clean(stage.moving_range_ucl, parameter["decimals"] + 2),
                        "Tests Broken": ", ".join(str(test) for test in point.tests),
                        "Out Of Control": "Yes" if point.tests else "No",
                        "Assessed": "Yes" if point.assessed else "No",
                        "Note": lot["note"],
                    }
                )
    return rows


def _stage_summary() -> list[Row]:
    rows: list[Row] = []
    starts = stage_starts()
    for product in PRODUCTS:
        lots = chart_lots(product)
        for parameter in PARAMETERS[product]:
            values = [lot["values"][parameter["key"]] for lot in lots]
            analysis = spc.analyze(values, starts)
            for number, stage in enumerate(analysis.stages, start=1):
                points = analysis.points[stage.start : stage.end]
                rows.append(
                    {
                        "Product": product,
                        "Parameter Key": parameter["key"],
                        "Parameter": parameter["label"],
                        "Unit": parameter["unit"],
                        "Stage": number,
                        "Process Change": STAGES[number - 1]["label"],
                        "Lots": stage.end - stage.start,
                        "Measured Lots": sum(1 for p in points if p.value is not None),
                        "Mean": _clean(stage.mean, parameter["decimals"] + 2),
                        "Sigma": _clean(stage.sigma, parameter["decimals"] + 2),
                        "UCL": _clean(stage.ucl, parameter["decimals"] + 2),
                        "LCL": _clean(stage.lcl, parameter["decimals"] + 2),
                        "Out Of Control Lots": sum(1 for p in points if p.tests),
                        "Beyond Limits Lots": sum(1 for p in points if 1 in p.tests),
                    }
                )
    return rows


def _process_column_rows() -> list[Row]:
    return [
        {"Product": product, "Column": c["key"], "Kind": c["kind"], "Unit": c["unit"]}
        for product in PRODUCTS
        for c in process_columns(product)
    ]


def _clean(value: float | None, decimals: int) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, decimals)


_TABLES = {
    "process_lots_pptg": lambda: list(_process_rows("pptg")),
    "process_lots_fracv": lambda: list(_process_rows("fracv")),
    "process_columns": _process_column_rows,
    "control_chart_parameters": _parameters,
    "process_changes": _process_changes,
    "control_chart_points": _points,
    "control_chart_stage_summary": _stage_summary,
}


def table(name: str) -> list[Row]:
    builder = _TABLES.get(name)
    return builder() if builder else []
