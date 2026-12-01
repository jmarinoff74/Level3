"""BYOP and My Reports over L3, with the Databricks MCP replaced by a recording fake."""

import asyncio
import io
import json
import zipfile
from typing import Any

import pytest

from central_reporting_agent.framework.datasets import QuerySpec
from central_reporting_agent.reports import claude_author, measure_agent, measures, table_agent
from central_reporting_agent.reports.service import ReportService, _name_candidates
from central_reporting_agent.reports.store import ReportStore
from central_reporting_core import lakebase_mcp
from central_reporting_domain_l3 import L3Datasets

ROWS = [
    {"batch_id": f"B{i}", "site": site, "status": status, "lead_days": days}
    for i, (site, status, days) in enumerate(
        [("Rieti", "Released", 10), ("Rieti", "Open", 30), ("Pisa", "Released", 5)]
    )
]


def test_report_catalog_includes_logical_alias_for_served_synced_table(monkeypatch):
    provider = L3Datasets()

    async def tables(*, refresh=False):
        return [{"table_name": "l3_batches_synced"}, {"table_name": "other"}]

    monkeypatch.setattr(provider, "tables", tables)
    assert asyncio.run(provider.report_tables()) == ["l3_batches", "l3_batches_synced", "other"]


def test_name_candidates_are_served_ranked_and_not_duplicate_physical_aliases():
    served = ["l3_quality_lab_investigation_detail_v1", "l3_quality_lab_investigation_detail_v1_synced",
              "l3_quality_lab_sample_v1", "l3_orders_v1"]
    assert _name_candidates("trkw_lab_investigation_vw", served) == ["l3_quality_lab_investigation_detail_v1"]
    assert _name_candidates("unknown_report", served) == []


class FakeLakebase:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, tool: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((tool, arguments))
        if tool == "list_tables":
            return {
                "tables": [
                    {"table_name": "l3_batches", "kind": "fact"},
                    {"table_name": "l3_rules", "kind": "governance"},
                ]
            }
        if tool == "describe_table":
            return {
                "columns": [
                    {"column_name": "batch_id", "data_type": "text"},
                    {"column_name": "site", "data_type": "text"},
                    {"column_name": "status", "data_type": "text"},
                    {"column_name": "lead_days", "data_type": "int"},
                ]
            }
        if tool == "match_report_to_l3":
            return {
                "report_match": {"l3_tables": [{"l3_table": "l3_batches"}]},
                "l3_columns": {},
                "tables": [
                    {
                        "pbix_table": "Batches",
                        "candidates": [
                            {
                                "l3_table": "l3_batches",
                                "score": 0.8,
                                "matched_columns": [
                                    {"pbix": "Site Name", "l3": "site"},
                                    {"pbix": "Batch", "l3": "batch_id"},
                                ],
                            }
                        ],
                    }
                ],
            }
        if tool == "query_table":
            rows = [r for r in ROWS if all(_keeps(r, f) for f in arguments.get("filters") or [])]
            if arguments.get("aggregations"):
                groups: dict[tuple, list] = {}
                for row in rows:
                    groups.setdefault(tuple(row[g] for g in arguments.get("group_by") or []), []).append(row)
                out = []
                for key, bucket in groups.items():
                    entry = dict(zip(arguments.get("group_by") or [], key))
                    for agg in arguments["aggregations"]:
                        eligible = [r for r in bucket if all(_keeps(r, f) for f in agg.get("filters") or [])]
                        values = [r[agg["column"]] for r in eligible] if agg.get("column") else eligible
                        function = agg["function"]
                        if function == "count_distinct":
                            entry[agg["alias"]] = len({value for value in values if value is not None})
                        else:
                            entry[agg["alias"]] = len(values) if function == "count" else sum(values)
                    out.append(entry)
                rows = out
            return {"rows": rows, "row_count": len(rows), "truncated": False, "total_count": len(rows)}
        raise AssertionError(tool)


def _keeps(row: dict[str, Any], f: dict[str, Any]) -> bool:
    value = row.get(f["column"])
    return {
        "eq": value == f.get("value"),
        "in": value in (f.get("value") or []),
        "not_in_or_null": value not in (f.get("value") or []),
    }.get(f["op"], True)


@pytest.fixture
def lakebase(monkeypatch):
    async def unexpected_model(*args, **kwargs):
        pytest.fail("L3 tests must stub the Claude structured output.")

    async def presentation(definition):
        return []

    fake = FakeLakebase()
    monkeypatch.setattr(lakebase_mcp, "client", lambda: fake)
    monkeypatch.setattr(claude_author, "structured", unexpected_model)
    monkeypatch.setattr(claude_author, "author_presentation", presentation)
    monkeypatch.setenv("BYOP_MEASURE_AGENT", "off")  # no model calls unless a test fakes one
    return fake


def _visual(name, visual_type, roles):
    return {
        "name": name,
        "position": {"x": 0, "y": 0, "width": 400, "height": 240},
        "visual": {
            "visualType": visual_type,
            "query": {
                "queryState": {
                    role: {"projections": [{"field": f, "queryRef": str(i)} for i, f in enumerate(fields)]}
                    for role, fields in roles.items()
                }
            },
        },
    }


def _col(table, name, measure=False):
    return {"Measure" if measure else "Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": name}}


