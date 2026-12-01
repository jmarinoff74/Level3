# Agentic Central Reporting

Central Reporting is an operational reporting copilot for manufacturing teams.
It brings metric discovery, KPI posture, trends, conversational analysis,
realtime voice, canvases, and dashboards into one governed experience. The
current implementation focuses on the Metric Warehouse `METRIQ_HUB` data scope
while preserving extension points for additional read-only data products and
future workflow automation.

> **Lifecycle:** proof of concept with a documented DEV deployment design.
>
> **Standard data runtime:** PostgreSQL/RDS. SQLite is an ignored local-only fallback.
> GSQ synthetic demo fixtures may separately use disposable per-pod SQLite;
> see [demo fixture setup](docs/runbooks/demo-fixtures.md).
>
> **Deployment status:** not yet implemented; see the
> [DEV deployment design](docs/architecture/dev-deployment-design.md).

## System at a glance

```mermaid
flowchart LR
  User["Operations user"]
  Web["Next.js frontend\nSnapshot, dashboard, chat, voice, canvas"]
  Agent["FastAPI agent orchestrator\nEntra auth + ChatKit"]
  MCP["Metric MCP\ndynamic catalogue + governed tools"]
  Core["Platform core\nRDS, cache, secrets, shared models"]
  RDS["Metric and app-state PostgreSQL"]
  Redis["Bounded in-memory cache\nRedis opt-in"]
  MSK["Kafka invalidation events"]
  OpenAI["OpenAI models and vector store"]

  User --> Web --> Agent
  Agent --> MCP
  Agent --> Core
  MCP --> Core
  Core --> RDS
  Core --> Redis
  MSK --> Core
  Agent --> OpenAI
```

The browser never accesses data stores directly. The orchestrator owns user
interaction and agent execution; the MCP owns metric discovery/query tools; and
shared data, cache, and secret behavior lives in `platform-core`.

## Technology stack

| Layer | Technologies | Purpose |
| --- | --- | --- |
| Monorepo and toolchain | Nx 22, pnpm 10, uv, Node.js 22+, Python 3.12+ | Coordinates the TypeScript and Python projects with locked, reproducible dependencies |
| Frontend | Next.js 15 App Router, React 19, TypeScript, Tailwind CSS 4 | Server-rendered application shell, responsive reporting UI, canvases, and dashboards |
| Frontend data and visualization | SWR, Highcharts, Recharts, React Markdown/GFM, html2canvas, jsPDF | API state, KPI/trend visualization, grounded rich text, and dashboard export |
| Authentication and assistant UX | Microsoft MSAL, OpenAI ChatKit, OpenAI GPT-Live over WebRTC | Entra sign-in, conversational analysis, client tools, and full-duplex voice answered by the chat agent |
| Agent backend | FastAPI, Uvicorn, OpenAI Python SDK, OpenAI Agents SDK, OpenAI ChatKit server, PyJWT | Authenticated REST/ChatKit transport, agent orchestration, streaming, voice tokens, and user-owned persistence |
| MCP | FastMCP 3 on Python 3.12 | Independently runnable Metric Warehouse tools and the dynamic `takgen://catalog` resource over HTTP |
| Shared data platform | psycopg 3 async pool, PostgreSQL/RDS, Redis, aiokafka, boto3, Pydantic, HTTPX | Governed metric/app-state access, caching, Kafka invalidation, AWS secret resolution, and shared contracts |
| Analytics | pandas, NumPy, statsmodels | Trend preparation, smoothing, forecasting, and reporting transformations |
| Quality | ESLint, TypeScript compiler, Ruff, Pyright, pytest, GitHub Actions | Lint, type, build, test, and CI quality gates |

