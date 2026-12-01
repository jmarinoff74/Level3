"""Execute Signals' production CTEs against synthetic duplicate-heavy rows."""

import sqlite3

import pytest
import sqlglot
from sqlglot import exp

from central_reporting_core import po_adherence_packs as packs
from central_reporting_core.pg_bridge_connector import validate


@pytest.fixture
def signals_db(monkeypatch):
    # Date predicate is separately validated below; SQLite fixture isolates grain.
    monkeypatch.setattr(packs, "_filter_window", lambda *a, **kw: "TRUE")
    with sqlite3.connect(":memory:") as db:
        db.execute("ATTACH DATABASE ':memory:' AS po_adh")
        db.execute("""CREATE TABLE po_adh.ref_batch_dtl_glbl (
            batch_num TEXT, mat_id INTEGER, glbl_brand_nm TEXT, mat_mrkt TEXT,
            batch_stg_cd TEXT, batch_stat_desc TEXT, batch_crt_dt TEXT, aud_upd_dts TEXT, mat_desc TEXT)""")
        db.execute("""CREATE TABLE po_adh.ref_po_dtl_glbl (
            batch_num TEXT, plant_id INTEGER, plant_nm TEXT, plant_rnk INTEGER, aud_upd_dts TEXT)""")
        # Watchlist mat_id is varchar here; the batch table's is integer.
        db.execute("CREATE TABLE po_adh.txn_mat_sdn_watchlist (mat_id TEXT, aud_load_dts TEXT)")
        db.execute("CREATE TABLE po_adh.txn_ud_batch_stat (batch_num TEXT, batch_stat_desc TEXT, aud_upd_dts TEXT)")
        for batch, material, status, stage, site in [
            ("f1", 100, "urgent", "S", "MFCT A"),
            ("f2", 100, "urgent", "S", "MFCT A"),
            ("f3", 200, "urgent", "S", "CMO B"),
            ("f4", 300, "in_progress", "S", "MFCT A"),
            ("missing", 400, "urgent", "S", "LOC X"),
            ("incomplete", 500, "incomplete", "S", "MFCT A"),
            ("b1", 100, "urgent", "B", "MFCT A"),
            ("b2", 100, "urgent", "B", "MFCT A"),
            # Urgent in the source, but cancelled / completed in the tool.
            ("cancelled", 600, "urgent", "S", "MFCT A"),
            ("done", 700, "urgent", "S", "MFCT A"),
        ]:
            db.execute(
                "INSERT INTO po_adh.ref_batch_dtl_glbl VALUES (?, ?, 'Brand A', 'UK', ?, ?, '2026-07-01', '2026-09-02', NULL)",
                (batch, material, stage, status),
            )
            db.execute("INSERT INTO po_adh.ref_po_dtl_glbl VALUES (?, 1, ?, 1, '2026-09-02')", (batch, site))
        # Older status must not resurrect a material as urgent.
        db.execute(
            "INSERT INTO po_adh.ref_batch_dtl_glbl VALUES ('f4',300,'Brand A','UK','S','urgent','2026-07-01','2026-09-01',NULL)"
        )
        db.execute("INSERT INTO po_adh.ref_batch_dtl_glbl SELECT * FROM po_adh.ref_batch_dtl_glbl WHERE batch_num='f1'")
        db.executemany(
            "INSERT INTO po_adh.txn_ud_batch_stat VALUES (?, ?, '2026-04-10')",
            [("cancelled", "incomplete"), ("done", "completed")],
        )
        # Duplicate rows per material are normal; the earlier load lands second so MIN() is exercised.
        db.executemany(
            "INSERT INTO po_adh.txn_mat_sdn_watchlist VALUES (?, ?)",
            [("100", "2026-04-01 03:00:00"), ("100", "2026-03-25 02:00:00"), ("300", "2026-04-01 00:00:00")],
        )
        yield db


def _execute_scope(db, filters, select):
    source = sqlglot.parse_one(packs._pred_signals_sql(filters), read="postgres")
    query = sqlglot.parse_one(select, read="postgres")
    query.set("with_", source.args["with_"].copy())
    return db.execute(query.sql(dialect="sqlite")).fetchall()


