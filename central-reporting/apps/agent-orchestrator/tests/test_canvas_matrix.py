"""Grouped charts preserve source values and never silently merge cells."""

import asyncio

import pytest

from central_reporting_agent import canvas_datasets
from central_reporting_agent.canvas_matrix import heatmap_options
from central_reporting_agent.framework import registry, widgets
from central_reporting_agent.framework.datasets import ResultSet


def test_heatmap_retains_zero_and_missing_separately():
    options = heatmap_options([
        {"Month": "Jan", "Site": "A", "Rate": 0},
        {"Month": "Feb", "Site": "B", "Rate": 92.3},
    ], "Month", "Site", "Rate", {"colorMin": 0, "colorMax": 100})
    points = options["series"][0]["data"]
    assert [p["value"] for p in points] == [0, None, None, 92.3]
    assert options["xAxis"]["categories"] == ["Jan", "Feb"]
    assert options["yAxis"]["categories"] == ["A", "B"]


def test_heatmap_rejects_ambiguous_cells_and_bad_scales():
    row = {"x": "a", "y": "b", "value": 1}
    with pytest.raises(ValueError, match="Duplicate"):
        heatmap_options([row, row], "x", "y", "value", {})
    with pytest.raises(ValueError, match="less than"):
        heatmap_options([row], "x", "y", "value", {"colorMin": 100, "colorMax": 0})
    with pytest.raises(ValueError, match="finite"):
        heatmap_options([{**row, "value": float("nan")}], "x", "y", "value", {})


def test_stacked_and_multiline_charts_align_missing_categories(monkeypatch):
    class Provider:
        async def query(self, spec):
            return ResultSet.from_rows([{"site": "A", "status": "Open", "n": 2},
                                        {"site": "B", "status": "Closed", "n": 5},
                                        {"site": "B", "status": "Open", "n": 0}])
    monkeypatch.setattr(registry, "dataset_provider", lambda _: Provider())
    spec = {"domain": "stub", "query": {"dataset": "counts"}, "chartType": "column",
            "x": "site", "y": "n", "series": "status", "stacking": "normal"}
    chart = asyncio.run(canvas_datasets.build_chart(spec))["children"][1]["options"]
    assert chart["series"][0]["data"] == [2.0, 0.0]
    assert chart["series"][1]["data"] == [None, 5.0]
    assert chart["plotOptions"]["series"]["stacking"] == "normal"
    rejected = asyncio.run(canvas_datasets.build_chart({**spec, "series": "missing"}))
    assert "returned query column" in str(rejected)
    rejected = asyncio.run(canvas_datasets.build_chart({**spec, "stacking": []}))
    assert "stacking must be" in str(rejected)


def test_legacy_single_series_chart_is_unchanged(monkeypatch):
    rows = [{"period": "Jan", "actual": 4}, {"period": "Feb", "actual": 7}]
    class Provider:
        async def query(self, spec):
            return ResultSet.from_rows(rows)
    monkeypatch.setattr(registry, "dataset_provider", lambda _: Provider())
    chart = asyncio.run(canvas_datasets.build_chart({"domain": "stub", "query": {"dataset": "counts"},
                                                    "chartType": "line", "x": "period", "y": "actual"}))
    assert chart["children"][1]["options"] == widgets.series_chart_options(rows, "line", "period", "actual", None)


def test_multiple_measure_lines_preserve_observations_and_specification_limits(monkeypatch):
    class Provider:
        async def query(self, spec):
            return ResultSet.from_rows([{"Period": "Oct", "Actual": 96.1, "Lower Limit": 98, "Upper Limit": 102}])
    monkeypatch.setattr(registry, "dataset_provider", lambda _: Provider())
    spec = {"domain": "stub", "query": {"dataset": "observations"}, "chartType": "line", "x": "Period", "y": "Actual",
            "values": ["Actual", "Lower Limit", "Upper Limit"]}
    chart = asyncio.run(canvas_datasets.build_chart(spec))["children"][1]["options"]
    assert [s["data"] for s in chart["series"]] == [[96.1], [98.0], [102.0]]
    assert [s["name"] for s in chart["series"]] == spec["values"]
    assert chart["legend"]["enabled"]
    invalid = asyncio.run(canvas_datasets.build_chart({**spec, "values": ["missing"]}))
    assert "returned numeric columns" in str(invalid)


def test_saved_color_edits_are_rendered_without_changing_data(monkeypatch):
    class Provider:
        async def query(self, spec):
            return ResultSet.from_rows([{"Site": "Rieti", "Tests": 105}])
    monkeypatch.setattr(registry, "dataset_provider", lambda _: Provider())
    spec = {"domain": "stub", "query": {"dataset": "tests"}, "chartType": "column",
            "x": "Site", "y": "Tests", "color": "#2563EB", "colors": ["#2563EB"]}
    options = asyncio.run(canvas_datasets.build_chart(spec))["children"][1]["options"]
    assert options["series"][0]["color"] == "#2563EB"
    assert options["series"][0]["custom"]["userColor"] is True
    assert options["series"][0]["data"] == [105.0]
    rejected = asyncio.run(canvas_datasets.build_chart({**spec, "colors": ["url(secret)"]}))
    assert "hex" in str(rejected)
