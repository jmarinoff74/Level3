# Adherence pack measure crosswalk

Reference for `bridge/canvas/adherence_packs.py` — how the curated pack SQL
maps back to the source Power BI report ("Pred Overview") and the `po_adh`
warehouse. Every mapping below was spot-verified against real batches in DEV2
(e.g. batch 12936721's UD start/expected/actual/days-late matched
`qa_inspection_start.event_actual_dt` / `qa_usage_decision.event_theor_dt` /
`qa_usage_decision.event_actual_dt` / 21 workdays exactly).

## Source-report column mapping

The PBIX's tables are an Excel extract ("On Time Delivery and In Full
Delivery ... Data.xlsx"); its precomputed columns map to the warehouse as:

| Report column | Warehouse source |
| --- | --- |
| [UD] Usage Decision Start Date | `qa_inspection_start.event_actual_dt` |
| [UD] Usage Decision Expected End | `qa_usage_decision.event_theor_dt` |
| [UD] QA Usage Decision Actual Date | `qa_usage_decision.event_actual_dt` |
| [UD] Month Year | month of the EXPECTED end date |
| [UD] UD Unique Key | `(batch_num, plant_id, expected end)` |
| [On Time] Requested delivery date | `po_req_orig_dlvr_dt` |
| [On Time] Month Year | month of the REQUESTED date |
| [On Time] Batch PO Delivery Key | `(batch_num, po_num, requested date)` |
| Days Late Power BI | workdays between expected/requested and actual (`workdays_between` macro) |
| Status Complete/Pending | actual date present / absent |

## Measure semantics

- Every matrix measure carries the DAX's default `Status = "Complete"`
  filter (the report's measures KEEPFILTER Status to "Complete" when the
  slicer is untouched) — which is why "Batches to be Released" equals
  Late + On Time in the original too.
- The card is `ROUND(AVERAGE(Days Late Power BI), 0)`; the M code replaces
  error rows (no actual date) with null, so only completed rows enter the
  average.
- UD plant attribution is the batch's rank-1 (origin) lane — the primary-lane
  convention the PO-adherence platform itself uses; it reproduces exactly the
  plant set the original report shows.

## Material Delivered days late (verified against "Examples for Sathya.xlsx")

Measured at ONE leg per batch, over the batch's `ref_po_dtl_glbl` legs
ordered by `plant_rnk` (MFCT → RDC → LOC for internal finished goods;
MFCT → receiving MFCT for internal bulk/API; the CMO leg for external):

- **External** (`batch_ext_flg = 'External'`): the FIRST leg — the CMO's own
  delivery. Later RDC/LOC legs exist in the data but are deliberately ignored.
- **Internal** (bulk/API and finished goods alike): the LAST leg BY RANK —
  the final destination. When the final leg has no requested date the batch
  is N/A; the workbook's 13042511 row proves there is no fallback to an
  earlier dated leg.
- Days Late is **calendar days** (`actual - requested`), negative = early —
  the workbook's 48/95/-21 figures are calendar diffs, not workdays.
- Two selectable requested-date bases (the end-user dropdown): original, or
  updated COALESCE'd back to original where no update exists.

Validation: 41/48 workbook rows exact against DEV2 on both bases; the 7
differences were data-vintage (actuals not yet landed / final-leg POs absent),
zero logic mismatches.

## Current home Dashboard and Spaces scopes

The former Overview is the home Dashboard; the editable PBIX canvas is Spaces.
The September 2026 delivery feedback separates the displayed manufacturing
site from the lane used to measure delivery:

| Surface | Measuring population |
| --- | --- |
| Home Delivery average, matrix and on-time charts | Attribute to rank-1 origin; measure external first lane / internal last lane |
| Home QA Release average and charts | Completed QA events joined to rank-1 batch/PO records |
| Home days-late bars | Same delivery/QA populations; latest 200 batches by requested/expected date, displayed chronologically |
| Spaces Delivery packs | Existing external-first/internal-last leg; display measuring site, completed-only averages and matrices |
| Spaces QA card/bars | Existing completed QA events; not the home rank-1 restriction |

