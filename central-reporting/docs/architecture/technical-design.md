# Technical design

## Purpose and scope

Agentic Central Reporting is a local-first proof of concept for an operational
reporting copilot. It currently supports Metric Warehouse data exploration,
ChatKit conversations, voice, Studio canvases, and editable dashboards.

It is deliberately **not** a production deployment design. Programmatic
Claude, scheduled alerts, Teams/email actions, EventBridge, and HITL approvals
remain future work. A reviewed but not-yet-implemented DEV topology is recorded
separately in [`dev-deployment-design.md`](./dev-deployment-design.md).

## Technology stack

The dependency manifests are the source of truth for exact versions. This table
explains the role of each technology in the current runtime.

| Boundary | Technologies | How they are used |
| --- | --- | --- |
| Workspace | Nx 22.7, pnpm 10.26, uv workspaces | Nx presents one task graph across JavaScript and Python; pnpm owns the frontend lockfile; uv owns the Python workspace and lockfile |
| Frontend runtime | Next.js 15 App Router, React 19, TypeScript 5.7 | Routes, application shell, client components, typed API clients, Snapshot, Studio, and Dashboard experiences |
| Styling and UI | Tailwind CSS 4, PostCSS, Lucide React | Responsive layout, design tokens, utility styling, and interface icons |
| Browser data | SWR | Request deduplication, bounded refresh, cache sharing, and explicit API error/loading state |
| Visualization and export | Highcharts, Recharts, React Markdown with GFM, html2canvas, jsPDF | Interactive charts, KPI/trend views, grounded assistant content, and client-side dashboard export |
| Browser identity | Microsoft Authentication Library (`@azure/msal-browser`) | Entra redirect login, session state, and silent acquisition of the API `access_as_user` token |
| Assistant clients | Custom React chat client on the ChatKit wire protocol, and OpenAI Realtime WebRTC | Persistent text conversations, client tool dispatch, voice audio, interruption, mute/end controls, and transcript mirroring |
| Agent API | Python 3.12, FastAPI, Uvicorn | Async REST routes, `/chatkit`, lifecycle hooks, health checks, scheduler startup, and local serving |
| Agent runtime | OpenAI Python SDK, OpenAI Agents SDK, OpenAI ChatKit server | Model turns, tool selection, MCP integration, streamed ChatKit events, transcription, and provider lifecycle |
| API security | PyJWT with cryptography, Entra JWKS | Signature, issuer, tenant, audience, expiry, scope, and optional client validation |
| MCP runtime | FastMCP 3.2+ | Streamable HTTP MCP service, governed tools, background catalogue discovery, and `takgen://catalog` resource publication |
| Database | PostgreSQL/RDS through psycopg 3 async connection pooling | Standard metric and application-state runtime; SQLite remains an explicit ignored developer fallback |
| Cache and invalidation | Bounded in-memory LRU, optional Redis/Redis Cluster, aiokafka | PoC memory default, three-hour general query TTL, six-hour dependent-filter TTL, request coalescing, and table-aware Kafka invalidation |
| AWS integration | boto3 | Secrets Manager resolution and environment-first credential fallback |
| Shared contracts and transport | Pydantic, pydantic-settings, HTTPX | Typed settings/models and outbound async HTTP integration |
| Analytics | pandas, NumPy, statsmodels | Data shaping, LOWESS smoothing, Holt-Winters forecasting, and metric analytics |
| Quality engineering | ESLint 9, TypeScript compiler, Ruff, Pyright, pytest | Frontend/Python linting, static checks, compilation, and regression tests orchestrated through Nx |
| Source Bridge runtime | Claude Agent SDK (Bedrock-authenticated), pbixray, sqlglot | `central_reporting_agent.bridge`'s agent-traced PowerBI lineage ingestion (a subpackage of `apps/agent-orchestrator`) — see [ADR-0004](../adr/0004-governed-arbitrary-sql-postgres-connector-for-bridge-lineage.md)/[ADR-0005](../adr/0005-fold-source-bridge-into-agent-orchestrator.md) |

Databricks connector code remains packaged in `platform-core` for the deferred
governed DBX path, but Databricks is not part of the current Central Reporting
runtime. See [ADR-0003](../adr/0003-defer-databricks-from-central-reporting.md)
for that boundary.

## Logical architecture

```mermaid
flowchart LR
  Browser["Next.js frontend\nMSAL, ChatKit, Studio, Dashboard"] -->|"Entra redirect / silent access token"| Entra["Microsoft Entra ID"]
  Browser -->|"Bearer token /api/* and /chatkit"| API["FastAPI agent orchestrator\nJWT validation"]
  API -->|"MCP HTTP"| Metric["Metric MCP\n:8001/mcp"]
  API --> State["RDS canvas/dashboard state\nexplicit local SQLite fallback"]
  Metric --> MetricData["Configured RDS metric data\nexplicit local SQLite fallback"]
  API --> RAG["OpenAI vector store\noptional local ID"]
```

