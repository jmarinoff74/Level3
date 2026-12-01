"""Unit tests for legacy report layouts: each reads as the PBIR parts it is rewritten into."""

from __future__ import annotations

import io
import json
import zipfile
from typing import TYPE_CHECKING

import pytest

from central_reporting_agent.reports.pbir import (
    UNREADABLE_PBIX,
    ReportIdentity,
    parse_pbix,
)
from central_reporting_agent.reports.pbir import legacy as legacy_module

from .byop_helpers import (
    PageSpec,
    StubModelReader,
    aggregated,
    build_legacy_pbix,
    build_pbix,
    column,
    legacy_layout,
    measure,
    sales_model,
    textbox,
    visual,
)
from .conftest import as_dict, as_list, expect

if TYPE_CHECKING:
    from pathlib import Path

_IDENTITY = ReportIdentity(file_name="Sales.pbix", upload_id="u-1", file_id="f-1")
_BOOKMARKS = "Report/definition/bookmarks"


def _parse(tmp_path: Path, data: bytes, name: str = "report.pbix") -> dict[str, object]:
    path = tmp_path / name
    path.write_bytes(data)
    return parse_pbix(path, identity=_IDENTITY, model_reader=StubModelReader(sales_model()))


def _condition(table: str, name: str, value: str) -> dict[str, object]:
    return {
        "Version": 2,
        "From": [{"Name": "a", "Entity": table, "Type": 0}],
        "Where": [
            {
                "Condition": {
                    "In": {
                        "Expressions": [
                            {
                                "Column": {
                                    "Expression": {"SourceRef": {"Source": "a"}},
                                    "Property": name,
                                },
                            },
                        ],
                        "Values": [[{"Literal": {"Value": f"'{value}'"}}]],
                    },
                },
            },
        ],
    }


def _filter(table: str, name: str, value: str) -> dict[str, object]:
    return {
        "name": f"f-{name}",
        "type": "Categorical",
        "field": column(table, name),
        "filter": _condition(table, name, value),
        "howCreated": "User",
    }


def _pages() -> list[PageSpec]:
    chart = visual(
        "chart",
        "clusteredColumnChart",
        box=(24, 96, 600, 300),
        roles={
            "Category": [column("product", "product_name")],
            "Y": [measure("_Measures", "Total amount")],
        },
        title="Amount by product",
    )
    body = as_dict(chart["visual"])
    # The author renamed the measure in this chart.
    query_state = as_dict(as_dict(body["query"])["queryState"])
    as_dict(as_list(as_dict(query_state["Y"])["projections"])[0])["displayName"] = "Sales"
    body["query"] = {
        **as_dict(body["query"]),
        "sortDefinition": {
            "sort": [{"field": measure("_Measures", "Total amount"), "direction": "Descending"}],
        },
    }
    chart["filterConfig"] = {"filters": [_filter("product", "product_name", "Bikes")]}
    card = visual("card", "card", roles={"Values": [aggregated(column("sales", "amount"), 0)]})
    card["isHidden"] = True
    # A title the measure builds, not typed text.
    as_dict(card["visual"])["visualContainerObjects"] = {
        "title": [{"properties": {"text": {"expr": measure("_Measures", "Total amount")}}}],
    }
    slicer = visual("slicer", "slicer", roles={"Values": [column("sales", "order_id")]})
    as_dict(slicer["visual"])["objects"] = {
        "general": [
            {"properties": {"filter": {"filter": _condition("sales", "order_id", "A-1")}}},
        ],
    }
    return [
        PageSpec(
            page_id="p1",
            name="Overview",
            visuals=[chart, card, slicer, textbox("title", "Sales review")],
            filters=[_filter("sales", "order_id", "A-1")],
        ),
        PageSpec(
            page_id="p2",
            name="Details",
            hidden=True,
            visuals=[visual("rows", "tableEx", roles={"Values": [column("sales", "order_id")]})],
        ),
        PageSpec(page_id="p3", name="Notes"),
    ]


def _bookmark(name: str) -> dict[str, object]:
    return {
        "name": name,
        "displayName": name.title(),
        "explorationState": {
            "activeSection": "p1",
            "sections": {
                "p1": {"visualContainers": {"card": {"singleVisual": {"display": {"mode": "hidden"}}}}},
            },
        },
        "options": {},
    }


