"""The domain-neutral report service: PBIR extraction, binding rules, grid and routes.

Async functions are driven via asyncio.run() directly. The provider below is a
plain in-memory dataset, so nothing here names a real domain.
"""

import asyncio
import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from central_reporting_agent.framework.datasets import Column, DatasetInfo, QuerySpec, ResultSet
from central_reporting_agent.reports import binding, claude_author, extract, grid, one_routes, routes
from central_reporting_agent.reports.service import ReportError, ReportService, run_plan
from central_reporting_agent.reports.store import ReportStore
from central_reporting_core import memory_datasets as mem
from central_reporting_core.lakebase_mcp import LakebaseError

ROWS = [
    {"Order ID": f"O-{i}", "Region": region, "Status": status, "Amount": amount}
    for i, (region, status, amount) in enumerate(
        [("North", "Open", 10.0), ("North", "Closed", 20.0), ("South", "Closed", 5.0), ("South", "Closed", 7.0)]
    )
]


def test_design_brief_includes_source_layout_and_rejects_unknown_widgets(monkeypatch):
    definition = {
        "pages": [{"id": "p", "name": "Overview", "filters": [{"label": "Site"}], "visuals": [
            {"id": "v", "title": "Lead time", "kind": "CHART", "position": {"x": 3}, "values": []}
        ]}],
        "widget_definitions": [],
    }

    async def fake_author(instructions, data, schema, **kwargs):
        assert data["pages"][0]["filters"][0]["label"] == "Site"
        assert data["pages"][0]["widgets"][0]["position"] == {"x": 3}
        return schema(widgets=[{"page_id": "p", "widget_id": "unknown", "title": None, "wide": False}])

    monkeypatch.setattr(claude_author, "structured", fake_author)
    with pytest.raises(ValueError, match="unknown widget"):
        asyncio.run(claude_author.author_presentation(definition))


class FakeProvider:
    report_measures = (
        {
            "id": "orders",
            "label": "Orders",
            "dataset": "orders",
            "kind": "simple",
            "column": "Order ID",
            "agg": "count",
            "format": "number",
        },
        {
            "id": "closed_pct",
            "label": "Closed %",
            "dataset": "orders",
            "kind": "ratio",
            "format": "percent",
            "numerator": {
                "column": "Order ID",
                "agg": "count",
                "filters": [{"column": "Status", "op": "eq", "value": "Closed"}],
            },
            "denominator": {"column": "Order ID", "agg": "count"},
        },
    )

    async def list_datasets(self):
        return [
            DatasetInfo(
                name="orders",
                label="Orders",
                description="",
                columns=tuple(Column(name=c, type=mem.infer_type(ROWS, c)) for c in ROWS[0]),
            )
        ]

    async def query(self, spec: QuerySpec) -> ResultSet:
        rows = [r for r in ROWS if all(mem.matches(r, f.column, f.op, f.value) for f in spec.filters)]
        if spec.measures:
            groups: dict[tuple, list] = {}
            for row in rows:
                groups.setdefault(tuple(row[d] for d in spec.dimensions), []).append(row)
            rows = [
                {
                    **dict(zip(spec.dimensions, key)),
                    **{m.label: mem.apply_aggregate(m.agg, [r.get(m.column) for r in bucket]) for m in spec.measures},
                }
                for key, bucket in groups.items()
            ]
        else:
            rows = [{d: r[d] for d in spec.dimensions} for r in rows]
        return ResultSet.from_rows(mem.order_rows(rows, spec.order)[: spec.limit], meta={})


def _ref(table, name, measure=False):
    return {"Measure" if measure else "Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": name}}


