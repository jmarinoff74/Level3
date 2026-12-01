---
name: governed-dbx-data-access
description: Safely modify Agentic Central Reporting's Databricks/EDB catalogue, structured query validation, DBX transports, natural-language-to-query flow, DBX FastMCP tools, or DBX API behavior. Use whenever a request can affect source-table access, filters, columns, credentials, SQL-warehouse mode, or read-only guarantees.
---

# Governed DBX Data Access

Maintain the explicit, testable read-only boundary between agent-generated
intent and DBX data access.

## Read first

1. `AGENTS.md`.
2. `docs/adr/0002-governed-read-only-dbx-access.md`.
3. `references/safety-contract.md`.
4. The current `catalog.py`, `query_spec.py`, and their tests.

## Hard rules

- Never accept, generate, parse, forward, or execute raw SQL text.
- Never add a write path or relax an allow-list to make a prompt succeed.
- Validate every structured request with `query_spec.validate` before transport.
- Resolve secrets from environment variables first and retain the AWS Secrets Manager fallback.
- Keep mock mode working unless the user explicitly removes it.

## Workflow

1. Decide whether the requested capability requires a new approved table,
   column, operator, derived analysis, or only a UI/API presentation change.
2. Change `catalog.py` for approved schema metadata; do not encode schema in prompts alone.
3. Change `query_spec.py` only when the structured contract itself changes.
4. Update mock/gateway/warehouse behavior consistently where applicable.
5. Update DBX MCP and FastAPI callers only after the safety boundary is in place.
6. Add acceptance and rejection tests, including an invalid table, column, or operator case.
7. Start the local stack and prove the DBX MCP appears in `/api/mcp/manifest`.

## Validation

```bash
pnpm nx run platform-core:test
pnpm nx run-many -t lint,typecheck,build,test
curl --fail http://127.0.0.1:8000/api/dbx/tables
```