def _pbix() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Report/definition/pages/pages.json", json.dumps({"pageOrder": ["p1"]}))
        archive.writestr("Report/definition/pages/p1/page.json", json.dumps({"name": "p1", "displayName": "Batches"}))
        for raw in [
            _visual(
                "by_site",
                "clusteredColumnChart",
                {"Category": [_col("Batches", "Site Name")], "Y": [_col("Batches", "Batch Count", True)]},
            ),
            _visual("slicer", "slicer", {"Values": [_col("Batches", "Site Name")]}),
        ]:
            archive.writestr(f"Report/definition/pages/p1/visuals/{raw['name']}/visual.json", json.dumps(raw))
    return buffer.getvalue()


@pytest.fixture
def service(lakebase):
    provider = L3Datasets()
    return ReportService(ReportStore(":memory:"), lambda domain: provider if domain == "l3" else None)


def test_query_spec_becomes_query_table(lakebase):
    provider = L3Datasets()
    spec = QuerySpec.from_dict(
        {
            "dataset": "l3_batches",
            "dimensions": ["site"],
            "measures": [{"column": "*", "agg": "count", "label": "Batches"}],
            "filters": [{"column": "status", "op": "ne", "value": "Open"}],
            "order": ["-Batches"],
        }
    )
    result = asyncio.run(provider.query(spec))
    tool, args = lakebase.calls[-1]
    assert tool == "query_table" and args["group_by"] == ["site"] and args["order_by"] == "m0" and args["descending"]
    assert args["aggregations"] == [{"function": "count", "alias": "m0"}]
    assert args["filters"] == [{"column": "status", "op": "not_in_or_null", "value": ["Open"]}]
    assert {r["site"]: r["Batches"] for r in result.rows} == {"Rieti": 1, "Pisa": 1}


def test_query_spec_preserves_a_distinct_count(lakebase):
    spec = QuerySpec.from_dict({
        "dataset": "l3_batches", "measures": [{"column": "site", "agg": "count_distinct", "label": "Sites"}],
    })
    result = asyncio.run(L3Datasets().query(spec))
    assert result.rows == ({"Sites": 2},)
    assert lakebase.calls[-1][1]["aggregations"][0]["function"] == "count_distinct"


def test_query_spec_sends_median_to_mcp(lakebase):
    provider = L3Datasets()
    spec = QuerySpec.from_dict({"dataset": "l3_batches", "measures": [{"column": "lead_days", "agg": "median"}]})
    asyncio.run(provider.query(spec))
    assert lakebase.calls[-1][1]["aggregations"][0]["function"] == "median"


def test_model_median_requires_explicit_mcp_capability(monkeypatch):
    reading = _reading("M", value={"column": "lead_days", "agg": "median", "filters": []})
    columns = {"l3_batches": {"lead_days": "number"}}
    monkeypatch.delenv("BYOP_MCP_MEDIAN_ENABLED", raising=False)
    assert measure_agent.validate(reading, columns) is None
    monkeypatch.setenv("BYOP_MCP_MEDIAN_ENABLED", "on")
    assert measure_agent.validate(reading, columns)["agg"] == "median"


def test_governance_tables_are_not_offered(lakebase):
    assert asyncio.run(L3Datasets().report_tables()) == ["l3_batches"]


def test_upload_matches_l3_and_reads_dax(service, lakebase):
    # The PBIX here has no data model, so the measure is unknown until the user answers.
    ingestion = asyncio.run(service.ingest("me", "l3", "Batches.pbix", _pbix()))
    assert any(tool == "match_report_to_l3" for tool, _ in lakebase.calls)
    review = ingestion["review"]
    assert review["tables"][0]["dataset"] == "l3_batches"
    site = next(f for f in review["fields"] if f["key"] == "Batches.Site Name")
    assert site["target"] == "site"  # from matched_columns, not the name
    measure = next(f for f in review["fields"] if f["kind"] == "MEASURE")
    assert measure["status"] == "UNMAPPED" and measure["choices"][0]["value"] == "count|l3_batches|*"


def test_upload_checks_served_schema_and_skips_an_unavailable_match(service, lakebase, monkeypatch):
    original = lakebase.call
    snapshot_served = False

    async def call(tool, arguments):
        result = await original(tool, arguments)
        if tool == "match_report_to_l3":
            candidates = result["tables"][0]["candidates"]
            candidates.insert(0, {**candidates[0], "l3_table": "l3_snapshot", "score": 0.99})
            result["l3_columns"] = {"l3_batches": [{"column_name": "unverified", "data_type": "text"}]}
        if tool == "list_tables" and snapshot_served:
            result["tables"].append({"table_name": "l3_snapshot", "kind": "fact"})
        return result

    monkeypatch.setattr(lakebase, "call", call)
    review = asyncio.run(service.ingest("me", "l3", "Batches.pbix", _pbix()))["review"]
    assert review["tables"][0]["dataset"] == "l3_batches"
    site = next(f for f in review["fields"] if f["key"] == "Batches.Site Name")
    assert site["target"] == "site"
    described = [args["table_name"] for tool, args in lakebase.calls if tool == "describe_table"]
    assert described == ["l3_batches"]
    snapshot_served = True
    next_review = asyncio.run(service.ingest("me", "l3", "Batches.pbix", _pbix()))["review"]
    assert next_review["tables"][0]["dataset"] == "l3_snapshot"


