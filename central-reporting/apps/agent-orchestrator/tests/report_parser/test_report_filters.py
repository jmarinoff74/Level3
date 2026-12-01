"""Unit tests for what narrows a visual: report, page and visual filters, slicers, sort, Top N."""

from __future__ import annotations

from typing import TYPE_CHECKING

from central_reporting_agent.reports.pbir import ReportIdentity, parse_pbix
from central_reporting_agent.reports.pbir.filters import (
    FilterScope,
    read_filter_config,
)

from .byop_helpers import (
    PageSpec,
    StubModelReader,
    build_legacy_pbix,
    build_pbix,
    column,
    measure,
    sales_model,
    visual,
)
from .conftest import as_dict, as_list, expect

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

_IDENTITY = ReportIdentity(file_name="Sales (3).pbix", upload_id="u-1", file_id="f-1")
# The chart's filters that pick something: categorical, advanced and Top N.
_NARROWING_FILTERS = 3


def _ref(alias: str, name: str, key: str = "Column") -> dict[str, object]:
    """Return a field as filter definitions spell it: through a `From` alias, not the table."""
    return {key: {"Expression": {"SourceRef": {"Source": alias}}, "Property": name}}


def _literal(value: str) -> dict[str, object]:
    return {"Literal": {"Value": value}}


def _definition(
    sources: dict[str, str],
    *conditions: Mapping[str, object],
) -> dict[str, object]:
    return {
        "Version": 2,
        "From": [{"Name": alias, "Entity": table, "Type": 0} for alias, table in sources.items()],
        "Where": [{"Condition": condition} for condition in conditions],
    }


def _filter(
    kind: str,
    field: dict[str, object],
    definition: dict[str, object] | None,
) -> dict[str, object]:
    container: dict[str, object] = {"name": f"f-{kind}", "field": field, "type": kind}
    if definition is not None:
        container["filter"] = definition
    return container


def _top_n() -> dict[str, object]:
    """Return the five products with the most sales, as Power BI saves a Top N filter."""
    subquery = {
        "Version": 2,
        "From": [
            {"Name": "t", "Entity": "Product", "Type": 0},
            {"Name": "m", "Entity": "_Measures", "Type": 0},
        ],
        "Select": [{**_ref("t", "product_name"), "Name": "field"}],
        "OrderBy": [{"Direction": 2, "Expression": _ref("m", "Total amount", "Measure")}],
        "Top": 5,
    }
    definition = {
        "Version": 2,
        "From": [
            {"Name": "subquery", "Expression": {"Subquery": {"Query": subquery}}, "Type": 2},
            {"Name": "t", "Entity": "product", "Type": 0},
        ],
        "Where": [
            {
                "Condition": {
                    "In": {
                        "Expressions": [_ref("t", "product_name")],
                        "Table": {"SourceRef": {"Source": "subquery"}},
                    },
                },
            },
        ],
    }
    return _filter("TopN", column("product", "product_name"), definition)


def _chart() -> dict[str, object]:
    chart = visual(
        "chart",
        "clusteredColumnChart",
        roles={
            "Category": [column("product", "product_name")],
            "Y": [measure("_Measures", "Total amount")],
        },
    )
    body = as_dict(chart["visual"])
    body["query"] = {
        **as_dict(body["query"]),
        "sortDefinition": {
            "sort": [
                {"field": measure("_Measures", "Total amount"), "direction": "Descending"},
                {"field": column("product", "product_name"), "direction": "Ascending"},
            ],
        },
    }
    in_bikes = {
        "In": {
            "Expressions": [_ref("p", "product_name")],
            "Values": [[_literal("'Bikes'")], [_literal("'O''Neil'")]],
        },
    }
    not_test = {"Not": {"Expression": {"Contains": {"Left": _ref("s", "order_id"), "Right": _literal("'TEST'")}}}}
    at_least = {
        "Comparison": {"ComparisonKind": 2, "Left": _ref("s", "amount"), "Right": _literal("100L")},
    }
    chart["filterConfig"] = {
        "filters": [
            # A filter card with nothing picked narrows nothing.
            _filter("Categorical", column("sales", "order_id"), None),
            {
                **_filter(
                    "Categorical",
                    column("PRODUCT", "product_name"),
                    _definition({"p": "PRODUCT"}, in_bikes),
                ),
                "isHiddenInViewMode": True,
            },
            _filter(
                "Advanced",
                column("sales", "amount"),
                _definition({"s": "sales"}, {"And": {"Left": not_test, "Right": at_least}}),
            ),
            _top_n(),
        ],
    }
    return chart


