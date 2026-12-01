# Contract map

Use this map before changing a cross-boundary flow.

| Contract | Producer | Consumer | Verification |
| --- | --- | --- | --- |
| Browser API rewrite | `apps/frontend/next.config.mjs` | Browser → FastAPI | `curl http://localhost:3000/api/health` |
| Entra token | `apps/frontend/lib/auth.ts` | Browser → FastAPI | Login callback and authenticated `GET /api/summary` |
| Entra JWT validation | `central_reporting_core.auth` | FastAPI routes in `apps/agent-orchestrator` (main agent and Source Bridge alike) | Missing token returns `401`; liveness stays public |
| REST and ChatKit | `central_reporting_agent.main` | Frontend | API smoke tests and `GET /api/health` |
| Agent provider | `central_reporting_agent.provider` | ChatKit server | Start orchestrator with Metric MCP live |
| Metric MCP | `central_reporting_mcp.metric_server` | Agent | `GET /api/mcp/manifest` reports metric tools |
| Canvas/dashboard storage | `saved_canvases.py`, `saved_dashboards.py` | Frontend | Create/open/render a canvas or dashboard |
| Dashboard readiness | `dashboard_readiness.py` | Dashboard health surface | Authenticated `GET /api/dashboards/readiness` returns only the caller's dashboard bindings |
| Local config | `.env`, `config/takgen.local.json` | All Python services | `GET /api/app-config` |
| Query cache | `central_reporting_core.query_cache` | Agent and Metric MCP data paths | Repeated calls hit Redis/LRU; table-change event invalidates dependent templates |
| Dependent PO-adherence slicers | `POST /api/bridge/dashboards/filter-options` | Dashboard filter bar | Each facet excludes its own selection; six-hour owner/context-keyed cache; rejected inputs, empty results, failures, and expiry covered by tests |
| Bridge dashboard reads | `bridge.routes` fetch/pack-fetch/filter-options | Bridge widgets and filter bar | 35-second query deadline returns actionable 504; 40-second browser deadline; same-key refresh retains loaded data |
| Dynamic metric catalogue | Metric MCP background refresh | Agent metric-tool selection | `takgen://catalog` exposes current dimensions and data coverage |
| Bridge API rewrite | `apps/frontend/next.config.mjs` (generic `/api/:path*`) | Browser → `apps/agent-orchestrator` (`central_reporting_agent.bridge.routes`) | `curl http://localhost:3000/api/bridge/sessions` (authenticated) |
| Bridge agent provider | `central_reporting_agent.bridge.claude_runtime.provider` | Source Bridge session orchestration | Start a session and confirm `claude_session_id` persists across a HITL pause/resume |
| Governed bridge SQL connector | `central_reporting_core.pg_bridge_connector` | `central_reporting_agent.bridge` only — see ADR-0004/0005 | `tools/python/check_pg_bridge_isolation.py`: no file outside that subpackage imports this package (wired into the `lint` target) |
| Domain registration | `domains/*` entry points in group `central_reporting.domains`, plus `config/domains.json` | `central_reporting_agent.framework.registry` | `GET /api/mcp/manifest` lists every registered domain's MCP tools; registry unit tests cover duplicate ids and an unreachable MCP |
| Capability/domain boundary | `apps/agent-orchestrator` (capabilities) vs `domains/*` (passengers) — ADR-0010 | Both directions | `tools/python/check_domain_isolation.py`: no capability file imports `central_reporting_domain_*`; no domain imports another domain (wired into the `lint` target) |
| Dataset query contract | `DatasetProvider.query(QuerySpec) -> ResultSet` implemented per domain | Canvas, dashboards, note bindings, alerts | Golden-file comparison: every legacy section kind produces byte-identical widget JSON before and after the move |
| Optional dataset initialization | Provider `initialize()` invoked by `registry.initialize_datasets` off the event loop | API lifespan, before external connections/background tasks | Only enabled providers are prepared; startup fails on initialization errors; GSQ providers also prepare lazily when enabled after startup |
| Lineage provider | `LineageProvider` implemented per domain (`pg_bridge_connector` first) | `central_reporting_agent.bridge.chat_session_surface` | Run a BYOP session end-to-end and confirm the same mappings resolve |
| Bridge → saved dashboard | `central_reporting_agent.bridge.ingest` calls `saved_dashboards.create_dashboard` in-process | `central_reporting_agent.saved_dashboards` (unmodified contract) | Ingest a session and confirm a `staticSnapshot` widget appears via `GET /api/dashboards` |

When changing a row, test both sides of the contract. Do not treat a successful
unit test as sufficient proof for a cross-process contract.

## Proposed DEV deployment contracts

These are approved design targets, not current repository behavior.

| Contract | Infrastructure owner | Runtime consumer | Required verification |
| --- | --- | --- | --- |
| Static frontend | Admin-GMSGQ Terraform + frontend delivery | Browser | CloudFront serves SPA routes and runtime auth config |
| Public agent API | Admin-GMSGQ API Gateway/VPC Link | Frontend | `/api/*` and `/chatkit` reach the internal agent NLB with auth preserved |
| Agent-to-MCP | Backend-deployment ClusterIP Service | Agent orchestrator | `central-reporting-metric-mcp:8001/mcp` is reachable only in cluster |
| RDS Proxy secret | `dev2/rds-secret` | Agent and MCP | Effective host is `rdsproxy-dev2`, TLS enabled |
| DEV2 runtime values | Backend-deployment Helm values | Agent and MCP | Rendered ConfigMap matches the documented environment contract |

See [`dev-deployment-design.md`](./dev-deployment-design.md) for topology and
rollout sequencing.
