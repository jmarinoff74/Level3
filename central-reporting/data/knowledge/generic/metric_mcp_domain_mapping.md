# Metric MCP Domain Mapping

## Capability to Use-case Mapping

- Catalogue discovery: `list_metrics`.
- Entity discovery: `list_entities`.
- Trend charting: `get_metric_trend`.
- Point lookup: `get_metric_value`.
- Missing required filters: `ask_for_missing_filters`.
- Definitions and calculation explanations: vector-store file search over
  local domain documents.

Do not hardcode environment-specific names in committed mapping docs.