## Primary request flow

```mermaid
sequenceDiagram
  actor User
  participant Web as Frontend
  participant API as Agent orchestrator
  participant MCP as Metric MCP
  participant Cache as Memory LRU / opt-in Redis
  participant DB as RDS metric data
  participant Model as OpenAI

  User->>Web: Open snapshot, dashboard, chat or voice
  Web->>API: Entra bearer token + request
  API->>API: Validate issuer, audience, scope and owner
  API->>MCP: Invoke governed metric tool
  MCP->>Cache: Lookup normalized template + parameters
  alt Cache hit
    Cache-->>MCP: Cached result
  else Cache miss
    MCP->>DB: Parameterized, METRIQ_HUB-scoped query
    DB-->>MCP: Bounded result
    MCP->>Cache: Store with dependency metadata and TTL
  end
  MCP-->>API: Structured tool result
  API->>Model: Grounded context
  Model-->>API: Streamed response / UI instructions
  API-->>Web: ChatKit stream or JSON response
  Web-->>User: Result, visualization or bounded error state
```

Table-aware Kafka events invalidate cache entries by their recorded SQL-template
dependencies. They do not execute arbitrary SQL or mutate reporting data.

## Runtime boundaries

| Unit | Path | Owns | Must not own |
| --- | --- | --- | --- |
| Frontend | `apps/frontend` | Browser state, pages, API clients, visual rendering | Credentials, direct data access, server persistence |
| Agent orchestrator | `apps/agent-orchestrator` | FastAPI, ChatKit transport, agent/provider lifecycle, REST routes, saved canvas/dashboard behavior, and (in `central_reporting_agent.bridge`) Source Bridge: PowerBI upload/parsing, Claude Agent SDK lineage-tracing sessions, HITL mapping resolution, in-process dashboard finalization | MCP implementation or shared metric primitives |
| MCP services | `apps/mcp-services` | Metric Warehouse FastMCP entry point | Browser/UI state or FastAPI routes |
| Platform core | `packages/python/platform-core` | Metric access, secrets, app-state DB primitives, shared models, the governed `pg_bridge_connector` (importable only from `central_reporting_agent.bridge`, see ADR-0004/0005) | Feature-specific UI or app orchestration |

## Public contracts

- The frontend reaches the backend through Next rewrites for `/api/:path*` and `/chatkit`.
- FastAPI exposes reporting, canvas, dashboard, voice, activity, health, and MCP-manifest endpoints. Preserve route shapes unless a breaking migration is explicitly approved.
- The metric MCP exposes `inspect_metric_catalog`, `search_metric_transactions`,
  `list_metrics`, `get_metric_trend`, `get_metric_value`, and `list_entities`.
  Its dynamic `takgen://catalog` resource is rebuilt asynchronously every hour
  so the agent can discover available dimensions and live-data coverage before
  choosing a query path.
- Studio canvas persistence stores source section definitions plus refresh metadata. Auto-update canvases regenerate from current data every minute while open; static canvases store and reopen a rendered widget snapshot. The browser-only sandbox is intentionally separate.

## Provider boundary

`central_reporting_agent.provider` isolates agent connection, streaming, and
cleanup. `AGENT_PROVIDER=openai` is the only implemented provider. Keep this
boundary stable when adding a future programmatic Claude adapter so that FastAPI,
ChatKit, and MCP contracts do not change.

## Security boundaries

The frontend uses the TakOS MSAL pattern: browser session storage, redirect
login, and silent access-token acquisition for the API `access_as_user` scope.
FastAPI validates Entra JWKS signatures plus issuer, tenant, audience, expiry,
scope, and optional approved client ID before every route except `/api/health`.
Canvas/dashboard ownership is derived from the verified Entra `oid`; clients
cannot choose an owner. See [`../onboarding/entra-authentication.md`](../onboarding/entra-authentication.md).

There is no supported raw SQL or write path for the chat agent or any
FastAPI/MCP surface reachable from it. Databricks/EDB is intentionally
outside this runtime until its Central Reporting data contract is approved; its
existing implementation remains in `takgen-demo`. See ADR-0003.

The one narrow, reviewed exception is `central_reporting_core.pg_bridge_connector`,
a read-only, statement-shape-validated (sqlglot) SQL connector used only by
`central_reporting_agent.bridge`'s lineage-tracing agent — never imported by
any other module in `apps/agent-orchestrator` or by `apps/mcp-services`
(enforced by `tools/python/check_pg_bridge_isolation.py`), never registered as
an MCP tool, never reachable from the chat agent. See
[ADR-0004](../adr/0004-governed-arbitrary-sql-postgres-connector-for-bridge-lineage.md)/[ADR-0005](../adr/0005-fold-source-bridge-into-agent-orchestrator.md).

RDS is the default database mode. `DATABASE_MODE=sqlite` is allowed only for
an ignored local fixture and must never become a shared default or source of
committed sample data.

