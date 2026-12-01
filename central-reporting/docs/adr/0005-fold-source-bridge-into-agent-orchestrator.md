# ADR-0005: Fold Source Bridge into apps/agent-orchestrator

- Status: Accepted
- Date: 2026-07-15

## Context

ADR-0004 placed Source Bridge in its own Nx app, `apps/powerbi-bridge-service`,
reasoning that its workflow (upload → static parse → multi-turn Claude Agent
SDK trace → arbitrarily-long human-in-the-loop pause → resume → ingest)
doesn't fit the one-chat-turn-per-request shape of `apps/agent-orchestrator`'s
`AgentProvider`/ChatKit contract. That reasoning about the *provider* shape
still holds. Running it as a fully separate process cost more than it bought
in practice: four local dev servers to manage instead of three, duplicated
FastAPI/lifespan/CORS/Entra scaffolding, a duplicate `/api/health`, and
repeated SSE-connection-blocks-graceful-shutdown friction restarting the
bridge dev server independently of the main one.

## Decision

Source Bridge's code now lives inside `apps/agent-orchestrator` as the
`central_reporting_agent.bridge` subpackage, mounted onto the same FastAPI
app via an `APIRouter` (`bridge/routes.py`). `apps/powerbi-bridge-service` is
deleted. This does **not** unify the two agent-provider seams:
`AgentProvider`/`OpenAIAgentProvider` (ChatKit, one-shot turns) and
`BridgeAgentProvider`/`ClaudeSDKBridgeProvider` (Claude Agent SDK over
Bedrock, long-lived resumable sessions) stay fully separate, distinctly
named, and structurally incompatible on purpose — they run different SDKs
and interaction shapes.

ADR-0004's isolation guarantee for `central_reporting_core.pg_bridge_connector`
carries forward, reframed from an app-level boundary to a directory-level
one: the connector may be imported only from
`apps/agent-orchestrator/src/central_reporting_agent/bridge/` (the one
sanctioned exception is `bridge/__init__.py`'s `close_pool()` wrapper, which
`main.py`'s app-level lifespan calls during shutdown instead of importing the
connector directly). This is now actually enforced —
`tools/python/check_pg_bridge_isolation.py`, wired into the
`agent-orchestrator:lint` Nx target, fails if any file outside that directory
imports the connector. Before this merge, the "isolation" was a documented
convention, not something the app-level uv-workspace split truly prevented —
all workspace packages share one venv, so nothing stopped a cross-app Python
import at runtime even under the old topology.

Also as part of this merge: ingestion's dashboard-finalization step
(`bridge/ingest.py`) now calls `saved_dashboards.create_dashboard(...)`
directly in-process instead of issuing a self-addressed `POST /api/dashboards`
over loopback HTTP with a forwarded bearer token. There's no security benefit
to re-validating a token against yourself in the same process — the calling
request's `owner_id` is already validated by the one shared
`EntraAuthenticationMiddleware` instance. This removed the
`AGENT_ORCHESTRATOR_URL` environment variable.

Bridge's own per-session activity hub (`bridge/activity.py`) stays separate
from agent-orchestrator's existing global `activity.hub` singleton — they
solve different problems (session-scoped HITL/progress events vs. global
chat activity), and merging them would leak cross-feature events into one
shared backlog.

## Consequences

- Local dev is back to three servers (frontend, agent-orchestrator,
  mcp-services) instead of four.
- `apps/frontend/next.config.mjs`'s bridge-specific rewrite is removed —
  `/api/bridge/*` now falls through to the same generic `/api/:path*` rule as
  everything else, since both are served by the same origin.
- Any new consumer of `pg_bridge_connector` still requires a new ADR
  amendment, per ADR-0004's original consequence — this decision only
  changes *where* the sanctioned consumer's code lives, not the guardrails
  themselves (statement-shape validation, dedicated read-only credential,
  `READ ONLY` transaction + timeout, row caps, full audit log, schema
  scoping).
- `docs/architecture/contract-map.md`, `docs/architecture/technical-design.md`,
  `AGENTS.md`, `docs/runbooks/local-stack.md`, and the onboarding docs are
  updated in the same change to reflect the merged topology.
