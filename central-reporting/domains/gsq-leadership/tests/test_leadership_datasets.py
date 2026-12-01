"""The demo domain must answer QuerySpec the same way a real domain does.

Async is driven with ``asyncio.run`` to match the rest of the suite; this
repo does not install pytest-asyncio.
"""

from __future__ import annotations

import asyncio

import pytest

from central_reporting_agent.framework.datasets import Filter, Measure, QuerySpec
from central_reporting_domain_gsq_leadership import DOMAIN
from central_reporting_domain_gsq_leadership.datasets import DATASETS, GsqLeadershipDatasets

PROVIDER = GsqLeadershipDatasets()


@pytest.fixture(autouse=True, params=["memory", "sqlite"])
def _demo_storage(request, tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DATA_STORAGE", request.param)
    monkeypatch.setenv("DEMO_DATA_DIR", str(tmp_path))


def test_every_dataset_preserves_generator_values():
    from central_reporting_domain_gsq_leadership import mock_data

    for name in DATASETS:
        assert list(_query(dataset=name, limit=5000).rows) == list(mock_data.table(name))


def _query(**kwargs):
    return asyncio.run(PROVIDER.query(QuerySpec(**kwargs)))


def test_domain_contributes_a_rail_app_and_assistant() -> None:
    assert DOMAIN.app is not None and DOMAIN.app["home"] == "/leadership"
    assert DOMAIN.assistant_id == "gsq_leadership"
    assert DOMAIN.datasets is not None


def test_lists_every_dataset_with_columns() -> None:
    infos = asyncio.run(PROVIDER.list_datasets())
    assert {info.name for info in infos} == set(DATASETS)
    assert all(info.columns for info in infos)


def test_scorecard_has_one_row_per_site_and_a_driver() -> None:
    result = _query(dataset="site_scorecard")
    assert len(result.rows) == 8
    assert all(row["Status Driver"] for row in result.rows)
    assert {row["Overall Status"] for row in result.rows} <= {"On Track", "At Risk", "Off Track"}


def test_scorecard_status_matches_its_own_stated_rule() -> None:
    for row in _query(dataset="site_scorecard").rows:
        attainment = row["Attainment %"]
        if attainment is not None and attainment < 88:
            assert row["Overall Status"] == "Off Track"
        elif attainment is not None and attainment >= 97 and row["Off Track"] == 0:
            assert row["Overall Status"] in ("On Track", "At Risk")


def test_meta_declares_the_data_is_synthetic() -> None:
    result = _query(dataset="projects", limit=1)
    assert result.meta["demo"] is True
    assert "synthetic" in result.meta["source"]


def test_filters_are_case_insensitive_on_strings() -> None:
    result = _query(dataset="projects", filters=(Filter(column="Site", op="eq", value="rieti"),))
    assert result.rows and all(row["Site"] == "Rieti" for row in result.rows)


def test_group_by_with_aggregate() -> None:
    result = _query(
        dataset="projects",
        dimensions=("Site",),
        measures=(Measure(column="Project ID", agg="count", label="projects"),),
        order=("-projects",),
    )
    counts = [row["projects"] for row in result.rows]
    assert sum(counts) == 60
    assert counts == sorted(counts, reverse=True)


def test_every_project_has_a_financial_metric() -> None:
    """Guards the demo against a site showing a zero value-creation total."""
    for row in _query(dataset="site_scorecard").rows:
        assert row["Value Creation Target (OY) USDm"] > 0, row["Site"]
        assert row["Attainment %"] is not None, row["Site"]


def test_numeric_comparison_and_iso_date_comparison() -> None:
    low = _query(dataset="site_scorecard", filters=(Filter(column="Attainment %", op="lt", value=88),))
    assert all(row["Attainment %"] < 88 for row in low.rows)

    future = _query(dataset="milestones", filters=(Filter(column="Baseline Date", op="gt", value="2026-09-04"),))
    assert future.rows and all(row["Baseline Date"] > "2026-09-04" for row in future.rows)


def test_notnull_and_in_operators() -> None:
    closed = _query(dataset="risks_issues", filters=(Filter(column="Risk/Issue Close Date", op="notnull"),))
    assert closed.rows and all(row["Risk/Issue Close Date"] for row in closed.rows)

    severe = _query(
        dataset="risks_issues", filters=(Filter(column="Risk/Issue Impact", op="in", value=["High", "Critical"]),)
    )
    assert severe.rows and all(row["Risk/Issue Impact"] in ("High", "Critical") for row in severe.rows)


def test_mixed_unit_value_creation_is_separable() -> None:
    """Summing across units would be wrong; the unit column must let a caller
    scope the sum, which is what the skill instructs the agent to do."""
    result = _query(
        dataset="value_creation",
        dimensions=("Value Creation Unit",),
        measures=(Measure(column="Value Creation Actual Value (OY)", agg="sum", label="actual"),),
    )
    units = {row["Value Creation Unit"] for row in result.rows}
    assert "USD m" in units and len(units) > 1


def test_limit_is_honoured() -> None:
    assert len(_query(dataset="projects", limit=5).rows) == 5


def test_unknown_dataset_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown dataset"):
        _query(dataset="not_a_table")


def test_data_is_deterministic() -> None:
    assert _query(dataset="site_scorecard").rows == _query(dataset="site_scorecard").rows


REAL_COLLEAGUES = (
    "Kelly",
    "Losinska",
    "Veneris",
    "Kogelmueller",
    "Sturm",
    "Flanagan",
    "Meyer",
    "Gjini",
    "Secco",
    "Bianchi",
    "Russo",
)


def test_no_real_colleague_is_named_as_an_owner() -> None:
    """Invented overdue risks and failing projects must never be attributed to
    a real person — least of all in a deck shown to that person."""
    people_columns = (
        ("projects", ("Portfolio Owner", "Project Sponsor", "Project Manager")),
        ("risks_issues", ("Risk/Issue Owner",)),
    )
    for dataset, columns in people_columns:
        for row in _query(dataset=dataset).rows:
            for column in columns:
                name = str(row[column])
                assert not any(real in name for real in REAL_COLLEAGUES), f"{dataset}.{column} = {name}"


def test_risk_owner_sits_in_the_function_that_owns_the_risk() -> None:
    from central_reporting_domain_gsq_leadership.mock_data import _PEOPLE

    function_of = dict(_PEOPLE)
    for row in _query(dataset="risks_issues").rows:
        assert function_of[row["Risk/Issue Owner"]] == row["Risk/Issue Owning Function"]


def test_project_name_type_and_kpi_agree() -> None:
    from central_reporting_domain_gsq_leadership.mock_data import _KPI_BY_THEME

    for row in _query(dataset="projects").rows:
        theme = str(row["Project Name"]).split(" — ")[0]
        assert _KPI_BY_THEME[theme] == row["Primary KPI"], row["Project Name"]
        if row["Project Type"] == "Operational Excellence":
            assert row["Operational Excellence Project Type"] == theme


def test_trend_lands_exactly_on_the_scorecard() -> None:
    scorecard = {r["Site"]: r["Attainment %"] for r in _query(dataset="site_scorecard").rows}
    trend = _query(dataset="attainment_trend", order=["Month"]).rows
    for site, attainment in scorecard.items():
        months = [r for r in trend if r["Site"] == site]
        assert len(months) == 12
        assert months[-1]["Attainment %"] == attainment, site


def test_history_covers_four_fiscal_years_per_site() -> None:
    from central_reporting_domain_gsq_leadership.mock_data import FISCAL_YEARS

    rows = _query(dataset="value_creation_history").rows
    assert len(rows) == 8 * len(FISCAL_YEARS)
    for site in {r["Site"] for r in rows}:
        years = [r["Fiscal Year"] for r in rows if r["Site"] == site]
        assert sorted(years) == sorted(FISCAL_YEARS), site


def test_history_current_year_reconciles_with_the_scorecard() -> None:
    """The two must never disagree — a leader will read both on one page."""
    scorecard = {
        r["Site"]: (r["Value Creation Target (OY) USDm"], r["Value Creation Actual (OY) USDm"])
        for r in _query(dataset="site_scorecard").rows
    }
    current = _query(
        dataset="value_creation_history",
        filters=(Filter(column="Is Current Year", op="eq", value=True),),
    ).rows
    assert len(current) == 8
    for row in current:
        expected = scorecard[row["Site"]]
        assert (row["Value Creation Target USDm"], row["Value Creation Actual USDm"]) == expected, row["Site"]


def test_history_attainment_matches_its_own_target_and_actual() -> None:
    for row in _query(dataset="value_creation_history").rows:
        expected = round(100.0 * row["Value Creation Actual USDm"] / row["Value Creation Target USDm"], 1)
        assert abs(row["Attainment %"] - expected) < 0.05, row


def test_weak_sites_show_a_multi_year_decline() -> None:
    """Pisa and Neuchatel carry the demo's story; it has to be visible."""
    for site in ("Pisa", "Neuchatel"):
        rows = _query(
            dataset="value_creation_history",
            filters=(Filter(column="Site", op="eq", value=site),),
            order=("Fiscal Year",),
        ).rows
        assert rows[0]["Attainment %"] > rows[-1]["Attainment %"], site


def test_mitigation_matches_the_risk_it_mitigates() -> None:
    """A supply risk mitigated by 'pre-submission meeting with the agency'
    reads as generated, and one mismatch discredits the whole table."""
    from central_reporting_domain_gsq_leadership.mock_data import _MITIGATIONS_BY_TYPE

    for row in _query(dataset="risks_issues").rows:
        allowed = _MITIGATIONS_BY_TYPE[row["Risk/Issue Type"]]
        assert row["Risk/Issue Mitigation"] in allowed, row
