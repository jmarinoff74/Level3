# DBX Domain Guide

## Scope

The DBX connector gives read-only access to two related quality/lab data
domains sourced from Takeda's Databricks (EDB) environment:

- **Lab Investigation** — TrackWise deviation/OOS/OOL investigations:
  status, ownership, dates, and risk/result classification.
- **Microbiology QC** — TAMC/TYMC and related microbial-count readings
  against alert/action limits, by test point, site, product, and batch.

## Glossary

- **OOS** — Out of Specification. A test result that falls outside the
  approved specification range.
- **OOL** — Out of Limit. A test result that falls outside an internal
  alert/action limit but may still be within specification.
- **TAMC** — Total Aerobic Microbial Count. A microbiology assay counting
  aerobic bacteria/fungi in a sample.
- **TYMC** — Total Yeast and Mold Count. A microbiology assay counting yeast
  and mold organisms in a sample.
- **Alert limit** — The threshold at which a result triggers heightened
  monitoring/review, without necessarily being out of specification.
- **Action limit** — The threshold at which a result requires a formal
  investigation or corrective action.
- **Owning Group** — The site/plant organizationally responsible for a Lab
  Investigation (e.g. "Rieti Plant - Italy").
- **Result Classification** — The disposition of a Lab Investigation's
  finding (e.g. Atypical, Confirmed OOL, Confirmed OOS, No Impact).

## Routing

- Use `list_dbx_tables` to see the full approved table catalogue.
- Use `describe_dbx_table` to get exact columns for one table before
  filtering/charting it.
- Use `query_dbx_data` for natural-language fact lookups and to discover
  what data actually exists before charting it.
- Only `SELECT`-shaped, allow-listed reads are possible — there is no write
  access and no arbitrary SQL, by construction.