The home Dashboard calls the origin scope **manufacturing and packaging sites** in its
captions. Filter options use the same population as the measures. Source rank
is authoritative; site names are not used as a substitute rank classifier.
The home Dashboard excludes LOC and RDC **origin** sites, even when their rank is 1. Rank-1 CMOs are included.
The source PO table has no site-type field, so the fixed SQL excludes plant names
starting with `LOC` or `RDC` after trimming and case normalization. This applies
before aggregation/sample selection, and to Delivery/QA facets and hover metadata.
It does not remove downstream LOC/RDC lanes before determining the last lane.
Dedicated home packs preserve existing Spaces scope.
Delivery captions display the selected original/updated requested-date basis;
updated dates fall back to original where absent. QA uses expected QA dates.
The market-risk card is a separate snapshot: distinct markets with urgent
Finished Goods (`S`) batches only, excluding API (`1`) and BDP (`B`).

Home internal delivery uses the last lane's requested date and actual GR date.
The measuring rank is chosen over all deduplicated PO lanes before filtering
dates. Internal single-rank-1 routes are excluded. Internal FG must end at a
LOC; a route ending at an RDC is not a completed LOC-delivery route. The LOC
ordinal is not hardcoded to 3 (a direct rank-2 LOC is eligible). Bulk/API use
the last lane above rank 1. Missing requested dates are excluded, with no
fallback to an earlier lane.

For internal records only, missing GR is evaluated as `CURRENT_DATE`. These
records participate in the home average and on-time denominator while their
status remains Pending and the source actual date remains null. Delivery
detail exposes the measuring site/rank and effective calculation date. Cache
keys include the as-of day. External average/matrix records remain actual-date
only, and external overdue-pending bars keep their existing as-of behavior.

Delivery lateness is signed calendar days (`effective actual - requested`).
QA bars use signed weekdays from expected
to actual date, excluding weekends (not a public-holiday calendar), and exclude
pending records. Each bar is the maximum applicable lateness for that batch,
not an average. QA averages exclude pending records. Early values remain signed.

**Home Delivered on time %** is `100 × measured deliveries with days late <= tolerance
/ all measured deliveries`. Early deliveries count as on time; their negative
day differences are never summed as percentages. Thus the result is 0–100%,
and the chart axes must use that same range. No eligible deliveries means no
percentage, not a synthetic zero. The window follows the requested delivery
date or expected QA date, not the batch creation date.

### DEV verification, 28 September 2026

Read-only Lambda-bridge execution of the home matrix SQL for ALOGLIPTIN,
FG (`S`), origin MFCT Bray, original dates, zero tolerance:

| Requested month | Total | Late | On time |
| --- | ---: | ---: | ---: |
| July 2026 | 24 | 10 | 14 |
| August 2026 | 12 | 7 | 5 |

These match the supplied checks. Including routes ending at RDC Germany TOF
would add four late July records and one late August record. An external
regression comparison over July–August across brands/stages found identical
241-row populations and measuring dates (no rows added or removed).
DEXLANSOPRAZOLE Bulk had rank-2 internal records with missing GR; the as-of
rule was checked against those records. These checks validate the query
builders, not deployment or end-to-end browser completion.

The primary delivery query materializes the date-filtered delivery-event
scan once. Without that fence, DEV's underestimated lane cardinality caused
repeated event-table scans and a 120-second timeout. The isolated matrix
check with the fence completed in 2.15 seconds; this is not a page-load SLA.

## Dashboard layout and filter contract

Material Delivered and Usage Decision share one filter bar, in the agreed
layout order: Brand, Stage, Plant name, Plant ID, Batch number and
Pending/Complete Status. Late tolerance stays delivery-only; QA release
late/on-time remains strict (actual after expected). These apply to the cards, charts,
matrix and detail drill-through; the date window uses requested delivery date
for delivery and expected release date for QA. Presets default to 12 months.
Explicit start/end dates override the preset, including older historical
windows. Completed-only QA summaries remain empty when Pending is selected;
the detail table can still show pending QA rows.

