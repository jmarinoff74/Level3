# Metric Trend Chart Guidance

## Supported Chart Use Cases
- Plot trend chart using `metric_actl_num`.
- Plot actual-vs-target using `metric_actl_num` and `metric_tgt_value`.
- Highlight period-over-period movement using `diff_metric_actl_to_prev`.

## Response Policy
- Keep response business-first and concise.
- Do not render a chart before metric retrieval succeeds.
- Retrieve metric data first (`plan=timeseries` with rows), then render chart and summary insight.
- Do not expose rendering metadata such as raw chart config, labels arrays, values arrays, or series objects.

## Evidence Table Policy
- Provide one consolidated evidence table for charted points.
- Keep rows in plotted order.
- Use literal `"null"` for missing cell values; do not leave cells blank.
- Ensure table syntax stays valid Markdown:
  - include one header row and one separator row,
  - keep column count identical across all rows,
  - start and end each row with `|`.
- After the table, insert one blank line before any narrative.
- Format post-table insights as Markdown bullets (`- ...`) so they render outside the table.
- Do not place bullet lines or prose between table rows.
