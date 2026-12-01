"""Tests for the deterministic dashboard readiness scheduler."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from central_reporting_agent import canvas_builder, dashboard_readiness
from central_reporting_agent.framework import readiness as framework_readiness


def test_postgres_is_enabled_by_default_but_sqlite_requires_an_explicit_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gated on use_postgres_dialect(), which is currently just an alias for
    use_rds() — kept as its own name since call sites read as "should I emit
    Postgres SQL", not "is the connection mode RDS"."""
    monkeypatch.delenv("DASHBOARD_READINESS_SCHEDULER_ENABLED", raising=False)
    monkeypatch.delenv("DASHBOARD_READINESS_RUN_ON_STARTUP", raising=False)
    monkeypatch.setattr(dashboard_readiness, "use_postgres_dialect", lambda: True)

    assert dashboard_readiness.SchedulerSettings.from_environment().enabled
    assert dashboard_readiness.SchedulerSettings.from_environment().run_on_startup
    assert dashboard_readiness.SchedulerSettings.from_environment().agent_enabled

    monkeypatch.setattr(dashboard_readiness, "use_postgres_dialect", lambda: False)
    settings = dashboard_readiness.SchedulerSettings.from_environment()
    assert not settings.enabled
    assert not settings.run_on_startup
    assert not settings.agent_enabled


def test_scheduler_uses_the_next_utc_day_when_todays_time_has_passed() -> None:
    settings = dashboard_readiness.SchedulerSettings(
        enabled=True,
        hour_utc=6,
        minute_utc=0,
        run_on_startup=False,
        agent_enabled=True,
    )
    now = datetime(2026, 7, 10, 7, 0, tzinfo=timezone.utc)

    assert dashboard_readiness.seconds_until_next_run(now, settings) == 23 * 60 * 60


def test_dashboard_widget_maps_to_the_shared_metric_builder_contract() -> None:
    section = framework_readiness.widget_to_section(
        {
            "kind": "trend",
            "metricName": "Inspection Success",
            "opu": "GMS & GQ",
            "rangeCd": "RM",
        }
    )

    assert section == {
        "kind": "trend",
        "metricName": "Inspection Success",
        "opu": "GMS & GQ",
        "rangeCd": "RM",
    }


def test_widgets_no_installed_domain_claims_are_reported_unsupported() -> None:
    # dbx has canvas kinds but declares no preflight mapping; note has no
    # live binding at all, so Dashboards skips it before asking anyone.
    assert framework_readiness.widget_to_section({"kind": "dbxChart"}) is None
    assert framework_readiness.widget_to_section({"kind": "note"}) is None
    assert "note" in framework_readiness.UNBOUND_WIDGET_KINDS


def test_canvas_preflight_reports_ready_no_data_and_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_build(spec: dict[str, object]):
        if spec["kind"] == "ready":
            return {"type": "Chart"}
        if spec["kind"] == "error":
            raise RuntimeError("source unavailable")
        return None

    monkeypatch.setattr(canvas_builder, "_build_section", fake_build)
    outcomes = asyncio.run(
        canvas_builder.preflight_canvas_sections([{"kind": "ready"}, {"kind": "empty"}, {"kind": "error"}])
    )

    assert [outcome["status"] for outcome in outcomes] == ["ready", "no_data", "error"]
    assert outcomes[2]["detail"] == "source unavailable"


def test_agent_receives_only_attention_evidence() -> None:
    report = dashboard_readiness._agent_report(
        "2026-07-10",
        {
            "checked": 3,
            "ready": 1,
            "no_data": 1,
            "errors": 1,
            "details": [
                {"surface": "dashboard", "surface_id": "ok", "status": "ready"},
                {"surface": "dashboard", "surface_id": "empty", "status": "no_data"},
                {"surface": "canvas", "surface_id": "bad", "status": "error"},
            ],
        },
    )

    assert report["run_date"] == "2026-07-10"
    assert [item["surface_id"] for item in report["attention"]] == ["empty", "bad"]


def test_latest_readiness_is_scoped_to_the_signed_in_owners_dashboards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def noop() -> None:
        return None

    async def fake_query(_sql: str, _params: tuple[object, ...] = ()) -> list[dict[str, object]]:
        return [
            {
                "id": "dr_1",
                "run_date": "2026-07-10",
                "status": "attention",
                "finished_at": "2026-07-10T06:00:00Z",
                "result_json": """{
                "checked": 3,
                "ready": 1,
                "no_data": 1,
                "errors": 1,
                "agent_diagnosis": "cross-user detail must not leak",
                "details": [
                    {"surface": "dashboard", "surface_id": "mine", "binding": "a", "kind": "trend", "status": "ready"},
                    {"surface": "dashboard", "surface_id": "mine", "binding": "b", "kind": "kpi", "status": "no_data"},
                    {"surface": "dashboard", "surface_id": "theirs", "binding": "c", "kind": "kpi", "status": "error"}
                ]
            }""",
            }
        ]

    async def fake_dashboards(owner_id: str) -> list[dict[str, object]]:
        assert owner_id == "owner-1"
        return [{"id": "mine"}]

    monkeypatch.setattr(dashboard_readiness, "ensure_table", noop)
    monkeypatch.setattr(dashboard_readiness, "query", fake_query)
    monkeypatch.setattr(dashboard_readiness.saved_dashboards, "list_dashboards", fake_dashboards)

    result = asyncio.run(dashboard_readiness.latest_dashboard_readiness_for_owner("owner-1"))

    assert result["checked"] == 2
    assert result["ready"] == 1
    assert result["no_data"] == 1
    assert result["errors"] == 0
    assert [detail["surface_id"] for detail in result["details"]] == ["mine", "mine"]
    assert "agent_diagnosis" not in result
