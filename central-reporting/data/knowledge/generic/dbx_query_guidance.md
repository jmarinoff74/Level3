# DBX Query & Filter Guidance

## Filter operators

Every filter is `{"column", "operator", "value"}`. Allowed operators:
`eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `like`, `ilike`, `in`, `is`.

- For `like`/`ilike`, the wildcard character is `*` (PostgREST syntax), e.g.
  `"*Rieti*"` — never SQL-style `%`.
- For `in`, `value` is a list (or, from chat, a comma-separated string that
  gets split automatically).

## Canvas chart sections

A `dbxChart` section needs `table`, `xColumn`, `yColumn`, and a `chartType`
of `"line"` (time trends), `"bar"` (category comparisons), or `"pie"`
(share-of-total breakdowns). An optional `seriesColumn` splits the chart into
multiple series (e.g. one line per site).

A `dbxTable` section needs `table` and optionally `columns` to restrict which
fields are shown.

## Why there's no arbitrary SQL

Every table/column reference is checked against an explicit allow-list
before anything is fetched. This is deliberate: it's what makes "read-only"
an actual guarantee rather than a prompting convention. If a question can't
be expressed as one allow-listed table plus simple filters, it's out of
scope for a single query — use two separate `query_dbx_data` calls or a
`dbxTable`/`dbxChart` pair instead of trying to force a join/aggregation
into one request.
