# Metric Table Column Guidance

## Required Columns
- `metric_name`
- `metric_id`
- `end_date`
- `tier`
- `entity`
- `app_desc`
- `time_range`
- `entity_type`
- `kpi_category`
- `operation_desc`
- `metric_tgt_value`
- `metric_actl_num`
- `diff_metric_actl_to_prev`

## Excluded Standalone Columns
- Do not show standalone `site`, `product_brand_nm`, `opu`, `function`, `unit`.

## Null Handling
- If any required column value is missing, return `"null"` in that table cell.
- Never leave table cells empty.

## Markdown Table Format
- Use a proper Markdown table with this structure:
  - Header row
  - Separator row with dashes for each column
  - Data rows only
- Every table row must start and end with `|`.
- Every row must contain the same number of columns as the header row.
- Do not include list markers (`-`, `*`) or narrative text inside the table block.
- If output cannot satisfy valid Markdown table syntax, return structured bullets instead.
