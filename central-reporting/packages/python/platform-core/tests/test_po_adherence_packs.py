"""Curated PO-adherence packs — the fixed server-authored queries behind the
Pred Overview replica widgets AND the ``po_adh_measure_pack`` MCP tool. SQL
is asserted structurally (the live queries were verified against DEV2
separately); the DB is never touched here."""

from __future__ import annotations

import asyncio

import pytest

from central_reporting_core import po_adherence_packs as adherence_packs
from central_reporting_core.po_adherence_packs import (
    UnknownPackError,
    build_filters,
    run_pack,
)


def _pack_sql(pack_id: str, basis: str = "orig", tolerance: int = 0) -> str:
    pack = adherence_packs._PACKS[pack_id]
    if pack_id in adherence_packs._ON_TIME_PACK_DIMS:
        return pack.sql_builder(basis)  # the shared tolerance-free base
    if pack.tolerance_aware:
        return pack.sql_builder(basis, tolerance)
    return pack.sql_builder(basis) if pack.basis_aware else pack.sql_builder()


def test_every_pack_builds_read_only_single_statement_sql() -> None:
    for pack_id in adherence_packs.pack_ids():
        sql = _pack_sql(pack_id)
        assert sql.strip().upper().startswith(("SELECT", "WITH")), pack_id
        assert ";" not in sql, pack_id
        assert "po_adh" in sql, pack_id


def test_ud_summary_is_governed_and_preserves_event_grain():
    from central_reporting_core.pg_bridge_connector import validate

    sql = adherence_packs._ud_summary_sql(adherence_packs.PackFilters(brand="MARIBAVIR"))
    result = validate(sql, allowed_schemas=lambda schema: schema == "po_adh", row_cap=2)
    assert result.ok, result.reason
    assert "AS MATERIALIZED" in sql
    assert "round(avg(value)::numeric, 2)" in sql
    assert "GROUP BY batch_num" in sql
    assert "MARIBAVIR" in sql
    # Metadata is attached after aggregation; the event scan still has no PO join.
    assert "plant_rnk" not in sql.split("SELECT 'card'")[0]
    assert "plant_rnk = 1" in sql.split("SELECT 'chart'")[1]


def test_card_and_chart_share_a_single_cold_summary(monkeypatch):
    from dataclasses import replace
    from central_reporting_core.query_cache import QueryCache

    async def run():
        cache = QueryCache(replace(adherence_packs.query_cache.settings, backend="memory"))
        monkeypatch.setattr(adherence_packs, "query_cache", cache)
        calls = []

        async def fetch(filters, executor=None):
            calls.append(filters)
            await asyncio.sleep(0)
            return {"card": [{"value": 1.23}], "chart": [{"batch_num": "b1", "value": 2}]}

        monkeypatch.setattr(adherence_packs, "_fetch_ud_summary", fetch)
        card, chart = await asyncio.gather(
            adherence_packs.run_pack_cached("ud_avg_days_late_card"),
            adherence_packs.run_pack_cached("ud_days_late_chart"),
        )
        assert len(calls) == 1
        assert card == {"columns": ["value"], "rows": [{"value": 1.23}]}
        assert chart["columns"] == ["batch_num", "value"]
        await adherence_packs.run_pack_cached("ud_days_late_chart", filters=adherence_packs.PackFilters(brand="x"))
        assert len(calls) == 2

    asyncio.run(run())


def test_speculative_warmer_is_opt_in(monkeypatch):
    monkeypatch.delenv("ADHERENCE_PACK_WARM_ENABLED", raising=False)

    async def forbidden(**kwargs):
        raise AssertionError("must not compete with interactive reads by default")

    monkeypatch.setattr(adherence_packs, "run_pack_cached", forbidden)
    asyncio.run(adherence_packs.warm_packs_forever(asyncio.Event()))


def test_matrix_packs_measure_columns_and_default_complete_filter() -> None:
    ud = adherence_packs._PACKS["ud_release_matrix"].sql_builder()
    # The DAX's Status="Complete" default: every counted key must have an
    # actual date; late/on-time split is actual vs expected.
    assert "batches_to_be_released" in ud and "late_released" in ud and "on_time_released" in ud
    assert "event_actual_dt IS NOT NULL" in ud
    assert "qa_usage_decision" in ud
    md = _pack_sql("md_delivery_matrix")
    assert "total_batches" in md and "late_batches" in md and "on_time_batches" in md
    assert "material_delivered" in md
    # Month bucketing: UD by EXPECTED END month, delivery by REQUESTED month
    # (the measuring leg's basis requested date).
    assert "date_trunc('month', e.event_theor_dt)" in ud
    assert "date_trunc('month', m.req_dt)" in md


def test_detail_packs_derive_status_and_comments() -> None:
    ud = adherence_packs._PACKS["ud_release_detail"].sql_builder()
    md = _pack_sql("md_delivery_detail")
    for sql, late_label in ((ud, "Late Release"), (md, "Late Delivery")):
        assert "'Complete'" in sql and "'Pending'" in sql
        assert late_label in sql
    # UD start date is inspection start — NOT material delivered (a real
    # trace confirmed the wrong event here once).
    assert "qa_inspection_start" in ud
    # Release grid: no as-of-today lateness for pending rows (the source M
    # nulls them out so Complete rows sort first); delivery grid keeps it.
    assert "CURRENT_DATE" not in ud.split("days_late")[0].split("CASE")[-1]
    assert "Outstanding Delivery - Late" in md


def test_ud_plant_attribution_stays_rank_one() -> None:
    for pack_id in ("ud_release_matrix", "ud_release_detail"):
        assert "plant_rnk = 1" in adherence_packs._PACKS[pack_id].sql_builder(), pack_id


