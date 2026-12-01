# Onboarding

A new contributor should be able to understand the workspace, run the stack,
and execute validation without relying on prior chat history.

## Choose a guide

| Guide | Read when working on |
| --- | --- |
| [`frontend.md`](./frontend.md) | Next.js, ChatKit, UI state, Studio, or Sandbox |
| [`entra-authentication.md`](./entra-authentication.md) | Entra login, bearer tokens, API access, or local auth setup |
| [`agent-orchestrator.md`](./agent-orchestrator.md) | FastAPI, agent lifecycle, canvas/dashboard APIs, voice, or activity |
| [`mcp-services.md`](./mcp-services.md) | Metric Warehouse MCP tools/resources |
| [`source-bridge.md`](./source-bridge.md) | Source Bridge: PowerBI ingestion, Claude Agent SDK lineage tracing, or the governed `pg_bridge_connector` |
| [`data-and-local-artifacts.md`](./data-and-local-artifacts.md) | RDS, local SQLite fallback, RAG docs, local config, or source material |

For changes that affect environment variables or deployment assumptions, also
read [`../engineering/configuration-management.md`](../engineering/configuration-management.md)
and the proposed
[`../architecture/dev-deployment-design.md`](../architecture/dev-deployment-design.md).

## Common setup

```bash
pnpm install --frozen-lockfile
uv sync --all-packages --group dev --locked
cp .env.example .env
cp config/takgen.local.example.json config/takgen.local.json
pnpm exec nx show projects
```

If local artifacts have already been supplied, preserve them in their ignored
paths instead of recreating them. See the data guide before copying any source
material.

## Before changing code

1. Read [`../../AGENTS.md`](../../AGENTS.md).
2. Read the relevant architecture/contract documentation.
3. Identify the owning Nx project with `pnpm exec nx show projects`.
4. Preserve public API and MCP contracts unless the change explicitly authorizes a break.
5. Identify whether the change belongs in this application repository,
   `backend-deployment`, or `admin-GMSGQ`; do not duplicate environment ownership.

## Validate every change

```bash
pnpm exec nx run-many '--targets=lint,typecheck,build,test'
```

For changes that cross runtime boundaries, use the smoke checks in
[`../runbooks/local-stack.md`](../runbooks/local-stack.md).
