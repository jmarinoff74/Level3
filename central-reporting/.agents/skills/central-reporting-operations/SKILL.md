---
name: central-reporting-operations
description: Start, stop, diagnose, or validate the Agentic Central Reporting local stack; manage ignored local artifacts; verify health and MCP registration; or remediate Dependabot and locked JavaScript dependencies. Use for frontend port 3000, agent-orchestrator port 8000, Metric MCP port 8001, RDS configuration, explicit local SQLite fallback data, CI parity, runtime smoke checks, and dependency alert work.
---

# Central Reporting Operations

Operate the local POC safely without exposing or staging local-only data.

## Read first

1. `docs/runbooks/local-stack.md` for runtime work.
2. `docs/onboarding/data-and-local-artifacts.md` before moving local data/config.
3. `references/operations-checklist.md` for commands and recovery order.

## Workflow

1. Inspect listeners on ports 3000, 8000, and 8001 before starting or stopping anything.
2. Confirm ignored local artifacts exist without printing their contents.
3. Start metric MCP, DBX MCP, agent orchestrator, then frontend.
4. Verify health, two MCP servers, metric summary, DBX summary, and the frontend proxy.
5. Stop only the scoped processes if requested; do not kill unrelated services.
6. For dependency alerts, inspect the live alert and dependency path, change the resolved lockfile version, run `pnpm audit`, validate the workspace, then confirm the live alert is closed.

## Required validation

```bash
pnpm install --frozen-lockfile
uv sync --all-packages --group dev --locked
pnpm nx run-many -t lint,typecheck,build,test
```

Use `git check-ignore` after copying local artifacts and before every commit.
