"""The shared PO Adherence domain implementation (central_reporting_core.
po_adherence) behind the Order Adherence MCP service and the orchestrator's
internal adapter. SQL is asserted structurally against the source package's
documented semantics; execution is faked via the injected executor so the DB
is never touched."""

from __future__ import annotations

import asyncio

import pytest

from central_reporting_core import po_adherence as tools
from central_reporting_core.po_adherence import PoAdherenceError as PoAdherenceToolError


class _Capture:
    def __init__(self) -> None:
        self.sql: str | None = None
        self.intent: str | None = None

    async def __call__(self, sql_text: str, *, intent: str) -> tools.ExecResult:
        self.sql = sql_text
        self.intent = intent
        return tools.ExecResult(ok=True, columns=["a"], rows=[{"a": 1}], row_count=1)


@pytest.fixture()
def capture() -> _Capture:
    return _Capture()


def test_list_batches_urgent_fg_encodes_source_semantics(capture: _Capture) -> None:
    asyncio.run(
        tools.list_batches(executor=capture, brand_name="Alunbrig", batch_statuses=["urgent"], stage_codes=["S"])
    )
    sql = capture.sql or ""
    # Primary PO line: plant_rnk 1, deduped with po_actl_flg as top tiebreaker.
    assert "plant_rnk = 1" in sql
    assert "po_actl_flg DESC NULLS LAST" in sql
    assert "LOWER(TRIM(b.batch_stat_desc)) IN ('urgent')" in sql
    assert "UPPER(TRIM(b.batch_stg_cd)) IN ('S')" in sql
    # Brand aliases: Alunbrig must also match its molecule name.
    assert "'alunbrig'" in sql and "'brigatinib'" in sql
    # Every call declares its intent — the executor owns audit/session naming.
    assert capture.intent == "po_adh:list_batches"


def test_list_batches_late_status_alias_maps_to_urgent(capture: _Capture) -> None:
    asyncio.run(tools.list_batches(executor=capture, brand_name="Ninlaro", batch_statuses=["Late"]))
    assert "IN ('urgent')" in (capture.sql or "")


def test_list_batches_count_view_splits_internal_external(capture: _Capture) -> None:
    asyncio.run(tools.list_batches(executor=capture, brand_name="Ninlaro", view="count"))
    sql = capture.sql or ""
    assert "internal_batch_count" in sql and "external_batch_count" in sql
    assert "COUNT(DISTINCT s.batch_num)" in sql


def test_list_batches_rejects_unknown_view_and_stage(capture: _Capture) -> None:
    with pytest.raises(PoAdherenceToolError):
        asyncio.run(tools.list_batches(executor=capture, brand_name="x", view="nope"))
    with pytest.raises(PoAdherenceToolError):
        asyncio.run(tools.list_batches(executor=capture, brand_name="x", stage_codes=["Z"]))


def test_currently_late_is_date_comparison_not_status(capture: _Capture) -> None:
    asyncio.run(tools.currently_late_batches(executor=capture, brand_name="Ninlaro"))
    sql = capture.sql or ""
    assert "material_delivered_actual_date IS NULL" in sql
    assert "requested_delivery_date IS NOT NULL" in sql
    assert "requested_delivery_date < CURRENT_DATE" in sql
    # Requested date: updated wins over original.
    assert "COALESCE(e.po_req_upd_dlvr_dt, e.po_req_orig_dlvr_dt)" in sql


def test_usage_decision_waiting_benchmark_scope_and_recency(capture: _Capture) -> None:
    asyncio.run(
        tools.usage_decision_waiting(
            executor=capture, brand_name="Ninlaro", status_scope="benchmark", overdue_only=True
        )
    )
    sql = capture.sql or ""
    # benchmark = urgent finished goods.
    assert "IN ('urgent')" in sql and "IN ('S')" in sql
    # Core filter: delivered, no decision.
    assert "qa_usage_decision_actual_date IS NULL" in sql
    assert "material_delivered_actual_date IS NOT NULL" in sql
    # overdue + the 180-day staleness window.
    assert "qa_usage_decision_due_date < CURRENT_DATE" in sql
    assert "INTERVAL '180 days'" in sql
    # Both QA-usage-decision spellings from the source package are matched.
    assert "'qa usage decision'" in sql


