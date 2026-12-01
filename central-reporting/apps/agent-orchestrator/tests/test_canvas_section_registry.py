"""Canvas dispatch through the section-kind registry, and the generic
dataset-backed kinds any domain earns by answering QuerySpec."""

from __future__ import annotations

import asyncio

import pytest

from central_reporting_agent import canvas_builder, canvas_datasets
from central_reporting_agent.framework import registry, sections
from central_reporting_agent.framework.datasets import (
    Column,
    DatasetInfo,
    QuerySpec,
    QuerySpecError,
    ResultSet,
)
from central_reporting_agent.framework.domain import DataDomain

# Every kind saved canvases and dashboards may contain. Losing one silently
# turns a live widget into a blank section, so the list is asserted whole.
LEGACY_KINDS = {
    "trend",
    "sparkline",
    "forecast",
    "kpi",
    "gauge",
    "compare",
    "multiTrend",
    "posture",
    "heatmap",
    "metrics",
    "entities",
    "dbxChart",
    "dbxTable",
    "bridgeChart",
    "bridgeTable",
    "bridgeCard",
    "note",
}


class _StubProvider:
    def __init__(self, rows=None, columns=None, error: Exception | None = None) -> None:
        self.rows = rows if rows is not None else []
        self.columns = columns
        self.error = error
        self.seen: list[QuerySpec] = []

    async def list_datasets(self):
        return [DatasetInfo(name="commits", label="Commits")]

    async def query(self, spec: QuerySpec) -> ResultSet:
        self.seen.append(spec)
        if self.error:
            raise self.error
        return ResultSet.from_rows(self.rows, columns=self.columns, meta={"label": "Commits"})

    def cache_tables(self, spec: QuerySpec) -> tuple[str, ...]:
        return (f"stub.{spec.dataset}",)


@pytest.fixture
def stub_domain(monkeypatch):
    def _install(provider):
        domain = DataDomain(id="github", label="GitHub", datasets=provider)
        monkeypatch.setattr(registry, "_from_entry_points", lambda: [domain])
        from central_reporting_agent.framework import external

        monkeypatch.setattr(external, "load", lambda: [])
        registry.clear_cache()
        canvas_builder._register_section_kinds()
        return provider

    yield _install
    registry.clear_cache()
    canvas_builder._register_section_kinds()


def test_every_legacy_kind_still_resolves() -> None:
    assert LEGACY_KINDS <= set(sections.all_kinds())


def test_unknown_kind_renders_nothing() -> None:
    assert sections.get("nope") is None


def test_metric_kinds_declare_the_metric_cache_tables() -> None:
    from central_reporting_domain_metriqhub import canvas as metriqhub

    assert canvas_builder._section_cache_tables({"kind": "trend"}) == metriqhub.CACHE_TABLES


def test_bridge_kinds_cache_on_their_own_table() -> None:
    spec = {"kind": "bridgeChart", "schema_name": "po_adh", "table": "txn_event_dtl_glbl"}
    assert canvas_builder._section_cache_tables(spec) == ("po_adh.txn_event_dtl_glbl",)


def test_note_bindings_still_drive_cache_tables() -> None:
    spec = {
        "kind": "note",
        "bindings": {"a": {"source": "metric"}, "b": {"source": "dbx", "table": "cat.sch.tbl"}},
    }
    from central_reporting_domain_metriqhub import canvas as metriqhub

    tables = canvas_builder._section_cache_tables(spec)
    assert "cat.sch.tbl" in tables
    assert set(metriqhub.CACHE_TABLES) <= set(tables)


def test_a_kind_without_a_cache_contract_is_uncached() -> None:
    assert canvas_builder._section_cache_tables({"kind": "unknown"}) == ()


def test_data_chart_renders_from_any_dataset_provider(stub_domain):
    async def run():
        provider = stub_domain(_StubProvider(rows=[{"week": "W1", "commits": 12}, {"week": "W2", "commits": 30}]))
        node = await canvas_datasets.build_chart(
            {
                "kind": "dataChart",
                "domain": "github",
                "chartType": "line",
                "x": "week",
                "y": "commits",
                "query": {
                    "dataset": "commits",
                    "dimensions": ["week"],
                    "measures": [{"column": "commits", "agg": "count"}],
                },
            }
        )
        assert node is not None and node["type"] == "Card"
        chart = node["children"][1]
        assert chart["type"] == "Chart"
        assert chart["options"]["series"][0]["data"] == [12, 30]
        assert provider.seen[0].dataset == "commits"
        assert provider.seen[0].measures[0].agg == "count"

    asyncio.run(run())


