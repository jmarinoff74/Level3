# Ownership map

| Change type | Owner |
| --- | --- |
| Next.js route, component, ChatKit browser behavior, Studio/Sandbox UI | `apps/frontend` |
| FastAPI endpoint, ChatKit server, voice, activity, provider, saved canvas/dashboard behavior | `apps/agent-orchestrator` |
| Metric or DBX MCP tool/resource/entry point | `apps/mcp-services` |
| DBX catalogue/query validation/transport, RDS primitives, explicit local SQLite fallback, secret resolver, shared model | `packages/python/platform-core` |
| Generic grounding document | `data/knowledge/generic` |

Read `docs/architecture/contract-map.md` when a change crosses more than one
row. Local configuration, runtime data, and external reference material do not
belong in a committed feature change.