def test_fg_counts_materials_and_coverage_uses_distinct_urgent_denominator(signals_db):
    assert _execute_scope(
        signals_db,
        packs.PackFilters(stage="S"),
        """
        SELECT count(DISTINCT unit), count(DISTINCT unit) FILTER (WHERE has_sdn_wl)
        FROM scoped WHERE status='urgent'""",
    ) == [(3, 1)]
    assert _execute_scope(
        signals_db, packs.PackFilters(stage="S", plant_nm="CMO B"), "SELECT DISTINCT site FROM scoped"
    ) == [("CMO B",)]
    assert _execute_scope(
        signals_db, packs.PackFilters(stage="S", plant_nm="(Unassigned)"), "SELECT DISTINCT batch_num FROM scoped"
    ) == [("missing",)]


def test_bulk_counts_batches_even_when_material_is_shared(signals_db):
    assert _execute_scope(
        signals_db,
        packs.PackFilters(stage="B"),
        """
        SELECT count(DISTINCT unit), count(DISTINCT unit) FILTER (WHERE has_sdn_wl)
        FROM scoped WHERE status='urgent'""",
    ) == [(2, 2)]


def test_signals_filters_are_governed_and_facets_exclude_their_own_selection():
    sql = packs._pred_signals_sql(
        packs.PackFilters(brand="O'Brien", stage="S", plant_nm="CMO B", date_start="2025-01-01")
    )
    assert validate(sql, allowed_schemas=lambda schema: schema == "po_adh", row_cap=10).ok
    assert "DATE '2025-01-01'" in sql
    assert "brand = 'O''Brien'" in sql
    assert "FROM eligible WHERE brand = 'O''Brien') AS sites" in sql
    assert "FROM eligible WHERE site = 'CMO B') AS brands" in sql
    assert not any(
        isinstance(node, (exp.Insert, exp.Update, exp.Delete))
        for node in sqlglot.parse_one(sql, read="postgres").walk()
    )
    with pytest.raises(packs.UnknownPackError):
        packs._pred_signals_sql(packs.PackFilters(stage="all"))


def test_watchlist_join_compares_material_ids_as_text_on_both_sides():
    # Watchlist mat_id is varchar in one database and integer in another; an uncast join fails the pack.
    assert "w.mat_id::text = b.mat_id::text" in packs._pred_signals_sql(packs.PackFilters(stage="S"))


def test_urgent_card_ties_out_to_the_signals_status_totals(signals_db):
    card = sqlglot.transpile(packs._fg_urgent_markets_summary_sql(), read="postgres", write="sqlite")[0]
    markets, batches, materials = signals_db.execute(card).fetchone()
    assert (markets, batches, materials) == (1, 4, 3)
    assert _execute_scope(
        signals_db,
        packs.PackFilters(stage="S"),
        """
        SELECT count(DISTINCT market), count(DISTINCT unit)
        FROM scoped WHERE status='urgent'""",
    ) == [(markets, materials)]


def test_creation_window_scopes_only_the_monthly_cohorts():
    sql = packs._pred_signals_sql(packs.PackFilters(stage="S", date_start="2025-01-01"))
    window = "batch_crt_dt >= DATE '2025-01-01'"
    assert sql.count(window) == 1
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {cte.alias: cte.sql(dialect="postgres") for cte in tree.find_all(exp.CTE)}
    assert all("2025-01-01" not in body for body in ctes.values())
    monthly = next(s for s in tree.find_all(exp.Select) if "'YYYY-MM'" in s.sql(dialect="postgres"))
    assert "2025-01-01" in monthly.sql(dialect="postgres")


def test_coverage_rows_carry_urgent_market_counts(signals_db):
    assert _execute_scope(
        signals_db,
        packs.PackFilters(stage="S"),
        """
        SELECT count(DISTINCT unit), count(DISTINCT unit) FILTER (WHERE has_sdn_wl), count(DISTINCT market)
        FROM scoped WHERE status='urgent' GROUP BY brand""",
    ) == [(3, 1, 1)]
    sql = packs._pred_signals_sql(packs.PackFilters(stage="S"))
    assert sql.count("count(DISTINCT market) AS market_count") == 1
    assert packs._PACK_REVISIONS["pred_signals"] == 4