Trend series are separated by plant. QA trends use the matrix's top eight
sites by completed volume; no observations render as gaps, not zero percent.
Monthly line charts retain readable month spacing and initially scroll to the
rightmost (latest) month, including the PRED Signals monthly chart.
The Dashboard batch charts select the latest 200 by their reference date and
order chronologically, initially scrolled to the newest. Spaces' existing
worst-lateness selection is unchanged. Matrices expose View batch details and
Back to matrix controls, retain the same filters, and open at the latest month.
Switching between Material Delivered and Usage Decision starts at that view's
matrix rather than carrying over an open detail panel from the other view.

## PRED Signals

This separate view uses a fixed, read-only `pred_signals` pack. It takes current
status from the latest batch/material source record and excludes incomplete
rows. The status matrix, SDN/WL coverage and headline totals use every current
record, the same population as the Urgent markets card; only the monthly
cohort chart is limited to batches created since 1 January 2025. Stage, Brand
and Site scope all three visualizations. FG counts distinct material numbers; Bulk/API
count distinct batches. A material can occur in more than one status or month,
so those groups must not be summed into an overall distinct-material total.

The status matrix sorts brands by urgent/late counts first and uses semantic
red/yellow/green colors. The monthly chart shows **current status grouped by
creation month**, not historical month-end urgency. Historical status snapshots
have not been established in the inspected DEV source; stakeholder confirmation
of this interpretation is still required.

SDN/WL coverage shows two bars per brand or rank-1 origin site: distinct urgent
units, and those with a linked material. The hover adds the linked share
(`100 * linked / urgent`) and, for FG, the distinct urgent markets. The monthly
chart gives the eight largest brands a validated categorical hue each and draws
the rest in one neutral; its shared tooltip lists every brand at that month. An `EXISTS` test against
`po_adh.txn_mat_sdn_watchlist` avoids duplicate notification joins. This follows
the existing PO service's any-linked-record definition (not Active-only).
Missing rank-1 origin is labeled Unassigned, never attributed to a LOC/RDC.

The Urgent markets card and PRED Signals share one current-record CTE
(`_CURRENT_BATCH_SQL`). The card shows distinct urgent FG markets and, beneath
it, distinct urgent FG materials. Unfiltered, the Signals headline repeats both
numbers and the status matrix's urgent row totals the materials figure (DEV,
28 September 2026: 63 markets, 134 materials, urgent row total 134). Markets
cannot be totalled per brand, because one market carries several brands.

`pred_signals_sdn_weekly` is the flat weekly companion to `pred_signals`, behind
the "Weekly SDN/WL coverage" chart. It returns one row per ISO week (Monday
`week_start`, `iso_week` as `IYYY-"W"IW`, e.g. 2026-W14) from
`date_trunc('week', date_start)` to `date_trunc('week', date_end)` via
`generate_series`, defaulting to the trailing 26 weeks when no dates are given;
exactly one date is rejected. The denominator `urgent_units` is the same current
urgent population as the coverage chart (`_pred_signals_scope`, status urgent,
Stage/Brand/Site applied) and is repeated on every row. "SDN/WL created" is
`MIN(aud_load_dts)` per material over `po_adh.txn_mat_sdn_watchlist` (duplicate
rows per material are normal; `mat_id` is compared as text). `new_linked_units`
counts units whose first row falls inside the week; `cumulative_linked_units`
counts first rows on or before the week's end, so links created before
`date_start` sit in the first week's cumulative figure but are never "new".
`*_pct = round(100 * count / urgent_units, 1)`, 0 when there are no urgent
units. Weeks without new SDNs still appear with 0. With the end date at today,
the last cumulative share equals the coverage chart's overall linked share.
Caveat: `aud_load_dts` is the warehouse load timestamp, not necessarily the SDN
business date, and materials whose watchlist rows carry no load timestamp count
in coverage (`has_sdn_wl`) but never in this series.

## Late tolerance

A slider (0–15 days exposed in the UI, 0–30 accepted by the API) reclassifies
deliveries up to N calendar days past the requested date as still on time.
Only the late/on-time classification moves; days-late values never change,
and "Early" remains "before the requested date". Tolerance 0 reproduces the
strict pre-tolerance behavior exactly.

Absolute counts differ from the client's own PBIX screenshots: their Excel
extract is a manually curated subset, while the packs read the live warehouse.
Same logic, fuller data.
