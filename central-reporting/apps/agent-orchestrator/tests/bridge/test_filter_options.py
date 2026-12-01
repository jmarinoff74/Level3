from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
import sqlglot
from sqlglot import exp
from central_reporting_core.pg_bridge_connector import AgentSqlResult, validate
from central_reporting_core.po_adherence_packs import PackFilters, UnknownPackError
from central_reporting_core.query_cache import CacheSettings, QueryCache

from central_reporting_agent.bridge import filter_options as facets


def test_facets_exclude_only_their_own_selection_and_keep_all_others():
    selections = {
        "brand": "MARIBAVIR",
        "stage": "S",
        "plant_nm": "Bray",
        "plant_id": "1501",
        "batch": "batch-1",
        "status": "Complete",
    }
    sql = facets.options_sql(selections, "md", "orig", PackFilters())
    result = validate(sql, allowed_schemas=lambda schema: schema == "po_adh", row_cap=10)
    assert result.ok, result.reason
    selects = [
        node
        for node in sqlglot.parse_one(sql, dialect="postgres").find_all(exp.Select)
        if node.expressions[0].alias == "id"
    ]
    assert len(selects) == 5
    for select in selects:
        chip_id = select.expressions[0].this.this
        own = facets.DIMENSIONS[chip_id]
        equals = {node.left.name: node.right.this for node in select.args["where"].find_all(exp.EQ)}
        assert equals == {key: value for key, value in selections.items() if key != own}


def test_family_date_basis_and_measuring_leg_match_report():
    sql = facets.options_sql({}, "md", "upd", PackFilters(date_start="2026-01-01", date_end="2026-03-31"))
    assert "COALESCE(e.po_req_upd_dlvr_dt, e.po_req_orig_dlvr_dt)" in sql
    assert "ranked.plant_rnk = ranked.measured_rnk" in sql
    assert "DATE '2026-01-01'" in sql and "DATE '2026-03-31' + INTERVAL '1 day'" in sql
    ud = facets.options_sql({}, "ud", "orig", PackFilters())
    assert "p.plant_rnk = 1" in ud and "qa_usage_decision" in ud
    assert validate(ud, allowed_schemas=lambda schema: schema == "po_adh", row_cap=10).ok
    primary = facets.options_sql({}, "md_primary", "upd", PackFilters())
    assert "WHERE plant_rnk = 1" in primary  # displayed origin
    assert "ranked.plant_rnk = ranked.measured_rnk" in primary  # delivery lane
    assert "origin.plant_id, origin.plant_nm" in primary
    assert "COALESCE(e.po_req_upd_dlvr_dt, e.po_req_orig_dlvr_dt)" in primary
    assert validate(primary, allowed_schemas=lambda schema: schema == "po_adh", row_cap=10).ok
    for family in ("md_primary", "ud_primary"):
        overview = facets.options_sql({}, family, "orig", PackFilters())
        assert "NOT LIKE 'LOC%'" in overview and "NOT LIKE 'RDC%'" in overview
        assert "NOT LIKE 'CMO%'" not in overview
        assert validate(overview, allowed_schemas=lambda schema: schema == "po_adh", row_cap=10).ok
    assert "NOT LIKE 'CMO%'" not in ud


@pytest.mark.parametrize(
    "selections,family,basis,dates",
    [
        ({"arbitrary_column": "x"}, "md", "orig", PackFilters()),
        ({"brand": "x'; DROP TABLE t;--"}, "md", "orig", PackFilters()),
        ({"status": "urgent"}, "md", "orig", PackFilters()),
        ({}, "other", "orig", PackFilters()),
        ({}, "md", "wrong", PackFilters()),
        ({}, "md", "orig", PackFilters(date_start="not-a-date")),
        ({}, "md", "orig", PackFilters(date_start="2026-03-01", date_end="2026-01-01")),
    ],
)
def test_rejects_unsupported_inputs(selections, family, basis, dates):
    with pytest.raises(UnknownPackError):
        facets.options_sql(selections, family, basis, dates)


def test_six_hour_cache_coalesces_and_partitions_requests_and_invalidates(monkeypatch):
    async def run():
        cache = QueryCache(replace(CacheSettings.from_environment(), backend="memory", enabled=True))
        monkeypatch.setattr(facets, "query_cache", cache)
        monkeypatch.setattr(facets.scope, "is_schema_allowed", lambda schema: schema == "po_adh")
        calls = []

        async def execute(sql, **kwargs):
            calls.append(sql)
            await asyncio.sleep(0)
            return AgentSqlResult(ok=True, rows=[{"id": "cf_stage", "options": ["S"]}])

        monkeypatch.setattr(facets, "execute_agent_sql", execute)
        request = {"owner": "alice", "selections": {"brand": "MARIBAVIR"}}
        results = await asyncio.gather(facets.get_options(**request), facets.get_options(**request))
        assert results == [{"cf_stage": ["S"]}] * 2
        assert len(calls) == 1
        import time

        expiry = next(iter(cache._entries.values()))[0]
        assert 21590 < expiry - time.monotonic() <= 21600
        await facets.get_options(owner="alice", selections={"brand": "OTHER"})
        await facets.get_options(owner="bob", selections={"brand": "MARIBAVIR"})
        await facets.get_options(**request, family="ud")
        await facets.get_options(**request, dates=PackFilters(date_start="2026-01-01"))
        assert len(calls) == 5
        await facets.get_options(**request, family="md_primary", basis="upd")
        assert len(calls) == 6
        assert "WHERE plant_rnk = 1" in calls[-1]
        assert "ranked.plant_rnk = ranked.measured_rnk" in calls[-1]
        assert "po_req_upd_dlvr_dt" in calls[-1]
        await facets.get_options(**request, family="ud_primary")
        assert len(calls) == 7
        assert "NOT LIKE 'LOC%'" in calls[-1]
        await cache.invalidate_tables(["po_adh.ref_batch_dtl_glbl"])
        await facets.get_options(**request)
        assert len(calls) == 8
        # Expire without sleeping six hours: the next call rebuilds.
        for key, (_, value, tables) in list(cache._entries.items()):
            cache._entries[key] = (0, value, tables)
        await facets.get_options(**request)
        assert len(calls) == 9
        # A cached value can never bypass a newly tightened schema allow-list.
        monkeypatch.setattr(facets.scope, "is_schema_allowed", lambda schema: False)
        with pytest.raises(PermissionError):
            await facets.get_options(**request)

    asyncio.run(run())


def test_failed_fetch_is_not_cached_as_empty_options(monkeypatch):
    async def run():
        cache = QueryCache(replace(CacheSettings.from_environment(), backend="memory", enabled=True))
        monkeypatch.setattr(facets, "query_cache", cache)
        monkeypatch.setattr(facets.scope, "is_schema_allowed", lambda _: True)

        async def fail(*args, **kwargs):
            return AgentSqlResult(ok=False, reason="unavailable")

        monkeypatch.setattr(facets, "execute_agent_sql", fail)
        with pytest.raises(RuntimeError):
            await facets.get_options(owner="alice", selections={})
        assert not cache._entries

    asyncio.run(run())
