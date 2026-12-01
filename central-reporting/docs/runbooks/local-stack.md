# Local stack

## When to run this

Run when developing a cross-service feature, when the frontend cannot reach the
agent, or when an agent reports missing MCP tools.

## Preconditions

- Install locked dependencies with pnpm and uv.
- Ensure `.env`, `config/takgen.local.json`, and optionally
  `data/vector_store_id.txt` exist if local artifacts were supplied.
- Configure the Entra browser/API pair from
  [`../onboarding/entra-authentication.md`](../onboarding/entra-authentication.md).
  The normal runtime requires `AUTH_MODE=entra`; use `AUTH_MODE=disabled` and
  `{ "mode": "disabled" }` in the ignored frontend auth config only for an
  isolated local demo.
- For the default RDS mode, ensure `ENVIRONMENT` and `RDS_ASYNC_URI` (or the
  Secrets Manager fallback it selects by `ENVIRONMENT`) resolve to the intended
  DEV2 database. MetriqHub's `ref_metric`/`txn_metric_dtl` always resolve from
  the hardcoded `gxp_metric` schema — no `.env` setting needed for that.
- Only when `DATABASE_MODE=sqlite`, ensure the ignored `data/takgen.db` local
  fixture exists.
- The dashboard readiness scheduler is enabled by default only in RDS mode.
  It runs one deterministic live-binding preflight per UTC day and stores the
  audit in `takgen_app.dashboard_readiness_run`. Attention runs also invoke a
  tool-free Dashboard Readiness Agent, unless
  `DASHBOARD_READINESS_AGENT_ENABLED=false`. Keep the scheduler disabled locally
  unless deliberately testing it with
  `DASHBOARD_READINESS_SCHEDULER_ENABLED=true`.
- Verify ports 3000, 8000, and 8001 are free.
- Source Bridge (`central_reporting_agent.bridge`) is served by the same
  `agent-orchestrator:serve` process below — no separate terminal or port. Its
  routes need `BRIDGE_PG_ALLOWED_SCHEMAS` set and the Node-based Claude Code
  CLI on PATH (`npm install -g @anthropic-ai/claude-code`) to work end to end;
  see
  [`../adr/0005-fold-source-bridge-into-agent-orchestrator.md`](../adr/0005-fold-source-bridge-into-agent-orchestrator.md).
- For slow cold dashboard reads, apply and verify the partial covering index in
  [`metric-dashboard-index.md`](./metric-dashboard-index.md).
- Canvas metric SQL is always scoped to `METRIQ_HUB` and cancelled after
  `CANVAS_METRIC_QUERY_TIMEOUT_SECONDS` (15 seconds by default). Complete
  agent turns are cancelled after `AGENT_TURN_TIMEOUT_SECONDS` (75 seconds by
  default) and limited to `AGENT_MAX_TURNS` (6 by default); ChatKit renders a
  retryable assistant message instead of spinning indefinitely.

## Start order

```bash
# terminal 1
pnpm nx run mcp-services:serve-metric

# terminal 2
pnpm nx run agent-orchestrator:serve

# terminal 3
pnpm nx run frontend:serve
```

## Verification

### Supervised macOS development (persistent processes, bounded memory cache)

Use this when terminal-owned servers disappear between sessions. Requires
`pnpm` and `uv`; Redis is not required for the default memory-only PoC.

```bash
uv run --all-packages python tools/local_stack.py start --local-bridge
uv run --all-packages python tools/local_stack.py status
uv run --all-packages python tools/local_stack.py restart backend
uv run --all-packages python tools/local_stack.py stop
# Optional shared/persistent local cache; requires installed redis-server:
uv run --all-packages python tools/local_stack.py restart --cache-backend redis
# Switch back; stops the managed Redis job but preserves its files:
uv run --all-packages python tools/local_stack.py restart --cache-backend memory
```

`--local-bridge` explicitly selects an already supplied, ignored
`local_dev/run_local.py`. Omit it on first setup only when direct RDS is
reachable. No database schema or indexes are created. Authentication remains
unchanged. The most recent bridge choice is retained in ignored runtime settings.

The launcher uses per-repository launchd jobs, survives terminal/agent-session
exit, restarts failed workers, and refuses unmanaged port collisions. It does
not install login items: after reboot, explicitly run `start` again. Stop only
these jobs with the command above; do not use broad `pkill` commands.

- Frontend: `3000`; API: loopback `8000`; optional Redis: loopback-only `6380`.
- Logs: `data/runtime/local-stack/logs/{backend,frontend,redis}.{out,err}.log`.
  Logs over 5 MiB are rotated on a managed restart; inspect/archive older logs
  as needed. No log retention service is implied.
- Opt-in Redis: ignored `data/runtime/local-stack/redis/`, AOF persistence with
  `appendfsync everysec`, 64 MiB dataset budget, `allkeys-lru` eviction. This
  is not a 64 MiB process-RSS ceiling; buffers and AOF rewrite need headroom.
  A crash may lose the most recent second of cache updates.
- Local Python retention: 16 MiB per worker, 1 MiB per entry. Redis responses
  are also subject to these local limits. Six-hour filter TTL is a maximum
  lifetime, not a promise against earlier capacity eviction.
- Memory-only is the default locally and in deployed code
  (`QUERY_CACHE_BACKEND=memory`). Each worker/replica has its own cache, which
  resets on restart. Redis environment variables alone do not enable Redis;
  opt in with `QUERY_CACHE_BACKEND=redis`. Explicit runtime overrides still win.
  The 16 MiB budget covers retained query results, not request buffers, other
  metadata caches, PBIX parsing, agents, or total container memory. Keep one
  backend worker for the memory-constrained PoC and measure pod working set
  under its actual workload before increasing worker count.
- The launcher overrides cache configuration for its child process only; it
  does not edit `.env` or change deployed Redis. Source credentials stay in
  the existing environment/configuration mechanism.

Rollback: stop the managed jobs and use the normal foreground commands. Runtime
files are ignored and kept on stop; only opt-in Redis responses survive a restart. Do
not copy these private cache files/logs into the repository or an image.

```bash
curl --fail http://127.0.0.1:8000/api/health
curl -i http://127.0.0.1:8000/api/summary # 401 without an Entra bearer token
```

After Entra sign-in, verify the manifest and metric summary in the browser or
with an acquired bearer token. The manifest must report the single Metric
Warehouse MCP server. The metric summary needs a reachable RDS database, or an
explicit local SQLite fixture.

## Recovery

- If the agent cannot start, verify that the Metric Warehouse MCP port is listening before retrying.
- If metric MCP exits in RDS mode, verify `ENVIRONMENT`, `RDS_ASYNC_URI`, and DEV2 network access. If it exits in explicit SQLite mode, verify `data/takgen.db` and pass `PRAGMA quick_check`.
- If the frontend gets API errors, verify port 8000, then inspect the rewrite in `apps/frontend/next.config.mjs`.
- Stop only this stack by finding listeners on ports 3000, 8000, and 8001; do not kill unrelated processes.
