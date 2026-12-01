"""Verify the demo's clinical-quality story at the shared query boundary."""

import asyncio

import pytest

from central_reporting_agent.framework.datasets import Filter, Measure, QuerySpec, QuerySpecError
from central_reporting_domain_gsq_quality import qc_data
from central_reporting_domain_gsq_quality.qc_showcase import DOMAIN, DESCRIPTIONS, QcShowcaseDatasets


@pytest.fixture(params=["memory", "sqlite"])
def provider(request, tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DATA_STORAGE", request.param)
    monkeypatch.setenv("DEMO_DATA_DIR", str(tmp_path))
    return QcShowcaseDatasets()


def query(provider, dataset, case=None, **kwargs):
    filters = (Filter("Exception ID", "eq", case),) if case else ()
    return asyncio.run(provider.query(QuerySpec(dataset=dataset, filters=filters, **kwargs)))


def test_every_table_round_trips_with_synthetic_provenance(provider):
    for name in DESCRIPTIONS:
        result = query(provider, name)
        assert list(result.rows) == qc_data.table(name)[:500]
        assert provider.fixture.table(name) == qc_data.table(name)
        assert result.meta["demo"] is True
        assert result.meta["domain"] == "qc_showcase"
    assert DOMAIN.app["home"] == "/qc"
    assert DOMAIN.assistant_id == "qc_showcase"


def test_every_case_has_connected_evidence_and_decision_context(provider):
    cases = query(provider, "exceptions").rows
    ids = {c["Exception ID"] for c in cases}
    for name in ("exceptions", "signals", "observations", "evidence", "decision_context", "decision_options", "history"):
        assert {r["Exception ID"] for r in query(provider, name).rows} == ids
    for case in cases:
        case_id = case["Exception ID"]
        assert len(query(provider, "evidence", case_id).rows) == 5
        assert len(query(provider, "decision_context", case_id).rows) == 5
        assert case["Shortfall Days"] == case["Days to Release"] - case["Days of Cover"]
        observations = query(provider, "observations", case_id, order=("Period",)).rows
        assert len(observations) == 12
        assert observations[-1]["Actual"] == case["Actual"]
        assert case["Source Record"] in query(provider, "signals", case_id).rows[0]["Source Record"]


def test_pack_completeness_is_derived_from_evidence(provider):
    case = query(provider, "exceptions", "QC-003").rows[0]
    evidence = query(provider, "evidence", "QC-003").rows
    assert case["Actual"] == 100 * sum(r["Status"] == "Verified" for r in evidence) / len(evidence)
    assert case["Kind"] == "Forecast"
    assert "not an OOS" in case["Rule"]


def test_query_scopes_aggregates_and_limits(provider):
    result = query(provider, "observations", "QC-001", dimensions=("Period",),
                   measures=(Measure("Actual", "avg", "Actual"),), order=("-Period",), limit=1)
    assert result.rows == ({"Period": "2026-10-25", "Actual": 96.1},)
    with pytest.raises(QuerySpecError, match="Unknown columns"):
        query(provider, "exceptions", dimensions=("unknown",))
    with pytest.raises(ValueError, match="unknown dataset"):
        query(provider, "arbitrary_table")
    grouped = query(provider, "evidence", dimensions=("Source System",),
                    measures=(Measure("Source Record", "count", "records"),), order=("-records",))
    assert sum(r["records"] for r in grouped.rows) == 15


def test_example_canvas_renders_from_provider(provider, monkeypatch):
    from central_reporting_agent import canvas_datasets
    from central_reporting_agent.framework import registry

    monkeypatch.setattr(registry, "dataset_provider", lambda domain: provider if domain == "qc_showcase" else None)
    spec = {"kind": "dataChart", "domain": "qc_showcase", "chartType": "line", "x": "Period", "y": "Actual",
            "query": {"dataset": "observations", "dimensions": ["Period"],
                      "measures": [{"column": "Actual", "agg": "avg", "label": "Actual"}],
                      "filters": [{"column": "Exception ID", "op": "eq", "value": "QC-001"}], "order": ["Period"]}}
    rendered = asyncio.run(canvas_datasets.build_chart(spec))
    # The renderer may wrap the chart with a title, but it must plot all 12 observations.
    chart = rendered if rendered["type"] == "Chart" else next(c for c in rendered["children"] if c["type"] == "Chart")
    assert len(chart["options"]["series"][0]["data"]) == 12


def test_analytics_are_large_linked_and_reconciled(provider):
    from collections import Counter

    tests = provider.fixture.table("lab_tests")
    assert len(tests) > 9000
    assert len({r["Test ID"] for r in tests}) == len(tests)
    instruments = {r["Instrument ID"] for r in provider.fixture.table("instruments")}
    assert all(r["Instrument ID"] in instruments for r in tests)
    assert len({r["Site"] for r in tests}) == 6
    assert len({r["Month"] for r in tests}) == 12
    for row in tests:
        assert (row["Turnaround Hours"] is not None) == (row["Status"] == "Completed")
        assert not row["Overdue"] or row["Status"] != "Completed"
        assert row["Completed Date"] is None or row["Completed Date"] < "2026-10-26"
    lot_states = {}
    for row in tests:
        key = row["Site"], row["Lot Number"]
        assert row["Lot Status"] == lot_states.setdefault(key, row["Lot Status"])
    totals = Counter((r["Site"], r["Month"]) for r in tests)
    completed = Counter((r["Site"], r["Month"]) for r in tests if r["Status"] == "Completed")
    on_time = Counter((r["Site"], r["Month"]) for r in tests if r["On Time"])
    for row in provider.fixture.table("quality_monthly"):
        key = row["Site"], row["Month"]
        assert row["Tests"] == totals[key]
        assert row["Completed Tests"] == completed[key]
        assert row["Tests"] == row["Completed Tests"] + row["Open Tests"]
        assert row["Completed Tests"] == row["On Time Tests"] + row["Late Completed Tests"]
        assert row["On Time %"] == round(100 * on_time[key] / completed[key], 2)
    for row in provider.fixture.table("turnaround_monthly"):
        hours = [t["Turnaround Hours"] for t in tests if t["Site"] == row["Site"]
                 and t["Month"] == row["Month"] and t["Test Type"] == row["Test Type"]
                 and t["Status"] == "Completed"]
        assert row["Completed Tests"] == len(hours)
        assert row["Total Turnaround Hours"] == round(sum(hours), 1)
        assert row["Average Turnaround Hours"] == round(sum(hours) / len(hours), 2)
    # Aggregation runs over the full dataset before applying a result limit.
    result = query(provider, "lab_tests", measures=(Measure("Test ID", "count", "Tests"),), limit=1)
    assert result.rows[0]["Tests"] == len(tests)
    assert query(provider, "lab_tests", limit=2).meta["truncated"] is True


def test_network_rates_and_capacity_use_their_real_denominators(provider):
    monthly = provider.fixture.table("quality_monthly")
    for row in provider.fixture.table("network_monthly"):
        sites = [r for r in monthly if r["Month"] == row["Month"]]
        assert row["Tests"] == sum(r["Tests"] for r in sites)
        assert row["On Time %"] == round(100 * sum(r["On Time Tests"] for r in sites) / sum(r["Completed Tests"] for r in sites), 2)
    for row in provider.fixture.table("instrument_monthly"):
        assert row["Available Hours"] + row["Downtime Hours"] == row["Planned Hours"]
        assert 0 <= row["Availability %"] <= 100
    assert len(provider.fixture.table("instrument_monthly")) == 576


def test_em_flags_and_case_links_are_consistent(provider):
    rows = provider.fixture.table("em_readings")
    assert len(rows) == 2497
    for row in rows:
        assert row["Excursions"] == int(row["CFU"] > row["Action Limit"])
        assert row["Alerts"] == int(row["Alert Limit"] < row["CFU"] <= row["Action Limit"])
    hero = query(provider, "lab_tests", "QC-001").rows[0]
    assert hero["Status"] == "Completed" and hero["Lot Status"] == "Quality hold"
    assert hero["Outcome"] == "OOS" and not hero["Right First Time"]
    capa = query(provider, "capa_actions", "QC-002").rows[0]
    assert capa["CAPA ID"] == "CAPA-2026-0204" and capa["Effectiveness Outcome"] == "Fail"
