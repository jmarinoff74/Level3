"""With AUTH_MODE=disabled every caller shares LOCAL_IDENTITY_USERNAME, so
saved canvases and dashboards pool under one synthetic owner. Reads for that
owner are limited to a trailing window; real Entra owners are never windowed.
"""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module
from central_reporting_core.auth import LOCAL_IDENTITY_USERNAME
from central_reporting_core.db import connect
from central_reporting_core.demo_retention import DEFAULT_RETENTION_DAYS, retention_cutoff

from central_reporting_agent import saved_canvases, saved_dashboards

REAL_OWNER = "sathya.t@takeda.com"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "retention_test.db")


async def _backdate(table: str, column: str, id_column: str, row_id: str, days: int) -> None:
    async with connect() as conn:
        await conn.execute(
            f"UPDATE {table} SET {column} = datetime('now', ?) WHERE {id_column} = ?",
            (f"-{days} days", row_id),
        )


def test_cutoff_only_applies_to_the_demo_owner() -> None:
    assert retention_cutoff(REAL_OWNER) is None
    assert retention_cutoff(LOCAL_IDENTITY_USERNAME) is not None


def test_demo_canvas_older_than_the_window_is_hidden() -> None:
    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=LOCAL_IDENTITY_USERNAME, title="Old demo", sections=[])
        await _backdate("txn_canvas", "canvas_upd_dtz", "canvas_id", canvas["id"], DEFAULT_RETENTION_DAYS + 1)

        assert await saved_canvases.list_canvases(LOCAL_IDENTITY_USERNAME) == []
        assert await saved_canvases.get_canvas(LOCAL_IDENTITY_USERNAME, canvas["id"]) is None

    asyncio.run(run())


def test_demo_canvas_inside_the_window_is_kept() -> None:
    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=LOCAL_IDENTITY_USERNAME, title="Recent demo", sections=[])
        await _backdate("txn_canvas", "canvas_upd_dtz", "canvas_id", canvas["id"], DEFAULT_RETENTION_DAYS - 1)

        listed = await saved_canvases.list_canvases(LOCAL_IDENTITY_USERNAME)
        assert [c["id"] for c in listed] == [canvas["id"]]
        assert await saved_canvases.get_canvas(LOCAL_IDENTITY_USERNAME, canvas["id"]) is not None

    asyncio.run(run())


def test_real_owner_is_never_windowed() -> None:
    async def run() -> None:
        canvas = await saved_canvases.create_canvas(owner_id=REAL_OWNER, title="Kept", sections=[])
        await _backdate("txn_canvas", "canvas_upd_dtz", "canvas_id", canvas["id"], DEFAULT_RETENTION_DAYS * 10)

        listed = await saved_canvases.list_canvases(REAL_OWNER)
        assert [c["id"] for c in listed] == [canvas["id"]]
        assert await saved_canvases.get_canvas(REAL_OWNER, canvas["id"]) is not None

    asyncio.run(run())


def test_demo_dashboard_window_matches_canvases() -> None:
    async def run() -> None:
        dash = await saved_dashboards.create_dashboard(
            owner_id=LOCAL_IDENTITY_USERNAME, title="Old demo", subtitle=None, dashboard={}
        )
        await _backdate(
            "txn_dashboard_poc", "dashboard_upd_dtz", "dashboard_id", dash["id"], DEFAULT_RETENTION_DAYS + 1
        )

        assert await saved_dashboards.list_dashboards(LOCAL_IDENTITY_USERNAME) == []
        assert await saved_dashboards.get_dashboard(LOCAL_IDENTITY_USERNAME, dash["id"]) is None

    asyncio.run(run())


def test_real_owner_dashboard_is_never_windowed() -> None:
    async def run() -> None:
        dash = await saved_dashboards.create_dashboard(owner_id=REAL_OWNER, title="Kept", subtitle=None, dashboard={})
        await _backdate(
            "txn_dashboard_poc", "dashboard_upd_dtz", "dashboard_id", dash["id"], DEFAULT_RETENTION_DAYS * 10
        )

        listed = await saved_dashboards.list_dashboards(REAL_OWNER)
        assert [d["id"] for d in listed] == [dash["id"]]

    asyncio.run(run())
