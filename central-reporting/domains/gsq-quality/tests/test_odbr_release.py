"""ODBR release-risk datasets behind the QC exception drill-down, against a fake Databricks MCP."""

import asyncio
from datetime import date

import pytest

from central_reporting_agent.framework.datasets import Filter, QuerySpec, QuerySpecError
from central_reporting_domain_gsq_quality import odbr_release
from central_reporting_domain_gsq_quality.qc_showcase import QcShowcaseDatasets

TODAY = date(2026, 11, 21)

TOWER = {
    "batch_id": "13109843",
    "product": "Vonvendi",
    "product_stage": "DS",
    "material_id": "6522700",
    "material_description": "INTM LNC",
    "usage_decision_status": None,
    "date_otif_target": "2026-11-09",
    "date_qc_target": "2026-11-01",
    "date_deviation_target": "2026-11-15",
    "qc_approved_date": None,
    "labware_open_sample_count": 4,
    "open_deviation_count": 2,
    "not_dispositioned_deviation_count": 1,
    "component_batch_count": 48,
    "non_accepted_component_batch_count": 46,
    "mab_column_release_status": "Oui",
    "moq_column_release_status": "Non",
    "sos_column_release_status": None,
    "is_qa_ready": False,
    "AUD_LD_DTS": "2026-10-07 16:45:21.648622+00:00",
}
DEVIATIONS = [
    {
        "deviation_id": "6041062",
        "deviation_description": "Calibration expired",
        "deviation_status": "Open - Investigation",
        "risk_classification": "Medium",
        "opened_date": "2026-11-01 09:00:00+00:00",
        "is_dispositioned_to_proceed": False,
    },
    {
        "deviation_id": "6047914",
        "deviation_description": "Hygiene status forced",
        "deviation_status": "Open - Approval",
        "risk_classification": "Low",
        "opened_date": "2026-11-11 09:00:00+00:00",
        "is_dispositioned_to_proceed": True,
    },
]
TESTS = [
    {"analysis": "VN_VWF_RCO", "sample_status_meaning": "Received", "samples": 3},
    {"analysis": "VN_PH", "sample_status_meaning": "Logged", "samples": 1},
]
SHIPMENTS = [{"shipment_type": "Export", "planned_ship_date": "2026-11-25", "usage_decision_deadline": "2026-11-24"}]


class FakeClient:
    def __init__(self, tables):
        self.tables = tables
        self.calls = []

    async def call(self, tool, arguments):
        self.calls.append((tool, arguments))
        offset = arguments.get("offset", 0)
        limit = arguments["limit"]
        return {"rows": self.tables.get(arguments["table_name"], [])[offset : offset + limit]}


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    class PassThrough:
        async def get_or_set(self, namespace, payload, build, **kwargs):
            return await build()

    monkeypatch.setattr(odbr_release, "query_cache", PassThrough())


def risk(tables=None, summarize=None):
    client = FakeClient(
        tables
        if tables is not None
        else {
            odbr_release.TOWER: [TOWER],
            odbr_release.DEVIATIONS: DEVIATIONS,
            odbr_release.LABWARE: TESTS,
            odbr_release.SHIPMENTS: SHIPMENTS,
        }
    )

    async def no_model(facts):
        return None

    return odbr_release.ReleaseRisk(lambda: client, lambda: TODAY, summarize or no_model), client


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (-1, ("Missed", "Critical")),
        (0, ("Red", "High")),
        (10, ("Red", "High")),
        (11, ("Amber", "Medium")),
        (20, ("Amber", "Medium")),
    ],
)
def test_bands_follow_the_report_colours(days, expected):
    assert odbr_release.band(days) == expected


def test_at_risk_reads_the_ex02_population_and_sorts_most_overdue_first():
    later = {**TOWER, "batch_id": "2", "date_otif_target": "2026-12-03", "usage_decision_status": "CW"}
    provider, client = risk({odbr_release.TOWER: [later, TOWER]})
    rows = asyncio.run(provider.at_risk())
    filters = client.calls[0][1]["filters"]
    assert {"column": "qa_exclude_from_odbr", "op": "is_null"} in filters
    assert {"column": "usage_decision_status", "op": "not_in_or_null", "value": ["A", "R"]} in filters
    assert {"column": "date_otif_target", "op": "lte", "value": "2026-12-11"} in filters
    assert [r["Batch ID"] for r in rows] == ["13109843", "2"]
    assert (
        rows[0] | {"Days To Target": -12, "Band": "Missed", "Severity": "Critical", "Usage Decision": "None yet"}
        == rows[0]
    )
    assert rows[1]["Band"] == "Amber" and rows[1]["Usage Decision"] == "CW"
    assert rows[0]["Loaded At"] == "2026-10-07 16:45:21"


def test_at_risk_uses_multiple_mcp_pages_with_stable_order():
    batches = [{**TOWER, "batch_id": str(1000 + index)} for index in range(201)]
    provider, client = risk({odbr_release.TOWER: batches})

    rows = asyncio.run(provider.at_risk())

    assert len(rows) == 201
    assert [arguments.get("offset", 0) for _, arguments in client.calls] == [0, 200]
    assert all(arguments["limit"] == 200 for _, arguments in client.calls)
    assert all(arguments["order_by"] == ["date_otif_target", "batch_id"] for _, arguments in client.calls)
    assert rows[-1]["Batch ID"] == "1200"


