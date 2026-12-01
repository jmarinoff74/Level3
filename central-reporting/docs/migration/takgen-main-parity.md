# TakGen main parity

Source baseline: `sathyat-takeda/takgen-demo` `origin/main` at
`2c6721d6651ea9971c4068d3c87d73a96fc9809c`.

| Source area | Target location | Preserved behavior |
| --- | --- | --- |
| `frontend/` | `apps/frontend/` | Next.js pages, ChatKit, voice, Studio canvas, sandbox, API proxying, exports, themes |
| `chat_backend/` | `apps/agent-orchestrator/src/central_reporting_agent/` | FastAPI routes, ChatKit, agent tools, activity stream, canvas/dashboard persistence |
| `chat_backend/dbx_connector/`, `db.py`, secrets/data helpers | `packages/python/platform-core/src/central_reporting_core/` | Allow-listed read-only DBX access, mock/gateway/warehouse transports, RDS-first state, explicit local SQLite fallback, AWS secret fallback |
| `mcp_server/` | `apps/mcp-services/src/central_reporting_mcp/` | Metric and DBX MCP tools/resources over independent HTTP services |
| `data/docs/` | `data/knowledge/generic/` | Generic RAG grounding documents |
| `scripts/` | `tools/python/` | Vector-store bootstrap only; no SQLite seed tooling is committed |
| `tests/` | owning Python package tests | Query-spec and note-binding tests |

The public FastAPI `/api/*` and `/chatkit` paths, DBX allow-list behavior,
MCP tool/resource names, environment variables, mock default, and
canvas/dashboard wire schemas are retained. `takgen-demo-takos`, uncommitted
source files, local SQLite state, local config, and vector-store IDs are
explicitly out of scope. The current runtime is RDS-first; SQLite survives
only as an ignored local fallback.
