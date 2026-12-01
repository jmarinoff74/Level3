# Agentic Central Reporting

This repository is a proof-of-concept Central Reporting monorepo. It preserves
the TakGen operational-copilot behavior while establishing clean boundaries for
the Next.js frontend, FastAPI agent orchestrator, and two MCP services.

## Read first

1. [`README.md`](./README.md) for local commands and workspace shape.
2. [`docs/onboarding/README.md`](./docs/onboarding/README.md) for the role-specific starting point.
3. [`docs/architecture/technical-design.md`](./docs/architecture/technical-design.md) before changing a cross-service flow.
4. [`docs/reference-data.md`](./docs/reference-data.md) before touching interview/PBIX material or local artifacts.
5. [`docs/runbooks/README.md`](./docs/runbooks/README.md) before starting, stopping, or diagnosing the stack.
6. [`../docs/final/README.md`](../docs/final/README.md) for the agreed Central Reporting API and data design. That folder is the source of truth for routes, payloads, tables and columns; the Confluence copy is generated from it and is never the newer version.

## Repo-local skills

Read the matching skill before acting on its subject.

| Skill | Use when |
| --- | --- |
| `central-reporting-development` | Adding or changing frontend, FastAPI, agent, MCP, persistence, or Nx workspace behavior. |
| `governed-dbx-data-access` | Changing DBX catalogues, queries, connectors, DBX MCP tools, or the natural-language-to-query flow. |
| `central-reporting-operations` | Starting/stopping/validating the local stack, resolving local-artifact issues, or remediating dependencies. |
| `central-reporting-pr-gate` | Reviewing a branch or pull request for commit/push readiness before merging. |

## Architectural ownership

- `apps/frontend` owns Next.js pages, ChatKit, voice, Studio canvas, and the local sandbox editor.
- `apps/agent-orchestrator` owns FastAPI routes, ChatKit transport, provider lifecycle, activity stream, persisted canvas/dashboard behavior, and (in its `central_reporting_agent.bridge` subpackage) Source Bridge: PowerBI upload/parsing, the Claude Agent SDK lineage-tracing session, and HITL mapping resolution. See [ADR-0005](./docs/adr/0005-fold-source-bridge-into-agent-orchestrator.md).
- `apps/mcp-services` owns the separately runnable metric and DBX MCP servers.
- `packages/python/platform-core` owns DBX governance, read-only transports, app-state database primitives, secret resolution, shared Entra auth, and the Source-Bridge-only governed SQL connector (`pg_bridge_connector`, see ADR-0004/0005).
- `data/knowledge/generic` is committed generic RAG content. Local data/config artifacts are intentionally ignored.

Do not create an application-to-application Python dependency. Move code used by both the orchestrator and an MCP service into `platform-core`.

## Non-negotiable data rules

- DBX access is read-only and allow-listed. Never add arbitrary SQL, SQL text forwarding, or a write path.
- Validate every DBX request through `central_reporting_core.dbx_connector.query_spec` before transport.
- The one narrow exception to "never arbitrary SQL" is `central_reporting_core.pg_bridge_connector`, used only by `central_reporting_agent.bridge`'s lineage-tracing agent and gated by sqlglot statement-shape validation, a dedicated read-only credential, and an explicit schema allow-list — see [ADR-0004](./docs/adr/0004-governed-arbitrary-sql-postgres-connector-for-bridge-lineage.md)/[0005](./docs/adr/0005-fold-source-bridge-into-agent-orchestrator.md). Never import it from anywhere outside that subpackage (enforced by `tools/python/check_pg_bridge_isolation.py`), from `apps/mcp-services`, or register it as an MCP/chat-agent tool.
- Use RDS for the standard runtime. Keep service-principal and RDS values in environment variables or AWS Secrets Manager, preserving the environment-first fallback.
- SQLite is an explicit private fallback only (`DATABASE_MODE=sqlite`); never commit its files/backups, `.env`, `config/takgen.local.json`, vector-store IDs, interview guides, transcripts, PBIX files, or derived private metadata.
- The GSQ PoC may additionally opt into disposable synthetic fixtures with `DEMO_DATA_STORAGE=sqlite`. Generate them under ignored `data/demo/` at API startup and read them locally per pod. This exception does not change `DATABASE_MODE` or application-state persistence; commit the generator code, never generated databases.

## Required validation

```bash
pnpm install --frozen-lockfile
uv sync --all-packages --group dev --locked
pnpm exec nx run-many '--targets=lint,typecheck,build,test'
```

For a runtime change, also follow the local-stack verification in
[`docs/runbooks/local-stack.md`](./docs/runbooks/local-stack.md).

## Change discipline

- Preserve `/api/*`, `/chatkit`, and MCP tool/resource contracts unless the user explicitly authorizes a breaking change.
- For the main chat agent (`central_reporting_agent.provider`), prefer the existing OpenAI provider implementation; a Claude provider for *that* seam is planned but not implemented. This is distinct from Source Bridge (`central_reporting_agent.bridge`), which has its own, separate Claude Agent SDK integration (`central_reporting_agent.bridge.claude_runtime`) for lineage tracing — do not conflate the two, even though both now live in `apps/agent-orchestrator`.
- This is not a production deployment repository. Do not invent release, EventBridge, email/Teams, HITL, or production infrastructure behavior.
- Use Conventional Commit syntax: `<type>(<scope>): <subject>`.


## Takeda API and Local Database Access

For deployed Takeda APIs, authenticate with
`/Users/sathyat/Developer/takeda/entra_auth.py`: run `login`, check with
`status`, and execute clients through `exec -- <command>` so the validated
bearer token is available only as `AUTH_TOKEN` in the child process. Never
read, print, source, log, or commit `entra_auth.secret`.

Local machines cannot connect directly to private `RDS_URI` or
`RDS_ASYNC_URI` hosts. Use an untracked `local_dev` Lambda bridge through
`lambda_query_gateway_dev2` (`us-east-1`) and keep production application code
unchanged. The bridge is read-path only and must never be committed. See
`/Users/sathyat/Developer/takeda/AGENTS.md` for the complete procedure.
