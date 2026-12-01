# Metric Domain Guide

## Scope

The metric MCP surface is used for read-only metric catalogue discovery,
periodic value lookup, trend reporting, and entity enumeration.

## Routing

- Use `list_metrics` for metric discovery.
- Use `list_entities` for brand, site, operating-unit, category, entity-type,
  range-code, and period discovery.
- Use `get_metric_trend` for time series.
- Use `get_metric_value` for a point reading.
- Use local private docs for organization-specific terminology.
