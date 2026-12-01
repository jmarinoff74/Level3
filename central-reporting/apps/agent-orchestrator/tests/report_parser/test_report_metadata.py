"""Unit tests for model properties, hierarchies, roles, page types, bookmarks, custom visuals."""

from __future__ import annotations

import io
import zipfile
from dataclasses import replace
from typing import TYPE_CHECKING

from central_reporting_agent.reports.pbir import (
    ModelUnavailableError,
    ReportIdentity,
    parse_pbix,
)
from central_reporting_agent.reports.pbir.bookmarks import parse_bookmarks
from central_reporting_agent.reports.pbir.dax import ModelNames, find_references
from central_reporting_agent.reports.pbir.layout import looks_custom
from central_reporting_agent.reports.pbir.model import (
    CalculationGroup,
    CalculationItem,
    HierarchyLevel,
    MetadataModelReader,
    ModelColumn,
    ModelHierarchy,
    ModelTable,
    SecurityRole,
    TableFilter,
)

from .byop_helpers import (
    PageSpec,
    StubModelReader,
    build_pbix,
    column,
    measure,
    sales_model,
    visual,
)
from .conftest import as_dict, as_list, expect
from .datamodel_helpers import (
    backup,
    metadata_database,
    metadata_database_with_properties,
    xpress9_single,
)

if TYPE_CHECKING:
    from pathlib import Path

    from central_reporting_agent.reports.pbir.model import SemanticModel

_IDENTITY = ReportIdentity(file_name="Sales.pbix", upload_id="u-1", file_id="f-1")
_LIMIT = 64 * 1024 * 1024
_BOOKMARKS = "Report/definition/bookmarks"


def _read_model(tmp_path: Path, database: bytes) -> SemanticModel:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("DataModel", xpress9_single(backup({"metadata.sqlitedb": database})))
    path = tmp_path / "model.pbix"
    path.write_bytes(buffer.getvalue())
    return MetadataModelReader(max_model_bytes=_LIMIT).read(path)


def _parse(tmp_path: Path, data: bytes, model: SemanticModel) -> dict[str, object]:
    path = tmp_path / "report.pbix"
    path.write_bytes(data)
    return parse_pbix(path, identity=_IDENTITY, model_reader=StubModelReader(model))


def _filter(table: str, name: str, value: str) -> dict[str, object]:
    """Return a captured categorical filter, which a bookmark keys by `expression`."""
    return {
        "name": f"f-{name}",
        "type": "Categorical",
        "expression": {
            "Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": name},
        },
        "filter": {
            "Version": 2,
            "From": [{"Name": "s", "Entity": table, "Type": 0}],
            "Where": [
                {
                    "Condition": {
                        "In": {
                            "Expressions": [
                                {
                                    "Column": {
                                        "Expression": {"SourceRef": {"Source": "s"}},
                                        "Property": name,
                                    },
                                },
                            ],
                            "Values": [[{"Literal": {"Value": f"'{value}'"}}]],
                        },
                    },
                },
            ],
        },
        "howCreated": 1,
    }


def test_column_measure_table_and_relationship_properties_are_read(tmp_path: Path) -> None:
    """Every property a recent Desktop writes comes through, with enum codes named."""
    model = _read_model(tmp_path, metadata_database_with_properties())
    columns = {(c.table, c.name): c for c in model.columns}
    expect(
        columns["sales", "amount"]
        == ModelColumn(
            "sales",
            "amount",
            "decimal.Decimal",
            kind="DATA",
            hidden=True,
            description="Net",
            display_folder="Money",
            format_string="#,0.00",
            summarize_by="SUM",
            source_column="amt",
        ),
        f"amount: {columns['sales', 'amount']}",
    )
    region = columns["sales", "region"]
    expect(
        (region.kind, region.expression, region.sort_by, region.data_category, region.source_column)
        == ("CALCULATED", "UPPER([amount])", "amount", "Country", ""),
        f"a calculated column keeps its DAX and sort-by column, not a source column: {region}",
    )
    expect(columns["Calc", "value"].kind == "CALCULATED_TABLE", "a calculated table's column")
    total = next(m for m in model.measures if m.name == "Total")
    expect(
        (total.hidden, total.description, total.display_folder, total.format_string)
        == (True, "All sales", "KPIs", "0"),
        f"measure properties: {total}",
    )
    expect(
        total.format_string_expression == '"#,0" & " units"',
        f"a dynamic format string is read: {total}",
    )
    expect(
        model.table_details["sales"]
        == ModelTable("sales", hidden=True, description="Order lines", data_category="Time"),
        f"table properties: {model.table_details['sales']}",
    )
    expect(
        model.table_details["Calc"].expression == "ROW(1)",
        f"a calculated table keeps its DAX: {model.table_details['Calc']}",
    )
    first = next(r for r in model.relationships if r.from_column == "amount")
    expect(
        (first.from_cardinality, first.to_cardinality, first.cross_filter, first.security_filter)
        == ("MANY", "ONE", "BOTH", "SINGLE"),
        f"relationship codes: {first}",
    )


