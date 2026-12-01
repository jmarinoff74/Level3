# Platform vision & roadmap — Central Reporting

- Source: the stakeholder architecture/roadmap decks maintained outside this
  repo (`../central_reporting_roadmap/` — `Central_Reporting_Architecture.pptx`
  and `central_reporting_v5_updated_1.pptx`, marked private/confidential, so
  the binaries are not committed; this doc captures their content as of
  2026-08). Update this page when those decks change.
- Timeline: Jul 2026 → Apr 2027, phased. "Live today" claims below reflect
  what this repo actually ships.

## The problem

The Takeda Power BI estate has sprawled: **31,416 reports**, 25,279 separate
data models (~1 per report), **72% effectively unused** yet still hosted and
refreshed, ~**$7.6M/yr** run cost. Root causes: every dashboard pulls its own
private copy of data (2,819 separate TrackWise pulls alone; 1,551 reports
would need rebuilding on the TrackWise → Veeva eQMS change), sprawl grows
~189 net new reports/month, and there is no AI layer — users hunt for the
red KPI instead of being told.

## The vision

> "A personal reporting agent for every user — onboarded through EDA
> interviews, remembering how each person works, powering Canvas, dynamic
> dashboards and bring-your-own-report on one governed data foundation."

Three pillars: a **governed data foundation** (one trusted, traceable,
read-only source), **Canvas** as the daily reporting surface replacing
Power BI, and an **agentic AI assistant** that watches data 24/7 and brings
the right insight to the right person.

## The EDA operating model

Reporting becomes a conversation, not a screen:

1. **Exception** — the assistant tells you. Your personal agent watches your
   data around the clock; when a metric on your watchlist breaches its
   threshold, you're notified. *What to watch comes from your persona — built
   at onboarding.*
2. **Drill-down** — you and the agent find the cause, in plain language, on
   governed data, evidence-first. *Every drill-down teaches the agent more
   about how you work.*
3. **Action** — you act and delegate. Routine cases resolve automatically;
   anything sensitive escalates to a human. *Bounded by the five-level
   authority model below.*

## System at a glance

```mermaid
flowchart LR
    subgraph UX["One web experience (Next.js, Entra SSO)"]
        HOME["Home — personalized KPIs,\nnudge, 'For you' prompts"]
        CANVAS["Canvas — analysis workspace"]
        DASH["Dashboards — saved,\nauto-refreshing, health-checked"]
        CHAT["Chat & voice assistant\n(ChatKit)"]
        BYOP["BYOP — report upload"]
    end
    subgraph AGENT["Agent layer (agent-orchestrator)"]
        HUB["Orchestration hub —\nevery request verified & user-scoped"]
        ONB["Onboarding agent —\nbuilds personas"]
        ING["Report-ingestion agent (BYOP)"]
        READY["Daily dashboard health check"]
    end
    subgraph KNOW["What the agent knows"]
        PERSONA["Persona memory —\ngxp_gen_ai.txn_user_persona (+hist)\n+ txn_user_interaction_event"]
        CONTEXT["Business context —\nKPI definitions, packs, lineage"]
    end
    subgraph DATA["Governed data foundation (read-only)"]
        PG["Postgres (metric warehouse, po_adh)"]
        FUTURE["EDB → Databricks/Dataverse/\nExcel/SharePoint/SAP (phased)"]
    end
    UX --> AGENT
    AGENT --> KNOW
    AGENT --> DATA
    PERSONA -->|"feeds home page, recommended\nquestions, chart suggestions, BYOP context"| UX
```

The browser never touches data directly — every request flows through the
verified agent layer, and users only ever see their own content.

## Persona onboarding (Phase 1) — implemented in this repo

Interview → onboarding agent → persona:

1. **EDA interview** — structured 1:1 per site stakeholder (12 done for the
   Rieti/Pisa pilot), every question mapping to Exception · Drill-down ·
   Action; guides pre-seeded from six months of real Power BI usage.
2. **Onboarding agent** — the "Get Started" chat assistant runs the same
   interview in-app (or extracts everything from a pasted transcript),
   persisting confirmed answers via `save_persona_fields` /
   `complete_onboarding`. Blueprint personas for the interviewed pilot users
   can be seeded through `POST /api/persona/declared`.