def test_usage_decision_waiting_include_stale_drops_recency(capture: _Capture) -> None:
    asyncio.run(
        tools.usage_decision_waiting(executor=capture, brand_name="Ninlaro", include_stale_usage_decisions=True)
    )
    assert "INTERVAL '180 days'" not in (capture.sql or "")


def test_stock_coverage_modes(capture: _Capture) -> None:
    asyncio.run(tools.stock_coverage(executor=capture, brand_name="Ninlaro", mode="stocked_out"))
    sql = capture.sql or ""
    # Current ISO week at the last-ranked plant, finished goods only.
    assert "EXTRACT(isoyear FROM CURRENT_DATE)" in sql
    assert "EXTRACT(week FROM CURRENT_DATE)" in sql
    assert "plant_rnk DESC NULLS LAST" in sql
    assert "UPPER(TRIM(b.batch_stg_cd)) = 'S'" in sql
    assert "current_weeks_of_coverage = 0" in sql

    asyncio.run(tools.stock_coverage(executor=capture, brand_name="Ninlaro", mode="at_risk"))
    sql = capture.sql or ""
    # At-risk excludes urgent (already-escalated) and uses planned safety stock.
    assert "<> 'urgent'" in sql
    assert "planned_safety_stock_weeks > c.current_weeks_of_coverage" in sql

    asyncio.run(
        tools.stock_coverage(executor=capture, brand_name="Ninlaro", mode="projected_stockout", threshold_weeks=6)
    )
    sql = capture.sql or ""
    # Band is strict-exclusive on both ends.
    assert "current_weeks_of_coverage > 0" in sql
    assert "current_weeks_of_coverage < 6" in sql

    with pytest.raises(PoAdherenceToolError):
        asyncio.run(tools.stock_coverage(executor=capture, brand_name="x", mode="nope"))


def test_batch_lookup_quotes_and_bounds(capture: _Capture) -> None:
    asyncio.run(tools.batch_lookup(executor=capture, batch_numbers=["B001", "O'Hare"]))
    sql = capture.sql or ""
    assert "'B001'" in sql
    assert "'O''Hare'" in sql  # single quotes doubled, never raw
    assert "material_delivered" in sql
    with pytest.raises(PoAdherenceToolError):
        asyncio.run(tools.batch_lookup(executor=capture, batch_numbers=["  ", ""]))


def test_open_sql_guard_read_only() -> None:
    for bad in (
        "UPDATE po_adh.ref_batch_dtl_glbl SET x = 1",
        "DELETE FROM t",
        "SELECT 1; SELECT 2",
        "DROP TABLE t",
        "WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d",
        "EXPLAIN ANALYZE SELECT 1",  # must start with SELECT/WITH
        "",
    ):
        with pytest.raises(PoAdherenceToolError):
            tools._guard_open_sql(bad)


def test_open_sql_wraps_with_limit_and_audits(capture: _Capture) -> None:
    payload = asyncio.run(
        tools.run_open_sql(
            executor=capture, sql="SELECT batch_num FROM po_adh.ref_batch_dtl_glbl -- trailing comment\n;", limit=7
        )
    )
    sql = capture.sql or ""
    assert sql.startswith("SELECT * FROM (")
    assert sql.rstrip().endswith("LIMIT 7")
    assert "trailing comment" not in sql
    assert capture.intent == "open_sql"
    assert payload["limit_applied"] == 7


def test_open_sql_allows_ctes_and_window_functions() -> None:
    body = tools._guard_open_sql(
        "WITH ranked AS (SELECT batch_num, ROW_NUMBER() OVER (ORDER BY batch_crt_dt DESC) rn "
        "FROM po_adh.ref_batch_dtl_glbl) SELECT * FROM ranked WHERE rn <= 5"
    )
    assert body.startswith("WITH ranked")


def test_domain_reference_carries_the_dummy_po_caveat() -> None:
    assert "po_actl_flg" in tools.DOMAIN_REFERENCE
    assert "dummy" in tools.DOMAIN_REFERENCE.lower()
    assert "ALUNBRIG" in tools.DOMAIN_REFERENCE