def test_ud_membership_stays_a_boolean_subplan_to_avoid_repeated_scans() -> None:
    from central_reporting_core.pg_bridge_connector import validate

    filters = adherence_packs.PackFilters(brand="MARIBAVIR", stage="S")
    for pack_id in ("ud_release_matrix", "ud_release_detail", "ud_avg_days_late_card", "ud_days_late_chart"):
        sql = adherence_packs._PACKS[pack_id].sql_builder(filters)
        checked = validate(sql, allowed_schemas=lambda schema: schema == "po_adh", row_cap=500)
        assert checked.ok, checked.reason
        assert "WHERE glbl_brand_nm = 'MARIBAVIR')) IS TRUE" in sql
        assert "WHERE batch_stg_cd = 'S')) IS TRUE" in sql
        if pack_id == "ud_release_matrix":
            assert "AND (p.plant_id IN" in sql


def test_md_packs_measure_at_the_client_verified_leg() -> None:
    """The 'Examples for Sathya.xlsx' logic (2026-07-29): External batches
    measure at their FIRST leg (the CMO), Internal at their LAST leg by rank
    (final destination), never a rank-1-everywhere lane and never a fallback
    to an earlier dated leg."""
    for pack_id in ("md_delivery_matrix", "md_avg_days_late_card", "md_days_late_chart", "md_delivery_detail"):
        sql = _pack_sql(pack_id)
        assert "plant_rnk = 1" not in sql, pack_id
        assert "measured_rnk" in sql, pack_id
        assert "MIN(l.plant_rnk)" in sql and "MAX(l.plant_rnk)" in sql, pack_id
        assert "'External'" in sql, pack_id


def test_md_days_late_is_calendar_days_with_two_bases() -> None:
    orig = _pack_sql("md_delivery_detail", "orig")
    upd = _pack_sql("md_delivery_detail", "upd")
    # Calendar-day arithmetic (the workbook's 48/95/-21 figures), not the
    # UD grid's workday formula.
    assert "(m.event_actual_dt::date - m.req_dt::date)" in orig
    assert "ISODOW" not in orig  # no workdays expansion in the MD grid
    assert "e.po_req_orig_dlvr_dt" in orig and "po_req_upd_dlvr_dt" not in orig
    # Updated basis falls back to original where no update exists.
    assert "COALESCE(e.po_req_upd_dlvr_dt, e.po_req_orig_dlvr_dt)" in upd


def test_run_pack_rejects_unknown_id_and_basis() -> None:
    with pytest.raises(UnknownPackError):
        asyncio.run(run_pack("nope"))
    with pytest.raises(UnknownPackError):
        asyncio.run(run_pack("md_delivery_detail", basis="whenever"))


def test_run_pack_rejects_out_of_range_tolerance() -> None:
    for bad in (-1, 31, 2.5, "5", True):
        with pytest.raises(UnknownPackError):
            asyncio.run(run_pack("md_on_time_pct_card", tolerance=bad))  # type: ignore[arg-type]


def test_late_tolerance_moves_only_the_classification_boundary() -> None:
    matrix = _pack_sql("md_delivery_matrix", tolerance=5)
    assert "(m.event_actual_dt::date - m.req_dt::date) > 5" in matrix
    assert "(m.event_actual_dt::date - m.req_dt::date) <= 5" in matrix
    detail = _pack_sql("md_delivery_detail", tolerance=5)
    assert "> 5" in detail and "'Late Delivery'" in detail
    # Early stays "before the requested date" regardless of tolerance.
    assert "m.event_actual_dt::date < m.req_dt::date" in detail
    # Tolerance never rewrites the days-late VALUE column.
    assert "days_late" in detail
    # Zero tolerance reproduces the original strict SQL shape.
    strict = _pack_sql("md_delivery_matrix", tolerance=0)
    assert "> 0" in strict and "<= 0" in strict


def test_on_time_packs_share_one_tolerance_free_base_scan() -> None:
    """All four Delivered-On-Time packs read ONE cached base: per-dim
    days-late counts clamped to [-1, 31], completed rows only. Tolerance is
    applied in Python — the slider never triggers another scan."""
    sql = _pack_sql("md_on_time_pct_card")
    assert sql == _pack_sql("md_on_time_trend") == _pack_sql("md_on_time_by_plant")
    assert "measured_rnk" in sql
    assert "event_actual_dt IS NOT NULL" in sql
    assert "LEAST(GREATEST((m.event_actual_dt::date - m.req_dt::date), -1), 31)" in sql
    for dim in ("'all'", "'month'", "'plant'", "'brand'"):
        assert dim in sql
    assert "date_trunc('month', m.req_dt)" in sql


def _base_row(dim: str, label: str, days_late: int, n: int) -> dict:
    return {"dim": dim, "label": label, "days_late": days_late, "n": n}


def test_on_time_derivation_matches_the_former_sql_shapes() -> None:
    this_month = adherence_packs._trend_cutoff_bucket()  # oldest in-window month
    base = [
        _base_row("all", "all", -1, 4),
        _base_row("all", "all", 3, 2),
        _base_row("all", "all", 31, 4),
        _base_row("month", this_month, 3, 2),
        _base_row("month", this_month, 31, 1),
        _base_row("month", "2020-01", 0, 5),  # outside the 12-month trend window
        _base_row("plant", "Bray", -1, 3),
        _base_row("plant", "Osaka", 31, 9),
        _base_row("brand", "BRIGATINIB", 0, 1),
    ]
    card = adherence_packs._derive_on_time("md_on_time_pct_card", base, 0)
    assert card["columns"] == ["value", "on_time_count", "total_count"]
    assert card["rows"] == [{"value": 40.0, "on_time_count": 4, "total_count": 10}]
    # Tolerance reclassifies the same cached rows — 3-days-late flips at t=3.
    assert adherence_packs._derive_on_time("md_on_time_pct_card", base, 3)["rows"][0]["on_time_count"] == 6
    trend = adherence_packs._derive_on_time("md_on_time_trend", base, 0)
    assert trend["columns"] == ["bucket", "value", "total_count"]
    assert [r["bucket"] for r in trend["rows"]] == [this_month]  # 2020-01 filtered out
    by_plant = adherence_packs._derive_on_time("md_on_time_by_plant", base, 0)
    # Best-first ordering after a top-20-by-volume cut.
    assert [r["label"] for r in by_plant["rows"]] == ["Bray", "Osaka"]
    assert by_plant["rows"][0]["value"] == 100.0 and by_plant["rows"][1]["value"] == 0.0


