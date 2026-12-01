"""Unit tests for the PBIX parser: PBIR layout, DAX references, sources and the payload."""

from __future__ import annotations

import io
import time
import zipfile
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from central_reporting_agent.reports.pbir import (
    UNREADABLE_PBIX,
    ModelUnavailableError,
    ReportIdentity,
    dax,
    layout,
    parse_pbix,
)
from central_reporting_agent.reports.pbir.dax import (
    DaxReferences,
    ModelNames,
    find_references,
    resolve_measure_tables,
)
from central_reporting_agent.reports.pbir.model import (
    CalculationGroup,
    CalculationItem,
    ModelColumn,
    ParameterField,
)
from central_reporting_agent.reports.pbir.sources import (
    CSV_FILE,
    DATABRICKS,
    DATAFLOW,
    DATAVERSE,
    DERIVED,
    EXCEL_FILE,
    EXCEL_SHAREPOINT,
    FILE,
    GENERATED,
    INLINE,
    ODATA,
    OTHER_CONNECTOR,
    PARAMETER,
    SHAREPOINT_FILE,
    SHAREPOINT_LIST,
    SQL_SERVER,
    UNKNOWN,
    WEB,
    SourceInfo,
    SourceResolver,
    classify_source,
    resolve_source,
)

from .byop_helpers import (
    PageSpec,
    StubModelReader,
    aggregated,
    build_legacy_pbix,
    build_pbix,
    column,
    group,
    measure,
    sales_model,
    textbox,
    visual,
)
from .conftest import as_dict, as_list, expect

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_IDENTITY = ReportIdentity(file_name="Sales (3).pbix", upload_id="u-1", file_id="f-1")
_MAX_EXPRESSION = 2000
# Generous for a linear pass; the per-measure walk it replaced took minutes on this chain.
_LINEAR_BUDGET_SECONDS = 5.0
_MIN = 3


def _sales_pages() -> list[PageSpec]:
    overview = PageSpec(
        page_id="p1",
        name="Overview",
        visuals=[
            visual(
                "chart",
                "clusteredColumnChart",
                box=(24, 96, 600, 300),
                roles={
                    "Category": [column("product", "product_name")],
                    "Y": [measure("_Measures", "Amount per product")],
                },
                title="Amount by product",
            ),
            visual(
                "card",
                "card",
                roles={"Values": [aggregated(column("sales", "amount"), 0)]},
            ),
            visual("slicer", "advancedSlicerVisual", roles={"Values": [column("sales", "order_id")]}),
            visual("button", "actionButton"),
            visual("empty-card", "card"),
            textbox("title", "Sales review", "Second line"),
            group("g1", x=100, y=200),
            {**visual("inner", "tableEx", box=(10, 20, 50, 50)), "parentGroupName": "g1"},
        ],
    )
    overview.visuals[-1]["visual"] = {
        "visualType": "tableEx",
        "query": {
            "queryState": {
                "Values": {
                    "projections": [
                        {"field": measure("_Measures", "Total amount")},
                        {"field": measure("_Measures", "Brand colour")},
                    ],
                },
            },
        },
    }
    details = PageSpec(page_id="p2", name="Details", hidden=True, width=1920, height=1080)
    return [overview, details]


def _parse(tmp_path: Path, data: bytes, reader: StubModelReader) -> dict[str, object]:
    path = tmp_path / "report.pbix"
    path.write_bytes(data)
    return parse_pbix(path, identity=_IDENTITY, model_reader=reader)


def _visuals(result: dict[str, object]) -> dict[str, dict[str, object]]:
    return {
        str(as_dict(item)["visual_id"]): as_dict(item)
        for page in as_list(result["pages"])
        for item in as_list(as_dict(page)["visuals"])
    }


def _tables(result: dict[str, object]) -> dict[str, dict[str, object]]:
    return {str(as_dict(item)["name"]): as_dict(item) for item in as_list(result["tables"])}