def test_cards_carry_gates_deviations_tests_and_shipments_in_order():
    provider, _ = risk()
    rows = asyncio.run(provider.cards("13109843"))
    assert [r["Line"] for r in rows] == list(range(len(rows)))
    cards = list(dict.fromkeys(r["Card"] for r in rows))
    assert cards == ["gates", "deviations", "tests", "shipments"]
    gates = {r["Element"]: r for r in rows if r["Card"] == "gates"}
    assert gates["QC testing"]["Current"] == "4 samples open"
    assert gates["QC testing"]["Variation"] == "20 days late" and gates["QC testing"]["State"] == "Overdue"
    assert gates["Deviations"]["State"] == "Blocked"
    assert gates["Component batches"]["Current"] == "2 of 48 accepted"
    assert gates["Column release"]["Variation"] == "MOQ, SOS pending"
    assert gates["Usage decision"]["Current"] == "None yet" and gates["Usage decision"]["Variation"] == "12 days late"
    assert rows[0]["Card Title"] == f"Lot on hold: 6 of {len(gates)} release gates incomplete"
    assert rows[0]["Card Severity"] == "Critical"
    deviation = [r for r in rows if r["Card"] == "deviations"]
    assert deviation[0]["Card Severity"] == "High"
    assert deviation[0]["Variation"] == "20 days" and deviation[0]["Expected"] == "Dispositioned to proceed"
    tests = [r for r in rows if r["Card"] == "tests"]
    assert tests[0]["Card Title"] == "4 QC samples not complete" and tests[0]["Element"] == "VN_VWF_RCO"
    shipment = next(r for r in rows if r["Card"] == "shipments")
    assert shipment["Variation"] == "3 days" and shipment["Expected"] == "24 Nov 2026"
    assert all(len(r["Headers"].split("|")) == 5 for r in rows)


def test_quiet_cards_are_left_out():
    provider, _ = risk({odbr_release.TOWER: [{**TOWER, "open_deviation_count": 0, "date_deviation_target": None}]})
    rows = asyncio.run(provider.cards("13109843"))
    assert {r["Card"] for r in rows} == {"gates"}
    assert "Deviations" not in {r["Element"] for r in rows}


def test_summary_uses_the_model_and_falls_back_to_the_rule_text():
    provider, _ = risk()
    summary = asyncio.run(provider.summary("13109843"))
    assert summary["Basis"] == "rule" and summary["Sources"] == 4
    assert summary["Title"] == "Lot release past its OTIF date"
    assert summary["Summary"].startswith("Batch 13109843 (Vonvendi DS) is 12 days past its OTIF target.")

    async def model(facts):
        assert facts["batch"]["Batch ID"] == "13109843" and facts["cards"][0]["lines"]
        return {"title": "Release blocked", "summary": "Two deviations hold it."}

    written = asyncio.run(risk(summarize=model)[0].summary("13109843"))
    assert (written["Title"], written["Summary"], written["Basis"]) == (
        "Release blocked",
        "Two deviations hold it.",
        "model",
    )


def test_unknown_batches_and_missing_filters_are_refused():
    provider, _ = risk({})
    with pytest.raises(QuerySpecError, match="not in the ODBR control tower"):
        asyncio.run(provider.cards("404"))
    with pytest.raises(QuerySpecError, match="needs a filter Batch ID"):
        asyncio.run(odbr_release.query(provider, QuerySpec(dataset="release_exception_cards")))


def test_the_showcase_offers_release_data_only_when_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_DATA_STORAGE", "memory")
    monkeypatch.setenv("DEMO_DATA_DIR", str(tmp_path))
    showcase = QcShowcaseDatasets()
    showcase.release, _ = risk()
    names = {d.name for d in asyncio.run(showcase.list_datasets())}
    assert set(odbr_release.DESCRIPTIONS) <= names
    result = asyncio.run(
        showcase.query(QuerySpec(dataset="release_exceptions", filters=(Filter("Band", "eq", "Missed"),)))
    )
    assert [r["Batch ID"] for r in result.rows] == ["13109843"] and result.meta["demo"] is False

    showcase.release = odbr_release.ReleaseRisk(lambda: None, lambda: TODAY)
    assert not set(odbr_release.DESCRIPTIONS) & {d.name for d in asyncio.run(showcase.list_datasets())}
    with pytest.raises(QuerySpecError, match="not configured"):
        asyncio.run(showcase.query(QuerySpec(dataset="release_exceptions")))


def test_approved_qc_drops_the_open_samples_card_and_wording_reads_right():
    approved = {**TOWER, "qc_approved_date": "2026-10-30"}
    provider, _ = risk(
        {
            odbr_release.TOWER: [approved],
            odbr_release.DEVIATIONS: DEVIATIONS[:1],
            odbr_release.LABWARE: TESTS,
        }
    )
    rows = asyncio.run(provider.cards("13109843"))
    assert "tests" not in {r["Card"] for r in rows}
    deviation = next(r for r in rows if r["Card"] == "deviations")
    assert deviation["Card Title"] == "1 open deviation affects this release"
    assert deviation["Card Summary"].startswith("1 of 1 has no disposition")
    assert "QA readiness" in rows[0]["Card Summary"] and "usage decision" in rows[0]["Card Summary"]