def _parse(tmp_path: Path, data: bytes) -> dict[str, object]:
    path = tmp_path / "report.pbix"
    path.write_bytes(data)
    return parse_pbix(path, identity=_IDENTITY, model_reader=StubModelReader(model=sales_model()))


def _visual(result: dict[str, object], visual_id: str) -> dict[str, object]:
    for page in as_list(result["pages"]):
        for item in as_list(as_dict(page)["visuals"]):
            if as_dict(item)["visual_id"] == visual_id:
                return as_dict(item)
    message = f"no visual {visual_id}"
    raise AssertionError(message)


def _field(table: str, name: str, kind: str = "COLUMN") -> dict[str, object]:
    return {"table": table, "name": name, "kind": kind, "aggregation": None}


def test_visual_filters_keep_values_conditions_and_top_n(tmp_path: Path) -> None:
    """Each visual filter comes out as a condition tree on model fields."""
    pages = [PageSpec(page_id="p1", name="Overview", visuals=[_chart()])]
    filters = [as_dict(item) for item in as_list(_visual(_parse(tmp_path, build_pbix(pages)), "chart")["filters"])]
    expect(len(filters) == _NARROWING_FILTERS, f"the empty filter card is left out: {filters}")
    categorical, advanced, top_n = filters
    expect(
        categorical
        == {
            "scope": "VISUAL",
            "type": "CATEGORICAL",
            "field": _field("product", "product_name"),
            "condition": {
                "op": "IN",
                "fields": [_field("product", "product_name")],
                "values": [["Bikes"], ["O'Neil"]],
            },
            "hidden": True,
            "how_created": None,
        },
        f"categorical filter, tables spelled as the model: {categorical}",
    )
    expect(
        advanced["condition"]
        == {
            "op": "AND",
            "of": [
                {
                    "op": "NOT",
                    "of": {"op": "CONTAINS", "field": _field("sales", "order_id"), "value": "TEST"},
                },
                {"op": "GTE", "field": _field("sales", "amount"), "value": 100},
            ],
        },
        f"advanced filter: {advanced['condition']}",
    )
    expect(
        (top_n["type"], top_n["condition"])
        == (
            "TOP_N",
            {
                "op": "TOP_N",
                "fields": [_field("product", "product_name")],
                "count": 5,
                "direction": "TOP",
                "by": _field("_Measures", "Total amount", "MEASURE"),
            },
        ),
        f"Top N names the count, the direction and the measure it ranks by: {top_n}",
    )


def test_visual_sort_keeps_its_fields_in_order(tmp_path: Path) -> None:
    """The sort lists each field with its direction; a sort the user set is not default."""
    pages = [PageSpec(page_id="p1", name="Overview", visuals=[_chart(), visual("card", "card")])]
    result = _parse(tmp_path, build_pbix(pages))
    expect(
        _visual(result, "chart")["sort"]
        == {
            "fields": [
                {**_field("_Measures", "Total amount", "MEASURE"), "direction": "DESC"},
                {**_field("product", "product_name"), "direction": "ASC"},
            ],
            "is_default": False,
        },
        f"sort: {_visual(result, 'chart')['sort']}",
    )
    expect(_visual(result, "card")["sort"] is None, "a visual that sets no sort has none")
    expect(_visual(result, "card")["filters"] == [], "and no filters")