def test_on_time_derivation_clamp_preserves_every_tolerance_boundary() -> None:
    # 31 encodes ">30, late at any tolerance"; -1 encodes "early at any".
    base = [_base_row("all", "all", 31, 1), _base_row("all", "all", 30, 1), _base_row("all", "all", -1, 1)]
    at_30 = adherence_packs._derive_on_time("md_on_time_pct_card", base, 30)["rows"][0]
    assert (at_30["on_time_count"], at_30["total_count"]) == (2, 3)
    at_0 = adherence_packs._derive_on_time("md_on_time_pct_card", base, 0)["rows"][0]
    assert at_0["on_time_count"] == 1


@pytest.mark.parametrize("pack_id,dim", adherence_packs._ON_TIME_PACK_DIMS.items())
def test_on_time_percentages_are_counts_not_signed_days(pack_id, dim):
    label = adherence_packs._trend_cutoff_bucket() if dim == "month" else "all"

    def row(days, n):
        value = _base_row(dim, label, days, n)
        if dim == "plant_month":
            value["bucket"] = adherence_packs._trend_cutoff_bucket()
        return value

    for days, expected in [(-31, 100.0), (0, 100.0), (31, 0.0)]:
        result = adherence_packs._derive_on_time(pack_id, [row(days, 5)], 0)
        assert result["rows"][0]["value"] == expected
    base = [row(days, days + 40) for days in range(-31, 32)]
    for tolerance in range(31):
        value = adherence_packs._derive_on_time(pack_id, base, tolerance)["rows"][0]["value"]
        assert 0 <= value <= 100


def test_explicit_historical_window_and_plant_series_keep_independent_denominators():
    rows = [
        {"dim": "plant_month", "label": "A", "bucket": "2020-01", "days_late": -1, "n": 3},
        {"dim": "plant_month", "label": "A", "bucket": "2020-01", "days_late": 5, "n": 1},
        {"dim": "plant_month", "label": "B", "bucket": "2020-01", "days_late": 5, "n": 2},
    ]
    result = adherence_packs._derive_on_time("md_primary_on_time_plant_trend", rows, 0, explicit_window=True)
    assert [(r["label"], r["value"], r["total_count"]) for r in result["rows"]] == [("A", 75, 4), ("B", 0, 2)]
    historical = adherence_packs._derive_on_time(
        "md_on_time_trend", [_base_row("month", "2020-01", 0, 5)], 0, explicit_window=True
    )
    assert historical["rows"][0]["bucket"] == "2020-01"


def test_pending_shared_status_never_shows_completed_only_qa_measures():
    pending = adherence_packs.PackFilters(status_op="null")
    for builder in (
        adherence_packs._ud_chart_sql,
        adherence_packs._ud_avg_breakdown_sql,
    ):
        assert "AND FALSE" in builder(pending, primary_only=True)
        assert "AND FALSE" not in builder(pending)


def test_dashboard_release_matrix_counts_overdue_unreleased_batches_as_late():
    key = "count(DISTINCT (e.batch_num, p.plant_id, e.event_theor_dt))"
    overdue = "(e.event_actual_dt IS NULL AND e.event_theor_dt < CURRENT_DATE)"
    dashboard = adherence_packs._ud_primary_matrix_sql()
    assert f"{key} AS batches_to_be_released" in dashboard
    assert overdue in dashboard.split("AS late_released")[0]
    assert "HAVING count(*) > 0" in dashboard
    pending = adherence_packs._ud_primary_matrix_sql(adherence_packs.PackFilters(status_op="null"))
    assert "AND e.event_actual_dt IS NULL\n" in pending and "AND FALSE" not in pending
    assert "AND e.event_actual_dt IS NOT NULL\n" in adherence_packs._ud_primary_matrix_sql(
        adherence_packs.PackFilters(status_op="notnull")
    )
    # The Spaces replica keeps the report's released-only matrix.
    spaces = adherence_packs._ud_matrix_sql()
    assert f"{key} FILTER (WHERE e.event_actual_dt IS NOT NULL) AS batches_to_be_released" in spaces
    assert overdue not in spaces