def test_answer_is_remembered_for_the_next_upload(service, lakebase):
    first = asyncio.run(service.ingest("me", "l3", "Batches.pbix", _pbix()))
    asyncio.run(service.remap("me", first["id"], {"measures": {"Batch Count": "count|l3_batches|*"}}))
    report_id = asyncio.run(service.publish("me", first["id"]))["report_id"]
    data = asyncio.run(service.page_data(report_id, "p1", {"filter_state": {"p1.slicer": ["Rieti"]}}))
    assert data["visuals"]["by_site"]["rows"] == [{"site": "Rieti", "Batch Count": 2}]
    again = asyncio.run(service.ingest("me", "l3", "Batches (2).pbix", _pbix()))
    measure = next(f for f in again["review"]["fields"] if f["kind"] == "MEASURE")
    assert measure["status"] == "MAPPED" and measure["source"] == "memory"
    other = asyncio.run(service.ingest("someone", "l3", "Batches.pbix", _pbix()))
    assert next(f for f in other["review"]["fields"] if f["kind"] == "MEASURE")["status"] == "UNMAPPED"


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("SUM('Lot'[Qty])", {"kind": "simple", "table": "Lot", "column": "Qty", "agg": "sum"}),
        ("COUNTROWS(Lot)", {"kind": "simple", "table": "Lot", "column": None, "agg": "count"}),
        (
            'CALCULATE(COUNT(Lot[Id]), Lot[Status] = "Open")',
            {
                "kind": "simple",
                "table": "Lot",
                "column": "Id",
                "agg": "count",
                "filters": [{"table": "Lot", "column": "Status", "op": "eq", "value": "Open"}],
            },
        ),
        ("DIVIDE([Released], COUNTROWS(Lot))", {"kind": "ratio"}),
    ],
)
def test_dax_measures_read(expression, expected):
    catalog = {
        "M": {"name": "M", "table": "Lot", "expression": expression},
        "Released": {
            "name": "Released",
            "table": "Lot",
            "expression": 'CALCULATE(COUNTROWS(Lot), Lot[Status] IN {"Released"})',
        },
    }
    read = measures.read("M", catalog)
    assert read is not None and all(read[k] == v for k, v in expected.items())
    if expected["kind"] == "ratio":
        assert read["numerator"]["filters"][0]["op"] == "in" and read["denominator"]["agg"] == "count"


def test_dax_in_filter_keeps_literal_types_and_rejects_expressions():
    numeric = {"M": {"table": "Facts", "expression": "CALCULATE(SUM(Facts[amount]), Facts[year] IN {2024, 2025})"}}
    assert measures.read("M", numeric)["filters"][0]["value"] == [2024, 2025]
    invalid = {"M": {"table": "Facts", "expression": "CALCULATE(SUM(Facts[amount]), Facts[year] IN {2024, YEAR(TODAY())})"}}
    assert measures.read("M", invalid) is None


def test_dax_divide_with_fallback_is_not_silently_changed():
    dax = {"M": {"table": "Facts", "expression": "DIVIDE(SUM(Facts[a]), SUM(Facts[b]), 0)"}}
    assert measures.read("M", dax) is None


def test_unreadable_dax_is_left_for_the_user():
    assert measures.read("M", {"M": {"name": "M", "expression": "VAR x = MAX(T[d]) RETURN NOW() - x"}}) is None


def _ingest_and_read(service, name="Batches.pbix"):
    """Upload, then wait for the background model step, in one event loop."""

    async def flow():
        ingestion = await service.ingest("me", "l3", name, _pbix())
        assert ingestion["measure_step"]["status"] == "running"
        await service.wait_for_measures(ingestion["id"])
        return await service.ingestion("me", ingestion["id"])

    return asyncio.run(flow())


def _reading(name, kind="simple", dataset="l3_batches", value=None, **extra):
    return {
        "name": name,
        "kind": kind,
        "dataset": dataset,
        "value": value,
        "numerator": None,
        "denominator": None,
        "percent": False,
        "explanation": extra.get("explanation", "why"),
    }


def _mock_measures(monkeypatch, read):
    async def structured(_instructions, payload, schema, *, skill):
        assert skill == "report-measure-review"
        return schema.model_validate({"measures": await read(payload)})

    monkeypatch.setattr(claude_author, "structured", structured)


def test_model_readings_are_checked_against_l3(service, lakebase, monkeypatch):
    monkeypatch.setenv("BYOP_MEASURE_AGENT", "on")
    asked = {}

    async def fake_model(payload):
        asked.update(payload)
        return [
            _reading(
                "Batch Count",
                value={
                    "column": "*",
                    "agg": "count",
                    "filters": [{"column": "status", "op": "eq", "value": "Released", "values": None}],
                },
                explanation="Released batches; the measure counts distinct batch ids",
            )
        ]

    _mock_measures(monkeypatch, fake_model)
    ingestion = _ingest_and_read(service)
    assert [m["name"] for m in asked["measures"]] == ["Batch Count"]
    assert set(asked["l3_tables"]) == {"l3_batches"} and asked["column_map"]["Batches.Site Name"] == "site"
    measure = next(f for f in ingestion["review"]["fields"] if f["kind"] == "MEASURE")
    assert measure["status"] == "MAPPED" and measure["source"] == "agent"
    report_id = asyncio.run(service.publish("me", ingestion["id"]))["report_id"]
    data = asyncio.run(service.page_data(report_id, "p1", {}))["visuals"]["by_site"]
    assert {r["site"]: r["Batch Count"] for r in data["rows"]} == {"Rieti": 1, "Pisa": 1}
    definition, _ = asyncio.run(service.definition(report_id))
    by_site = next(v for v in definition["pages"][0]["visuals"] if v["id"] == "by_site")
    assert by_site["approximate"] and "distinct batch ids" in by_site["notes"][-1]


