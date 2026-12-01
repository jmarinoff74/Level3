# 0003 — Defer Databricks from the Central Reporting runtime

**Status:** Accepted

## Context

The Databricks/EDB dashboard and agent path is already implemented in
`takgen-demo`, but Central Reporting does not yet have an approved data
contract or supported runtime path for it. Exposing mock or incomplete DBX
widgets here makes the product appear capable of answering questions it cannot
reliably support.

## Decision

Central Reporting exposes Metric Warehouse data only. The dashboard has no
Databricks source selector, DBX widgets, or DBX-only filters. The agent starts
only the Metric Warehouse MCP service and the local stack does not run a DBX
service.

## Consequences

- Databricks work remains in `takgen-demo` until its source contract is
  approved for Central Reporting.
- Reintroduction requires a new decision, an explicit data contract, and
  end-to-end dashboard and agent verification.
- This supersedes ADR-0002 for this repository's active runtime only.