def test_pages_follow_page_order_with_size_and_visibility(tmp_path: Path) -> None:
    """Pages come in `pageOrder`, with ordinal, hidden flag and pixel size."""
    data = build_pbix(_sales_pages(), page_order=["p2", "p1"])
    result = _parse(tmp_path, data, StubModelReader(model=sales_model()))
    pages = [as_dict(page) for page in as_list(result["pages"])]
    expect([page["page_id"] for page in pages] == ["p2", "p1"], "pageOrder should win")
    expect(pages[0]["ordinal"] == 0, "first page is ordinal 0")
    expect(pages[0]["hidden"] is True, "HiddenInViewMode means hidden")
    expect((pages[0]["width"], pages[0]["height"]) == (1920, 1080), "page size")
    expect(pages[1]["name"] == "Overview", "display name is the page name")


def test_visual_categories_follow_the_contract(tmp_path: Path) -> None:
    """Charts with fields are DATA; slicers FILTER; textboxes TEXT; the rest DECORATION."""
    result = _parse(tmp_path, build_pbix(_sales_pages()), StubModelReader(model=sales_model()))
    visuals = _visuals(result)
    categories = {name: item["category"] for name, item in visuals.items()}
    expect(categories["chart"] == "DATA", "a chart with fields is DATA")
    expect(categories["card"] == "DATA", "a card with fields is DATA")
    expect(categories["slicer"] == "FILTER", "slicers are FILTER")
    expect(categories["title"] == "TEXT", "textboxes are TEXT")
    expect(categories["button"] == "DECORATION", "buttons are DECORATION")
    expect(categories["empty-card"] == "DECORATION", "a card with no field is not data")
    expect(categories["g1"] == "DECORATION", "groups are DECORATION")
    fingerprint = as_dict(as_dict(result["report"])["fingerprint"])
    expect(fingerprint["data_visuals"] == _MIN, f"three DATA visuals, got {fingerprint}")


def test_visual_fields_title_text_and_position(tmp_path: Path) -> None:
    """Fields keep role, kind and aggregation; titles and textbox text are plain text."""
    visuals = _visuals(
        _parse(tmp_path, build_pbix(_sales_pages()), StubModelReader(model=sales_model())),
    )
    chart = visuals["chart"]
    expect(chart["title"] == "Amount by product", "the title literal is unquoted")
    expect(
        chart["position"] == {"x": 24, "y": 96, "w": 600, "h": 300, "z": 1000},
        f"position kept in pixels: {chart['position']}",
    )
    fields = [as_dict(item) for item in as_list(chart["fields"])]
    expect(
        fields[0]
        == {
            "table": "product",
            "name": "product_name",
            "kind": "COLUMN",
            "role": "Category",
            "aggregation": None,
            "label": None,
        },
        f"column field: {fields[0]}",
    )
    expect(fields[1]["kind"] == "MEASURE", "measure field")
    card_field = as_dict(as_list(visuals["card"]["fields"])[0])
    expect(card_field["aggregation"] == "SUM", "aggregation function 0 is SUM")
    expect(visuals["title"]["text"] == "Sales review\nSecond line", "one line per paragraph")
    expect(visuals["chart"]["text"] is None, "only textboxes carry text")


def test_grouped_visual_position_is_made_absolute(tmp_path: Path) -> None:
    """PBIR stores a grouped visual relative to its group; the payload is absolute."""
    pages = [
        PageSpec(
            page_id="p1",
            name="Page",
            visuals=[
                group("outer", x=100, y=200),
                group("inner", x=10, y=10, parent="outer"),
                {**visual("leaf", "card", box=(5, 6, 40, 30)), "parentGroupName": "inner"},
            ],
        ),
    ]
    visuals = _visuals(_parse(tmp_path, build_pbix(pages), StubModelReader(model=sales_model())))
    position = as_dict(visuals["leaf"]["position"])
    expect((position["x"], position["y"]) == (115, 216), f"offsets add up: {position}")
    expect(visuals["inner"]["title"] == "Group inner", "a group's display name is its title")