@pytest.mark.parametrize(
    ("reading", "kept"),
    [
        (_reading("M", value={"column": "lead_days", "agg": "avg", "filters": []}), "simple"),
        (_reading("M", value={"column": "status", "agg": "sum", "filters": []}), None),  # not a number
        (_reading("M", value={"column": "invented", "agg": "count", "filters": []}), None),
        (_reading("M", dataset="l3_unknown", value={"column": "*", "agg": "count", "filters": []}), None),
        (_reading("M", kind="text", dataset=None), "text"),
        (_reading("M", kind="unsupported"), None),
    ],
)
def test_validate_keeps_only_what_l3_has(reading, kept):
    tables = {"l3_batches": {"batch_id": "string", "status": "string", "lead_days": "number"}}
    checked = measure_agent.validate(reading, tables)
    assert (checked or {}).get("kind") == kept


def test_text_measures_are_answered_and_explained(service, lakebase, monkeypatch):
    monkeypatch.setenv("BYOP_MEASURE_AGENT", "on")

    async def fake_model(payload):
        return [_reading("Batch Count", kind="text", dataset=None, explanation="A tooltip label")]

    _mock_measures(monkeypatch, fake_model)
    review = _ingest_and_read(service)["review"]
    measure = next(f for f in review["fields"] if f["kind"] == "MEASURE")
    assert measure["source"] == "agent" and measure["status"] == "UNMAPPED"
    visual = next(v for p in review["pages"] for v in p["visuals"] if v["id"] == "by_site")
    assert "text measure" in visual["reason"]


def test_axis_is_read_from_the_figures_table(service, lakebase, monkeypatch):
    """A KPI read from one L3 table, charted by a field another table maps: the same L3 column is used."""
    monkeypatch.setenv("BYOP_MEASURE_AGENT", "on")

    async def fake_model(payload):
        assert "l3_kpi" in payload["l3_tables"]
        assert "l3_kpi" in payload["measures"][0]["l3_candidates"]
        return [_reading("Batch Count", dataset="l3_kpi", value={"column": "*", "agg": "count", "filters": []})]

    original = lakebase.call

    async def call(tool, arguments):
        if tool == "list_tables":
            return {"tables": [{"table_name": "l3_batches", "kind": "fact"}, {"table_name": "l3_kpi", "kind": "fact"}]}
        if tool == "match_report_to_l3":
            result = await original(tool, arguments)
            result["tables"][0]["candidates"].append({
                "l3_table": "l3_kpi", "score": 0.4, "matched_columns": [{"pbix": "Site Name", "l3": "site"}],
            })
            return result
        return await original(tool, arguments)

    monkeypatch.setattr(lakebase, "call", call)
    _mock_measures(monkeypatch, fake_model)
    review = _ingest_and_read(service)["review"]
    visual = next(v for p in review["pages"] for v in p["visuals"] if v["id"] == "by_site")
    assert visual["status"] == "READY", visual["reason"]


def test_axis_can_bind_to_a_verified_field_on_the_alternative_measure_dataset():
    from central_reporting_agent.reports import binding

    catalog = binding.Catalog(columns={"l3_batches": {"batch_id": "string"}, "l3_kpi": {"site": "string"}}, measures=())
    mapping = binding.FieldMapping(
        tables={"Batches": {"dataset": "l3_batches"}},
        measures={"Batch Count": {"spec": {"kind": "simple", "dataset": "l3_kpi", "column": "*", "agg": "count"}}},
    )
    visual = {
        "id": "chart", "type": "clusteredColumnChart", "position": {},
        "filters": [{"condition": {
            "op": "EQ", "field": {"kind": "COLUMN", "table": "Batches", "name": "Site Name"}, "value": "Pisa",
        }}],
        "fields": [
            {"kind": "COLUMN", "role": "Category", "table": "Batches", "name": "Site Name"},
            {"kind": "MEASURE", "role": "Y", "table": "Batches", "name": "Batch Count"},
        ],
    }
    match = {"tables": [{"pbix_table": "Batches", "candidates": [
        {"l3_table": "l3_kpi", "matched_columns": [{"pbix": "Site Name", "l3": "site"}]},
    ]}]}
    plan = binding.plan_visual({"filters": []}, visual, [], mapping, catalog, match)
    assert (plan["status"], plan["dataset"], plan["category"]) == ("READY", "l3_kpi", "site")
    assert plan["fixed_filters"] == [{"column": "site", "op": "eq", "value": "Pisa"}]


