"""The Rieti/Pisa sample must match takOS value for value and answer QuerySpec like a real domain.

Async is driven with ``asyncio.run`` to match the rest of the suite.
"""

from __future__ import annotations

import asyncio
import hashlib

import pytest

from central_reporting_agent.framework.datasets import Filter, QuerySpec
from central_reporting_domain_rieti_pisa import DOMAIN, mock_data, spc
from central_reporting_domain_rieti_pisa.datasets import DATASETS, RietiPisaDatasets

PROVIDER = RietiPisaDatasets()

# Exported from the takOS TypeScript (control-chart.mock-data.ts + control-chart.util.ts, limits
# per process change): a fingerprint of every value and the exact flagged lots with their tests.
TAKOS_CHARTS: dict[str, tuple[str, list[str]]] = {
    "pptg:Step4_EtOHAdded_kg": ("6b4e454a730664ab", ["PG-1009:3", "PG-1018:1", "PG-1041:1"]),
    "pptg:Step4_PrecipitationTemp_C": (
        "59ff726a89d46ad6",
        ["PG-1004:1", "PG-1052:1", "PG-1066:1", "PG-1081:1", "PG-1111:1"],
    ),
    "pptg:Step4_Yield_pct": (
        "783b1e76e83be303",
        ["PG-1009:2", "PG-1030:1", "PG-1064:1", "PG-1082:1", "PG-1085:1", "PG-1093:1", "PG-1153:1"],
    ),
    "fracv:Time_fromEndSupernatant23Collection_toBufferAdditionEnd_h": (
        "b5f657c6476a84be",
        ["FV-1050:2", "FV-1051:1", "FV-1052:1", "FV-1067:1", "FV-1119:1"],
    ),
    "fracv:Step6_BufferEnd_pH": ("e3ebac0fe8f7469a", ["FV-1089:1", "FV-1091:1", "FV-1151:1", "FV-1160:1"]),
    "fracv:Step6_SlowMixing_min": (
        "105ef19650a457d1",
        ["FV-1031:1", "FV-1082:1", "FV-1113:2", "FV-1114:2", "FV-1115:2", "FV-1126:1", "FV-1130:1"],
    ),
}
# Fingerprints of the takOS process data sheets (process-data.mock-data.ts), cells joined as strings.
TAKOS_SHEETS = {"pptg": "e326dd9bc1fe8abf", "fracv": "7eafcd493a503471"}


@pytest.fixture(autouse=True, params=["memory", "sqlite"])
def _demo_storage(request, tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DATA_STORAGE", request.param)
    monkeypatch.setenv("DEMO_DATA_DIR", str(tmp_path))


def _query(**kwargs):
    return asyncio.run(PROVIDER.query(QuerySpec(**kwargs)))


def _fingerprint(items: list[str | None]) -> str:
    return hashlib.sha256("|".join("null" if v is None else v for v in items).encode()).hexdigest()[:16]


def _cell(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


@pytest.mark.parametrize("key", sorted(TAKOS_CHARTS))
def test_control_chart_series_match_takos(key: str) -> None:
    product, parameter_key = key.split(":")
    parameter = next(p for p in mock_data.PARAMETERS[product] if p["key"] == parameter_key)
    lots = mock_data.chart_lots(product)
    values = [lot["values"][parameter_key] for lot in lots]
    analysis = spc.analyze(values, mock_data.stage_starts())

    fingerprint, flagged = TAKOS_CHARTS[key]
    assert _fingerprint([None if v is None else f"{v:.{parameter['decimals']}f}" for v in values]) == fingerprint
    assert [
        f"{lots[i]['lot_id']}:{','.join(map(str, p.tests))}" for i, p in enumerate(analysis.points) if p.tests
    ] == flagged


@pytest.mark.parametrize("product", sorted(TAKOS_SHEETS))
def test_process_sheets_match_takos(product: str) -> None:
    columns = mock_data.process_columns(product)
    lines = ["|".join(_cell(row[c["key"]]) for c in columns) for row in mock_data.table(f"process_lots_{product}")]
    assert hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16] == TAKOS_SHEETS[product]
    assert len(lines) == 60 and len(columns) == {"pptg": 240, "fracv": 158}[product]


def test_every_dataset_preserves_generator_values() -> None:
    for name in DATASETS:
        assert list(_query(dataset=name, limit=5000).rows) == list(mock_data.table(name))


def test_points_carry_the_flags_and_stage_limits() -> None:
    flagged = _query(
        dataset="control_chart_points",
        filters=(
            Filter(column="Product", op="eq", value="pptg"),
            Filter(column="Parameter Key", op="eq", value="Step4_EtOHAdded_kg"),
            Filter(column="Out Of Control", op="eq", value="Yes"),
        ),
    )
    rows = list(flagged.rows)
    assert [(r["Lot"], r["Tests Broken"], r["Stage"]) for r in rows] == [
        ("PG-1009", "3", 1),
        ("PG-1018", "1", 1),
        ("PG-1041", "1", 2),
    ]
    assert all(r["UCL"] is not None and r["LCL"] is not None for r in rows)
    assert flagged.meta["demo"] is True


def test_stage_summary_has_six_process_changes_per_parameter() -> None:
    rows = list(_query(dataset="control_chart_stage_summary", limit=5000).rows)
    assert len(rows) == 6 * 6
    assert {r["Process Change"] for r in rows} == {stage["label"] for stage in mock_data.STAGES}
    assert sum(r["Lots"] for r in rows if r["Parameter Key"] == "Step4_EtOHAdded_kg") == 160


def test_a_stage_without_consecutive_lots_has_no_limits() -> None:
    analysis = spc.analyze([4.0, None, 6.0], [0])
    assert analysis.stages[0].mean == 5.0
    assert all(p.tests == () for p in analysis.points)
    assert analysis.stages[0].ucl != analysis.stages[0].ucl  # NaN
    assert [p.assessed for p in analysis.points] == [False, False, False]


def test_every_measured_sample_lot_is_assessed() -> None:
    rows = mock_data.table("control_chart_points")
    assert {r["Assessed"] for r in rows if r["Value"] is not None} == {"Yes"}
    assert {r["Assessed"] for r in rows if r["Value"] is None} <= {"No"}


def test_unknown_dataset_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown dataset"):
        _query(dataset="nope")


def test_domain_contributes_a_rail_app_and_assistant() -> None:
    assert DOMAIN.app is not None and DOMAIN.app["home"] == "/rieti-pisa"
    assert DOMAIN.assistant_id == "rieti_pisa"
    assert DOMAIN.datasets is not None
