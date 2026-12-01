# Local development

For a full start/verify/recovery procedure, use
[`local-stack.md`](./local-stack.md). This guide covers first-time setup only.

## First run

```bash
pnpm install
uv sync --all-packages --group dev
cp .env.example .env
cp config/takgen.local.example.json config/takgen.local.json
```

The metric service uses configured RDS by default. For a private local-only
fixture, set `DATABASE_MODE=sqlite` in ignored `.env` and provide an ignored
database file through `TAKGEN_DB`.

## Runtime order

1. `pnpm nx run mcp-services:serve-metric`
2. `pnpm nx run agent-orchestrator:serve`
3. `pnpm nx run frontend:serve`

The agent connects to the Metric Warehouse MCP endpoint at startup. Validate the running
stack with `GET http://127.0.0.1:8000/api/health` and
`GET http://127.0.0.1:8000/api/mcp/manifest`.