See the [technical design technology stack](docs/architecture/technical-design.md#technology-stack)
for component boundaries and the frontend, agent, and MCP onboarding guides for
where each technology is used.

## Capabilities

- Authenticated Snapshot and Dashboard experiences for current KPI posture.
- Metric trends, leaderboards, target comparisons, and governed slice lookup.
- ChatKit-based conversational analysis with realtime voice and interruption.
- Studio canvases and persisted dashboards with auto-refresh readiness checks.
- Dynamic MCP catalogue refreshed hourly from available metric/site/entity,
  brand, OPU, and related metadata.
- Bounded in-memory query caching by default, with optional Redis backing and
  Kafka table-aware invalidation. General queries default to three hours;
  dependent dashboard filters use six hours.
- Explicit request timeouts and frontend failure states instead of indefinite
  loading.

## Monorepo

| Project | Responsibility | Local endpoint |
| --- | --- | --- |
| `apps/frontend` | Next.js UI, MSAL, ChatKit, voice, canvas and dashboards | `http://localhost:3000` |
| `apps/agent-orchestrator` | FastAPI APIs, agent lifecycle, persistence and readiness, and (via `central_reporting_agent.bridge`) Source Bridge self-service PowerBI ingestion with Claude-agent-traced lineage | `http://127.0.0.1:8000` |
| `apps/mcp-services` | Independently runnable Metric Warehouse MCP | `http://127.0.0.1:8001/mcp` |
| `packages/python/platform-core` | RDS, cache, secrets, metric access and shared contracts | Library |

Nx orchestrates targets, pnpm manages the JavaScript workspace, and uv manages
the Python workspace. Application projects communicate through HTTP/MCP rather
than importing one another.

## Prerequisites

- Node.js `>=22.12`
- pnpm `>=10` (the repository pins `10.26.0`)
- Python matching `.python-version`
- uv `0.11.x` or compatible
- Access to the configured DEV data and secret sources when using RDS
- A registered Entra application; see the
  [authentication guide](docs/onboarding/entra-authentication.md)

## Quick start

Install locked dependencies and create ignored local configuration:

```bash
pnpm install --frozen-lockfile
uv sync --all-packages --group dev --locked
cp .env.example .env
cp config/takgen.local.example.json config/takgen.local.json
```

Review `.env` before starting. RDS is the normal runtime. Set
`DATABASE_MODE=sqlite` only when intentionally using a private local fixture.

Start each process in its own terminal, in dependency order:

```bash
# Terminal 1 — Metric MCP (:8001)
pnpm nx run mcp-services:serve-metric

# Terminal 2 — Agent API (:8000)
pnpm nx run agent-orchestrator:serve

# Terminal 3 — Frontend (:3000)
pnpm nx run frontend:serve
```

Open <http://localhost:3000>. Verify the backend before debugging the UI:

```bash
curl http://127.0.0.1:8000/api/health
curl http://localhost:3000/api/health
```

For authentication setup, Windows commands, startup verification, recovery,
and safe shutdown, use the [local-stack runbook](docs/runbooks/local-stack.md).

## Common development commands

```bash
# Discover projects and targets
pnpm exec nx show projects

# Run a focused project test
pnpm nx test agent-orchestrator
pnpm nx test mcp-services

# Full repository validation
pnpm exec nx run-many '--targets=lint,typecheck,build,test'
```

CI performs frozen pnpm/uv installation followed by the same Nx target matrix.
Cross-service changes also require the local contract smoke checks documented in
the runbooks.

## Authentication and data safety

Central Reporting uses Microsoft Entra ID with MSAL and the TakOS-style
`access_as_user` bearer-token contract. The API fails closed when Entra
configuration is missing; only `/api/health` remains public.

- Never commit `.env`, database files, PBIX/interview material, tokens, or
  derived private metadata.
- Metric reporting must remain scoped to
  `group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'`.
- DBX and metric access are governed and read-only; do not add arbitrary SQL.
  The one exception is Source Bridge's ingestion-only connector
  (`pg_bridge_connector`), scoped and audited per
  [ADR-0004](docs/adr/0004-governed-arbitrary-sql-postgres-connector-for-bridge-lineage.md)/[0005](docs/adr/0005-fold-source-bridge-into-agent-orchestrator.md).
- Database indexes or other DDL are outside the application contract.
- Browser runtime configuration may contain public identifiers, never client
  secrets.

Read the [reference-data policy](docs/reference-data.md) before handling source
material or local artifacts.

## Architecture and operations

| Need | Document |
| --- | --- |
| Understand the current runtime | [Technical design](docs/architecture/technical-design.md) |
| Understand public boundaries | [Contract map](docs/architecture/contract-map.md) |
| Review the proposed DEV topology | [DEV deployment design](docs/architecture/dev-deployment-design.md) |
| Add or change environment variables | [Configuration management](docs/engineering/configuration-management.md) |
| Follow repository standards | [Repository maintenance](docs/engineering/repository-maintenance.md) |
| Start or diagnose the local stack | [Runbooks](docs/runbooks/README.md) |
| Onboard by subsystem | [Onboarding](docs/onboarding/README.md) |
| Record a broad decision | [Architecture decisions](docs/adr/README.md) |

The [documentation index](docs/README.md) is the canonical map for all guides.

## Contributing

1. Read `AGENTS.md` and the documentation for the boundary being changed.
2. Keep changes within the owning project; move genuinely shared Python logic
   into `platform-core`.
3. Preserve `/api/*`, `/chatkit`, MCP tool/resource, and persistence contracts
   unless a breaking change is explicitly approved.
4. Add tests and documentation in the same change.
5. Run the affected project checks and the full validation matrix.
6. Use Conventional Commits: `<type>(<scope>): <subject>`.

Detailed PR, dependency, documentation, release, and rollback expectations are
defined in the [repository maintenance standard](docs/engineering/repository-maintenance.md).
