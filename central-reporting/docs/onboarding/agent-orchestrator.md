# Agent orchestrator onboarding

## Ownership

`apps/agent-orchestrator` is the FastAPI and ChatKit runtime. It owns public
REST routes, `/chatkit`, agent/provider lifecycle, activity streaming, voice
token/turn behavior, and persisted canvas/dashboard operations. It also hosts
Source Bridge (`central_reporting_agent.bridge`, its own `APIRouter` and
agent-provider seam) — see
[`source-bridge.md`](./source-bridge.md) for that subpackage specifically.

## Technology stack

| Technology | Role in the agent orchestrator |
| --- | --- |
| Python 3.12 | Async application runtime and uv workspace target |
| FastAPI and Uvicorn | REST/ChatKit endpoints, application lifecycle, health checks, and local ASGI serving |
| OpenAI Python SDK | Realtime session tokens, transcription, vector-store access, and model APIs |
| OpenAI Agents SDK | Agent definition, model turns, tool execution, streaming, and MCP connectivity |
| OpenAI ChatKit server | Self-hosted conversation transport and Agents-to-ChatKit event bridge |
| PyJWT with cryptography | Entra JWKS and bearer-token validation |
| Pydantic settings | Typed, environment-driven runtime configuration through `platform-core` |
| psycopg 3 async pool | PostgreSQL/RDS canvas, dashboard, readiness, and reporting persistence through `platform-core` |
| Redis and aiokafka | Shared query caching and table-aware invalidation through `platform-core` |

Exact versions are declared in `apps/agent-orchestrator/pyproject.toml` and the
shared `packages/python/platform-core/pyproject.toml`.

## Runtime invariants

- Start the Metric MCP before this service. Startup connects to that service.
- Preserve `/api/*` and `/chatkit` contracts consumed by the frontend.
- Use `central_reporting_agent.provider` for agent turn connection/streaming.
  Only `AGENT_PROVIDER=openai` is implemented today.
- Keep shared metric, app-state database, and secret logic in `platform-core`.
- Return a clear HTTP error rather than silently broadening a governed data request.

## Commands

```bash
pnpm nx run agent-orchestrator:serve
pnpm nx run agent-orchestrator:test
pnpm nx run agent-orchestrator:lint
pnpm nx run agent-orchestrator:typecheck
```

Use `GET /api/health` and `GET /api/mcp/manifest` to prove that startup and
the Metric MCP connection succeeded.