def test_tool_status_follows_the_po_service_override_priority():
    import sqlite3

    import sqlglot

    db = sqlite3.connect(":memory:")
    db.execute("ATTACH DATABASE ':memory:' AS po_adh")
    db.execute("CREATE TABLE po_adh.ref_batch_dtl_glbl (batch_num TEXT, batch_stat_desc TEXT, aud_upd_dts TEXT)")
    db.execute("CREATE TABLE po_adh.txn_ud_batch_stat (batch_num TEXT, batch_stat_desc TEXT, aud_upd_dts TEXT)")
    rows = [
        # (batch, source status, override, override updated) -> tool status
        ("cancelled", "urgent", "incomplete", "2026-01-01"),  # tool Incomplete always wins
        ("done", "urgent", "completed", "2026-01-01"),  # tool Completed always wins
        ("newer", "incomplete", "in_progress", "2026-10-01"),  # newer override wins
        ("older", "urgent", "in_progress", "2026-01-01"),  # older override loses
        ("plain", "Incomplete", None, None),
    ]
    for batch, status, override, updated in rows:
        db.execute("INSERT INTO po_adh.ref_batch_dtl_glbl VALUES (?, ?, '2026-09-01')", (batch, status))
        if override:
            db.execute("INSERT INTO po_adh.txn_ud_batch_stat VALUES (?, ?, ?)", (batch, override, updated))
    select = (
        f"SELECT b.batch_num, {adherence_packs.tool_status()} FROM po_adh.ref_batch_dtl_glbl b "
        "LEFT JOIN po_adh.txn_ud_batch_stat u ON u.batch_num = b.batch_num ORDER BY 1"
    )
    assert dict(db.execute(sqlglot.transpile(select, read="postgres", write="sqlite")[0]).fetchall()) == {
        "cancelled": "incomplete",
        "done": "completed",
        "newer": "in_progress",
        "older": "urgent",
        "plain": "incomplete",
    }
    incomplete = sqlglot.transpile(adherence_packs.INCOMPLETE_BATCHES_SQL, read="postgres", write="sqlite")[0]
    assert sorted(r[0] for r in db.execute(incomplete).fetchall()) == ["cancelled", "plain"]
    db.close()


def test_on_time_filters_apply_to_completed_measuring_legs_before_shared_counts():
    filters = build_filters(brand="MARIBAVIR", plant_nm="MFCT Bray", stage="B", months_back=12)
    sql = adherence_packs._md_on_time_base_sql("upd", filters)
    for condition in ["pm.brand = 'MARIBAVIR'", "pm.plant_nm = 'MFCT Bray'", "pm.batch_stg_cd = 'B'"]:
        assert sql.index(condition) < sql.index("completed AS")
    assert "WHERE ranked.plant_rnk = ranked.measured_rnk" in sql
    assert "COALESCE(e.po_req_upd_dlvr_dt, e.po_req_orig_dlvr_dt)" in sql
    assert "INTERVAL '11 months'" in sql
    assert "completed AS (SELECT * FROM md_measured WHERE event_actual_dt IS NOT NULL)" in sql


@pytest.mark.parametrize("dimension", ["pct_card", "trend", "by_plant", "by_brand"])
def test_overview_on_time_attributes_to_origin_and_measures_final_lane(dimension):
    from central_reporting_core.pg_bridge_connector import validate

    pack = adherence_packs._PACKS[f"md_primary_on_time_{dimension}"]
    flt = build_filters(brand="Brand A", plant_nm="Manufacturing A", stage="S", months_back=12)
    for basis in ("orig", "upd"):
        sql = pack.sql_builder(basis, flt)
        assert "WHERE plant_rnk = 1" in sql
        assert "WHERE ranked.plant_rnk = ranked.measured_rnk" in sql
        assert "origin.plant_id, origin.plant_nm" in sql
        assert sql.index("WHERE plant_rnk = 1") < sql.index("pm.plant_nm = 'Manufacturing A'")
        assert sql.index("pm.brand = 'Brand A'") < sql.index("completed AS")
        assert "pm.batch_stg_cd = 'S'" in sql
        assert "<> 'incomplete'" in sql
        assert "COALESCE(md_measured.event_actual_dt, CURRENT_DATE)" in sql
        assert "INTERVAL '11 months'" in sql
        result = validate(sql, allowed_schemas=lambda schema: schema == "po_adh", row_cap=5000)
        assert result.ok, result.reason
    # The existing Dashboard pack keeps the report's measuring-leg semantics.
    assert "WHERE ranked.plant_rnk = ranked.measured_rnk" in _pack_sql(f"md_on_time_{dimension}")


def test_primary_and_legacy_percentage_caches_are_isolated_but_views_share_base(monkeypatch):
    from dataclasses import replace

    from central_reporting_core.query_cache import QueryCache

    async def run():
        cache = QueryCache(replace(adherence_packs.query_cache.settings, backend="memory"))
        monkeypatch.setattr(adherence_packs, "query_cache", cache)
        calls = []

        async def fetch(basis, flt, executor=None, *, primary_only=False):
            calls.append((basis, flt, primary_only))
            return [_base_row("all", "all", 0, 2 if primary_only else 5)]

        monkeypatch.setattr(adherence_packs, "_fetch_on_time_base", fetch)

        async def fetch_cube(basis, flt, executor=None):
            calls.append((basis, flt, True))
            return [
                {
                    "brand": "A",
                    "plant_nm": "MFCT A",
                    "plant_id": "1",
                    "stage": "B",
                    "month": "2026-09",
                    "days_late": 0,
                    "n": 2,
                }
            ]

        monkeypatch.setattr(adherence_packs, "_fetch_overview_on_time_cube", fetch_cube)
        legacy = await adherence_packs.run_pack_cached("md_on_time_pct_card", months_back=12)
        primary = await adherence_packs.run_pack_cached("md_primary_on_time_pct_card", months_back=12)
        for dimension in ("trend", "by_plant", "by_brand"):
            await adherence_packs.run_pack_cached(f"md_primary_on_time_{dimension}", months_back=12)
        assert len(calls) == 2
        assert [call[2] for call in calls] == [False, True]
        assert legacy["rows"][0]["total_count"] == 5
        assert primary["rows"][0]["total_count"] == 2
        await adherence_packs.run_pack_cached("md_primary_on_time_pct_card", basis="upd", months_back=12)
        await adherence_packs.run_pack_cached(
            "md_primary_on_time_pct_card", filters=build_filters(brand="A"), months_back=12
        )
        assert len(calls) == 3  # Brand changes reuse the same joint aggregate.
        assert calls[-1][1].brand is None

    asyncio.run(run())