def _visual(name, visual_type, x, y, roles, filters=None):
    raw = {
        "name": name,
        "position": {"x": x, "y": y, "width": 400, "height": 240},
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
    if filters:
        raw["filterConfig"] = {"filters": filters}
    return raw


def _pbix(visuals, other_visuals=None, *, bookmarks=None, page_bindings=None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        pages = [("p1", "Sales", visuals)]
        if other_visuals is not None:
            pages.append(("p2", "Details", other_visuals))
        archive.writestr("Report/definition/pages/pages.json", json.dumps({"pageOrder": [p[0] for p in pages]}))
        for page_id, title, children in pages:
            root = f"Report/definition/pages/{page_id}"
            archive.writestr(
                f"{root}/page.json",
                json.dumps({"name": page_id, "displayName": title, "width": 1280, "height": 720,
                            "pageBinding": (page_bindings or {}).get(page_id, {})}),
            )
            for raw in children:
                archive.writestr(f"{root}/visuals/{raw['name']}/visual.json", json.dumps(raw))
        for name, state in (bookmarks or {}).items():
            path = f"Report/definition/bookmarks/{name}.bookmark.json"
            archive.writestr(path, json.dumps(state))
    return buffer.getvalue()


SAMPLE = _pbix(
    [
        _visual("slicer", "slicer", 0, 0, {"Values": [_ref("Orders", "Region")]}),
        _visual(
            "by_region",
            "clusteredColumnChart",
            0,
            80,
            {"Category": [_ref("Orders", "Region")], "Y": [_ref("Orders", "Orders", True)]},
        ),
        _visual("closed", "card", 420, 80, {"Values": [_ref("Orders", "Closed %", True)]}),
        _visual(
            "open_only",
            "tableEx",
            840,
            80,
            {"Values": [_ref("Orders", "Order ID"), _ref("Orders", "Region")]},
            filters=[
                {
                    "name": "f",
                    "type": "Categorical",
                    "filter": {
                        "Version": 2,
                        "From": [{"Name": "o", "Entity": "Orders", "Type": 0}],
                        "Where": [
                            {
                                "Condition": {
                                    "In": {
                                        "Expressions": [
                                            {
                                                "Column": {
                                                    "Expression": {"SourceRef": {"Source": "o"}},
                                                    "Property": "Status",
                                                }
                                            }
                                        ],
                                        "Values": [[{"Literal": {"Value": "'Open'"}}]],
                                    }
                                }
                            }
                        ],
                    },
                }
            ],
        ),
        _visual("scatter", "scatterChart", 0, 340, {"X": [_ref("Orders", "Amount")]}),
    ]
)


@pytest.fixture
def service():
    provider = FakeProvider()
    return ReportService(ReportStore(":memory:"), lambda domain: provider if domain == "sales" else None)


def _publish(service):
    ingestion = asyncio.run(service.ingest("me", "sales", "Sales.pbix", SAMPLE))
    return ingestion, asyncio.run(service.publish("me", ingestion["id"]))["report_id"]


def test_review_flags_unsupported_types_and_maps_filters(service):
    ingestion, _ = _publish(service)
    visuals = {v["id"]: v for v in ingestion["review"]["pages"][0]["visuals"]}
    assert visuals["scatter"]["status"] == "UNSUPPORTED"
    assert visuals["by_region"]["status"] == visuals["closed"]["status"] == "READY"
    assert ingestion["review"]["pages"][0]["filters"][0]["column"] == "Region"


def test_visual_filter_and_ratio_measure(service, monkeypatch):
    monkeypatch.setenv("BYOP_MCP_FILTERED_AGGREGATES", "on")
    _, report_id = _publish(service)
    data = asyncio.run(service.page_data(report_id, "p1", {}))["visuals"]
    assert data["open_only"]["rows"] == [{"Order ID": "O-0", "Region": "North"}]
    assert data["closed"]["rows"][0]["Closed %"] == 75.0
    assert [r["Region"] for r in data["by_region"]["rows"]] == ["North", "South"]


def test_literal_card_and_missing_tooltip_do_not_block_the_primary_visual(service, monkeypatch):
    upload = _pbix([
        _visual("notice", "card", 0, 0, {"Values": [_ref("Orders", "Notice", True)]}),
        _visual("snapshot", "multiRowCard", 400, 0, {"Values": [_ref("Refresh", "RefreshDate")]}),
        _visual("orders", "clusteredColumnChart", 0, 240, {
            "Category": [_ref("Orders", "Region")],
            "Y": [_ref("Orders", "Orders", True)],
            "Tooltips": [_ref("Orders", "Missing tooltip")],
        }),
    ])
    original = extract.extract_pbix

    def with_model(path, file_name):
        result = original(path, file_name)
        result["measures"] = [{"table": "Orders", "name": "Notice", "expression": '"For review only"'}]
        result["snapshot_refresh"] = {"Refresh": {"RefreshDate": "Refresh date: 01-Jun-2026 10:00:00"}}
        return result

    monkeypatch.setattr(extract, "extract_pbix", with_model)
    ingestion = asyncio.run(service.ingest("me", "sales", "Sales.pbix", upload))
    report_id = asyncio.run(service.publish("me", ingestion["id"]))["report_id"]
    definition, _ = asyncio.run(service.definition(report_id))
    visuals = {visual["id"]: visual for visual in definition["pages"][0]["visuals"]}
    card, snapshot, chart = (visuals[name] for name in ("notice", "snapshot", "orders"))
    assert card["widget_kind"] == "NOTE@1"
    assert card["config"]["content"] == "For review only"
    assert snapshot["widget_kind"] == "NOTE@1"
    assert snapshot["title"] == "Power BI snapshot"
    assert snapshot["config"]["content"] == "Refresh date: 01-Jun-2026 10:00:00"
    assert chart["status"] == "READY" and chart["notes"]
    data = asyncio.run(service.page_data(report_id, "p1", {}))
    assert "notice" not in data["visuals"]
    assert "snapshot" not in data["visuals"]
    assert [row["Region"] for row in data["visuals"]["orders"]["rows"]] == ["North", "South"]


def test_a_rejected_lakebase_query_leaves_other_widgets_available(service, monkeypatch):
    _, report_id = _publish(service)
    original = FakeProvider.query

    async def query(self, spec):
        if spec.dimensions == ("Region",) and spec.measures:
            raise LakebaseError("query_table rejected one chart")
        return await original(self, spec)

    monkeypatch.setattr(FakeProvider, "query", query)
    data = asyncio.run(service.page_data(report_id, "p1", {}))["visuals"]
    assert data["by_region"]["status"] == "error"
    assert data["closed"]["status"] == "ok"


def test_a_saved_chart_groups_a_column_only_once(monkeypatch):
    original = FakeProvider.query

    async def query(self, spec):
        assert spec.dimensions == ("Region",)
        return await original(self, spec)

    monkeypatch.setattr(FakeProvider, "query", query)
    plan = {
        "kind": "COMBO_CHART", "dataset": "orders", "category": "Region", "series": "Region",
        "values": [{"kind": "simple", "label": "Orders", "column": "Order ID", "agg": "count"}],
        "fixed_filters": [], "order": [], "limit": 12,
    }
    data = asyncio.run(run_plan(FakeProvider(), plan, []))
    assert data["status"] == "ok"
    assert [column["role"] for column in data["columns"]] == ["category", "value"]


def test_slicer_state_and_cache(service):
    _, report_id = _publish(service)
    body = {"filter_state": {"p1.slicer": ["South"]}}
    first = asyncio.run(service.page_data(report_id, "p1", body))["visuals"]["closed"]
    again = asyncio.run(service.page_data(report_id, "p1", body))["visuals"]["closed"]
    assert first["rows"][0]["Closed %"] == 100.0 and not first["cached"] and again["cached"]


def test_unreadable_upload_is_a_422(service):
    with pytest.raises(ReportError) as error:
        asyncio.run(service.ingest("me", "sales", "broken.pbix", b"not a zip"))
    assert error.value.status == 422


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ({"op": "GT", "field": {"table": "Orders", "name": "Amount"}, "value": 5}, [("Amount", "gt", 5)]),
        (
            {"op": "BETWEEN", "field": {"table": "Orders", "name": "Amount"}, "low": 1, "high": 9},
            [("Amount", "gte", 1), ("Amount", "lte", 9)],
        ),
        (
            {"op": "NOT", "of": {"op": "IN", "fields": [{"table": "Orders", "name": "Status"}], "values": [["Open"]]}},
            [("Status", "ne", "Open")],
        ),
        (
            {"op": "NOT", "of": {"op": "EQ", "field": {"table": "Orders", "name": "Status"}, "value": "Open"}},
            [("Status", "ne", "Open")],
        ),
        (
            {"op": "NOT", "of": {"op": "EQ", "field": {"table": "Orders", "name": "Status"}, "value": None}},
            [("Status", "notnull", None)],
        ),
        (
            {"op": "EQ", "field": {"table": "Orders", "name": "Status"}, "value": None},
            [("Status", "isnull", None)],
        ),
    ],
)
def test_filter_conditions_convert(condition, expected):
    mapping = binding.FieldMapping(
        tables={"Orders": {"dataset": "orders"}},
        columns={"Orders.Amount": {"column": "Amount"}, "Orders.Status": {"column": "Status"}},
    )
    converted, _reason = binding._convert(condition, "orders", mapping)
    assert [(f["column"], f["op"], f["value"]) for f in converted or []] == expected