def test_hierarchy_level_and_date_variation_fields(tmp_path: Path) -> None:
    """A hierarchy level names its level; an auto date variation names its base column."""
    variation: dict[str, object] = {
        "Column": {
            "Expression": {
                "PropertyVariationSource": {
                    "Expression": {"SourceRef": {"Entity": "sales"}},
                    "Name": "Variation",
                    "Property": "order_date",
                },
            },
            "Property": "Year",
        },
    }
    level: dict[str, object] = {
        "HierarchyLevel": {
            "Expression": {
                "Hierarchy": {
                    "Expression": {"SourceRef": {"Entity": "product"}},
                    "Hierarchy": "Products",
                },
            },
            "Level": "product_name",
        },
    }
    pages = [
        PageSpec(
            page_id="p1",
            name="Page",
            visuals=[visual("line", "lineChart", roles={"Category": [variation, level]})],
        ),
    ]
    visuals = _visuals(_parse(tmp_path, build_pbix(pages), StubModelReader(model=sales_model())))
    fields = [as_dict(item) for item in as_list(visuals["line"]["fields"])]
    expect((fields[0]["table"], fields[0]["name"]) == ("sales", "order_date"), str(fields[0]))
    expect((fields[1]["table"], fields[1]["name"]) == ("product", "product_name"), str(fields[1]))


def test_measures_resolve_to_the_tables_their_dax_reads(tmp_path: Path) -> None:
    """A measure counts toward the tables its DAX (and nested measures) reference."""
    result = _parse(tmp_path, build_pbix(_sales_pages()), StubModelReader(model=sales_model()))
    measures = {str(as_dict(item)["name"]): as_dict(item) for item in as_list(result["measures"])}
    per_product = measures["Amount per product"]
    expect(
        per_product["tables_referenced"] == ["product", "sales"],
        f"[Total amount] brings sales: {per_product['tables_referenced']}",
    )
    expect(
        {"table": "product", "name": "product_id"} in as_list(per_product["columns_referenced"]),
        "the quoted table column is found",
    )
    expect(measures["Brand colour"]["tables_referenced"] == [], "strings and comments are skipped")
    expect(len(str(measures["Long"]["expression"])) == _MAX_EXPRESSION, "cut at 2,000 chars")

    tables = _tables(result)
    # chart: product (column) + sales, product (measure); card: sales; table: sales (measure)
    expect(tables["sales"]["visual_count"] == _MIN, f"sales: {tables['sales']}")
    expect(tables["product"]["visual_count"] == 1, f"product: {tables['product']}")
    expect(tables["_Measures"]["visual_count"] == 0, "a measures table holds no data")
    expect(tables["sales"]["pages"] == ["Overview"], "pages that use the table")


def test_table_kinds_sources_and_fingerprint(tmp_path: Path) -> None:
    """Kinds follow the model; auto date tables stay out of model_tables and relationships."""
    result = _parse(tmp_path, build_pbix(_sales_pages()), StubModelReader(model=sales_model()))
    tables = _tables(result)
    kinds = {name: table["kind"] for name, table in tables.items()}
    expect(
        kinds
        == {
            "sales": "TABLE",
            "product": "TABLE",
            "_Measures": "MEASURES_ONLY",
            "LocalDateTable_1": "AUTO_DATE",
            "Targets": "INLINE",
            "Summary": "CALCULATED",
        },
        f"kinds: {kinds}",
    )
    expect(
        tables["sales"]["source"]
        == {
            "type": DATABRICKS,
            "object": "cat.sch.sales_vw",
            "sources": [{"type": DATABRICKS, "object": "cat.sch.sales_vw"}],
        },
        f"sales follows Source = sales_view: {tables['sales']['source']}",
    )
    amount = as_dict(as_list(tables["sales"]["columns"])[1])
    expect(
        (amount["name"], amount["data_type"]) == ("amount", "number"),
        "pandas types become plain types",
    )
    report = as_dict(result["report"])
    expect(report["format"] == "PBIR", "PBIR format")
    expect(report["file_name"] == "Sales (3).pbix", "file name kept")
    expect(
        report["fingerprint"]
        == {
            "pages": 2,
            "visuals": 8,
            "data_visuals": 3,
            "model_tables": 5,
            "relationships": 1,
            "measures": 4,
        },
        f"fingerprint: {report['fingerprint']}",
    )
    expect(
        as_list(result["relationships"])
        == [
            {
                "from_table": "sales",
                "from_column": "product_id",
                "to_table": "product",
                "to_column": "product_id",
                "active": True,
                # The test model leaves cardinality and filter direction unset.
                "from_cardinality": None,
                "to_cardinality": None,
                "cross_filter": None,
                "security_filter": None,
            },
        ],
        "relationships to auto date tables are dropped",
    )