def test_a_legacy_layout_reads_as_its_pbir_parts_do(tmp_path: Path) -> None:
    """The same report saved both ways gives the same pages, filters, tables and bookmarks."""
    pages = _pages()
    report_filter = _filter("product", "product_name", "Bikes")
    pbir = _parse(
        tmp_path,
        build_pbix(
            pages,
            report_filters=[report_filter],
            parts={
                f"{_BOOKMARKS}/bookmarks.json": {
                    "items": [
                        {"name": "g", "displayName": "Views", "children": ["one"]},
                        {"name": "two"},
                    ],
                },
                f"{_BOOKMARKS}/one.bookmark.json": _bookmark("one"),
                f"{_BOOKMARKS}/two.bookmark.json": _bookmark("two"),
            },
        ),
        "pbir.pbix",
    )
    layout = legacy_layout(
        pages,
        report_filters=[report_filter],
        bookmarks=[
            {"name": "g", "displayName": "Views", "children": [_bookmark("one")]},
            _bookmark("two"),
        ],
    )
    legacy = _parse(tmp_path, build_legacy_pbix(layout), "legacy.pbix")
    for key in ("filters", "pages", "tables", "measures", "relationships", "bookmarks"):
        expect(legacy[key] == pbir[key], f"{key} differ:\n{legacy[key]}\n{pbir[key]}")
    legacy_report, pbir_report = as_dict(legacy["report"]), as_dict(pbir["report"])
    expect(legacy_report["format"] == "LEGACY_LAYOUT", f"format: {legacy_report['format']}")
    expect(legacy_report["fingerprint"] == pbir_report["fingerprint"], "same fingerprint")
    # The parse found what the layout holds, so the equality above is not of two empty reports.
    names = [as_dict(p)["name"] for p in as_list(legacy["pages"])]
    expect(names == ["Overview", "Details", "Notes"], f"pages in ordinal order: {names}")
    first = as_dict(as_list(legacy["pages"])[0])
    chart = next(as_dict(v) for v in as_list(first["visuals"]) if as_dict(v)["visual_id"] == "chart")
    expect(
        [(as_dict(f)["table"], as_dict(f)["name"]) for f in as_list(chart["fields"])]
        == [("product", "product_name"), ("_Measures", "Total amount")],
        f"fields through the query's aliases: {chart['fields']}",
    )
    expect(as_dict(as_list(first["filters"])[0])["how_created"] == "USER", "a numbered howCreated")
    card = next(as_dict(v) for v in as_list(first["visuals"]) if as_dict(v)["visual_id"] == "card")
    expect(as_dict(card["title_field"])["name"] == "Total amount", f"title field: {card}")
    labels = [as_dict(f)["label"] for f in as_list(chart["fields"])]
    expect(labels == [None, "Sales"], f"the renamed field keeps its label: {labels}")
    expect(len(as_list(legacy["bookmarks"])) == len(["one", "two"]), "both bookmarks")


def test_legacy_groups_custom_visuals_and_drill_through_pages(tmp_path: Path) -> None:
    """A group keeps its members' page boxes; listed custom visuals and bindings carry over."""
    custom = "WordCloud1447959067750"
    binding = {
        "name": "b",
        "type": "Drillthrough",
        "parameters": [
            {
                "name": "x",
                "fieldExpr": {
                    "Column": {
                        "Expression": {"SourceRef": {"Entity": "sales"}},
                        "Property": "order_id",
                    },
                },
            },
        ],
    }
    group = {
        "x": 100,
        "y": 200,
        "z": 0,
        "width": 300,
        "height": 300,
        "config": json.dumps({"name": "g1", "singleVisualGroup": {"displayName": "Header"}}),
        "filters": "[]",
    }
    member = {
        "x": 110,
        "y": 220,
        "z": 1,
        "width": 50,
        "height": 50,
        "config": json.dumps({"name": "cloud", "parentGroupName": "g1", "singleVisual": {"visualType": custom}}),
        "filters": "[]",
    }
    layout = {
        "sections": [
            {
                "name": "p1",
                "displayName": "Details",
                "width": 1280,
                "height": 720,
                "filters": "[]",
                "config": json.dumps({"pageBinding": binding}),
                "visualContainers": [group, member],
            },
        ],
        "publicCustomVisuals": [custom],
    }
    result = _parse(tmp_path, build_legacy_pbix(layout))
    page = as_dict(as_list(result["pages"])[0])
    boxes = {
        as_dict(v)["visual_id"]: (as_dict(v)["type"], as_dict(as_dict(v)["position"])["x"])
        for v in as_list(page["visuals"])
    }
    expect(boxes == {"g1": ("group", 100), "cloud": (custom, 110)}, f"absolute boxes: {boxes}")
    expect(
        (page["drillthrough"], page["type"], page["drillthrough_fields"])
        == (True, "DRILLTHROUGH", [{"table": "sales", "name": "order_id", "kind": "COLUMN"}]),
        f"a drill-through page: {page}",
    )
    expect(
        result["custom_visuals"] == [{"type": custom, "source": "APPSOURCE", "visual_count": 1}],
        f"custom visuals: {result['custom_visuals']}",
    )


@pytest.mark.parametrize(
    "layout",
    [
        {"sections": [{"name": "p1", "config": "{not json"}]},
        {"sections": [{"name": "p1", "visualContainers": [{"config": "[1, 2"}]}]},
        {"sections": [{"name": "p1", "filters": '"a string"'}]},
    ],
    ids=["page-config", "visual-config", "filters"],
)
def test_a_damaged_legacy_part_fails_the_parse(tmp_path: Path, layout: dict[str, object]) -> None:
    """A page or visual that cannot be read would leave the report looking whole without it."""
    result = _parse(tmp_path, build_legacy_pbix(layout))
    expect(result["reason"] == UNREADABLE_PBIX, f"reason: {result.get('reason')}")


def test_a_legacy_layout_past_its_caps_is_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The layout's bytes and its number of visuals are both capped."""
    data = build_legacy_pbix(legacy_layout(_pages()))
    monkeypatch.setattr(legacy_module, "_MAX_VISUALS", 1)
    expect(_parse(tmp_path, data)["reason"] == UNREADABLE_PBIX, "too many visuals")
    monkeypatch.setattr(legacy_module, "_MAX_VISUALS", 10_000)
    monkeypatch.setattr(legacy_module, "_MAX_LAYOUT_BYTES", 10)
    expect(_parse(tmp_path, data)["reason"] == UNREADABLE_PBIX, "too many bytes")


def test_a_legacy_layout_that_is_not_json_is_unreadable(tmp_path: Path) -> None:
    """The layout part itself must decode to a JSON object."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Report/Layout", json.dumps([{"sections": []}]).encode("utf-16-le"))
        archive.writestr("DataModel", b"placeholder")
    result = _parse(tmp_path, buffer.getvalue())
    expect(result["reason"] == UNREADABLE_PBIX, f"reason: {result.get('reason')}")
