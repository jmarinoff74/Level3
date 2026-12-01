# DBX Table & Column Guidance

## Lab Investigation — `trkw_glbl_lab_investigation_vw` / `trkw_lab_investigation_gsqm_vw`

One row per investigation record. Key columns:

- `pr_id` — primary record id.
- `Status_Name` — e.g. Open, Pending Approval, Closed.
- `opened_dt` / `Target_Date` / `closed_dt` — lifecycle dates.
- `Owning Group` — e.g. "Rieti Plant - Italy".
- `Result Classification` — e.g. Atypical, Confirmed OOL, Confirmed OOS,
  No Impact.
- `LI Type` — e.g. Lab Investigation, OOS Investigation, OOL Investigation.
- `Initial Risk Classification` / `Final Risk Classification` — Low/Medium/High.
- `Month_Opened_Date` / `Year_Opened_Date` (and the Closed/Target
  equivalents) — pre-split month/year integers, convenient for grouping by
  period without a date function.

Call `describe_dbx_table("trkw_glbl_lab_investigation_vw")` for the full
column list — it carries ~35 approved columns, more than fit here.

## Microbiology QC — `gmsgq_moda_ripa_rpt_sample_mart_t`

One row per test reading. Key columns:

- `test_type_desc` — the assay identifier, e.g.
  `RI-A3_A9_L4-PRODBIO-MF-TAMC` / `-TYMC`. The suffix (`TAMC`/`TYMC`) tells
  you which assay it is.
- `site_name` — e.g. Rieti, Los Angeles, Vienna.
- `start_date` — when the test was performed; the natural x-axis for a
  trend chart.
- `test_result_number_value` — the numeric reading (with `uom`, typically
  cfu/mL).
- `alert_limit_value` / `action_limit_value` — the two reference lines a
  trend chart should show alongside the reading.
- `most_severe_deviation` — non-null when a reading breached a limit.
- `product_1` / `batch_1` / `LOT_ID` — what was tested.

## Supporting LIMS tables

`gmsgq_glims_sample`, `gmsgq_glims_lot`, `gmsgq_moda_ripa_sample_t`, and
`gmsgqmi_sql_lims_ri_sqa_lot_request_history` carry sample/lot/workflow
context that can be joined to the mart table (see
`describe_dbx_table`/`list_dbx_tables` for the exact join keys) when a
question needs sample- or lot-level detail beyond the reading itself.