def test_or_filter_is_named_not_dropped():
    converted, reason = binding._convert({"op": "OR", "of": []}, "orders", binding.FieldMapping())
    assert converted is None and "or filter" in (reason or "")


def test_grid_packs_without_overlap():
    visuals = [
        {"id": str(i), "kind": "BAR_CHART", "position": {"x": x, "y": y, "w": 600, "h": 240}}
        for i, (x, y) in enumerate([(0, 0), (500, 10), (0, 260)])
    ]
    placed = grid.place(visuals, 1280)
    cells = [
        (c, r)
        for box in placed.values()
        for c in range(box["x"], box["x"] + box["w"])
        for r in range(box["y"], box["y"] + box["h"])
    ]
    assert len(cells) == len(set(cells)) and all(b["x"] + b["w"] <= 12 for b in placed.values())


def test_legacy_layout_falls_back(tmp_path):
    layout = {
        "sections": [
            {
                "name": "s1",
                "displayName": "Legacy",
                "visualContainers": [
                    {
                        "x": 0,
                        "y": 0,
                        "width": 300,
                        "height": 200,
                        "config": json.dumps(
                            {
                                "name": "v1",
                                "singleVisual": {
                                    "visualType": "barChart",
                                    "projections": {"Category": [{"queryRef": "o.Region"}]},
                                    "prototypeQuery": {
                                        "From": [{"Name": "o", "Entity": "Orders"}],
                                        "Select": [
                                            {
                                                "Column": {
                                                    "Expression": {"SourceRef": {"Source": "o"}},
                                                    "Property": "Region",
                                                },
                                                "Name": "o.Region",
                                            }
                                        ],
                                    },
                                },
                            }
                        ),
                    }
                ],
            }
        ]
    }
    path = tmp_path / "legacy.pbix"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Report/Layout", json.dumps(layout).encode("utf-16-le"))
    extraction = extract.extract_pbix(path)
    assert extraction["format"] == extract.LEGACY
    assert extraction["pages"][0]["visuals"][0]["fields"][0]["name"] == "Region"