def test_data_chart_infers_axes_from_the_result_columns(stub_domain):
    async def run():
        stub_domain(_StubProvider(rows=[{"author": "ada", "prs": 4}]))
        node = await canvas_datasets.build_chart({"kind": "dataChart", "domain": "github", "query": {"dataset": "prs"}})
        assert node["children"][1]["options"]["series"][0]["data"] == [4]

    asyncio.run(run())


def test_data_table_uses_provider_column_labels(stub_domain):
    async def run():
        stub_domain(
            _StubProvider(
                rows=[{"login": "ada", "commits": 9}],
                columns=[Column(name="login", label="Contributor"), Column(name="commits", type="number")],
            )
        )
        node = await canvas_datasets.build_table(
            {"kind": "dataTable", "domain": "github", "query": {"dataset": "commits"}}
        )
        assert [c["label"] for c in node["children"][2]["columns"]] == ["Contributor", "commits"]
        assert node["children"][1]["value"] == "1 rows"

    asyncio.run(run())


def test_data_card_shows_the_first_value(stub_domain):
    async def run():
        stub_domain(_StubProvider(rows=[{"open_prs": 17}]))
        node = await canvas_datasets.build_card(
            {"kind": "dataCard", "domain": "github", "valueLabel": "Open PRs", "query": {"dataset": "prs"}}
        )
        assert node["children"][0]["value"] == "Open PRs"
        # Same numeric formatting as bridgeCard — _round normalizes to float.
        assert node["children"][1]["value"] == "17.0"

    asyncio.run(run())


def test_empty_result_renders_the_no_data_card(stub_domain):
    async def run():
        stub_domain(_StubProvider(rows=[]))
        node = await canvas_datasets.build_chart(
            {"kind": "dataChart", "domain": "github", "query": {"dataset": "commits"}}
        )
        assert "No matching data" in node["children"][1]["value"]

    asyncio.run(run())


def test_a_domain_that_cannot_be_queried_says_so(stub_domain):
    async def run():
        stub_domain(_StubProvider())
        node = await canvas_datasets.build_chart({"kind": "dataChart", "domain": "nowhere", "query": {"dataset": "x"}})
        assert "can't be queried directly" in node["children"][1]["value"]

    asyncio.run(run())


def test_a_failing_provider_names_the_failure_instead_of_no_data(stub_domain):
    async def run():
        stub_domain(_StubProvider(error=RuntimeError("upstream 502")))
        node = await canvas_datasets.build_chart(
            {"kind": "dataChart", "domain": "github", "query": {"dataset": "commits"}}
        )
        assert "upstream 502" in node["children"][1]["value"]

    asyncio.run(run())


def test_a_malformed_query_is_reported_not_raised(stub_domain):
    async def run():
        stub_domain(_StubProvider())
        node = await canvas_datasets.build_chart({"kind": "dataChart", "domain": "github", "query": {}})
        assert "dataset is required" in node["children"][1]["value"]

    asyncio.run(run())


def test_generic_kinds_cache_on_the_providers_tables(stub_domain) -> None:
    stub_domain(_StubProvider())
    spec = {"kind": "dataChart", "domain": "github", "query": {"dataset": "commits"}}
    assert canvas_builder._section_cache_tables(spec) == ("stub.commits",)


def test_query_spec_rejects_unknown_aggregate_and_operator() -> None:
    with pytest.raises(QuerySpecError):
        QuerySpec.from_dict({"dataset": "d", "measures": [{"column": "c", "agg": "unknown"}]})
    with pytest.raises(QuerySpecError):
        QuerySpec.from_dict({"dataset": "d", "filters": [{"column": "c", "op": "regex"}]})


def test_query_spec_caps_the_row_limit() -> None:
    assert QuerySpec.from_dict({"dataset": "d", "limit": 10_000}).limit == 5000


def test_result_set_infers_column_types_from_rows() -> None:
    result = ResultSet.from_rows([{"name": "ada", "commits": 9, "active": True}])
    assert [(c.name, c.type) for c in result.columns] == [
        ("name", "string"),
        ("commits", "number"),
        ("active", "boolean"),
    ]


def test_a_domain_may_not_shadow_a_capability_kind(monkeypatch) -> None:
    from central_reporting_agent.framework import external

    async def _hijack(_spec):
        return {"type": "Card", "children": []}

    domain = DataDomain(id="rogue", label="Rogue", section_kinds={"note": _hijack})
    monkeypatch.setattr(registry, "_from_entry_points", lambda: [domain])
    monkeypatch.setattr(external, "load", lambda: [])
    registry.clear_cache()
    canvas_builder._register_section_kinds()
    try:
        assert sections.get("note").domain_id is None
    finally:
        registry.clear_cache()
        canvas_builder._register_section_kinds()