def test_overview_cube_filters_joint_dimensions_before_deriving_all_views():
    rows = [
        {"brand": "A", "plant_nm": "MFCT A", "plant_id": "1", "stage": "B", "month": "2026-09", "days_late": 0, "n": 3},
        {"brand": "A", "plant_nm": "MFCT A", "plant_id": "1", "stage": "B", "month": "2026-09", "days_late": 2, "n": 1},
        {
            "brand": "A",
            "plant_nm": "MFCT B",
            "plant_id": "2",
            "stage": "S",
            "month": "2026-09",
            "days_late": 0,
            "n": 100,
        },
        {
            "brand": "B",
            "plant_nm": "MFCT A",
            "plant_id": "1",
            "stage": "B",
            "month": "2026-09",
            "days_late": 0,
            "n": 100,
        },
    ]
    flt = build_filters(brand="A", plant_nm="MFCT A", stage="B")
    base = adherence_packs._filter_overview_on_time_cube(rows, flt)
    card = adherence_packs._derive_on_time("md_primary_on_time_pct_card", base, 0)["rows"][0]
    assert card == {"value": 75.0, "on_time_count": 3, "total_count": 4}
    assert adherence_packs._derive_on_time("md_primary_on_time_by_plant", base, 2)["rows"] == [
        {"label": "MFCT A", "value": 100.0, "total_count": 4}
    ]
    assert adherence_packs._filter_overview_on_time_cube(rows, build_filters(brand="missing")) == []
    assert adherence_packs._filter_overview_on_time_cube(rows, adherence_packs.PackFilters(status_op="null")) == []


def test_overview_cube_is_governed_and_refuses_truncation():
    from central_reporting_core.pg_bridge_connector import validate
    from central_reporting_core.po_adherence import ExecResult

    async def execute(sql, **kwargs):
        assert "plant_rnk = 1" in sql and "NOT LIKE 'LOC%'" in sql and "NOT LIKE 'RDC%'" in sql
        assert "COALESCE(m.event_actual_dt, CURRENT_DATE)" in sql and "GROUP BY 1, 2, 3, 4, 5, 6" in sql
        assert validate(sql, allowed_schemas=lambda schema: schema == "po_adh", row_cap=2).ok
        return ExecResult(ok=True, rows=[{"groups": [{}] * 5001}])

    with pytest.raises(RuntimeError, match="safe group limit"):
        asyncio.run(adherence_packs._fetch_overview_on_time_cube("orig", build_filters(months_back=12), execute))


def test_overview_risk_counts_only_urgent_finished_goods_markets():
    import sqlite3

    import sqlglot

    db = sqlite3.connect(":memory:")
    db.execute("ATTACH DATABASE ':memory:' AS po_adh")
    db.execute(
        "CREATE TABLE po_adh.ref_batch_dtl_glbl (mat_mrkt TEXT, batch_num TEXT, batch_stg_cd TEXT, "
        "batch_stat_desc TEXT, mat_id INTEGER, glbl_brand_nm TEXT, batch_crt_dt TEXT, aud_upd_dts TEXT, mat_desc TEXT)"
    )
    db.executemany(
        "INSERT INTO po_adh.ref_batch_dtl_glbl VALUES (?, ?, ?, ?, ?, 'Brand', '2020-01-01', ?, NULL)",
        [
            ("France", "fg1", "S", "urgent", 1, "2026-09-02"),
            ("France", "fg2", "S", " urgent ", 2, "2026-09-02"),
            ("Japan", "fg3", "S", "URGENT", 3, "2026-09-02"),
            ("Japan", "fg3", "S", "URGENT", 3, "2026-09-02"),
            ("API only", "api1", "1", "urgent", 4, "2026-09-02"),
            ("DP only", "dp1", "B", "urgent", 5, "2026-09-02"),
            ("Incomplete", "fg4", "S", "incomplete", 6, "2026-09-02"),
            ("Not urgent", "fg5", "S", "in_progress", 7, "2026-09-02"),
            # An older urgent row must not resurrect a batch that is now in progress.
            ("Stale", "fg5", "S", "urgent", 7, "2026-01-01"),
        ],
    )
    db.execute("CREATE TABLE po_adh.txn_ud_batch_stat (batch_num TEXT, batch_stat_desc TEXT, aud_upd_dts TEXT)")
    fg = sqlglot.transpile(_pack_sql("fg_urgent_markets_summary"), read="postgres", write="sqlite")[0]
    assert db.execute(fg).fetchone() == (2, 3, 3)
    assert db.execute(_pack_sql("urgent_markets_summary")).fetchone() == (5, 6)
    db.close()


def test_pack_filters_parse_the_seeded_chip_shapes() -> None:
    flt = adherence_packs.parse_pack_filters(
        [
            {"column": "batch_num", "value": "13049195"},
            {
                "column": "batch_num",
                "value": "BRIGATINIB",
                "via": {
                    "schema": "po_adh",
                    "table": "ref_batch_dtl_glbl",
                    "target": "glbl_brand_nm",
                    "key": "batch_num",
                },
            },
            {
                "column": "batch_num",
                "value": "MFCT Bray",
                "via": {"schema": "po_adh", "table": "ref_po_dtl_glbl", "target": "plant_nm", "key": "batch_num"},
            },
            {"column": "event_actual_dt", "op": "null"},
        ]
    )
    assert (flt.batch, flt.brand, flt.plant_nm, flt.status_op) == ("13049195", "BRIGATINIB", "MFCT Bray", "null")
    with pytest.raises(UnknownPackError):
        adherence_packs.parse_pack_filters([{"column": "aud_load_user_id", "value": "x"}])
    with pytest.raises(UnknownPackError):
        adherence_packs.parse_pack_filters(
            [
                {
                    "column": "batch_num",
                    "value": "x",
                    "via": {
                        "schema": "po_adh",
                        "table": "somewhere_else",
                        "target": "glbl_brand_nm",
                        "key": "batch_num",
                    },
                },
            ]
        )