def test_hierarchies_order_their_levels_and_leave_out_auto_date_tables(tmp_path: Path) -> None:
    """An auto date table's Date Hierarchy is Power BI's, like its relationships."""
    model = _read_model(tmp_path, metadata_database_with_properties())
    expect(
        model.hierarchies
        == (
            ModelHierarchy(
                "sales",
                "Geography",
                description="Where",
                display_folder="Places",
                levels=(
                    HierarchyLevel("Region", "region", 0),
                    HierarchyLevel("Amount", "amount", 1),
                ),
            ),
        ),
        f"hierarchies: {model.hierarchies}",
    )


def test_roles_keep_their_row_filters_only(tmp_path: Path) -> None:
    """A permission without a filter only hides a table, so it is not a row filter."""
    model = _read_model(tmp_path, metadata_database_with_properties())
    expect(
        model.roles
        == (
            SecurityRole(
                "EMEA",
                "Europe only",
                "READ",
                (TableFilter("sales", '[region] = "EMEA"'),),
            ),
            SecurityRole("Everyone", permission="READ"),
        ),
        f"roles: {model.roles}",
    )


def test_an_older_schema_leaves_the_properties_unset(tmp_path: Path) -> None:
    """A schema without these columns or tables still reads; what it lacks stays empty."""
    model = _read_model(tmp_path, metadata_database())
    amount = next(c for c in model.columns if c.name == "amount")
    expect(amount == ModelColumn("sales", "amount", "decimal.Decimal"), f"amount: {amount}")
    relationship = model.relationships[0]
    expect(
        (relationship.from_cardinality, relationship.cross_filter) == ("", ""),
        f"no codes: {relationship}",
    )
    expect(model.hierarchies == () and model.roles == (), "no hierarchies or roles")
    expect(model.table_details["sales"] == ModelTable("sales"), "no table properties")


def test_a_calculated_columns_bare_name_is_its_own_tables_column() -> None:
    """Inside a calculated column `[amount]` is the row's column, unless a measure has the name."""
    names = ModelNames.build(
        tables=("sales", "product"),
        columns=(("sales", "amount"), ("product", "amount"), ("sales", "Total")),
        measures=("Total",),
    )
    found = find_references("[amount] * 2 + [Total]", names, own_table="sales")
    expect(
        found.columns == (("sales", "amount"), ("sales", "Total")) and found.measures == (),
        f"own table first: {found}",
    )
    measure = find_references("[amount] + [Total]", names)
    expect(measure.columns == () and measure.measures == ("Total",), f"a measure: {measure}")


