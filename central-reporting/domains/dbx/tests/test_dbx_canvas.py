"""The DBX domain owns its canvas kinds and rejects unapproved tables."""

from __future__ import annotations

import asyncio

from central_reporting_agent.framework import sections
from central_reporting_domain_dbx import DOMAIN, canvas


def test_domain_registers_the_dbx_kinds() -> None:
    assert set(DOMAIN.section_kinds) == {"dbxChart", "dbxTable"}
    for kind in DOMAIN.section_kinds:
        registered = sections.get(kind)
        assert registered is not None and registered.domain_id == "dbx"


def test_domain_declares_no_mcp_because_databricks_is_deferred() -> None:
    # ADR-0003: the code has an owner; nothing is started.
    assert DOMAIN.mcp is None


def test_cache_tables_name_the_sections_own_table() -> None:
    assert canvas._cache_tables({"table": "cat.sch.tbl"}) == ("cat.sch.tbl",)
    assert canvas._cache_tables({}) == ()


def test_a_rejected_query_spec_renders_no_data_rather_than_raising(monkeypatch) -> None:
    async def rejected(_spec, columns=None):
        return None

    monkeypatch.setattr(canvas, "_run_query_spec", rejected)
    node = asyncio.run(canvas._build_dbx_chart({"table": "cat.sch.tbl", "xColumn": "a", "yColumn": "b"}))
    assert node is not None
    assert "No matching data" in node["children"][1]["value"]