def test_a_legacy_layout_without_pages_is_unreadable_without_reading_the_model(
    tmp_path: Path,
) -> None:
    """A `Report/Layout` with no page answers UNREADABLE_PBIX and empty lists."""
    reader = StubModelReader(model=sales_model())
    result = _parse(tmp_path, build_legacy_pbix(), reader)
    expect(result["supported"] is False, "nothing to read")
    expect(result["reason"] == UNREADABLE_PBIX, f"reason: {result['reason']}")
    expect(result["pages"] == [], "no pages")
    expect(result["field_parameters"] == [], "no field parameters")
    expect(result["calculation_groups"] == [], "no calculation groups")
    expect(not reader.paths, "the slow model read is skipped")


def test_a_file_that_is_not_a_zip_is_unreadable(tmp_path: Path) -> None:
    """Bytes that are not a PBIX archive answer UNREADABLE_PBIX."""
    result = _parse(tmp_path, b"not a zip", StubModelReader(model=sales_model()))
    expect(result["reason"] == UNREADABLE_PBIX, f"reason: {result.get('reason')}")


def test_a_damaged_layout_member_is_unreadable(tmp_path: Path) -> None:
    """A member whose bytes do not match its CRC fails as it is read: UNREADABLE_PBIX."""
    data = bytearray(build_pbix(_sales_pages()))
    marker = data.find(b"pageOrder")
    data[marker : marker + 9] = b"XXXXXXXXX"
    result = _parse(tmp_path, bytes(data), StubModelReader(model=sales_model()))
    expect(result["reason"] == UNREADABLE_PBIX, f"reason: {result.get('reason')}")


def test_non_finite_and_huge_layout_numbers_become_zero(tmp_path: Path) -> None:
    """JSON allows NaN, Infinity and huge integers; none of them breaks the parse."""
    child = {**visual("c", "card", box=(1e308, 0, 10, 10)), "parentGroupName": "g"}
    odd = visual("odd", "card")
    odd["position"] = {"x": float("nan"), "y": float("inf"), "width": 10**400, "height": 5}
    page = PageSpec(page_id="p1", name="Odd", visuals=[group("g", x=1e308, y=0), child, odd])
    result = _parse(tmp_path, build_pbix([page]), StubModelReader(model=sales_model()))
    expect(result["supported"] is True, f"parsed: {result.get('reason')}")
    boxes = {
        item["visual_id"]: item["position"]
        for item in as_list(as_dict(as_list(result["pages"])[0])["visuals"])
        for item in [as_dict(item)]
    }
    expect(as_dict(boxes["odd"])["x"] == 0, f"NaN is zero: {boxes['odd']}")
    expect(as_dict(boxes["odd"])["w"] == 0, "a huge integer is zero")
    expect(as_dict(boxes["c"])["x"] == 0, "an offset past a float's range is zero")


def test_a_layout_past_the_total_budget_is_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Many small parts cannot add up past the layout budget."""
    monkeypatch.setattr(layout, "_MAX_LAYOUT_BYTES", 10)
    result = _parse(tmp_path, build_pbix(_sales_pages()), StubModelReader(model=sales_model()))
    expect(result["reason"] == UNREADABLE_PBIX, f"reason: {result.get('reason')}")


def test_a_layout_with_too_many_parts_is_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Many tiny parts under the byte budget are still refused before any is decoded."""
    monkeypatch.setattr(layout, "_MAX_LAYOUT_PARTS", 1)
    decoded: list[bytes] = []
    monkeypatch.setattr(layout, "decode_json", decoded.append)
    result = _parse(tmp_path, build_pbix(_sales_pages()), StubModelReader(model=sales_model()))
    expect(result["reason"] == UNREADABLE_PBIX, f"reason: {result.get('reason')}")
    expect(decoded == [], "no part is decoded once the count is over")