def test_urgent_markets_breakdown_ties_out_to_the_card(signals_db):
    card = sqlglot.transpile(packs._fg_urgent_markets_summary_sql(), read="postgres", write="sqlite")[0]
    markets, batches, materials = signals_db.execute(card).fetchone()
    source = sqlglot.parse_one(packs._fg_urgent_markets_breakdown_sql(), read="postgres")
    with_ = source.args["with_"].copy()

    def scalar(select):
        query = sqlglot.parse_one(select, read="postgres")
        query.set("with_", with_.copy())
        return signals_db.execute(query.sql(dialect="sqlite")).fetchall()

    assert scalar("SELECT count(DISTINCT market), count(DISTINCT mat_id), count(DISTINCT batch_num) FROM urgent") == [
        (markets, materials, batches)
    ]
    per_brand = scalar("SELECT sum(n) FROM (SELECT count(DISTINCT mat_id) AS n FROM urgent GROUP BY brand) t")
    assert per_brand == [(materials,)]
    filtered = packs._fg_urgent_markets_breakdown_sql(packs.build_filters(brand="O'Brien"))
    assert "brand = 'O''Brien'" in filtered
    assert validate(filtered, allowed_schemas=lambda schema: schema == "po_adh", row_cap=10).ok
    catalog = {entry["id"]: entry for entry in packs.pack_catalog()}
    assert "COUNT(DISTINCT mat_mrkt)" in catalog["fg_urgent_markets_breakdown"]["description"]
    assert "COUNT(DISTINCT mat_mrkt)" in catalog["fg_urgent_markets_summary"]["description"]


def test_signals_use_the_tool_status_overrides(signals_db):
    assert _execute_scope(
        signals_db,
        packs.PackFilters(stage="S"),
        "SELECT batch_num, status FROM eligible WHERE batch_num IN ('cancelled', 'done') ORDER BY 1",
    ) == [("done", "completed")]


def test_sdn_gap_rows_match_the_coverage_missing_list(signals_db):
    sql = sqlglot.transpile(
        packs._pred_signals_sdn_gaps_sql(packs.PackFilters(stage="S")), read="postgres", write="sqlite"
    )[0]
    # SQLite's DISTINCT aggregates take one argument; Postgres keeps the ', ' separator.
    sql = sql.replace("GROUP_CONCAT(DISTINCT site, ', ')", "GROUP_CONCAT(DISTINCT site)")
    rows = signals_db.execute(sql).fetchall()
    # Urgent FG units 100 (linked), 200 and 400 (not linked); 'cancelled' is tool-Incomplete.
    assert [(r[0], r[1], r[3], r[5]) for r in rows] == [("Brand A", "200", "UK", 1), ("Brand A", "400", "UK", 1)]
    assert _execute_scope(
        signals_db,
        packs.PackFilters(stage="S"),
        "SELECT count(DISTINCT unit) FROM scoped WHERE status='urgent' AND NOT has_sdn_wl",
    ) == [(len(rows),)]
    assert validate(
        packs._pred_signals_sdn_gaps_sql(packs.build_filters(brand="O'Brien")),
        allowed_schemas=lambda schema: schema == "po_adh",
        row_cap=10,
    ).ok


_WEEKS_W14_W17 = [
    ("2026-03-30", "2026-04-06", "2026-W14"),
    ("2026-04-06", "2026-04-13", "2026-W15"),
    ("2026-04-13", "2026-04-20", "2026-W16"),
    ("2026-04-20", "2026-04-27", "2026-W17"),
]


def _weekly(db, monkeypatch, filters, weeks):
    """Run the weekly pack with a fixed ``weeks`` CTE: generate_series / date_trunc('week') /
    to_char ISO formats have no SQLite equivalent, so the series is the one seam tests replace."""
    rows = " UNION ALL ".join(
        f"SELECT DATE '{start}' AS week_start, DATE '{end}' AS week_end, '{label}' AS iso_week"
        for start, end, label in weeks
    )
    monkeypatch.setattr(packs, "_week_series_cte", lambda flt: f"weeks AS ({rows})")
    sql = sqlglot.transpile(packs._pred_signals_sdn_weekly_sql(filters), read="postgres", write="sqlite")[0]
    return db.execute(sql).fetchall()


