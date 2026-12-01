# Metric Tool Filters and Parameters

## Purpose
Reference for list-tools and read-tool inspection so callers pass supported input filters and parameter formats.

## Tool
- `obtain_metric_definitions`
- `obtain_metric_transactions`
- `obtain_metric_entities_and_names`

## Primary Inputs
- `metric_ids`: integer | string integer | array.
- `metric_names`: string | array[string].
- `entities`: string | array[string].

## Optional Filters
- `site_names`, `brand_names`, `opu_descs`, `func_descs`, `proc_stg_descs`: string | array[string].
- `group_map_filters`: object of key to string or array[string] values.
- `metric_range_cd`: `LM|PM|RM|RYTD`.
- `auto_select_entity_when_missing`: boolean (supported by `obtain_metric_definitions`,
  `obtain_metric_transactions`, and `obtain_metric_entities_and_names`).
- `auto_select_metric_when_missing`: boolean (supported by `obtain_metric_entities_and_names`;
  used for "any metric" style requests when metric name is missing).
- `fetch_all_entities`: boolean (supported by `obtain_metric_definitions`,
  `obtain_metric_transactions`, and `obtain_metric_entities_and_names`).
- `question`: string (raw user query for tier intent in fetch-all flows).
- Trend/date filters (supported by split tools and `obtain_metric_entities_and_names`):
  `start_date`, `end_date` (`YYYY-MM-DD`), `time_grain`
  (`day|daily|week|weekly|month|monthly`), and `agg_func` (`avg|sum|count|min|max`).

## Notes
- Always consult `resource://metric/entity-lookup` FIRST to bootstrap candidate
  `metric_names` and `entities`; this resource is the metric-specialized, higher-priority
  replacement for Core MCP `retrieve_entities`. Only if no canonical match is found there,
  fall back to `retrieve_entities(user_query)`. In either case, do not treat the output as
  authoritative — cherry-pick only values clearly supported by the current user query or
  explicitly confirmed before passing them into this tool. Exception: for availability-intent
  asks ("all/available metrics", "available OPUs/sites", and count/total variants), call
  `obtain_metric_entities_and_names` directly and keep `entities=[]` unless a concrete entity
  is explicitly present in the query.
- If `metric_ids` are explicitly provided, do not force entity clarification.
- `group_map_filters` should not include `app_desc`, `entity`, or `time_range`.
- Input normalization accepts a scalar or array shape for most text filters.
- `operation_desc`, `kpi_category`, `entity_type`, and `tier` must be passed via `group_map_filters`,
  not via `entities`.
- For intents like "pick any one entity with operation_desc=...", use:
  `obtain_metric_entities_and_names` with `auto_select_entity_when_missing=true`,
  `entities=[]`, `group_map_filters={"operation_desc":["<value>"]}`.
- For grouped-scope queries with no explicit entity, infer tiers from user question and fetch all
  entities before applying filters, preferably through
  `obtain_metric_entities_and_names`:
  Sites => `tier=3`, OPU/operating unit => `tier=4`,
  GMS/GQ Overall variations => `tier=5`.
- If multiple grouped scopes are present, combine all matched tiers and fetch entities for all.
- For outputs that list metrics, entities, sites, or OPUs, default to Markdown bullet points
  (`- item`) rather than Markdown tables.
- Exception: when timeseries evidence is returned with `plan=timeseries` and
  `display_hint=table_with_bullets`, render the evidence as a Markdown table.
