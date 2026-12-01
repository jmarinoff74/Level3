# ADR-0010: Capabilities are the framework; data domains are plug-ins

- Status: Accepted
- Date: 2026-08-01
- Relates to: ADR-0003 (Databricks deferred), ADR-0004/0005 (governed connector
  isolation), ADR-0008 (`gxp_gen_ai` app state), ADR-0009 (BYOP as chat)

## Context

The stakeholder architecture deck defines the product as a set of reusable
capabilities that use cases plug into — "today's metric reporting pilot exists
to prove those capabilities; it is the first passenger, not the vehicle".

The code is the other way round. Canvas, Dashboards, BYOP and Persona are
written around two specific passengers:

- `agent_definition.build_agent()` constructs exactly two MCP servers from two
  named env vars, and hands the agent a hardcoded tool list.
- `build_instructions()` is one f-string naming `ref_metric`, `txn_metric_dtl`,
  TrackWise/EDB tables and each MCP's tool inventory.
- `canvas_builder._build_section` is an if-chain over three source families;
  the metric kinds issue SQL directly against `METRIQHUB_SCHEMA`.
- `dashboard_readiness._widget_to_section` allow-lists metric kinds and metric
  field names.
- `provider._ASSISTANT_STEERING` carries `po_adh` schema facts inline.
- `platform-core` — nominally the data-access package — holds
  `po_adherence.py`, `po_adherence_packs.py` and `dbx_connector/`.

Meanwhile `ai/insight-center-dev-ai-mcp-services` ships nine MCP services and
the roadmap adds four more connector families by Apr 2027. Under the current
shape, each new passenger edits capability code. That is the sprawl the
platform exists to end, reproduced one level up.

## Decision

Split the runtime along a boundary that is checked in CI.

1. **Capabilities live in `apps/agent-orchestrator` and must not name a
   domain.** Canvas, Dynamic Dashboards, BYOP, Persona & Memory, Alerts.
2. **Domains live in `domains/<id>/`**, one uv workspace member each, and must
   not import each other. A domain owns its schema knowledge, MCP endpoint,
   widget kinds, lineage provider, and REST routes.
3. **`central_reporting_agent/framework/` is the only domain-aware code** in
   the orchestrator: the `DataDomain` descriptor, the registry, and the
   `DatasetRef` / `QuerySpec` / `ResultSet` data contract every capability
   speaks.
4. **Discovery is by Python entry point** (`central_reporting.domains`), so the
   framework never imports a domain by name. An MCP-only domain needs no
   package — a `config/domains.json` entry is materialized into a `DataDomain`.
5. **Legacy section kinds keep their names**, re-registered by their owning
   domain as adapters. No saved canvas or dashboard is migrated; ingested BYOP
   replicas stay exact replicas.
6. **The boundary is enforced** by `tools/python/check_domain_isolation.py` in
   the `lint` target, alongside the existing `check_pg_bridge_isolation.py`.

## Alternatives considered

- **Leave it hardcoded, add passengers by hand.** Cheapest per passenger today,
  and it is what produced the current `main.py` (2137 lines) and
  `canvas_builder.py` (2143 lines). Rejected: the cost is superlinear and lands
  on the capabilities, which are the asset.
- **Config-only plug-ins (MCP URL + prompt text, no code contract).** Adds new
  chat surfaces cheaply but leaves Canvas, Dashboards, BYOP and Alerts
  permanently metric/po_adh-shaped. Rejected as insufficient — kept as the
  *fast path* within the larger design.
- **Extract a standalone framework package published outside the monorepo.**
  Cleanest boundary in theory; premature while the `DatasetProvider` and
  `LineageProvider` contracts have exactly one and zero non-pilot
  implementations respectively. Revisit once a third domain has exercised them.

## Consequences

**Easier**

- A new MCP-backed use case is a config entry; a new data domain is a folder.
- The roadmap's connector sequence (EDB → Databricks/Dataverse/Excel/SAP)
  becomes `LineageProvider` implementations rather than BYOP rewrites.
- Always-on alerts become one evaluator over `QuerySpec`, working for every
  domain the day it lands, instead of per-source alerting code.
- `main.py` and `canvas_builder.py` shed the majority of their domain bulk to
  the domains that own it.

**Harder / accepted costs**

- Four new workspace members with their own pyproject, nx project and CI wiring.
- One indirection between a capability and the SQL it ultimately runs; a
  domain-boundary violation now fails `lint` rather than merging quietly.
- The refactor is staged across five PRs and must prove *zero* behavior change
  at each step (same widgets, same numbers, same DEV2 dashboards) — verified by
  golden-file comparison of widget JSON, not by reasoning.

**Explicitly out of scope**

- Building the alert engine; only its seam lands here.
- EDB and Databricks lineage providers — ADR-0003 keeps Databricks deferred at
  runtime; `domains/dbx` is where that code belongs, not a decision to start it.
- Frontend restructuring: API paths are preserved, so the frontend is unchanged
  until domain-composed home widgets.