def test_the_payload_carries_the_model_properties(tmp_path: Path) -> None:
    """Columns, calculated tables, roles and hierarchies are listed with what their DAX reads."""
    base = sales_model()
    model = replace(
        base,
        columns=(
            *base.columns,
            ModelColumn(
                "sales",
                "net",
                "Float64",
                kind="CALCULATED",
                expression="[amount] - RELATED(product[product_name])",
                format_string="0.0",
            ),
        ),
        table_details={
            "Summary": ModelTable("Summary", expression="SUMMARIZE(sales, sales[product_id])"),
            "product": ModelTable("product", hidden=True, description="Catalog"),
        },
        hierarchies=(ModelHierarchy("sales", "When", levels=(HierarchyLevel("Day", "order_date", 0),)),),
        roles=(
            SecurityRole(
                "EU",
                table_filters=(TableFilter("sales", '[order_id] <> "" && [Total amount] > 0'),),
            ),
        ),
    )
    page = PageSpec(page_id="p1", name="Overview")
    result = _parse(tmp_path, build_pbix([page]), model)
    tables = {str(as_dict(t)["name"]): as_dict(t) for t in as_list(result["tables"])}
    net = next(as_dict(c) for c in as_list(tables["sales"]["columns"]) if as_dict(c)["name"] == "net")
    expect(
        (net["kind"], net["format_string"], net["tables_referenced"], net["hidden"])
        == ("CALCULATED", "0.0", ["sales", "product"], False),
        f"a calculated column lists the tables it reads: {net}",
    )
    expect(
        net["columns_referenced"]
        == [{"table": "sales", "name": "amount"}, {"table": "product", "name": "product_name"}],
        f"and its columns: {net['columns_referenced']}",
    )
    summary = tables["Summary"]
    expect(
        (summary["expression"], summary["tables_referenced"]) == ("SUMMARIZE(sales, sales[product_id])", ["sales"]),
        f"a calculated table names where its rows come from: {summary}",
    )
    expect(
        (tables["product"]["hidden"], tables["product"]["description"]) == (True, "Catalog"),
        "table properties",
    )
    expect(tables["sales"]["expression"] is None, "a loaded table has no DAX")
    role = as_dict(as_list(result["roles"])[0])
    role_filter = as_dict(as_list(role["table_filters"])[0])
    expect(
        role_filter["tables_referenced"] == ["sales"],
        f"a role filter reads through the measures it calls: {role_filter}",
    )
    expect(
        {"table": "sales", "name": "order_id"} in as_list(role_filter["columns_referenced"]),
        f"a bare [column] is the filtered table's: {role_filter['columns_referenced']}",
    )
    expect(
        result["hierarchies"]
        == [
            {
                "table": "sales",
                "name": "When",
                "hidden": False,
                "description": None,
                "display_folder": None,
                "levels": [{"name": "Day", "column": "order_date", "ordinal": 0}],
            },
        ],
        f"hierarchies: {result['hierarchies']}",
    )


def test_a_field_renamed_in_a_visual_keeps_its_label(tmp_path: Path) -> None:
    """The model field stays the field; the name the visual shows is its label."""
    chart = visual(
        "chart",
        "clusteredColumnChart",
        roles={"Category": [column("sales", "order_id")], "Y": [column("sales", "amount")]},
    )
    query_state = as_dict(as_dict(as_dict(chart["visual"])["query"])["queryState"])
    projection = as_dict(as_list(as_dict(query_state["Category"])["projections"])[0])
    projection["displayName"] = "  Order  "
    page = PageSpec(page_id="p1", name="Overview", visuals=[chart])
    result = _parse(tmp_path, build_pbix([page]), sales_model())
    fields = as_list(as_dict(as_list(as_dict(as_list(result["pages"])[0])["visuals"])[0])["fields"])
    labels = [(as_dict(f)["name"], as_dict(f)["label"]) for f in fields]
    expect(labels == [("order_id", "Order"), ("amount", None)], f"labels: {labels}")


def test_a_title_built_by_a_measure_names_that_measure(tmp_path: Path) -> None:
    """A typed title is the title; a title bound to a measure names the measure instead."""
    built = visual("built", "tableEx", roles={"Values": [column("sales", "order_id")]})
    as_dict(built["visual"])["visualContainerObjects"] = {
        "title": [{"properties": {"text": {"expr": measure("_MEASURES", "Total amount")}}}],
    }
    typed = visual("typed", "card", roles={"Values": [column("sales", "amount")]}, title="Sales")
    page = PageSpec(page_id="p1", name="Overview", visuals=[built, typed])
    result = _parse(tmp_path, build_pbix([page]), sales_model())
    found = {
        str(as_dict(v)["visual_id"]): (as_dict(v)["title"], as_dict(v)["title_field"])
        for v in as_list(as_dict(as_list(result["pages"])[0])["visuals"])
    }
    expect(
        found
        == {
            "built": (None, {"table": "_Measures", "name": "Total amount", "kind": "MEASURE"}),
            "typed": ("Sales", None),
        },
        f"titles: {found}",
    )


