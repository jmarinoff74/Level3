# MCP services onboarding

`apps/mcp-services` contains the independently started Metric Warehouse FastMCP runtime.

## Technology stack

| Technology | Role in the MCP boundary |
| --- | --- |
| Python 3.12 and uv | Runtime and locked workspace dependency management |
| FastMCP 3.2+ | MCP tools/resources, lifespan management, and streamable HTTP transport |
| Pydantic and pydantic-settings | Validated tool inputs, structured results, and environment configuration through `platform-core` |
| psycopg 3 async pool | Parameterized, read-only PostgreSQL/RDS metric queries through `platform-core` |
| Redis/Redis Cluster and in-memory LRU | Shared query caching with bounded local fallback |
| aiokafka | Table-aware cache invalidation events |
| pandas, NumPy, and statsmodels | Shared metric shaping, trend smoothing, and forecast helpers |
| boto3 | Optional AWS Secrets Manager resolution for runtime configuration |

FastMCP owns the protocol surface; `platform-core` owns data access, cache,
secrets, and reusable models. Exact versions are declared in
`apps/mcp-services/pyproject.toml` and
`packages/python/platform-core/pyproject.toml`.

| Service | Command | Port | Contract |
| --- | --- | --- | --- |
| Metric MCP | `pnpm nx run mcp-services:serve-metric` | 8001 | Metric discovery/trend/value/entity tools |

Keep these services independently runnable even while they share
`platform-core`. Do not put FastAPI routes, browser state, or secret values in
the MCP package.

The Metric MCP starts an asynchronous catalogue discovery task. It refreshes
every hour by default and publishes `takgen://catalog` plus the
`inspect_metric_catalog` tool with discovered metric names, sites, brands,
OPUs, group-map entities, categories, and live-data coverage. Configure the
interval with `MCP_METADATA_REFRESH_SECONDS`; refresh never blocks MCP startup.

`search_metric_transactions` mirrors the optimized behavior of Metric GraphQL
PR #328: every query is scoped to `METRIQ_HUB`, the default path reads only
`ref_metric`, `has_value` uses `EXISTS`, transaction data is optional, counts
are opt-in, and pagination uses an opaque cursor.

The orchestrator consumes it over HTTP. After a tool/resource change, start
the stack and inspect `GET /api/mcp/manifest`; then exercise the matching
FastAPI or frontend route.

Databricks is intentionally not exposed by Central Reporting at this stage.
Keep that work in `takgen-demo` until a supported Central Reporting data path
is explicitly approved.