def test_combo_binds_both_measures_through_the_active_date_relationship():
    from central_reporting_agent.reports import binding

    catalog = binding.Catalog(
        columns={"l3_snapshot": {}, "l3_kpi": {"production_date": "date", "actual": "number", "target": "number"}},
        measures=(),
    )
    mapping = binding.FieldMapping(
        tables={"Calendar": {"dataset": "l3_snapshot"}},
        measures={
            name: {"spec": {"kind": "simple", "dataset": "l3_kpi", "column": column, "agg": "max"}}
            for name, column in [("Actual days", "actual"), ("Target days", "target")]
        },
    )
    visual = {
        "id": "comparison", "type": "lineClusteredColumnComboChart", "position": {}, "filters": [],
        "fields": [
            {"kind": "COLUMN", "role": "Category", "table": "Calendar", "name": "Year"},
            {"kind": "MEASURE", "role": "Y", "table": "Batches", "name": "Actual days"},
            {"kind": "MEASURE", "role": "Y2", "table": "Batches", "name": "Target days"},
        ],
    }
    match = {"tables": [{"pbix_table": "Batches", "candidates": [{
        "l3_table": "l3_kpi", "matched_columns": [{"pbix": "Start Date", "l3": "production_date"}],
    }]}]}
    relationship = {
        "from_table": "Batches", "from_column": "Start Date", "to_table": "Calendar", "to_column": "Date",
        "to_cardinality": "ONE", "active": True,
    }
    plan = binding.plan_visual({"filters": []}, visual, [], mapping, catalog, match, [relationship])
    assert (plan["status"], plan["widget_kind"], plan["dataset"]) == ("READY", "COMBO_CHART@1", "l3_kpi")
    assert plan["grains"] == {"production_date": "year"}
    assert [(v["column"], v["chart_type"]) for v in plan["values"]] == [("actual", "column"), ("target", "line")]
    inactive = binding.plan_visual({"filters": []}, visual, [], mapping, catalog, match, [{**relationship, "active": False}])
    assert inactive["status"] == "UNBOUND"


def test_refresh_stamp_table_maps_to_the_load_timestamp():
    from central_reporting_agent.reports import binding

    extraction = {
        "pages": [
            {
                "id": "p",
                "name": "P",
                "filters": [],
                "visuals": [
                    {
                        "id": "v",
                        "type": "card",
                        "category": "DATA",
                        "title": "Last update",
                        "position": {},
                        "filters": [],
                        "fields": [
                            {
                                "table": "Last Refreshed Date",
                                "name": "LastRefreshCET",
                                "kind": "COLUMN",
                                "role": "Values",
                                "aggregation": None,
                            }
                        ],
                    }
                ],
            }
        ],
        "match": {
            "report_match": {"l3_tables": [{"l3_table": "l3_x_source_freshness_v1"}]},
            "tables": [{"pbix_table": "Last Refreshed Date", "candidates": []}],
        },
    }
    catalog = binding.Catalog(
        columns={"l3_x_source_freshness_v1": {"latest_source_load_timestamp": "date"}},
        measures=(),
        datasets=("l3_x_source_freshness_v1",),
    )
    asked = binding.auto_map(extraction, catalog)
    assert asked.tables["Last Refreshed Date"]["suggested_by"] == "refresh"
    answered = binding.auto_map(extraction, catalog, {"tables": {"Last Refreshed Date": "l3_x_source_freshness_v1"}})
    assert answered.columns["Last Refreshed Date.LastRefreshCET"]["column"] == "latest_source_load_timestamp"
    plan = binding.plan_visual(extraction["pages"][0], extraction["pages"][0]["visuals"][0], [], answered, catalog)
    assert plan["status"] == "READY" and plan["values"][0]["agg"] == "max"


def _genealogy_pbix() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Report/definition/pages/pages.json", json.dumps({"pageOrder": ["p1"]}))
        archive.writestr("Report/definition/pages/p1/page.json", json.dumps({"name": "p1", "displayName": "Genealogy"}))
        raw = _visual(
            "links",
            "tableEx",
            {
                "Values": [
                    _col("gen_for_vonvendi", "Vonvendi_Batch_Number"),
                    _col("gen_for_vonvendi", "Advate_Batch_Number"),
                ]
            },
        )
        archive.writestr("Report/definition/pages/p1/visuals/links/visual.json", json.dumps(raw))
    return buffer.getvalue()


def _resolver_setup(lakebase, monkeypatch, *, confident: bool):
    monkeypatch.setenv("BYOP_MEASURE_AGENT", "on")
    original = lakebase.call

    async def call(tool, arguments):
        if tool == "list_tables":
            return {
                "tables": [{"table_name": "l3_batches", "kind": "fact"}, {"table_name": "l3_genealogy", "kind": "fact"}]
            }
        if tool == "match_report_to_l3":
            return {
                "report_match": {"l3_tables": []},
                "l3_columns": {},
                "tables": [{"pbix_table": "gen_for_vonvendi", "candidates": []}],
            }
        if tool == "discover":
            return {"candidates": [{"l3_table": "l3_genealogy"}]}
        if tool == "describe_table" and arguments["table_name"] == "l3_genealogy":
            return {
                "columns": [
                    {"column_name": c, "data_type": "text"} for c in ("parent_batch_id", "related_advate_batch_id")
                ]
            }
        return await original(tool, arguments)

    monkeypatch.setattr(lakebase, "call", call)
    asked = {}

    async def fake_tables(_instructions, payload, schema, *, skill):
        assert skill == "report-source-binding"
        asked["entries"] = payload["tables"]
        return schema.model_validate({"tables": [
            {
                "pbix_table": "gen_for_vonvendi",
                "l3_table": "l3_genealogy",
                "confident": confident,
                "columns": [
                    {"pbix": "Vonvendi_Batch_Number", "l3": "parent_batch_id"},
                    {"pbix": "Advate_Batch_Number", "l3": "related_advate_batch_id"},
                ],
                "filters": [{"column": "related_advate_batch_id", "op": "not_null", "value": None, "values": None}],
                "explanation": "Vonvendi rows of l3_genealogy that have an Advate batch",
            }
        ]})

    monkeypatch.setattr(claude_author, "structured", fake_tables)
    return asked