def test_a_hierarchy_level_is_named_by_the_column_it_shows(tmp_path: Path) -> None:
    """An auto date level shows its date column; an author's level the column it was built on."""

    def level(hierarchy: dict[str, object], name: str) -> dict[str, object]:
        return {
            "HierarchyLevel": {
                "Expression": {"Hierarchy": {"Expression": hierarchy, "Hierarchy": "H"}},
                "Level": name,
            },
        }

    dated: dict[str, object] = {
        "PropertyVariationSource": {
            "Expression": {"SourceRef": {"Entity": "sales"}},
            "Name": "Variation",
            "Property": "order_date",
        },
    }
    own: dict[str, object] = {"SourceRef": {"Entity": "product"}}
    model = replace(
        sales_model(),
        hierarchies=(
            ModelHierarchy(
                "product",
                "Catalog",
                levels=(HierarchyLevel("Product", "product_name", 0),),
            ),
        ),
    )
    roles = {"Category": [level(dated, "Year"), level(own, "Product")]}
    page = PageSpec(page_id="p1", name="Overview", visuals=[visual("line", "lineChart", roles=roles)])
    result = _parse(tmp_path, build_pbix([page]), model)
    line = as_dict(as_list(as_dict(as_list(result["pages"])[0])["visuals"])[0])
    names = [(as_dict(f)["table"], as_dict(f)["name"]) for f in as_list(line["fields"])]
    expect(
        names == [("sales", "order_date"), ("product", "product_name")],
        f"the columns, not the level names: {names}",
    )


def test_a_calculation_item_lists_what_its_measures_and_format_string_read(
    tmp_path: Path,
) -> None:
    """An item's tables come through the measures it calls and its dynamic format string."""
    item = CalculationItem(
        "Bikes",
        'CALCULATE([Total amount], product[product_name] = "Bike")',
        0,
        'SELECTEDVALUE(Targets[target], "0")',
    )
    model = replace(sales_model(), calculation_groups=(CalculationGroup("Time", 1, (item,)),))
    result = _parse(tmp_path, build_pbix([PageSpec(page_id="p1", name="Overview")]), model)
    found = as_dict(as_list(as_dict(as_list(result["calculation_groups"])[0])["items"])[0])
    expect(
        found["tables_referenced"] == ["product", "sales", "Targets"],
        f"its own, its measure's and its format string's tables: {found['tables_referenced']}",
    )
    expect(
        {"table": "Targets", "name": "target"} in as_list(found["columns_referenced"]),
        f"and their columns: {found['columns_referenced']}",
    )


def test_page_types_and_drillthrough_fields(tmp_path: Path) -> None:
    """The page part's type wins; a binding alone still marks a drill-through or tooltip page."""
    target = {"Column": {"Expression": {"SourceRef": {"Entity": "SALES"}}, "Property": "order_id"}}
    pages = [
        PageSpec(
            page_id="details",
            name="Details",
            binding={
                "name": "b",
                "type": "Drillthrough",
                "parameters": [
                    {"name": "x", "fieldExpr": target},
                    {"name": "y", "fieldExpr": target},
                ],
            },
        ),
        PageSpec(page_id="tip", name="Tip", page_type="Tooltip"),
        PageSpec(page_id="plain", name="Plain", binding={"name": "c", "type": "Default"}),
    ]
    result = _parse(tmp_path, build_pbix(pages), sales_model())
    by_id = {str(as_dict(p)["page_id"]): as_dict(p) for p in as_list(result["pages"])}
    expect(
        by_id["details"]["drillthrough_fields"] == [{"table": "sales", "name": "order_id", "kind": "COLUMN"}],
        f"each field once, spelled as the model spells it: {by_id['details']}",
    )
    expect(
        [by_id[p]["type"] for p in ("details", "tip", "plain")] == ["DRILLTHROUGH", "TOOLTIP", "DEFAULT"],
        "page types",
    )