def test_report_page_and_slicer_filters(tmp_path: Path) -> None:
    """Report filters sit on the report, page filters on the page, a slicer's pick on the slicer."""
    last_30_days = {
        "Between": {
            "Expression": _ref("s", "order_date"),
            "LowerBound": {
                "DateSpan": {
                    "TimeUnit": 0,
                    "Expression": {"DateAdd": {"Amount": -30, "TimeUnit": 0, "Expression": {"Now": {}}}},
                },
            },
            "UpperBound": {"DateSpan": {"TimeUnit": 0, "Expression": {"Now": {}}}},
        },
    }
    before_2026 = {
        "Comparison": {
            "ComparisonKind": 3,
            "Left": _ref("s", "order_date"),
            "Right": _literal("datetime'2026-01-01T00:00:00'"),
        },
    }
    slicer = visual("slicer", "slicer", roles={"Values": [column("sales", "order_id")]})
    as_dict(slicer["visual"])["objects"] = {
        "general": [
            {
                "properties": {
                    "filter": {
                        "filter": _definition(
                            {"o": "sales"},
                            {
                                "In": {
                                    "Expressions": [_ref("o", "order_id")],
                                    "Values": [[_literal("'A-1'")]],
                                }
                            },
                        ),
                    },
                },
            },
        ],
    }
    page = PageSpec(
        page_id="p1",
        name="Overview",
        visuals=[slicer],
        filters=[_filter("Advanced", column("sales", "order_date"), _definition({"s": "sales"}, before_2026))],
    )
    data = build_pbix(
        [page],
        report_filters=[
            _filter(
                "RelativeDate",
                column("sales", "order_date"),
                _definition({"s": "sales"}, last_30_days),
            ),
        ],
    )
    result = _parse(tmp_path, data)

    report_filter = as_dict(as_list(result["filters"])[0])
    expect(
        (report_filter["scope"], report_filter["type"]) == ("REPORT", "RELATIVE_DATE"),
        f"report filter: {report_filter}",
    )
    expect(
        report_filter["condition"]
        == {
            "op": "BETWEEN",
            "field": _field("sales", "order_date"),
            "low": {
                "date_span": {
                    "unit": "DAY",
                    "of": {"date_add": {"amount": -30, "unit": "DAY", "of": {"now": True}}},
                },
            },
            "high": {"date_span": {"unit": "DAY", "of": {"now": True}}},
        },
        f"a relative date keeps its offset from now: {report_filter['condition']}",
    )
    page_filter = as_dict(as_list(as_dict(as_list(result["pages"])[0])["filters"])[0])
    expect(
        (page_filter["scope"], page_filter["condition"])
        == (
            "PAGE",
            {"op": "LT", "field": _field("sales", "order_date"), "value": "2026-01-01T00:00:00"},
        ),
        f"page filter: {page_filter}",
    )
    picked = as_list(_visual(result, "slicer")["filters"])
    expect(
        picked
        == [
            {
                "scope": "SLICER",
                "type": "SELECTION",
                "field": None,
                "condition": {
                    "op": "IN",
                    "fields": [_field("sales", "order_id")],
                    "values": [["A-1"]],
                },
                "hidden": False,
                "how_created": None,
            },
        ],
        f"the slicer's saved pick: {picked}",
    )