def _without(data: bytes, dropped: Callable[[str], bool]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(buffer, "w") as target:
        for item in source.infolist():
            if not dropped(item.filename):
                target.writestr(item, source.read(item))
    return buffer.getvalue()


@pytest.mark.parametrize(
    "dropped",
    [
        pytest.param(lambda name: "/pages/" in name, id="only-version-json"),
        pytest.param(lambda name: name.endswith("/pages.json"), id="no-page-manifest"),
        pytest.param(lambda name: name.endswith("/p1/page.json"), id="page-without-definition"),
    ],
)
def test_an_incomplete_report_definition_is_unreadable(tmp_path: Path, dropped: Callable[[str], bool]) -> None:
    """A page the manifest or its visuals name must be there; none silently disappears."""
    data = _without(build_pbix(_sales_pages()), dropped)
    result = _parse(tmp_path, data, StubModelReader(model=sales_model()))
    expect(result["supported"] is False, "unsupported")
    expect(result["reason"] == UNREADABLE_PBIX, f"reason: {result.get('reason')}")


_PROBLEMS = ["not json", "not an object", "huge number", "too deep", "past the stack", "too large"]


@pytest.mark.parametrize("problem", _PROBLEMS)
def test_a_rejected_layout_part_fails_the_parse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    """A page or visual part that cannot be read never leaves a silently incomplete layout."""
    data = build_pbix(_sales_pages())
    replacements = {
        "not json": b"\xff\xfe not json",
        "not an object": b"0",
        "huge number": b'{"x": ' + b"9" * 5000 + b"}",
        "too deep": b'{"x": ' + b"[" * 200 + b"]" * 200 + b"}",
        "past the stack": b'{"x": ' + b"[" * 100_000 + b"]" * 100_000 + b"}",
    }
    if problem in replacements:
        replacement = replacements[problem]
        buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(buffer, "w") as target:
            for item in source.infolist():
                raw = source.read(item)
                if item.filename.endswith("/visual.json"):
                    raw = replacement
                target.writestr(item, raw)
        data = buffer.getvalue()
    else:
        monkeypatch.setattr(layout, "_MAX_PART_BYTES", 10)
    result = _parse(tmp_path, data, StubModelReader(model=sales_model()))
    expect(result["supported"] is False, "unsupported")
    expect(result["reason"] == UNREADABLE_PBIX, f"reason: {result.get('reason')}")


def test_a_missing_model_is_reported(tmp_path: Path) -> None:
    """A thin report without its own model answers the reader's reason."""
    reader = StubModelReader(failure=ModelUnavailableError("NO_EMBEDDED_MODEL"))
    result = _parse(tmp_path, build_pbix(_sales_pages()), reader)
    expect(result["supported"] is False, "unsupported")
    expect(result["reason"] == "NO_EMBEDDED_MODEL", "the reader's reason is returned")


def test_dax_references_ignore_functions_strings_and_comments() -> None:
    """Only model names count; a function named like a table is not a table reference."""
    names = ModelNames.build(
        tables=["Date", "sales", "Sales Targets"],
        columns=[("sales", "amount"), ("Sales Targets", "target")],
        measures=["Total"],
    )
    found = find_references(
        "CALCULATE([Total], DATE(2024,1,1)) + 'Sales Targets'[target] /* sales[amount] */"
        ' + "sales" -- Date\n + COUNTROWS(Date) + sales[missing] + Sales[AMOUNT]',
        names,
    )
    expect(found.measures == ("Total",), f"measures: {found.measures}")
    expect(
        found.tables == ("Sales Targets", "Date", "sales"),
        f"tables: {found.tables}",
    )
    expect(
        found.columns == (("Sales Targets", "target"), ("sales", "amount")),
        f"columns resolve case-insensitively: {found.columns}",
    )


def test_measure_references_are_followed_without_looping() -> None:
    """Measures that reference each other still resolve."""
    names = ModelNames.build(tables=["t"], columns=[("t", "c")], measures=["A", "B"])
    direct = {
        "A": find_references("[B] + SUM(t[c])", names),
        "B": find_references("[A] * 2", names),
    }
    resolved = resolve_measure_tables(direct)
    expect(resolved["A"].tables == ("t",), "A reads t")
    expect(resolved["B"].tables == ("t",), "B reaches t through A")


def test_a_long_measure_chain_resolves_in_linear_time() -> None:
    """Each measure is folded once, so a 50,000-measure chain is not walked per measure."""
    count = 50_000
    direct = {
        f"m{i}": DaxReferences(tables=("t",), measures=(f"m{i + 1}",) if i + 1 < count else ()) for i in range(count)
    }
    started = time.perf_counter()
    resolved = resolve_measure_tables(direct)
    expect(resolved["m0"].tables == ("t",), "the head of the chain reads t")
    expect(time.perf_counter() - started < _LINEAR_BUDGET_SECONDS, "resolved in linear time")


def test_measure_resolution_stops_growing_past_its_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Past the budget a measure keeps its own references, so a crafted model cannot run forever."""
    monkeypatch.setattr(dax, "_MAX_RESOLVED_REFERENCES", 3)
    direct = {
        "top": DaxReferences(tables=("a",), measures=("middle",)),
        "middle": DaxReferences(tables=("b",), measures=("leaf",)),
        "leaf": DaxReferences(tables=("c", "d", "e")),
    }
    resolved = resolve_measure_tables(direct)
    expect(resolved["leaf"].tables == ("c", "d", "e"), "a leaf keeps its own tables")
    expect(resolved["top"].tables == ("a",), f"folding stopped at the budget: {resolved['top']}")


@pytest.mark.parametrize(
    ("expression", "expected_type", "expected_object"),
    [
        ('Sql.Database("srv", "db")', SQL_SERVER, "srv/db"),
        (
            'Excel.Workbook(Web.Contents("https://x.sharepoint.com/a/Exp%20list.xlsx")){[Item="Exp",Kind="Table"]}',
            EXCEL_SHAREPOINT,
            "Exp list.xlsx | Exp",
        ),
        ('SharePoint.Tables("https://x/sites/a/"){[Id="L1"]}', SHAREPOINT_LIST, "L1"),
        ('SharePoint.Files("https://x.sharepoint.com/sites/a/")', SHAREPOINT_FILE, "a"),
        ('Excel.Workbook(File.Contents("/d/b.xlsx"))', EXCEL_FILE, "b.xlsx"),
        ('Csv.Document(File.Contents("/d/c.csv"))', CSV_FILE, "c.csv"),
        ('OData.Feed("https://svc/odata/Items")', ODATA, "Items"),
        (
            'Csv.Document(Web.Contents("https://acct.blob/c/sales.csv?sv=1&sig=placeholder#p"))',
            CSV_FILE,
            "sales.csv",
        ),
        ('OData.Feed("https://svc/odata/Items?access_token=placeholder")', ODATA, "Items"),
        ('Csv.Document(File.Contents("C:\\data\\q1%20sales.csv"))', CSV_FILE, "q1 sales.csv"),
        ("Table.FromRows(Json.Document(...))", INLINE, ""),
        ("Table.Combine({a, b})", DERIVED, ""),
        ("#date(2024, 1, 1)", UNKNOWN, ""),
        ('Databricks.Query("h", "/sql/1")', DATABRICKS, "(native query)"),
        (
            'CommonDataService.Database("org.crm.dynamics.com"){[Schema="dbo",Item="acct"]}',
            DATAVERSE,
            "acct",
        ),
        (
            'PowerPlatform.Dataflows(null){[dataflowName="Sales"]}[Data]{[entity="Orders"]}',
            DATAFLOW,
            "Sales | Orders",
        ),
        ('Json.Document(Web.Contents("https://api/x/items?key=placeholder"))', WEB, "items"),
        ('Json.Document(File.Contents("C:\\d\\cfg.json"))', FILE, "cfg.json"),
        ('Oracle.Database("srv"){[Schema="S",Item="T"]}', OTHER_CONNECTOR, "Oracle.Database"),
        ('"PROD" meta [IsParameterQuery=true, Type="Text"]', PARAMETER, ""),
        ("let d = List.Dates(#date(2024,1,1), 3, #duration(1,0,0,0)) in d", GENERATED, ""),
        ("#table(1, {{DateTime.LocalNow()}})", GENERATED, ""),
    ],
)
def test_classify_source(expression: str, expected_type: str, expected_object: str) -> None:
    """Each connector family is recognised with the object it names, never a URL's query."""
    info = classify_source(expression)
    expect(info.type == expected_type, f"{expression!r}: {info}")
    expect(info.object == expected_object, f"{expression!r}: {info}")


def test_a_table_reads_the_sources_of_every_query_it_names() -> None:
    """References count anywhere in the query and in any Desktop language, not only `Source`."""
    view = 'Databricks.Catalogs("h"){[Name="c",Kind="Database"]}{[Name="s",Kind="Schema"]}'
    queries = {
        "orders_vw": f'{view}{{[Name="orders",Kind="View"]}}[Data]',
        "lines_vw": f'{view}{{[Name="lines",Kind="View"]}}[Data]',
        # German Desktop names the first step Quelle.
        "orders": 'let Quelle = orders_vw, #"Gefilterte Zeilen" = Quelle in #"Gefilterte Zeilen"',
        "both": 'let J = Table.NestedJoin(orders, {"id"}, #"lines_vw", {"id"}, "l") in J',
        "grouped": "let G = Table.Group(orders_vw, {}, {}) in G",
        # A string, a comment and a [field] that name a query are not references.
        "quiet": 'let t = Table.SelectRows(x, each [orders_vw] = "lines_vw") // lines_vw\nin t',
        # A step of the query's own shadows the query of that name.
        "shadow": "let orders_vw = #table(1, {{1}}) in orders_vw",
        "dates": "let d = List.Dates(#date(2024,1,1), Days, #duration(1,0,0,0)) in d",
        "Days": "3 meta [IsParameterQuery=true]",
        "role_play": "let Source = dates in Source",
        # Its own connector, then a merge with another query's rows.
        "orders_with_lines": (
            f'let S = {view}{{[Name="orders",Kind="View"]}}[Data], '
            'J = Table.NestedJoin(S, {"id"}, lines_vw, {"id"}, "l") in J'
        ),
        "Kept": "let Source = Table.Combine({gone}) in Source",
    }
    resolver = SourceResolver(queries)
    orders = SourceInfo(DATABRICKS, "c.s.orders")
    lines = SourceInfo(DATABRICKS, "c.s.lines")
    expect(resolver.resolve("orders") == replace(orders, sources=(orders,)), "followed past Quelle")
    expect(
        resolver.resolve("grouped") == replace(orders, sources=(orders,)),
        "a reference inside a call",
    )
    both = resolver.resolve("both")
    expect(
        (both.type, both.object, both.sources) == (DERIVED, "orders, lines_vw", (orders, lines)),
        f"several sources are each listed: {both}",
    )
    merged = resolver.resolve("orders_with_lines")
    expect(
        (merged.type, merged.sources) == (DERIVED, (orders, lines)),
        f"its own source and the merged query's: {merged}",
    )
    expect(resolver.references("quiet") == (), "strings, comments and fields are no references")
    expect(resolver.resolve("shadow").type == GENERATED, "its own step, not the query")
    expect(resolver.resolve("role_play").type == GENERATED, "a copy of a generated date table")
    expect(resolver.resolve("Days").type == PARAMETER, "a parameter")
    expect(resolver.resolve("Kept").type == DERIVED, "a combine of nothing known stays derived")
    payload = both.to_dict()
    expect(
        payload["sources"]
        == [
            {"type": DATABRICKS, "object": "c.s.orders"},
            {"type": DATABRICKS, "object": "c.s.lines"},
        ],
        f"the payload lists them: {payload}",
    )


def test_resolve_source_names_the_query_it_cannot_follow() -> None:
    """A reference to a query with no connector stays derived, naming that query."""
    queries = {"copy": "let\n    Source = base\nin\n    Source", "base": "#date(2024,1,1)"}
    info = resolve_source("copy", queries)
    expect((info.type, info.object) == (DERIVED, "base"), str(info))
    expect(resolve_source("absent", queries).type == UNKNOWN, "no query, no source")


def test_field_parameters_and_calculation_groups_are_their_own_kinds(tmp_path: Path) -> None:
    """Neither is a table of data: each gets its kind, and a parameter counts what it shows."""
    base = sales_model()
    model = replace(
        base,
        tables=(*base.tables, "Pick", "Time"),
        columns=(
            *base.columns,
            ModelColumn("Pick", "Pick", "string"),
            ModelColumn("Time", "Name", "string"),
        ),
        calculated_tables=base.calculated_tables | {"Pick"},
        field_parameters={
            "Pick": (
                ParameterField("Amount", "sales", "amount", 0),
                ParameterField("Per product", "", "Amount per product", 1),
                ParameterField("Gone", "sales", "old_column", 2),
            ),
        },
        calculation_groups=(
            CalculationGroup(
                "Time",
                5,
                (
                    CalculationItem(
                        "YTD",
                        "CALCULATE(SELECTEDMEASURE(), DATESYTD(sales[order_date]))",
                        0,
                        '"0.0"',
                    ),
                ),
            ),
        ),
    )
    page = PageSpec(
        page_id="p1",
        name="Overview",
        visuals=[
            visual("switch", "clusteredColumnChart", roles={"Category": [column("Pick", "Pick")]}),
            visual(
                "ytd",
                "tableEx",
                roles={"Values": [column("Time", "Name"), measure("_Measures", "Total amount")]},
            ),
        ],
    )
    result = _parse(tmp_path, build_pbix([page]), StubModelReader(model=model))
    tables = _tables(result)
    expect(tables["Pick"]["kind"] == "FIELD_PARAMETER", f"Pick: {tables['Pick']['kind']}")
    expect(tables["Time"]["kind"] == "CALCULATION_GROUP", f"Time: {tables['Time']['kind']}")
    expect(
        as_dict(tables["Time"]["source"])["type"] == "Calculated (DAX)",
        "a calculation group is written in DAX",
    )
    # The parameter's visual reads sales (amount) and, through the measure, product;
    # the calculation group's visual reads sales through its measure.
    counts = {name: tables[name]["visual_count"] for name in ("sales", "product", "Pick", "Time")}
    expect(
        counts == {"sales": 2, "product": 1, "Pick": 0, "Time": 0},
        f"visual counts: {counts}",
    )
    for no_data in ("Pick", "Time"):
        expect(tables[no_data]["pages"] == [], f"{no_data} is never a chart table")
    expect(
        as_list(result["field_parameters"])
        == [
            {
                "table": "Pick",
                "fields": [
                    {
                        "label": "Amount",
                        "table": "sales",
                        "name": "amount",
                        "kind": "COLUMN",
                        "ordinal": 0,
                    },
                    {
                        "label": "Per product",
                        "table": "_Measures",
                        "name": "Amount per product",
                        "kind": "MEASURE",
                        "ordinal": 1,
                    },
                    # A field the model no longer has is kept, with no kind.
                    {
                        "label": "Gone",
                        "table": "sales",
                        "name": "old_column",
                        "kind": None,
                        "ordinal": 2,
                    },
                ],
            },
        ],
        f"field parameters: {result['field_parameters']}",
    )
    expect(
        as_list(result["calculation_groups"])
        == [
            {
                "table": "Time",
                "precedence": 5,
                "items": [
                    {
                        "name": "YTD",
                        "ordinal": 0,
                        "expression": "CALCULATE(SELECTEDMEASURE(), DATESYTD(sales[order_date]))",
                        "format_string_expression": '"0.0"',
                        "tables_referenced": ["sales"],
                        "columns_referenced": [{"table": "sales", "name": "order_date"}],
                    },
                ],
            },
        ],
        f"calculation groups: {result['calculation_groups']}",
    )


def test_a_calculation_group_visual_counts_the_tables_its_items_read(tmp_path: Path) -> None:
    """An item's DAX can read a table the visual's own fields do not: that table counts."""
    base = sales_model()
    model = replace(
        base,
        tables=(*base.tables, "Scale"),
        columns=(*base.columns, ModelColumn("Scale", "Name", "string")),
        calculation_groups=(
            CalculationGroup(
                "Scale",
                1,
                (
                    CalculationItem("As is", "SELECTEDMEASURE()", 0),
                    CalculationItem(
                        "Per product",
                        "DIVIDE(SELECTEDMEASURE(), DISTINCTCOUNT('product'[product_id]))",
                        1,
                    ),
                ),
            ),
        ),
    )
    page = PageSpec(
        page_id="p1",
        name="Overview",
        visuals=[
            visual(
                "scaled",
                "tableEx",
                roles={"Values": [column("Scale", "Name"), measure("_Measures", "Total amount")]},
            ),
        ],
    )
    tables = _tables(_parse(tmp_path, build_pbix([page]), StubModelReader(model=model)))
    counts = {name: tables[name]["visual_count"] for name in ("sales", "product", "Scale")}
    # sales through the measure, product only through the item, never the group's own table.
    expect(counts == {"sales": 1, "product": 1, "Scale": 0}, f"visual counts: {counts}")
    expect(tables["product"]["pages"] == ["Overview"], "the item's table is a chart table")
