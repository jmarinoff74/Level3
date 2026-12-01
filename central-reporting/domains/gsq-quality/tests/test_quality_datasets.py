"""The inspection-readiness demo must answer QuerySpec and hold its story."""

from __future__ import annotations

import asyncio

import pytest

from central_reporting_agent.framework.datasets import Filter, Measure, QuerySpec
from central_reporting_domain_gsq_quality import DOMAIN
from central_reporting_domain_gsq_quality.datasets import DATASETS, GsqQualityDatasets
from central_reporting_domain_gsq_quality.mock_data import HERO_LOT

PROVIDER = GsqQualityDatasets()


@pytest.fixture(autouse=True, params=["memory", "sqlite"])
def _demo_storage(request, tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DATA_STORAGE", request.param)
    monkeypatch.setenv("DEMO_DATA_DIR", str(tmp_path))


def test_every_dataset_preserves_generator_values():
    from central_reporting_domain_gsq_quality import mock_data

    for name in DATASETS:
        assert list(_query(dataset=name, limit=5000).rows) == list(mock_data.table(name))


def _query(**kwargs):
    return asyncio.run(PROVIDER.query(QuerySpec(**kwargs)))


def test_domain_contributes_a_rail_app_and_assistant() -> None:
    assert DOMAIN.app is not None and DOMAIN.app["home"] == "/quality"
    assert DOMAIN.assistant_id == "gsq_quality"
    assert DOMAIN.datasets is not None


def test_lists_every_dataset_with_columns() -> None:
    infos = asyncio.run(PROVIDER.list_datasets())
    assert {info.name for info in infos} == set(DATASETS)
    assert all(info.columns for info in infos)


def test_meta_declares_the_data_is_synthetic() -> None:
    result = _query(dataset="lots", limit=1)
    assert result.meta["demo"] is True
    assert "synthetic" in result.meta["source"]


def test_every_site_has_a_readiness_row_with_a_driver() -> None:
    rows = _query(dataset="inspection_readiness").rows
    assert len(rows) == 6
    assert all(row["Status Driver"] for row in rows)
    assert {row["Readiness Status"] for row in rows} <= {"Ready", "At Risk", "Not Ready"}


def test_readiness_status_matches_its_own_stated_rule() -> None:
    for row in _query(dataset="inspection_readiness").rows:
        if row["Evidence Complete %"] < 90 or row["Items Missing"] >= 4:
            assert row["Readiness Status"] == "Not Ready", row["Site"]
        elif row["Evidence Complete %"] >= 97 and not row["Failed CAPA Effectiveness"] and row["Repeat Deviations"] < 2:
            assert row["Readiness Status"] == "Ready", row["Site"]


def test_the_hero_lot_carries_the_whole_story() -> None:
    """The demo turns on one lot: a lab phase that found no cause, a repeat
    deviation, a CAPA whose fix did not hold, and evidence we cannot produce."""
    evidence = _query(dataset="evidence_chain", filters=(Filter(column="Lot Number", op="eq", value=HERO_LOT),)).rows
    assert len(evidence) == 10
    gaps = [row for row in evidence if row["Status"] != "Complete"]
    assert len(gaps) == 2, "the hero lot must have exactly two evidence gaps"
    assert {row["Status"] for row in gaps} == {"Missing", "Expired"}
    assert all(row["Note"] for row in gaps), "a gap must explain itself"

    phases = _query(dataset="investigations", filters=(Filter(column="Lot Number", op="eq", value=HERO_LOT),)).rows
    assert {row["Type"] for row in phases} == {"Phase I Laboratory", "Phase II Full"}
    phase_one = next(row for row in phases if row["Type"] == "Phase I Laboratory")
    assert phase_one["Assignable Laboratory Cause"] == "No", "Phase I must escalate, not close"

    failed = _query(dataset="capa", filters=(Filter(column="Effectiveness Outcome", op="eq", value="Fail"),)).rows
    assert any(row["Site"] == "Rieti" for row in failed), "Rieti must show a fix that did not hold"


def test_evidence_spans_several_source_systems() -> None:
    """The argument for a governed foundation is the number of systems."""
    result = _query(
        dataset="evidence_chain",
        dimensions=("Source System",),
        measures=(Measure(column="Lot Number", agg="count", label="items"),),
    )
    assert len({row["Source System"] for row in result.rows}) >= 5


def test_filters_and_ordering() -> None:
    rieti = _query(dataset="lots", filters=(Filter(column="Site", op="eq", value="rieti"),))
    assert rieti.rows and all(row["Site"] == "Rieti" for row in rieti.rows)

    repeats = _query(dataset="deviations", filters=(Filter(column="Prior Occurrences (24m)", op="gte", value=2),))
    assert all(row["Prior Occurrences (24m)"] >= 2 for row in repeats.rows)

    ordered = _query(dataset="inspection_readiness", order=("-Evidence Complete %",)).rows
    values = [row["Evidence Complete %"] for row in ordered]
    assert values == sorted(values, reverse=True)


def test_unknown_dataset_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown dataset"):
        _query(dataset="not_a_table")


def test_data_is_deterministic() -> None:
    assert _query(dataset="inspection_readiness").rows == _query(dataset="inspection_readiness").rows


def test_supply_alerts_are_ranked_and_explained() -> None:
    rows = _query(dataset="supply_alerts", order=("-Shortfall Days",)).rows
    assert rows, "the proactive surface must have something on it"
    assert all(row["Why You Are Seeing This"] for row in rows), "an alert must explain itself"
    assert all(row["Recommended Action"] and row["Decision Needed By"] for row in rows)
    assert {row["Severity"] for row in rows} <= {"Critical", "High", "Medium"}


def test_shortfall_is_the_arithmetic_it_claims_to_be() -> None:
    """Severity has to be derivable, not asserted — an executive will check."""
    for row in _query(dataset="supply_alerts").rows:
        if row["Alert Status"] != "New":
            continue  # closed history carries no live arithmetic
        expected = row["Projected Days To Release"] - row["Days of Cover Remaining"]
        assert row["Shortfall Days"] == expected, row["Alert ID"]
        if row["Shortfall Days"] >= 0:
            assert row["Severity"] == "Critical", row["Alert ID"]


def test_the_critical_alert_is_the_hero_lot() -> None:
    """The proactive alert and the evidence chain must be the same story."""
    critical = [
        r for r in _query(dataset="supply_alerts").rows if r["Severity"] == "Critical" and r["Alert Status"] == "New"
    ]
    assert len(critical) == 1
    assert critical[0]["Lot Number"] == HERO_LOT
    assert critical[0]["Shortfall Days"] > 0, "we must run short before the lot can release"
    assert critical[0]["Site"] == "Rieti"


def test_exposure_rolls_alerts_up_to_product_and_market() -> None:
    """An executive manages whether a market is supplied, not a batch."""
    live = [r for r in _query(dataset="supply_alerts").rows if r["Alert Status"] == "New"]
    exposure = _query(dataset="supply_exposure").rows
    assert exposure, "there must be an executive-level view of the alerts"
    assert len(exposure) <= len(live)
    assert sum(row["Lots Held"] for row in exposure) == len(live)
    assert all(row["Earliest Decision Date"] and row["Primary Cause"] for row in exposure)
    projected = [row for row in exposure if row["Worst Shortfall Days"] >= 0]
    assert all(row["Exposure"] == "Shortfall projected" for row in projected)


def test_right_first_time_covers_twelve_months_per_site() -> None:
    from central_reporting_domain_gsq_quality.mock_data import MONTHS

    rows = _query(dataset="right_first_time").rows
    assert len(rows) == 6 * len(MONTHS)
    for site in {row["Site"] for row in rows}:
        series = [r for r in rows if r["Site"] == site]
        assert len(series) == len(MONTHS), site
        assert all(0 < r["Right First Time %"] <= 100 for r in series), site


def test_right_first_time_direction_matches_the_series() -> None:
    """A declining site must actually be declining — the label cannot lie."""
    rows = _query(dataset="right_first_time", order=("Month",)).rows
    for site in {row["Site"] for row in rows}:
        series = [r for r in rows if r["Site"] == site]
        first, last = series[0]["Right First Time %"], series[-1]["Right First Time %"]
        assert series[0]["Direction"] == ("improving" if last > first else "declining"), site


def test_the_weak_sites_are_the_ones_declining() -> None:
    rows = _query(dataset="right_first_time", order=("Month",)).rows
    for site in ("Pisa", "Rieti"):
        series = [r for r in rows if r["Site"] == site]
        assert series[-1]["Right First Time %"] < series[0]["Right First Time %"], site


def test_every_alert_says_where_it_came_from() -> None:
    """An executive who cannot verify a number will not act on it. Each alert
    must name the records behind it, when the data was read, and how it was
    sent — otherwise the surface is asking to be taken on faith."""
    for row in _query(dataset="supply_alerts").rows:
        assert row["Source Records"], row["Alert ID"]
        assert row["Source Systems"], row["Alert ID"]
        assert row["Data As Of"], row["Alert ID"]
        assert row["Notified Via"] and row["Notified At"], row["Alert ID"]


def test_the_critical_alert_cites_a_deviation_that_exists() -> None:
    """Provenance has to point somewhere real, not look like it does."""
    critical = next(
        r for r in _query(dataset="supply_alerts").rows if r["Severity"] == "Critical" and r["Alert Status"] == "New"
    )
    cited = critical["Source Records"].split("TrackWise ")[1].split(" ")[0]
    deviations = {row["Deviation ID"] for row in _query(dataset="deviations").rows}
    assert cited in deviations, f"{cited} is cited but does not exist"


def test_the_feed_shows_alerts_that_already_closed() -> None:
    """One live alert is a designed tile; a history is a running process."""
    rows = _query(dataset="supply_alerts").rows
    statuses = {row["Alert Status"] for row in rows}
    assert "New" in statuses and "Resolved" in statuses
    assert sum(1 for row in rows if row["Alert Status"] != "New") >= 3