3. **The persona** — role, site, owned processes & team; watchlist (metrics
   with personal thresholds); escalation chain & working hours; language,
   detail level & risk tolerance; the data-source map behind their reports.
   Stored per user with full SCD2 history in `gxp_gen_ai.txn_user_persona`.

From day one the persona personalizes the home page (featured trend, "For
you" prompt chips), ChatKit's recommended questions, the per-turn agent
context, and BYOP source-matching — degrading gracefully to defaults for
anyone not yet onboarded. See
[persona-memory-data-model.md](persona-memory-data-model.md) for the data
model and pipeline.

## The memory loop (Phase 2) — write side implemented

Every meaningful interaction is a signal: canvas/dashboard saves, chat
questions, BYOP ingests land in `gxp_gen_ai.txn_user_interaction_event`
(which schema/domain/pack was touched, as real columns). The persona's
`derived` half is re-derived from this history (debounced, background), so
it drifts with real behavior — not what an interview said months ago —
while the `declared` half stays the user's own words. Changes keep history.

## Platform capabilities (use cases plug in; reports don't multiply)

The deck's phrasing is the architectural rule, not a slogan: *"use cases plug
into a set of reusable platform capabilities — today's metric reporting pilot
exists to prove those capabilities, it is the first passenger, not the
vehicle."* Capabilities belong to the framework
(`apps/agent-orchestrator`); each passenger — the metric warehouse, PO
adherence, ingested BYOP datasets, a future EDB or Databricks source, or a
foreign MCP — is a plug-in domain under `domains/`. See
[capability-framework.md](./capability-framework.md) and
[ADR-0010](../adr/0010-capabilities-vs-domains.md).

| Capability | Today | Next |
| --- | --- | --- |
| Canvas | Charts/tables/dashboards live | Drag & drop, more connectors, cross-source filtering |
| Dynamic dashboards | Saved + daily readiness health check | Sharing, persona defaults, role-based templates |
| BYOP | Live for Postgres-backed reports | EDB, then Databricks/Dataverse/Excel/SharePoint |
| Always-on alerts | Design | Threshold alerts from persona watchlists → predictive anomalies |
| Persona & memory | Onboarding agent + memory loop live | Alert-feed personalization, richer derivation |

## Authority model (five levels, defaults down, never up)

| Level | May do |
| --- | --- |
| 0 · Read-only | Inspect, summarize, explain, show evidence — always allowed |
| 1 · Draft-only | Prepare messages/tasks/reports — never send |
| 2 · Low-risk auto | Standard reminders, routine non-GxP tasks |
| 3 · Approval required | Escalations, regulated decisions, status changes — human approves first |
| 4 · Forbidden | Approving quality decisions, altering validated records — never the agent's |

## Data-layer non-negotiables

Every connector, same rules: **read-only** (never writes to a source
system), **traceable** (every number follows back to its source),
**scoped** (agents only see approved data areas), **audited** (every agent
query validated and logged — see `pg_bridge_connector` and
`txn_bridge_query_audit`).

## Consolidated roadmap (Jul 2026 → Apr 2027)

| Workstream | Live now (Jul–Aug 26) | Phase 1 (Sep–Dec 26) | Phase 2 (Jan–Apr 27) |
| --- | --- | --- | --- |
| Canvas & dashboards | Charts, tables, saved dashboards, daily health check | Drag & drop, all chart types, sharing, Postgres connector | Cross-source filtering, role-based templates, enterprise rollout |
| Persona & memory | EDA interviews done; onboarding agent + memory loop shipped here | Persona seed per user, personalized home page | Continuous refinement from every interaction |
| BYOP & connectors | Report ingestion live for Postgres-backed reports | EDB connector (read-only, service principal) | Databricks, Dataverse, Excel/SharePoint, SAP + MetrIQ |
| Alerts & actions | Design sprint | Threshold alerts, scheduled watchlist scans, Teams/email with approval | Predictive anomalies, intelligent prioritization, multi-agent workflows |
