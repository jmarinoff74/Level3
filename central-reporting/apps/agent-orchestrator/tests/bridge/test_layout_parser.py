"""Tests for the reverse-engineered Report/Layout wireframe parser.

Unlike test_pbix_parser.py (which needs a real pbixray-readable .pbix and
skips without one), this parser only reads a zip + UTF-16LE JSON entry, so
every test builds a small synthetic .pbix-shaped zip in-memory — no external
fixture file needed, and nothing here depends on a real report ever being
committed to this repo.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from central_reporting_agent.bridge.pbix.layout_parser import LayoutParseError, parse_report_layout


def _visual_container(
    *,
    x: float = 0,
    y: float = 0,
    width: float = 100,
    height: float = 100,
    visual_type: str = "clusteredColumnChart",
    from_: list[dict[str, Any]] | None = None,
    select: list[dict[str, Any]] | None = None,
    projections: dict[str, Any] | None = None,
    title: str | None = None,
    config_name: str = "vis1",
) -> dict[str, Any]:
    single_visual: dict[str, Any] = {
        "visualType": visual_type,
        "projections": projections or {},
        "prototypeQuery": {"From": from_ or [], "Select": select or []},
    }
    config: dict[str, Any] = {"name": config_name, "singleVisual": single_visual}
    if title is not None:
        config["vcObjects"] = {"title": [{"properties": {"text": {"expr": {"Literal": {"Value": f"'{title}'"}}}}}]}
    return {"x": x, "y": y, "width": width, "height": height, "config": json.dumps(config)}


def _write_pbix(tmp_path: Path, layout: dict[str, Any]) -> Path:
    path = tmp_path / "report.pbix"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Report/Layout", json.dumps(layout).encode("utf-16-le"))
    return path


def test_parses_page_and_visual_position_and_category(tmp_path: Path) -> None:
    layout = {
        "sections": [
            {
                "name": "s1",
                "displayName": "Overview",
                "width": 1280,
                "height": 720,
                "visualContainers": [
                    _visual_container(x=10, y=20, width=300, height=150, visual_type="tableEx"),
                ],
            }
        ]
    }
    path = _write_pbix(tmp_path, layout)

    parsed = parse_report_layout(path)

    assert len(parsed.pages) == 1
    page = parsed.pages[0]
    assert page.display_name == "Overview"
    assert page.width == 1280
    assert page.height == 720
    assert len(page.visuals) == 1
    visual = page.visuals[0]
    assert (visual.x, visual.y, visual.width, visual.height) == (10, 20, 300, 150)
    assert visual.category == "table"


def test_field_ids_resolve_via_entity_not_display_name_prefix(tmp_path: Path) -> None:
    """Regression guard: a real report had Select[].Name == "OTIF.Brand" bound
    to Entity == "On Time" — string-splitting Name would silently resolve to
    the wrong field_id and break the cross-join against confirmed mappings."""
    vc = _visual_container(
        from_=[{"Name": "o", "Entity": "On Time", "Type": 0}],
        select=[
            {
                "Column": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": "Brand"},
                "Name": "OTIF.Brand",
                "NativeReferenceName": "Brand",
            }
        ],
    )
    layout = {"sections": [{"name": "s1", "displayName": "Page", "visualContainers": [vc]}]}
    path = _write_pbix(tmp_path, layout)

    parsed = parse_report_layout(path)

    assert parsed.pages[0].visuals[0].field_ids == ("On Time",)


def test_bindings_distinguish_raw_column_from_dax_measure(tmp_path: Path) -> None:
    """A chart's Y-axis bound to a DAX measure can't be safely charted without
    further confirmation (see orchestrator._charted_measures) — the raw
    Column/Measure distinction from the real Select entry must survive into
    ParsedVisual.bindings, not just the table name."""
    vc = _visual_container(
        from_=[{"Name": "o", "Entity": "On Time", "Type": 0}],
        select=[
            {
                "Measure": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": "Days Late Measure v3"},
                "Name": "On Time.Days Late Measure v3",
                "NativeReferenceName": "Days Late",
            },
            {
                "Column": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": "Batch PO Delivery Key"},
                "Name": "On Time.Batch PO Delivery Key",
                "NativeReferenceName": "Batch PO Delivery Key",
            },
        ],
        projections={
            "Y": [{"queryRef": "On Time.Days Late Measure v3"}],
            "Category": [{"queryRef": "On Time.Batch PO Delivery Key", "active": True}],
        },
    )
    layout = {"sections": [{"name": "s1", "displayName": "Page", "visualContainers": [vc]}]}
    path = _write_pbix(tmp_path, layout)

    parsed = parse_report_layout(path)
    bindings = {b.role: b for b in parsed.pages[0].visuals[0].bindings}

    assert bindings["Y"].is_measure is True
    assert bindings["Y"].table == "On Time"
    assert bindings["Y"].column == "Days Late Measure v3"
    assert bindings["Y"].display_name == "Days Late"
    assert bindings["Category"].is_measure is False
    assert bindings["Category"].column == "Batch PO Delivery Key"


def test_bindings_capture_a_visual_side_aggregation_over_a_raw_column(tmp_path: Path) -> None:
    """Regression guard: a real uploaded report's chart bound its Y-axis to
    ``CountNonNull(UD.Days Late Power BI)`` — PowerBI auto-aggregating a raw
    column with no named DAX measure at all — via an ``Aggregation`` wrapper
    Select shape, not the plain ``Column``/``Measure``/``HierarchyLevel``
    shapes. Before this fix, that binding was silently dropped entirely
    (chart_type resolved, Category resolved, but the Y-axis value vanished),
    degrading a real production chart into an incomplete table."""
    vc = _visual_container(
        from_=[{"Name": "u", "Entity": "UD", "Type": 0}],
        select=[
            {
                "Column": {"Expression": {"SourceRef": {"Source": "u"}}, "Property": "Batch number"},
                "Name": "UD.Batch number",
                "NativeReferenceName": "Batch number",
            },
            {
                "Aggregation": {
                    "Expression": {
                        "Column": {"Expression": {"SourceRef": {"Source": "u"}}, "Property": "Days Late Power BI"},
                    },
                    "Function": 0,
                },
                "Name": "CountNonNull(UD.Days Late Power BI)",
                "NativeReferenceName": "Days Late",
            },
        ],
        projections={
            "Category": [{"queryRef": "UD.Batch number", "active": True}],
            "Y": [{"queryRef": "CountNonNull(UD.Days Late Power BI)"}],
        },
    )
    layout = {"sections": [{"name": "s1", "displayName": "Page", "visualContainers": [vc]}]}
    path = _write_pbix(tmp_path, layout)

    parsed = parse_report_layout(path)
    bindings = {b.role: b for b in parsed.pages[0].visuals[0].bindings}

    assert "Y" in bindings, "the aggregated Y-axis binding must not be dropped"
    assert bindings["Y"].table == "UD"
    assert bindings["Y"].column == "Days Late Power BI"
    assert bindings["Y"].display_name == "Days Late"
    assert bindings["Y"].is_measure is False
    assert bindings["Y"].agg_hint == "CountNonNull"
    assert bindings["Category"].agg_hint is None


def test_custom_title_override_is_used_when_present(tmp_path: Path) -> None:
    vc = _visual_container(title="Custom Title")
    layout = {"sections": [{"name": "s1", "displayName": "Page", "visualContainers": [vc]}]}
    path = _write_pbix(tmp_path, layout)

    parsed = parse_report_layout(path)

    assert parsed.pages[0].visuals[0].title == "Custom Title"


def test_title_falls_back_to_primary_projection_native_reference_name(tmp_path: Path) -> None:
    vc = _visual_container(
        from_=[{"Name": "o", "Entity": "On Time", "Type": 0}],
        select=[
            {
                "Measure": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": "Avg Days Late"},
                "Name": "On Time.Avg Days Late",
                "NativeReferenceName": "Avg Days Late",
            }
        ],
        projections={"Data": [{"queryRef": "On Time.Avg Days Late"}]},
    )
    layout = {"sections": [{"name": "s1", "displayName": "Page", "visualContainers": [vc]}]}
    path = _write_pbix(tmp_path, layout)

    parsed = parse_report_layout(path)

    assert parsed.pages[0].visuals[0].title == "Avg Days Late"


def test_unrecognized_visual_type_falls_back_to_other_category(tmp_path: Path) -> None:
    vc = _visual_container(visual_type="someBrandNewVisualPowerBiAddedLater")
    layout = {"sections": [{"name": "s1", "displayName": "Page", "visualContainers": [vc]}]}
    path = _write_pbix(tmp_path, layout)

    parsed = parse_report_layout(path)

    assert parsed.pages[0].visuals[0].category == "other"


def test_visual_group_without_single_visual_is_skipped(tmp_path: Path) -> None:
    group_container = {"x": 0, "y": 0, "width": 10, "height": 10, "config": json.dumps({"name": "grp"})}
    layout = {"sections": [{"name": "s1", "displayName": "Page", "visualContainers": [group_container]}]}
    path = _write_pbix(tmp_path, layout)

    parsed = parse_report_layout(path)

    assert parsed.pages[0].visuals == ()


def test_missing_layout_entry_raises(tmp_path: Path) -> None:
    path = tmp_path / "report.pbix"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Version", "1.0")

    with pytest.raises(LayoutParseError):
        parse_report_layout(path)


def test_not_a_zip_file_raises(tmp_path: Path) -> None:
    path = tmp_path / "report.pbix"
    path.write_bytes(b"this is not a zip file")

    with pytest.raises(LayoutParseError):
        parse_report_layout(path)