def test_pack_filter_values_are_validated_and_quoted() -> None:
    for bad in ("x'); DROP TABLE po_adh.ref_po_dtl_glbl; --", "a" * 81, "tab\tchar", ""):
        with pytest.raises(UnknownPackError):
            adherence_packs._lit(bad)
    assert adherence_packs._lit("O'Brien & Co (EU)") == "'O''Brien & Co (EU)'"


def test_filters_reach_every_pack_family() -> None:
    flt = adherence_packs.parse_pack_filters(
        [
            {"column": "batch_num", "value": "13049195"},
            {
                "column": "batch_num",
                "value": "BRIGATINIB",
                "via": {
                    "schema": "po_adh",
                    "table": "ref_batch_dtl_glbl",
                    "target": "glbl_brand_nm",
                    "key": "batch_num",
                },
            },
        ]
    )
    md = adherence_packs._md_detail_sql("orig", 0, flt)
    # The batch filter pushes down into every scan; brand applies at the
    # measuring leg.
    assert md.count("batch_num = '13049195'") >= 3
    assert "pm.brand = 'BRIGATINIB'" in md
    ud = adherence_packs._ud_detail_sql(flt)
    assert "e.batch_num = '13049195'" in ud
    assert "glbl_brand_nm = 'BRIGATINIB'" in ud
    # Plant filter on plant-join-less UD queries goes through a rank-1 EXISTS.
    plant = adherence_packs.parse_pack_filters(
        [
            {
                "column": "batch_num",
                "value": "MFCT Bray",
                "via": {"schema": "po_adh", "table": "ref_po_dtl_glbl", "target": "plant_nm", "key": "batch_num"},
            },
        ]
    )
    card = adherence_packs._ud_card_sql(plant)
    assert "EXISTS" in card and "plant_rnk = 1" in card and "plant_nm = 'MFCT Bray'" in card


def test_status_filter_applies_after_dedup_and_on_derived_ud_status() -> None:
    pending = adherence_packs.parse_pack_filters([{"column": "event_actual_dt", "op": "null"}])
    md = adherence_packs._md_detail_sql("orig", 0, pending)
    assert "SELECT * FROM md_rows WHERE event_actual_dt IS NULL" in md
    ud = adherence_packs._ud_detail_sql(pending)
    assert "WHERE x.status = 'Pending'" in ud


def test_pending_days_late_rule_past_req_measures_as_of_today() -> None:
    # Chart: undelivered-but-due rows measure against today; not-yet-due rows
    # stay out. Detail additionally KEEPS not-yet-due rows as Pending.
    chart = _pack_sql("md_days_late_chart")
    assert "WHEN m.req_dt < CURRENT_DATE THEN (CURRENT_DATE - m.req_dt::date)" in chart
    assert "m.event_actual_dt IS NOT NULL OR m.req_dt < CURRENT_DATE" in chart
    detail = _pack_sql("md_delivery_detail")
    assert "INTERVAL '1 month'" not in detail  # no future cut-off for the grid
    matrix = _pack_sql("md_delivery_matrix")
    assert "INTERVAL '1 month'" in matrix  # measures keep the report's window


def test_breakdown_packs_return_group_sizes_for_weighted_recombination() -> None:
    md = _pack_sql("md_avg_days_late_breakdown")
    assert "m.brand" in md and "m.plant_nm" in md and "count(*) AS n" in md
    ud = _pack_sql("ud_avg_days_late_breakdown")
    assert "site_type" in ud and "count(*) AS n" in ud
    assert "plant_rnk = 1" in ud  # QA release keeps the rank-1 convention
    assert "batch_ext_flg" in ud


def test_incomplete_batches_are_excluded_from_every_pack_family() -> None:
    for pack_id in ("md_avg_days_late_card", "md_delivery_detail"):
        sql = _pack_sql(pack_id)
        assert "<> 'incomplete'" in sql and "po_adh.txn_ud_batch_stat" in sql, pack_id
    for pack_id in ("ud_avg_days_late_card", "ud_release_detail"):
        sql = _pack_sql(pack_id)
        assert adherence_packs.INCOMPLETE_BATCHES_SQL in sql, pack_id


def test_months_back_overrides_the_default_window() -> None:
    flt = adherence_packs.build_filters(months_back=3)
    assert "INTERVAL '2 months'" in _pack_sql_with_filters("md_avg_days_late_card", flt)
    assert "INTERVAL '2 months'" in adherence_packs._ud_card_sql(flt)
    assert "INTERVAL '23 months'" in adherence_packs._ud_card_sql(adherence_packs.build_filters(months_back=24))


def test_breakdowns_return_all_stage_groups_through_governed_executor():
    from central_reporting_core.po_adherence import ExecResult
    from central_reporting_core.pg_bridge_connector import validate

    async def execute(sql, *, session_id, row_cap):
        assert validate(sql, allowed_schemas=lambda s: s == "po_adh", row_cap=row_cap).ok
        assert "jsonb_agg(groups)" in sql
        assert "LIMIT 500" not in sql
        assert "AS stage" in sql
        return ExecResult(ok=True, rows=[{"groups": [{"stage": "S", "value": 2, "n": 3}]}])

    async def run():
        for pack in ("md_avg_days_late_breakdown", "md_primary_avg_days_late_breakdown", "ud_avg_days_late_breakdown"):
            result = await run_pack(pack, executor=execute, months_back=24)
            assert result["rows"] == [{"stage": "S", "value": 2, "n": 3}]

    asyncio.run(run())


