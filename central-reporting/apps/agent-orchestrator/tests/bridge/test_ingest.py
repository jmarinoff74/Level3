"""Tests for the in-process saved-dashboard creation call used to finalize an
ingestion session. No HTTP is involved — Source Bridge and the main agent
share one process, so this just forwards to ``saved_dashboards.create_dashboard``."""

from __future__ import annotations

import asyncio

import pytest

from central_reporting_agent import saved_dashboards
from central_reporting_agent.bridge import ingest


def test_create_dashboard_forwards_owner_title_and_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    async def fake_create_dashboard(*, owner_id, dashboard_id, title, subtitle, dashboard):
        captured["owner_id"] = owner_id
        captured["dashboard_id"] = dashboard_id
        captured["title"] = title
        captured["subtitle"] = subtitle
        captured["dashboard"] = dashboard
        return {"id": "dash_1", "title": title}

    monkeypatch.setattr(saved_dashboards, "create_dashboard", fake_create_dashboard)

    async def run() -> dict:
        return await ingest.create_dashboard(owner_id="user_1", title="Lab Investigation", dashboard={"widgets": []})

    result = asyncio.run(run())

    assert result == {"id": "dash_1", "title": "Lab Investigation"}
    assert captured["owner_id"] == "user_1"
    assert captured["dashboard_id"] is None
    assert captured["title"] == "Lab Investigation"
    assert captured["dashboard"] == {"widgets": []}


def test_create_dashboard_wraps_failures_as_ingest_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing_create_dashboard(**_kwargs):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(saved_dashboards, "create_dashboard", failing_create_dashboard)

    async def run() -> None:
        with pytest.raises(ingest.IngestError, match="db unavailable"):
            await ingest.create_dashboard(owner_id="user_1", title="Lab Investigation", dashboard={"widgets": []})

    asyncio.run(run())
