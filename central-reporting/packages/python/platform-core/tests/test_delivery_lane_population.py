"""Execute the production lane-selection SQL on synthetic relational fixtures.

sqlglot lowers DISTINCT ON to ROW_NUMBER for SQLite. Only the date-window
predicate is bypassed here; calendar/window behavior has separate tests.
"""

from datetime import UTC, datetime
import sqlite3

import sqlglot

from central_reporting_core import po_adherence_packs as packs


def test_dashboard_delivery_separates_origin_from_measuring_lane(monkeypatch):
    monkeypatch.setattr(packs, "_filter_window", lambda *a, **kw: "1=1")
    with sqlite3.connect(":memory:") as db:
        db.execute("ATTACH DATABASE ':memory:' AS po_adh")
        db.execute("""CREATE TABLE po_adh.ref_batch_dtl_glbl (
            batch_num TEXT, glbl_brand_nm TEXT, mat_id INTEGER, mat_desc TEXT,
            batch_stg_cd TEXT, batch_ext_flg TEXT, batch_stat_desc TEXT, aud_upd_dts TEXT)""")
        db.execute("""CREATE TABLE po_adh.ref_po_dtl_glbl (
            batch_num TEXT, po_num INTEGER, plant_id INTEGER, plant_nm TEXT, plant_rnk INTEGER, aud_upd_dts TEXT)""")
        db.execute("""CREATE TABLE po_adh.txn_event_dtl_glbl (
            batch_num TEXT, po_num INTEGER, event_nm TEXT, event_actual_dt TEXT,
            po_req_orig_dlvr_dt TEXT, po_req_upd_dlvr_dt TEXT)""")
        cases = [
            ("fg", "S", "Internal", ["MFCT A", "RDC A", "LOC A"], "2026-07-10"),
            ("fg_direct", "S", "Internal", ["MFCT A", "LOC A"], "2026-07-11"),
            ("fg_rdc_only", "S", "Internal", ["MFCT A", "RDC A"], "2026-07-12"),
            ("bulk", "B", "Internal", ["MFCT A", "MFCT B"], None),
            ("api", "1", "Internal", ["MFCT A", "MFCT B"], "2026-07-13"),
            ("bulk_single", "B", "Internal", ["MFCT A"], "2026-07-14"),
            ("api_single", "1", "Internal", ["MFCT A"], "2026-07-14"),
            ("external", "B", "External", ["CMO A", "LOC A"], "2026-07-15"),
            ("ext_pend", "B", "External", ["CMO A"], None),
            ("undated_last", "B", "Internal", ["MFCT A", "MFCT B"], "2026-07-16"),
            # Cancelled in the tool (status override Incomplete): never measured.
            ("cancelled", "B", "Internal", ["MFCT A", "MFCT B"], None),
        ]
        for batch, stage, kind, sites, actual in cases:
            db.execute(
                "INSERT INTO po_adh.ref_batch_dtl_glbl VALUES (?, 'Brand A', 1, 'Material', ?, ?, 'completed', '2026-07-01')",
                (batch, stage, kind),
            )
            for rank, site in enumerate(sites, 1):
                db.execute(
                    "INSERT INTO po_adh.ref_po_dtl_glbl VALUES (?, ?, ?, ?, ?, '2026-07-01')",
                    (batch, rank, rank, site, rank),
                )
                req = None if batch == "undated_last" and rank == len(sites) else "2026-07-01"
                lane_actual = actual if rank == len(sites) else "2026-06-30"
                db.execute(
                    "INSERT INTO po_adh.txn_event_dtl_glbl VALUES (?, ?, 'material_delivered', ?, ?, NULL)",
                    (batch, rank, lane_actual, req),
                )
        db.execute("CREATE TABLE po_adh.txn_ud_batch_stat (batch_num TEXT, batch_stat_desc TEXT, aud_upd_dts TEXT)")
        db.execute("INSERT INTO po_adh.txn_ud_batch_stat VALUES ('cancelled', 'incomplete', '2026-04-10')")
        # Identical source duplicates must not multiply the measured population.
        db.execute("INSERT INTO po_adh.ref_po_dtl_glbl SELECT * FROM po_adh.ref_po_dtl_glbl WHERE batch_num='fg'")
        db.execute("INSERT INTO po_adh.txn_event_dtl_glbl SELECT * FROM po_adh.txn_event_dtl_glbl WHERE batch_num='fg'")
        query = (
            packs._md_measured_cte("orig", primary_only=True)
            + f"""
            SELECT m.batch_num, m.plant_nm, m.measuring_plant_nm,
                   m.event_actual_dt, {packs._md_effective_actual(True)} AS effective_actual
            FROM md_measured m ORDER BY m.batch_num"""
        )
        rows = db.execute(sqlglot.transpile(query, read="postgres", write="sqlite")[0]).fetchall()
        assert rows == [
            ("api", "MFCT A", "MFCT B", "2026-07-13", "2026-07-13"),
            ("bulk", "MFCT A", "MFCT B", None, datetime.now(UTC).date().isoformat()),  # SQLite CURRENT_DATE is UTC
            ("ext_pend", "CMO A", "CMO A", None, None),
            ("external", "CMO A", "CMO A", "2026-06-30", "2026-06-30"),
            ("fg", "MFCT A", "LOC A", "2026-07-10", "2026-07-10"),
            ("fg_direct", "MFCT A", "LOC A", "2026-07-11", "2026-07-11"),
        ]
        filtered = packs._md_measured_cte("orig", packs.PackFilters(plant_nm="CMO A"), primary_only=True)
        filtered += "SELECT batch_num FROM md_measured ORDER BY batch_num"
        assert db.execute(sqlglot.transpile(filtered, read="postgres", write="sqlite")[0]).fetchall() == [
            ("ext_pend",),
            ("external",),
        ]
