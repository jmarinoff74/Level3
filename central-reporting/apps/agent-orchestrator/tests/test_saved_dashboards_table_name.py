"""Saved dashboards live in txn_dashboard_poc. The vacated name belongs to
Central Reporting's page table and must never be read or written by the POC."""

from __future__ import annotations

import asyncio
import inspect
import re

import pytest
from central_reporting_core import db as db_module
from central_reporting_core.db import query

from central_reporting_agent import saved_dashboards

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "saved_dashboards_table_test.db")


async def _tables() -> set[str]:
    return {row["name"] for row in await query("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_every_dashboard_operation_uses_the_poc_table() -> None:
    async def run() -> None:
        assert await saved_dashboards.list_dashboards(OWNER) == []
        dash = await saved_dashboards.create_dashboard(owner_id=OWNER, title="Ops", subtitle=None, dashboard={})
        await saved_dashboards.update_dashboard(owner_id=OWNER, dashboard_id=dash["id"], title="Ops v2")
        await saved_dashboards.open_dashboard(OWNER, dash["id"])
        assert [d["title"] for d in await saved_dashboards.list_dashboards(OWNER)] == ["Ops v2"]

        [row] = await query(
            "SELECT dashboard_title_nm, dashboard_last_opened_dtz, dashboard_del_dtz "
            "FROM txn_dashboard_poc WHERE dashboard_id = ?",
            (dash["id"],),
        )
        assert (row["dashboard_title_nm"], row["dashboard_last_opened_dtz"] is not None) == ("Ops v2", True)
        assert row["dashboard_del_dtz"] is None

        assert await saved_dashboards.delete_dashboard(OWNER, dash["id"]) is True
        assert await saved_dashboards.list_dashboards(OWNER) == []
        tables = await _tables()
        assert "txn_dashboard_poc" in tables
        assert saved_dashboards.TABLE_NAME.removesuffix("_poc") not in tables

    asyncio.run(run())


def test_postgres_reference_is_the_poc_table(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(saved_dashboards, "use_postgres_dialect", lambda: True)
    assert saved_dashboards._table_ref().replace('"', "") == "gxp_gen_ai.txn_dashboard_poc"
    source = inspect.getsource(saved_dashboards)
    assert not re.search(r"\btxn_dashboard\b(?!_)", source)