The GSQ PoC has a separate opt-in exception for synthetic read-only datasets:
`DEMO_DATA_STORAGE=sqlite` prepares versioned files in ignored `data/demo/`
before the API serves requests. Each pod owns its disposable files. These
fixtures do not change the application-state/metric database configuration.
See [demo fixtures](../runbooks/demo-fixtures.md).

## Quality attributes

| Attribute | Design response |
| --- | --- |
| Security | Entra bearer validation, caller-derived ownership, read-only governed data tools, ignored local secrets |
| Performance | PostgreSQL pooling, 16 MiB per-worker memory query cache, opt-in Redis, background MCP catalogue refresh |
| Resilience | Request timeouts, explicit UI error states, cache fallback, health endpoints, advisory-lock scheduler ownership |
| Observability | Public liveness, structured activity/readiness state, service-boundary diagnostics without credentials |
| Maintainability | Nx project boundaries, shared `platform-core`, contract map, ADRs, locked dependency managers |
| Portability | Environment-driven endpoints and secret resolution; SQLite is an explicit developer fallback only |

## Deployment ownership boundary

The application repository owns runtime behavior and container build inputs but
not live environment definitions. When the proposed DEV deployment is
implemented, Kubernetes workload configuration and environment values belong
to `insight-center-backend-deployment`; AWS/VPC/edge resources belong to
`insight-center-admin-GMSGQ-predictive-insight-center`. See the
[deployment design](./dev-deployment-design.md) and
[configuration standard](../engineering/configuration-management.md).

## Daily dashboard readiness

The agent orchestrator includes an optional in-process daily scheduler. It is
enabled by default for RDS and disabled by default for the explicit SQLite
fallback. Every pod starts the scheduler, while a PostgreSQL advisory lock and
a unique daily run record select one effective worker. The worker preflights
the live bindings in saved auto-update canvases and dashboards, then records
`ready`, `no_data`, or `error` outcomes in
`takgen_app.dashboard_readiness_run`. When a run needs attention, a tool-free
Dashboard Readiness Agent receives only those results and stores a concise
diagnosis with the audit. It cannot mutate dashboards or replace a static
canvas snapshot.

The authenticated dashboard UI receives a caller-scoped projection through
`GET /api/dashboards/readiness`. It exposes only the signed-in owner's
dashboard bindings and aggregate readiness counts, never the scheduler's
cross-user details or agent diagnosis.

## Source Bridge (PowerBI ingestion)

`central_reporting_agent.bridge` is a subpackage of `apps/agent-orchestrator`
(its own frontend tab at `/bridge`, mounted onto the same FastAPI app via an
`APIRouter`) that lets a team upload a `.pbix`/`.dax` file and get it ingested
as a live dashboard without a platform-team ticket. It originally shipped as
a fully standalone Nx app (see superseded [ADR-0004](../adr/0004-governed-arbitrary-sql-postgres-connector-for-bridge-lineage.md));
[ADR-0005](../adr/0005-fold-source-bridge-into-agent-orchestrator.md) folded
it into `apps/agent-orchestrator` to cut local-dev process count from four
servers to three, while keeping its own agent-provider seam
(`BridgeAgentProvider`/`ClaudeSDKBridgeProvider`) fully separate from the main
chat agent's `AgentProvider`/`OpenAIAgentProvider` — the workflow (upload →
static extraction → multi-turn Claude Agent SDK trace → an arbitrarily long
human-in-the-loop pause → resume → ingest) still doesn't fit the
one-chat-turn-per-request ChatKit contract the main chat agent uses; only the
process boundary changed, not the provider shape.

A session's status is always derived from durable Postgres state (unresolved
`bridge_lineage_candidate` rows) after each Claude turn completes, never from
trying to control how many tool calls happen inside one turn. Finalization
calls `saved_dashboards.create_dashboard(...)` directly, in-process — since
both now run in the same FastAPI process, there's no reason to round-trip
through `POST /api/dashboards` over loopback HTTP the way the standalone app
had to. The resulting dashboard uses one new widget kind, `staticSnapshot`
(an opaque, pre-built `WidgetNode` tree with no live re-query), which
`apps/frontend/components/sandbox/WidgetRenderer.tsx` renders by delegating
to the existing generic `WidgetRenderer` and which the daily
dashboard-readiness preflight skips, the same way it already skips `note`
widgets.

This is the only place in the workspace that authenticates against Anthropic
(via AWS Bedrock, not `ANTHROPIC_API_KEY`) and the only place that runs
agent-authored, free-text SQL — see
[ADR-0004](../adr/0004-governed-arbitrary-sql-postgres-connector-for-bridge-lineage.md)/[ADR-0005](../adr/0005-fold-source-bridge-into-agent-orchestrator.md)
for the guardrails that scope that exception, now enforced by
`tools/python/check_pg_bridge_isolation.py` rather than an app boundary.