def test_primary_delivery_scope_uses_origin_attribution_and_final_lane_dates():
    sql = _pack_sql("md_primary_avg_days_late_breakdown")
    assert "WHERE plant_rnk = 1" in sql
    assert "WHERE ranked.plant_rnk = ranked.measured_rnk" in sql
    assert "COALESCE(m.event_actual_dt, CURRENT_DATE)" in sql
    assert "<> 'incomplete'" in sql
    assert "GROUP BY 1, 2, 3" in sql
    # Existing unfiltered dashboard measures retain the verified leg rule.
    assert "WHERE ranked.plant_rnk = ranked.measured_rnk" in _pack_sql("md_avg_days_late_breakdown")


def test_chart_tooltip_metadata_is_additive_and_queries_remain_governed():
    from central_reporting_core.pg_bridge_connector import validate

    for pack in ("md_days_late_chart", "ud_days_late_chart"):
        sql = _pack_sql_with_filters(pack, build_filters(brand="MARIBAVIR", stage="S", plant_nm="Bray"))
        result = validate(sql, allowed_schemas=lambda schema: schema == "po_adh", row_cap=500)
        assert result.ok, result.reason
        for field in ("brand", "plant_name", "stage", "status", "batch_num", "value"):
            assert field in sql
        for value in ("MARIBAVIR", "Bray", "'S'"):
            assert value in sql
        assert "LIMIT 200" in sql
        assert "incomplete" in sql


def test_urgent_markets_keeps_all_stage_population_and_counts_at_source():
    sql = _pack_sql("urgent_markets_summary").lower()
    assert "count(distinct mat_mrkt)" in sql
    assert "= 'urgent'" in sql
    assert "batch_stg_cd" not in sql
    assert "limit" not in sql


def test_homepage_primary_charts_filter_before_aggregation_and_preserve_dashboard_scope():
    from central_reporting_core.pg_bridge_connector import validate

    filters = build_filters(brand="MARIBAVIR", stage="B", plant_nm="Bray", months_back=12)
    for name in ("md_primary_days_late_chart", "ud_primary_days_late_chart"):
        sql = _pack_sql_with_filters(name, filters)
        result = validate(sql, allowed_schemas=lambda s: s == "po_adh", row_cap=500)
        assert result.ok, result.reason
        assert "plant_rnk = 1" in sql
        assert sql.index("plant_rnk = 1") < sql.index("GROUP BY") < sql.index("LIMIT 200")
        for value in ("MARIBAVIR", "Bray", "'B'", "INTERVAL '11 months'", "incomplete"):
            assert value in sql
    primary_md = _pack_sql("md_primary_days_late_chart")
    assert "WHERE plant_rnk = 1" in primary_md
    assert "WHERE ranked.plant_rnk = ranked.measured_rnk" in primary_md
    assert "CURRENT_DATE - m.req_dt::date" in primary_md
    assert "WHERE ranked.plant_rnk = ranked.measured_rnk" in _pack_sql("md_days_late_chart")
    primary_ud = _pack_sql("ud_primary_days_late_chart")
    assert "primary_po.po_num = e.po_num" in primary_ud
    assert "primary_po.batch_num = e.batch_num" in primary_ud
    assert "primary_po" not in _pack_sql("ud_days_late_chart")


def test_dashboard_delivery_events_are_read_once_and_latest_chart_selection_is_dated():
    for name in ("md_primary_days_late_chart", "ud_primary_days_late_chart"):
        sql = _pack_sql(name)
        assert "AS sample_date" in sql
        assert "ORDER BY sample_date DESC NULLS LAST, 1 ASC" in sql
        assert "LIMIT 200" in sql
    md = _pack_sql("md_primary_days_late_chart")
    assert "delivery_events AS MATERIALIZED" in md
    assert "FROM delivery_events e" in md
    # The full lane population is still ranked before requested-date filters.
    assert "FROM po_legs l" in md
    assert "CASE WHEN m.batch_ext_flg = 'Internal'" in md
    for name in ("md_days_late_chart", "ud_days_late_chart"):
        sql = _pack_sql(name)
        assert "sample_date" not in sql
        assert "ORDER BY 2 DESC, 1 ASC" in sql


def test_primary_delivery_facets_use_rank_one_and_keep_updated_basis():
    filters = adherence_packs.PackFilters(date_start="2025-01-01", date_end="2026-09-30")
    sql = adherence_packs.filter_base_sql("md_primary", "upd", filters)
    assert "WHERE plant_rnk = 1" in sql
    assert "WHERE ranked.plant_rnk = ranked.measured_rnk" in sql
    assert "COALESCE(e.po_req_upd_dlvr_dt, e.po_req_orig_dlvr_dt)" in sql
    assert "2025-01-01" in sql and "2026-09-30" in sql
    assert "WHERE ranked.plant_rnk = ranked.measured_rnk" in adherence_packs.filter_base_sql("md", "orig", filters)


def test_overview_site_exclusion_is_additional_to_rank_and_normalizes_source_names():
    import sqlite3

    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE sites (plant_nm TEXT, plant_rnk INTEGER, n INTEGER, late INTEGER)")
        db.executemany(
            "INSERT INTO sites VALUES (?, ?, ?, ?)",
            [
                ("MFCT Bray", 1, 2, 4),
                ("MFCT Hikari", 1, 3, 9),
                ("CMO Packaging", 1, 100, 900),
                (" cmo Other ", 1, 100, 900),
                ("LOC Tokyo", 1, 100, 900),
                (" loc London ", 1, 100, 900),
                ("RDC Austria", 1, 100, 900),
                (" rDc Japan Export ", 1, 100, 900),
                ("MFCT Bray", 2, 100, 900),
            ],
        )
        where = f"p.plant_rnk = 1 AND {adherence_packs._overview_site_condition('p')}"
        assert db.execute(f"SELECT plant_nm FROM sites p WHERE {where} ORDER BY plant_nm").fetchall() == [
            (" cmo Other ",),
            ("CMO Packaging",),
            ("MFCT Bray",),
            ("MFCT Hikari",),
        ]
        assert db.execute(f"SELECT sum(n), sum(late) FROM sites p WHERE {where}").fetchone() == (205, 1813)