def test_bookmarks_follow_the_pane_and_restore_only_what_they_capture(tmp_path: Path) -> None:
    """Groups and order come from bookmarks.json; suppressed state is not reported as applied."""
    parts: dict[str, object] = {
        f"{_BOOKMARKS}/bookmarks.json": {
            "items": [
                {"name": "g1", "displayName": "Views", "children": ["b2", "b1"]},
                {"name": "b3"},
            ],
        },
        f"{_BOOKMARKS}/b1.bookmark.json": {
            "name": "b1",
            "displayName": "Everything",
            "explorationState": {
                "activeSection": "p1",
                "filters": {"byExpr": [_filter("sales", "order_id", "A")]},
                "sections": {
                    "p1": {
                        "filters": {"byName": {"f": _filter("product", "product_name", "B")}},
                        "visualContainers": {
                            "chart": {
                                "singleVisual": {"display": {"mode": "hidden"}},
                                "filters": {"byExpr": [_filter("sales", "amount", "1")]},
                            },
                            "pick": {
                                "singleVisual": {
                                    "objects": {
                                        "merge": {
                                            "general": [
                                                {
                                                    "properties": {
                                                        "filter": {
                                                            "filter": _filter("sales", "x", "C")["filter"],
                                                        },
                                                    },
                                                },
                                            ],
                                        },
                                    },
                                },
                            },
                            "box": {"singleVisualGroup": {"isHidden": True}},
                        },
                    },
                },
            },
            "options": {},
        },
        f"{_BOOKMARKS}/b2.bookmark.json": {
            "name": "b2",
            "displayName": "Only the chart",
            "explorationState": {
                "activeSection": "p1",
                "sections": {
                    "p1": {
                        "filters": {"byExpr": [_filter("sales", "order_id", "A")]},
                        "visualContainers": {
                            "chart": {"singleVisual": {"display": {"mode": "hidden"}}},
                            "other": {"singleVisual": {"display": {"mode": "hidden"}}},
                        },
                    },
                },
            },
            "options": {
                "applyOnlyToTargetVisuals": True,
                "targetVisualNames": ["chart"],
                "suppressData": True,
                "suppressActiveSection": True,
            },
        },
        f"{_BOOKMARKS}/b3.bookmark.json": {"name": "b3", "options": {"suppressDisplay": True}},
        f"{_BOOKMARKS}/b0.bookmark.json": {"name": "b0", "displayName": "Unlisted"},
    }
    page = PageSpec(page_id="p1", name="Overview")
    result = _parse(tmp_path, build_pbix([page], parts=parts), sales_model())
    bookmarks = [as_dict(b) for b in as_list(result["bookmarks"])]
    expect(
        [(b["bookmark_id"], b["group"]) for b in bookmarks]
        == [("b2", "Views"), ("b1", "Views"), ("b3", None), ("b0", None)],
        f"pane order, then any bookmark it does not list: {bookmarks}",
    )
    everything, only_chart = bookmarks[1], bookmarks[0]
    expect(
        (everything["page"], everything["target_visuals"], everything["hidden_visuals"])
        == ("Overview", None, ["chart", "box"]),
        f"every visual, hidden ones and hidden groups: {everything}",
    )
    scopes = [(as_dict(f)["scope"], as_dict(f).get("visual_id")) for f in as_list(everything["filters"])]
    expect(
        scopes == [("REPORT", None), ("PAGE", None), ("VISUAL", "chart"), ("SLICER", "pick")],
        f"captured filters at every level, a slicer's picks included: {scopes}",
    )
    field = as_dict(as_dict(as_list(everything["filters"])[1])["field"])
    expect(field["table"] == "product", f"a bookmark filter's expression is its field: {field}")
    expect(
        (only_chart["target_visuals"], only_chart["hidden_visuals"], only_chart["filters"])
        == (["chart"], ["chart"], []),
        f"selected visuals only, and no data captured: {only_chart}",
    )
    expect(
        (only_chart["captures_data"], only_chart["captures_display"], only_chart["captures_page"])
        == (False, True, False),
        "what it captures",
    )
    expect(
        (bookmarks[2]["captures_display"], bookmarks[2]["page_id"], bookmarks[3]["name"]) == (False, None, "Unlisted"),
        "a bookmark with no state",
    )