def test_unknown_conditions_and_literals_are_kept_not_dropped(tmp_path: Path) -> None:
    """A condition or literal the reader does not know stays visible to the caller."""
    values = [["null"], ["true"], ["24L"], ["2.5D"], ["3M"], ["1e999D"], ["raw"]]
    odd_values = {
        "In": {
            "Expressions": [_ref("s", "amount")],
            "Values": [[_literal(value) for value in row] for row in values],
        },
    }
    starts = {"StartsWith": {"Left": _ref("s", "order_id"), "Right": _ref("s", "product_id")}}
    others = [
        {"Exists": {"Expression": {"SourceRef": {"Source": "s"}}}},
        {"Comparison": {"ComparisonKind": 9, "Left": _ref("s", "amount"), "Right": _literal("1L")}},
        {"In": {"Expressions": [_ref("s", "amount")], "Table": {"SourceRef": {"Source": "q"}}}},
        {"VisualTopN": {"ItemCount": 3}},
    ]
    no_top = {"Name": "q", "Expression": {"Subquery": {"Query": {"From": [], "Select": []}}}}
    definition = _definition({"s": "sales"}, odd_values, starts, *others)
    definition["From"] = [*as_list(definition["From"]), no_top, {"Entity": "sales"}]
    pages = [
        PageSpec(
            page_id="p1",
            name="Overview",
            filters=[_filter("Advanced", column("sales", "amount"), definition)],
        ),
    ]
    page = as_dict(as_list(_parse(tmp_path, build_pbix(pages))["pages"])[0])
    conditions = as_list(as_dict(as_dict(as_list(page["filters"])[0])["condition"])["of"])
    literals, prefix, exists, comparison, outside, visual_top = map(as_dict, conditions)
    expect(
        literals["values"] == [[None], [True], [24], [2.5], [3.0], ["1e999D"], ["raw"]],
        f"typed literals decoded, a number past float range kept as text: {literals['values']}",
    )
    expect(
        prefix["value"] == {"field": _field("sales", "product_id")},
        f"a field compared with another field names it: {prefix}",
    )
    expect(
        [exists, comparison, outside]
        == [
            {"op": "OTHER", "kind": "Exists"},
            {"op": "OTHER", "kind": "Comparison"},
            {"op": "OTHER", "kind": "In"},
        ],
        f"an unknown condition is named, not dropped: {[exists, comparison, outside]}",
    )
    expect(visual_top == {"op": "VISUAL_TOP_N", "count": 3}, f"visual Top N: {visual_top}")


def test_a_drill_through_page_names_its_drilled_item(tmp_path: Path) -> None:
    """A drill-through page's saved item is marked, so it is not mistaken for a real filter."""
    drilled = {
        **_filter(
            "Categorical",
            column("sales", "order_id"),
            _definition(
                {"s": "sales"},
                {"In": {"Expressions": [_ref("s", "order_id")], "Values": [[_literal("'A-7'")]]}},
            ),
        ),
        "howCreated": "Drillthrough",
    }
    pages = [
        PageSpec(page_id="p1", name="Overview"),
        PageSpec(page_id="p2", name="Order details", drillthrough=True, filters=[drilled]),
    ]
    overview, details = map(as_dict, as_list(_parse(tmp_path, build_pbix(pages))["pages"]))
    expect(overview["drillthrough"] is False, "a normal page is not drill-through")
    expect(details["drillthrough"] is True, "pageBinding type Drillthrough")
    expect(
        as_dict(as_list(details["filters"])[0])["how_created"] == "DRILLTHROUGH",
        f"the drilled item is marked: {details['filters']}",
    )


def test_an_unsupported_report_has_no_filters(tmp_path: Path) -> None:
    """The payload keeps its shape when the report cannot be read."""
    result = _parse(tmp_path, build_legacy_pbix())
    expect(result["supported"] is False, "a layout without pages")
    expect(result["filters"] == [], "filters is an empty list")


def test_a_top_n_subquery_reference_survives_alias_resolution() -> None:
    """Table aliases are named by their table; the subquery a Top N keeps is not one of them."""
    (top_n,) = read_filter_config({"filters": [_top_n()]}, scope=FilterScope.PAGE)
    condition = as_dict(top_n["condition"])
    expect(
        (condition["op"], condition["count"]) == ("TOP_N", 5),
        f"a Top N of five, not an IN with no values: {condition}",
    )
    expect(
        condition["fields"] == [_field("product", "product_name")],
        f"the field resolves through its table alias: {condition}",
    )