def test_resolver_maps_an_unmatched_table_with_a_row_filter(service, lakebase, monkeypatch):
    asked = _resolver_setup(lakebase, monkeypatch, confident=True)

    async def flow():
        ingestion = await service.ingest("me", "l3", "Genealogy.pbix", _genealogy_pbix())
        await service.wait_for_measures(ingestion["id"])
        ingestion = await service.ingestion("me", ingestion["id"])
        report_id = (await service.publish("me", ingestion["id"]))["report_id"]
        await service.page_data(report_id, "p1", {})
        return ingestion

    review = asyncio.run(flow())["review"]
    assert set(asked["entries"][0]["candidates"]) == {"l3_genealogy"}
    table = review["tables"][0]
    assert table["dataset"] == "l3_genealogy" and table["source"] == "agent"
    assert {f["key"]: f["target"] for f in review["fields"]} == {
        "gen_for_vonvendi.Advate_Batch_Number": "related_advate_batch_id",
        "gen_for_vonvendi.Vonvendi_Batch_Number": "parent_batch_id",
    }
    query = next(args for tool, args in lakebase.calls if tool == "query_table")
    assert {"column": "related_advate_batch_id", "op": "not_null"} in query["filters"]


def _unsure_review(service, lakebase, monkeypatch, rows_in_l3: int):
    _resolver_setup(lakebase, monkeypatch, confident=False)
    resolver_call = lakebase.call

    async def call(tool, arguments):
        if tool == "query_table" and arguments["table_name"] == "l3_genealogy":
            lakebase.calls.append((tool, arguments))
            return {"rows": [{"m0": rows_in_l3}], "row_count": 1, "truncated": False, "total_count": 1}
        return await resolver_call(tool, arguments)

    monkeypatch.setattr(lakebase, "call", call)

    async def flow():
        ingestion = await service.ingest("me", "l3", "Genealogy.pbix", _genealogy_pbix())
        await service.wait_for_measures(ingestion["id"])
        return await service.ingestion("me", ingestion["id"])

    return asyncio.run(flow())["review"]


def test_rows_do_not_prove_an_unsure_resolver_answer(service, lakebase, monkeypatch):
    review = _unsure_review(service, lakebase, monkeypatch, rows_in_l3=42)
    table = review["tables"][0]
    assert table["dataset"] is None and table["suggested"] == "l3_genealogy"
    assert "Checked in L3: 42 rows" in table["note"]
    assert "still unverified" in table["note"]
    count = next(a for t, a in lakebase.calls if t == "query_table" and a["table_name"] == "l3_genealogy")
    assert count["aggregations"] == [{"function": "count", "alias": "m0"}]


def test_an_unsure_answer_with_no_rows_in_l3_is_only_suggested(service, lakebase, monkeypatch):
    table = _unsure_review(service, lakebase, monkeypatch, rows_in_l3=0)["tables"][0]
    assert table["dataset"] is None and table["suggested"] == "l3_genealogy" and table["suggested_by"] == "model"


def test_lineage_follows_the_queries_a_table_starts_from():
    queries = {
        "gen_for_vonvendi": "let Source = gen_vonvendi, Kept = Table.SelectRows(Source, each [lot] <> null) in Kept",
        "gen_vonvendi": 'let Source = #"gen all" in Source',
        "gen all": 'let View = Source{[Name="l3_genealogy_vw",Kind="View"]}[Data] in View',
        "lot": "unrelated",
    }
    text = table_agent.lineage("gen_for_vonvendi", queries) or ""
    assert "// query gen_vonvendi" in text and "// query gen all" in text and "l3_genealogy_vw" in text
    assert "unrelated" not in text


def test_a_generated_date_table_is_a_calendar():
    from central_reporting_agent.reports import binding

    extraction = {"tables": [{"name": "Date (order)", "kind": "TABLE", "source": {"type": "Generated in Power Query"}}]}
    assert binding.table_not_in_l3(extraction, "Date (order)") == "it is a Power BI calendar column"


def test_a_filter_left_on_a_deleted_auto_date_table_is_a_calendar():
    from central_reporting_agent.reports import binding

    assert binding.table_not_in_l3({"tables": []}, "LocalDateTable_0001") == "it is a Power BI calendar column"


def test_a_column_of_a_power_query_join_is_explained():
    from central_reporting_agent.reports import binding

    extraction = {
        "tables": [{"name": "J", "kind": "TABLE", "source": {"type": "Derived (query reference)", "object": "A"}}],
        "queries": {
            "J": 'let L = orders, R = shipments, M = Table.NestedJoin(L, {"id"}, R, {"id"}, "R") in M',
            "orders": "let v = 1 in v",
            "shipments": "let v = 2 in v",
        },
    }
    assert "joins other tables" in (binding.not_in_l3(extraction, "J", "shipped_on") or "")