def test_weekly_sdn_series_counts_first_link_per_urgent_unit(signals_db, monkeypatch):
    signals_db.execute(
        "INSERT INTO po_adh.ref_batch_dtl_glbl VALUES ('f5', 800, 'Brand A', 'UK', 'S', 'urgent', "
        "'2026-07-01', '2026-09-02', NULL)"
    )
    signals_db.execute("INSERT INTO po_adh.ref_po_dtl_glbl VALUES ('f5', 1, 'MFCT A', 1, '2026-09-02')")
    signals_db.executemany(
        "INSERT INTO po_adh.txn_mat_sdn_watchlist VALUES (?, ?)",
        # 600 belongs to the tool-Incomplete batch and must never count.
        [("200", "2026-04-07 01:00:00"), ("800", "2026-04-15 01:00:00"), ("600", "2026-04-02 00:00:00")],
    )
    rows = _weekly(signals_db, monkeypatch, packs.PackFilters(stage="S"), _WEEKS_W14_W17)
    # Urgent FG units: 100 (first load 25 Mar, before the window), 200 (W15), 800 (W16), 400 (unlinked).
    assert rows == [
        ("2026-03-30", "2026-W14", 4, 0, 1, 0.0, 25.0),
        ("2026-04-06", "2026-W15", 4, 1, 2, 25.0, 50.0),
        ("2026-04-13", "2026-W16", 4, 1, 3, 25.0, 75.0),
        ("2026-04-20", "2026-W17", 4, 0, 3, 0.0, 75.0),
    ]
    # The last cumulative figure ties out to the coverage chart's linked count.
    assert _execute_scope(
        signals_db,
        packs.PackFilters(stage="S"),
        "SELECT count(DISTINCT unit) FROM scoped WHERE status='urgent' AND has_sdn_wl",
    ) == [(rows[-1][4],)]


def test_weekly_sdn_series_zero_denominator_yields_zero_pct(signals_db, monkeypatch):
    rows = _weekly(signals_db, monkeypatch, packs.PackFilters(stage="S", brand="Nope"), _WEEKS_W14_W17[:1])
    assert rows == [("2026-03-30", "2026-W14", 0, 0, 0, 0, 0)]


def test_weekly_sdn_series_sql_is_governed_and_dates_define_the_series():
    sql = packs._pred_signals_sdn_weekly_sql(
        packs.PackFilters(stage="S", brand="O'Brien", date_start="2026-03-30", date_end="2026-04-20")
    )
    assert validate(sql, allowed_schemas=lambda schema: schema == "po_adh", row_cap=600).ok
    assert (
        "generate_series(date_trunc('week', DATE '2026-03-30'), date_trunc('week', DATE '2026-04-20'), "
        "INTERVAL '1 week')"
    ) in sql
    assert "to_char(gs, 'IYYY-\"W\"IW')" in sql
    assert "MIN(w.aud_load_dts)::date" in sql
    assert "w.mat_id::text = u.mat_id::text" in sql
    assert "brand = 'O''Brien'" in sql
    assert "NULLIF(t.urgent_units, 0)" in sql
    # Dates shape the week series only; they never filter the urgent population.
    assert sql.count("DATE '2026-03-30'") == 1
    assert "batch_crt_dt >=" not in sql


def test_weekly_sdn_series_defaults_and_rejections():
    default_sql = packs._pred_signals_sdn_weekly_sql()
    assert "date_trunc('week', CURRENT_DATE) - INTERVAL '25 weeks'" in default_sql
    assert "DATE '" not in default_sql
    with pytest.raises(packs.UnknownPackError):
        packs._pred_signals_sdn_weekly_sql(packs.PackFilters(date_start="2026-03-30"))
    with pytest.raises(packs.UnknownPackError):
        packs._pred_signals_sdn_weekly_sql(packs.PackFilters(date_start="2000-01-01", date_end="2026-01-01"))
    with pytest.raises(packs.UnknownPackError):
        packs._pred_signals_sdn_weekly_sql(packs.PackFilters(date_start="2026-13-01", date_end="2026-12-31"))
    assert "pred_signals_sdn_weekly" in packs.pack_ids()
    assert packs._PACK_REVISIONS["pred_signals_sdn_weekly"] == 1