def test_routes_return_etag_and_304(service, monkeypatch):
    monkeypatch.setattr(routes, "_service", service)
    monkeypatch.setattr(routes, "_owner", lambda request: "me")
    monkeypatch.setattr(routes.registry, "dataset_provider", lambda domain: SimpleNamespace())
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    _, report_id = _publish(service)
    first = client.get(f"/api/reports/{report_id}")
    assert first.status_code == 200 and "dataset" not in json.dumps(first.json()["pages"][0]["visuals"][0])
    again = client.get(f"/api/reports/{report_id}", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    assert client.post(f"/api/reports/{report_id}/pages/nope/data", json={}).status_code == 404


def test_report_keeps_saved_layout_when_catalogue_is_unavailable(service, monkeypatch):
    monkeypatch.setattr(routes, "_service", service)
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    _, report_id = _publish(service)
    path = f"/api/reports/{report_id}"
    ready = client.get(path)

    async def unavailable(definition):
        raise LakebaseError("catalogue offline")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_definition_catalog", unavailable)
        fallback = client.get(path, headers={"If-None-Match": ready.headers["etag"]})
        assert fallback.status_code == 200
        assert fallback.headers["cache-control"] == "private, no-store"
        assert "etag" not in fallback.headers
        assert fallback.json()["data_unavailable"] is True
        assert fallback.json()["pages"][0]["id"] == ready.json()["pages"][0]["id"]
        assert fallback.json()["pages"][0]["visuals"][0]["id"] == ready.json()["pages"][0]["visuals"][0]["id"]

    assert "data_unavailable" not in client.get(path).json()


def test_report_dispatch_applies_saved_widget_bindings(service, monkeypatch):
    monkeypatch.setattr(routes, "_service", service)
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    _, report_id = _publish(service)
    path = f"/api/reports/{report_id}/dispatch"

    opened = client.post(path, json={"page_id": "p1", "version": 1})
    assert opened.status_code == 200
    assert opened.json()["visuals"]["closed"]["rows"] == [{"Closed %": 75.0}]

    selected = client.post(
        path,
        json={
            "page_id": "p1",
            "version": 1,
            "filter_state": {"p1.slicer": ["South"]},
            "cross_filter": {"visual_id": "by_region", "value": "South"},
            "visual_ids": ["closed"],
        },
    )
    assert selected.status_code == 200
    assert selected.json()["cross_filter"] == {"visual_id": "by_region", "value": "South"}
    assert list(selected.json()["visuals"]) == ["closed"]
    result = selected.json()["visuals"]["closed"]
    assert result["rows"] == [{"Closed %": 100.0}]
    assert result["applied_filters"] == ["p1.slicer"]
    assert result["cross_filtered"] is True
    assert client.post(path, json={"page_id": "p1", "version": 2}).status_code == 404
    assert client.post(path, json={"page_id": "missing", "version": 1}).status_code == 404


def test_one_pie_and_row_drillthrough_share_the_published_report(tmp_path, monkeypatch):
    library = tmp_path / "one-library.json"
    template = {
        "kind": "WIDGET", "status": "PUBLISHED", "definition_id": "bbd9312f-abb6-41ed-83d0-b8d59165d31c",
        "definition_key": "PIE_CHART", "version": 3, "name": "Pie chart",
        "template_config": {"category": "chart", "renderer": "pie", "options": {"showLegend": True},
                            "data": {"minSources": 1, "maxSources": 1, "mappingFields": ["category", "value"]}},
    }
    library.write_text(json.dumps([template]))
    monkeypatch.setenv("BYOP_ONE_LIBRARY_SNAPSHOT", str(library))
    test_service = ReportService(ReportStore(":memory:"), lambda domain: FakeProvider())
    monkeypatch.setattr(routes, "_service", test_service)
    monkeypatch.setattr(routes, "_owner", lambda request: "me")
    app = FastAPI()
    app.include_router(routes.router)
    app.include_router(one_routes.router)
    client = TestClient(app)
    fields = {"Values": [_ref("Orders", "Region"), _ref("Orders", "Order ID")]}
    source = _visual("source", "tableEx", 0, 0, fields)
    pie = _visual("pie", "pieChart", 0, 160, {
        "Category": [_ref("Orders", "Region")], "Y": [_ref("Orders", "Orders", True)],
    })
    detail = _visual("detail", "tableEx", 0, 0, fields)
    field = {"Column": {"Expression": {"SourceRef": {"Entity": "Orders"}}, "Property": "Region"}}
    pbix = _pbix([source, pie], [detail], page_bindings={
        "p2": {"type": "Drillthrough", "parameters": [{"fieldExpr": field}]},
    })
    upload = client.post("/api/report-ingestions", data={"domain": "l3"}, files={"file": ("Test.pbix", pbix)})
    assert upload.status_code == 200, upload.text
    published = client.post(f"/api/report-ingestions/{upload.json()['id']}/publish", json={})
    assert published.status_code == 200, published.text
    path = f"/api/reports/{published.json()['report_id']}"
    output = client.get(path).json()
    page = output["pages"][0]
    pie_widget = next(v for v in page["visuals"] if v["id"] == "pie")
    assert pie_widget["widget_kind"] == "PIE_CHART@3"
    assert output["widget_definitions"]["PIE_CHART@3"] == template
    widgets = client.get("/api/v1/one-widgets", params={"dashboard_id": page["dashboard_id"]})
    assert widgets.json()["data"]["total_count"] == 1
    widget = widgets.json()["data"]["widgets"][0]
    assert widget["widget_definition_id"] == template["definition_id"]
    assert widget["data_source"]["sources"][0]["connector"] == "mcp-central-reporting"
    assert widget["config"]["mapping"] == {"category": "Region", "value": "widget_value"}
    data = client.get("/api/v1/one-widget-data", params={"widget_id": pie_widget["widget_id"]}).json()["data"]
    assert data["chart_data"] == [{"category": "North", "value": 2}, {"category": "South", "value": 2}]
    assert data["config"]["options"] == template["template_config"]["options"]

    selected = client.post(path + "/dispatch", json={
        "page_id": "p1", "cross_filter": {"visual_id": "source", "column": "Region", "value": "North"},
    }).json()
    assert selected["visuals"]["pie"]["rows"] == [{"Region": "North", "Orders": 2}]
    click = {"page_id": "p1", "widget_id": "source", "drill": {"action_id": "p2", "value": "South"}}
    drilled = client.post(path + "/dispatch", json=click)
    assert drilled.status_code == 200, drilled.text
    assert drilled.json()["page_id"] == "p2"
    assert drilled.json()["filter_state"] == {"p2.drillthrough": ["South"]}
    assert {row["Region"] for row in drilled.json()["visuals"]["detail"]["rows"]} == {"South"}
    assert client.post(path + "/dispatch", json={**click, "widget_id": "pie"}).status_code == 422


def test_one_routes_forward_dashboard_and_space_contracts(service, monkeypatch):
    monkeypatch.setattr(routes, "_service", service)
    monkeypatch.setenv("ONE_DASHBOARDING_API_BASE", "https://dashboarding.example/dashboards/api/v1")
    requests = []

    def upstream(request):
        requests.append(request)
        return httpx.Response(200, json={"status": "success", "data": {"dashboards": []}})

    async_client = httpx.AsyncClient
    monkeypatch.setattr(one_routes.httpx, "AsyncClient", lambda **kwargs: async_client(
        transport=httpx.MockTransport(upstream), **kwargs,
    ))
    app = FastAPI()
    app.include_router(one_routes.router)
    client = TestClient(app)
    path = "/api/v1/one-dashboards"
    assert client.get(path).status_code == 401
    headers = {"Authorization": "Bearer testing", "App_auth_token": "testing-app"}
    for dashboard_type in ("DASHBOARD", "SPACE"):
        response = client.get(path, params={"dashboard_type": dashboard_type}, headers=headers)
        assert response.json() == {"status": "success", "data": {"dashboards": []}}
        assert requests[-1].url.path == "/dashboards/api/v1/one-dashboards"
        assert requests[-1].url.params["dashboard_type"] == dashboard_type
        assert requests[-1].headers["app_auth_token"] == "testing-app"
    payload = {"dashboards": [{"dashboard_title": "Review", "dashboard_type": "SPACE"}]}
    assert client.post(path, headers=headers, json=payload).status_code == 200
    assert requests[-1].method == "POST" and json.loads(requests[-1].content) == payload


def _button(name, kind, target=None):
    properties = {"show": {"expr": {"Literal": {"Value": "true"}}}, "type": {"expr": {"Literal": {"Value": f"'{kind}'"}}}}
    if target:
        prop = "bookmark" if kind == "Bookmark" else "navigationSection"
        properties[prop] = {"expr": {"Literal": {"Value": f"'{target}'"}}}
    raw = _visual(name, "actionButton", 0, 0, {})
    raw["visual"]["visualContainerObjects"] = {"visualLink": [{"properties": properties}]}
    return raw


def test_published_button_dispatches_only_its_saved_action(service, monkeypatch):
    monkeypatch.setattr(routes, "_service", service)
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    card = _visual("closed", "card", 0, 120, {"Values": [_ref("Orders", "Closed %", True)]})
    file = _pbix(
        [_button("details", "PageNavigation", "p2"), _button("external", "WebUrl"), card],
        [_button("back", "Back"), card],
    )
    ingestion = asyncio.run(service.ingest("me", "sales", "Sales.pbix", file))
    report = asyncio.run(service.publish("me", ingestion["id"]))
    path = f"/api/reports/{report['report_id']}"
    definition = client.get(path).json()
    button = next(v for v in definition["pages"][0]["visuals"] if v["id"] == "details")
    assert button["widget_kind"] == "NAVIGATION_BUTTON@1"
    assert definition["widget_definitions"][button["widget_kind"]]["template_config"]["data"]["maxSources"] == 0
    assert button["config"]["action"]["page_id"] == "p2"

    forward = client.post(path + "/dispatch", json={"page_id": "p1", "widget_id": "details", "version": 1})
    assert forward.status_code == 200 and forward.json()["page_id"] == "p2"
    assert forward.json()["visuals"]["closed"]["rows"] == [{"Closed %": 75.0}]
    assert "back" not in forward.json()["visuals"]
    back = client.post(path + "/dispatch", json={"page_id": "p2", "widget_id": "back", "previous_page_id": "p1"})
    assert back.status_code == 200 and back.json()["page_id"] == "p1"
    assert client.post(path + "/dispatch", json={"page_id": "p1", "widget_id": "external"}).status_code == 422
    assert client.post(
        path + "/dispatch", json={"page_id": "p1", "widget_id": "details", "target_page_id": "p1"}
    ).status_code == 422


def test_bookmark_button_applies_its_saved_slicer_selection(service):
    selection = {
        "From": [{"Name": "o", "Entity": "Orders", "Type": 0}],
        "Where": [{
            "Condition": {"In": {
                "Expressions": [{"Column": {
                    "Expression": {"SourceRef": {"Source": "o"}}, "Property": "Region",
                }}],
                "Values": [[{"Literal": {"Value": "'South'"}}]],
            }},
        }],
    }
    file = _pbix(
        [
            _button("bookmark", "Bookmark", "south"),
            _visual("slicer", "slicer", 0, 30, {"Values": [_ref("Orders", "Region")]}),
            _visual("closed", "card", 0, 120, {"Values": [_ref("Orders", "Closed %", True)]}),
        ],
        bookmarks={"south": {
            "displayName": "South",
            "options": {"suppressDisplay": True, "suppressActiveSection": True},
            "explorationState": {"activeSection": "p1", "sections": {"p1": {"visualContainers": {"slicer": {
                "singleVisual": {"objects": {"merge": {"general": [
                    {"properties": {"filter": {"filter": selection}}},
                ]}}},
            }}}}},
        }},
    )
    ingestion = asyncio.run(service.ingest("me", "sales", "Sales.pbix", file))
    report = asyncio.run(service.publish("me", ingestion["id"]))
    selected = asyncio.run(service.dispatch(report["report_id"], "p1", {"version": 1, "widget_id": "bookmark"}))
    assert selected["filter_state"] == {"p1.slicer": ["South"]}
    assert selected["visuals"]["closed"]["rows"] == [{"Closed %": 100.0}]