def test_a_measure_no_single_query_computes_is_explained(service, lakebase, monkeypatch):
    monkeypatch.setenv("BYOP_MEASURE_AGENT", "on")

    async def fake_model(payload):
        return [
            _reading(n, kind="unsupported", dataset=None, explanation="It adds two dates.")
            for n in (m["name"] for m in payload["measures"])
        ]

    _mock_measures(monkeypatch, fake_model)
    fields = _ingest_and_read(service)["review"]["fields"]
    unreadable = [f for f in fields if f["kind"] == "MEASURE" and f["status"] == "UNMAPPED"]
    assert unreadable and all(f["not_in_l3"] == "its DAX needs more than one L3 query" for f in unreadable)
    assert all(f["note"] == "It adds two dates." for f in unreadable)


def test_a_max_of_a_timestamp_reads_as_a_date():
    reading = _reading("Diff last update", value={"column": "loaded_at", "agg": "max", "filters": []})
    checked = measure_agent.validate(reading, {"l3_batches": {"loaded_at": "date"}})
    assert checked is not None and checked["format"] == "date"


@pytest.mark.parametrize(
    ("table", "column", "why"),
    [
        (
            {"name": "T", "kind": "TABLE", "source": {"type": "Excel on SharePoint", "object": "Tier.xlsm | T1"}},
            "a",
            "Tier.xlsm",
        ),
        (
            {
                "name": "T",
                "kind": "TABLE",
                "source": {"type": "SharePoint list", "object": "00000000-0000-0000-0000-000000000000"},
            },
            "a",
            "comes from a SharePoint list,",
        ),
        ({"name": "T", "kind": "CALCULATED", "source": {"type": "Calculated (DAX)", "object": ""}}, "a", "DAX"),
        ({"name": "T", "kind": "AUTO_DATE", "source": {"type": "Calculated (DAX)", "object": ""}}, "a", "calendar"),
        (
            {"name": "T", "kind": "TABLE", "source": {"type": "Generated in Power Query", "object": ""}},
            "a",
            "generated",
        ),
        (
            {
                "name": "T",
                "kind": "TABLE",
                "source": {
                    "type": "Derived (query reference)",
                    "object": "q1, q2",
                    "sources": [
                        {"type": "Excel on SharePoint", "object": "Plan.xlsx | P"},
                        {"type": "SharePoint list", "object": "00000000-0000-0000-0000-000000000000"},
                    ],
                },
            },
            "a",
            "Plan.xlsx | P and a SharePoint list",
        ),
        (
            {
                "name": "T",
                "kind": "TABLE",
                "source": {
                    "type": "Derived (query reference)",
                    "object": "q1, q2",
                    "sources": [
                        {"type": "Databricks (database)", "object": "c.s.orders_vw"},
                        {"type": "Excel on SharePoint", "object": "Plan.xlsx | P"},
                    ],
                },
            },
            "lot_name",
            None,
        ),
        ({"name": "T", "kind": "INLINE", "source": {"type": "Inline hardcoded", "object": ""}}, "a", "typed into"),
        (
            {"name": "T", "kind": "TABLE", "source": {"type": "Derived (query reference)", "object": "Date"}},
            "a",
            "calendar",
        ),
        (
            {"name": "T", "kind": "TABLE", "source": {"type": "Databricks (database)", "object": "x.y.z"}},
            "lot_highlevel",
            "Power Query",
        ),
        (
            {"name": "T", "kind": "TABLE", "source": {"type": "Databricks (database)", "object": "x.y.z"}},
            "days_left",
            "calculated in Power BI",
        ),
        (
            {"name": "T", "kind": "TABLE", "source": {"type": "Databricks (database)", "object": "x.y.z"}},
            "lot_name",
            None,
        ),
    ],
)
def test_fields_l3_cannot_have_are_explained(table, column, why):
    from central_reporting_agent.reports import binding

    extraction = {
        "tables": [table],
        "queries": {"T": 'Table.AddColumn(#"Rows", "lot_highlevel", each Text.BeforeDelimiter([lot_name], "-"))'},
        "calculated_columns": {"T": {"days_left": "DATEDIFF(T[start], T[due], DAY)"}},
    }
    reason = binding.not_in_l3(extraction, "T", column)
    assert (reason is None) if why is None else (why in (reason or ""))


def test_l3_join_and_per_figure_filters_are_validated_before_query(lakebase, monkeypatch):
    original = lakebase.call

    async def call(tool, arguments):
        if tool == "list_tables":
            return {"tables": [{"table_name": "l3_batches"}, {"table_name": "l3_lookup"}]}
        if tool == "query_table":
            lakebase.calls.append((tool, arguments))
            return {"rows": [{"m0": 2}], "row_count": 1, "total_count": 1}
        return await original(tool, arguments)

    monkeypatch.setattr(lakebase, "call", call)
    spec = QuerySpec.from_dict({
        "dataset": "l3_batches",
        "join": {"dataset": "l3_lookup", "left_key": "batch_id", "right_key": "batch_id", "columns": ["site"]},
        "measures": [{"column": "*", "agg": "count", "filters": [{"column": "right__site", "op": "eq", "value": "Rieti"}]}],
    })
    result = asyncio.run(L3Datasets().query(spec))
    args = lakebase.calls[-1][1]
    assert result.rows[0]["count_*"] == 2
    assert args["join"]["table_name"] == "l3_lookup"
    assert args["aggregations"][0]["filters"] == [{"column": "right__site", "op": "eq", "value": "Rieti"}]