def test_bookmarks_alone_need_no_pane_order() -> None:
    """A report without bookmarks.json lists its bookmarks by id."""
    found = parse_bookmarks(
        {f"{_BOOKMARKS}/z.bookmark.json": {}, f"{_BOOKMARKS}/a.bookmark.json": {"name": "a"}},
    )
    expect([b.bookmark_id for b in found] == ["a", "z"], f"by id: {found}")


def test_custom_visuals_are_listed_with_where_they_come_from(tmp_path: Path) -> None:
    """Listed, embedded and unlisted custom visuals are named, and each visual is flagged."""
    # Shaped like a custom visual's GUID suffix, with no entropy for a secrets scan to flag.
    appsource = "VendorPie" + "AB12" * 8
    embedded = "myVisual" + "CD34" * 8
    unlisted = "OrgVisual_AAAA1111_AAAA_1111_AAAA_1111AAAA1111"
    parts: dict[str, object] = {
        "Report/definition/report.json": {"publicCustomVisuals": [appsource, "unused"]},
        f"Report/CustomVisuals/{embedded}/package.json": {"visual": {"guid": embedded}},
    }
    page = PageSpec(
        page_id="p1",
        name="Overview",
        visuals=[
            visual("pie", appsource, roles={"Values": [column("sales", "amount")]}),
            visual("mine", embedded, roles={"Values": [column("sales", "amount")]}),
            visual("flow", unlisted),
            visual("chart", "clusteredColumnChart", roles={"Y": [column("sales", "amount")]}),
        ],
    )
    result = _parse(tmp_path, build_pbix([page], parts=parts), sales_model())
    expect(
        result["custom_visuals"]
        == [
            {"type": unlisted, "source": "UNLISTED", "visual_count": 1},
            {"type": appsource, "source": "APPSOURCE", "visual_count": 1},
            {"type": embedded, "source": "EMBEDDED", "visual_count": 1},
            {"type": "unused", "source": "APPSOURCE", "visual_count": 0},
        ],
        f"custom visuals: {result['custom_visuals']}",
    )
    visuals = {
        str(as_dict(v)["visual_id"]): as_dict(v)["custom"]
        for p in as_list(result["pages"])
        for v in as_list(as_dict(p)["visuals"])
    }
    expect(
        visuals == {"pie": True, "mine": True, "flow": True, "chart": False},
        f"flags: {visuals}",
    )


def test_only_a_custom_visual_type_looks_custom() -> None:
    """GUIDs and the oldest visuals' timestamps mark a custom type; built-in names have neither."""
    for name in ("lineClusteredColumnComboChart", "tableEx", "pivotTable", "card", ""):
        expect(not looks_custom(name), f"built in: {name}")
    for name in ("WordCloud1447959067750", "PBI_CV_9894B302_1DFF_4A96_ABFE_BF8588197166"):
        expect(looks_custom(name), f"custom: {name}")


def test_an_unsupported_report_has_every_new_list_empty(tmp_path: Path) -> None:
    """A thin report still answers with each list, so a caller never checks for a key."""
    path = tmp_path / "thin.pbix"
    path.write_bytes(build_pbix([PageSpec(page_id="p1", name="Overview")], with_model=False))
    reader = StubModelReader(failure=ModelUnavailableError("NO_EMBEDDED_MODEL"))
    result = parse_pbix(path, identity=_IDENTITY, model_reader=reader)
    expect(result["supported"] is False, f"unsupported: {result}")
    for key in ("hierarchies", "roles", "bookmarks", "custom_visuals"):
        expect(result[key] == [], f"{key}: {result[key]}")