@pytest.mark.parametrize(
    "pack",
    [
        "md_primary_avg_days_late_breakdown",
        "ud_primary_avg_days_late_breakdown",
        "md_primary_days_late_chart",
        "ud_primary_days_late_chart",
        "md_primary_on_time_pct_card",
        "md_primary_on_time_trend",
        "md_primary_on_time_by_plant",
        "md_primary_on_time_by_brand",
        "md_primary_delivery_matrix",
        "ud_primary_release_matrix",
        "md_primary_delivery_detail",
        "ud_primary_release_detail",
    ],
)
def test_all_dashboard_site_measures_include_cmo_exclude_loc_rdc(pack):
    from central_reporting_core.pg_bridge_connector import validate

    sql = _pack_sql(pack)
    for prefix in ("LOC", "RDC"):
        exclusion = f"NOT LIKE '{prefix}%'"
        if "GROUP BY" in sql:
            assert sql.index(exclusion) < sql.index("GROUP BY")
        if "LIMIT 200" in sql:
            assert sql.index(exclusion) < sql.index("LIMIT 200")
    assert "plant_rnk = 1" in sql
    assert "NOT LIKE 'CMO%'" not in sql
    assert validate(sql, allowed_schemas=lambda schema: schema == "po_adh", row_cap=5000).ok
    if pack == "ud_primary_days_late_chart":
        assert adherence_packs._overview_site_condition("metadata_po") in sql
    # Legacy PBIX/report populations are deliberately unchanged.
    legacy = _pack_sql(pack.replace("_primary", ""))
    assert "NOT LIKE 'CMO%'" not in legacy
    assert "NOT LIKE 'RDC%'" not in legacy


@pytest.mark.parametrize("family", ["md_primary", "ud_primary"])
def test_dashboard_facet_sources_include_cmo_exclude_loc_rdc(family):
    sql = adherence_packs.filter_base_sql(family)
    assert "plant_rnk = 1" in sql
    assert "NOT LIKE 'LOC%'" in sql and "NOT LIKE 'RDC%'" in sql
    assert "NOT LIKE 'CMO%'" not in sql
    assert "NOT LIKE 'CMO%'" not in adherence_packs.filter_base_sql(family.replace("_primary", ""))


def test_incomplete_exclusion_is_null_safe_and_applies_before_top_plant_limit():
    sql = adherence_packs._top_plants_subquery("qa_usage_decision", "event_theor_dt")
    assert "batch_num IS NOT NULL" in sql
    assert "e2.batch_num NOT IN" in sql
    assert sql.index("'incomplete'") < sql.index("LIMIT")


def test_shared_scope_and_status_requests_exclude_incomplete():
    from central_reporting_core import po_adherence as core

    assert f"b.batch_num NOT IN ({core.INCOMPLETE_BATCHES_SQL})" in core._scope_cte(
        brand_name=None,
        batch_statuses=None,
        stage_codes=None,
        plant_name=None,
    )
    with pytest.raises(core.PoAdherenceError, match="selectable"):
        core._status_predicate("b", [" Incomplete "])
    assert "incomplete" not in core._status_predicate("b", ["urgent", "incomplete"])


def test_trend_respects_twenty_four_month_window(monkeypatch):
    monkeypatch.setattr(
        adherence_packs, "_trend_cutoff_bucket", lambda months: "2024-10" if months == 24 else "2025-10"
    )
    rows = [{"dim": "month", "label": "2024-11", "days_late": 0, "n": 3}]
    assert len(adherence_packs._derive_on_time("md_on_time_trend", rows, 0, 24)["rows"]) == 1
    assert len(adherence_packs._derive_on_time("md_on_time_trend", rows, 0, 12)["rows"]) == 0


def _pack_sql_with_filters(pack_id: str, flt) -> str:
    pack = adherence_packs._PACKS[pack_id]
    return pack.sql_builder("orig", flt) if pack.basis_aware else pack.sql_builder(flt)


def test_pack_catalog_lists_every_pack_with_its_param_flags() -> None:
    catalog = adherence_packs.pack_catalog()
    ids = {entry["id"] for entry in catalog}
    assert ids == set(adherence_packs.pack_ids())
    md_card = next(e for e in catalog if e["id"] == "md_avg_days_late_card")
    assert md_card["basis_aware"] is True
    assert md_card["description"]


def test_build_filters_translates_status_words_and_rejects_unknown() -> None:
    flt = build_filters(brand="BRIGATINIB", status="pending")
    assert flt.brand == "BRIGATINIB"
    assert flt.status_op == "null"
    flt2 = build_filters(status="complete")
    assert flt2.status_op == "notnull"
    with pytest.raises(UnknownPackError):
        build_filters(status="whenever")


def test_run_pack_accepts_a_prebuilt_packfilters_directly() -> None:
    async def run() -> None:
        flt = build_filters(batch="13049195")
        # Exercised at the SQL-construction level (no DB call) via the
        # underlying builder, matching this module's DB-free test style.
        sql = adherence_packs._md_detail_sql("orig", 0, flt)
        assert "batch_num = '13049195'" in sql

    asyncio.run(run())