def test_l3_join_rejects_unserved_table_before_query(lakebase):
    spec = QuerySpec.from_dict({"dataset": "l3_batches", "join": {"dataset": "unserved", "left_key": "batch_id", "right_key": "batch_id", "columns": ["site"]}})
    with pytest.raises(ValueError, match="not served"):
        asyncio.run(L3Datasets().query(spec))
    assert not any(tool == "query_table" for tool, _ in lakebase.calls)


def test_byop_uses_only_active_unique_lookup_relationship(monkeypatch):
    from central_reporting_agent.reports import binding

    monkeypatch.setenv("BYOP_MCP_JOINS_ENABLED", "on")
    mapping = binding.FieldMapping(
        tables={"Facts": {"dataset": "fact"}, "Lookup": {"dataset": "lookup"}},
        columns={"Facts.key": {"column": "fact_key"}, "Lookup.key": {"column": "lookup_key"}},
    )
    relationship = {"active": True, "from_table": "Facts", "from_column": "key", "from_cardinality": "MANY",
                    "to_table": "Lookup", "to_column": "key", "to_cardinality": "ONE"}
    result = binding._relationship_join("fact", "lookup", mapping, [relationship])
    assert result == {"dataset": "lookup", "left_key": "fact_key", "right_key": "lookup_key", "columns": [], "kind": "left"}
    assert binding._relationship_join("fact", "lookup", mapping, [{**relationship, "active": False}]) is None
    assert binding._relationship_join("fact", "lookup", mapping, [{**relationship, "to_cardinality": "MANY"}]) is None


def test_joined_visual_field_keeps_lookup_column_on_valid_relationship(monkeypatch):
    from central_reporting_agent.reports import binding

    monkeypatch.setenv("BYOP_MCP_JOINS_ENABLED", "on")
    mapping = binding.FieldMapping(
        tables={"Facts": {"dataset": "fact"}, "Lookup": {"dataset": "lookup"}},
        columns={"Facts.key": {"column": "fact_key"}, "Lookup.key": {"column": "lookup_key"}, "Lookup.site": {"column": "site"}},
    )
    catalog = binding.Catalog({"fact": {"fact_key": "string"}, "lookup": {"lookup_key": "string", "site": "string"}}, ())
    relationship = {"active": True, "from_table": "Facts", "from_column": "key", "from_cardinality": "MANY",
                    "to_table": "Lookup", "to_column": "key", "to_cardinality": "ONE"}
    parts = binding._Parts(dataset="fact")
    problem = binding._add_field(parts, {"kind": "COLUMN", "table": "Lookup", "name": "site", "role": "Category"},
                                 "BAR_CHART", mapping, catalog, None, [relationship])
    assert problem is None
    assert parts.dims == ["right__site"]
    assert parts.join["columns"] == ["site"]


def test_duplicate_join_lookup_stays_unbound(service, monkeypatch):
    from central_reporting_agent.framework.datasets import ResultSet

    class Duplicates:
        async def query(self, spec):
            return ResultSet.from_rows([{"rows": 3, "keys": 2}])

    monkeypatch.setattr(service, "_providers", lambda _: Duplicates())
    visual = {"status": "READY", "join": {"dataset": "lookup", "right_key": "batch_id"}}
    asyncio.run(service._check_join_keys("l3", {"pages": [{"visuals": [visual]}]}))
    assert visual["status"] == "UNBOUND"
    assert "duplicate" in visual["reason"]


def test_l3_rows_do_not_exceed_mcp_limit(lakebase):
    spec = QuerySpec.from_dict({"dataset": "l3_batches", "dimensions": ["batch_id"], "limit": 201})
    asyncio.run(L3Datasets().query(spec))
    args = next(args for tool, args in lakebase.calls if tool == "query_table")
    assert args["limit"] == 200


def test_report_shows_when_mcp_truncated_table():
    from central_reporting_agent.framework.datasets import ResultSet
    from central_reporting_agent.reports.service import run_plan

    class Limited:
        async def query(self, spec):
            return ResultSet.from_rows([{"batch_id": "B1"}], meta={"truncated": True})

    plan = {"dataset": "l3_batches", "fixed_filters": [], "kind": "TABLE", "values": [],
            "columns": ["batch_id"], "order": [], "limit": 200, "top_n": None}
    result = asyncio.run(run_plan(Limited(), plan, []))
    assert result["status"] == "truncated"
    assert result["truncated"] is True


def test_distinctcount_dax_never_becomes_plain_count():
    dax = {"Batches": {"table": "Facts", "expression": "DISTINCTCOUNT('Facts'[batch_id])"}}
    result = measures.read("Batches", dax)
    assert result is not None
    assert result["agg"] == "count_distinct"
    assert result["approximate"] is True


def test_calculate_with_unknown_filter_does_not_drop_it():
    dax = {"Total": {"table": "Facts", "expression": "CALCULATE(SUM('Facts'[amount]), FILTER('Facts', 'Facts'[amount] > 10))"}}
    assert measures.read("Total", dax) is None
