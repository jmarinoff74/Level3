# Container deployment — Central Reporting

Three images, one repo-root build context each. The containerization pattern
mirrors oneTakeda's `insight-center-dev-ai-mcp-services` repo (uv workspace,
per-service Dockerfile, pinned uv copied from `ghcr.io/astral-sh/uv`,
`uv sync --frozen --package …`, non-root user, probes/secrets owned by K8s),
so the existing `common-dev-mono.yml` pipeline shape (per-Dockerfile `PATH:`
input, Trivy scan, JFrog push) applies unchanged.

## Images

| Image | Dockerfile | Serves | Port |
| --- | --- | --- | --- |
| agent-orchestrator | `apps/agent-orchestrator/Dockerfile` | FastAPI + ChatKit API, Source Bridge, dashboards | 8000 |
| mcp-services | `apps/mcp-services/Dockerfile` | `metric_server` (takgen-metric-mcp) **or** `po_adherence_server` (order-adherence-mcp), selected by `MCP_SERVICE` env / build arg | 8001 / 8002 |
| frontend | `apps/frontend/Dockerfile` | Next.js 15 standalone server | 3000 |

Build (always from the repository root):

```bash
docker build -f apps/agent-orchestrator/Dockerfile -t central-reporting-agent-orchestrator .
docker build -f apps/mcp-services/Dockerfile      -t central-reporting-mcp .
docker build -f apps/frontend/Dockerfile          -t central-reporting-frontend .
```

The MCP image is **one image, two deployables** — run it twice:

```bash
docker run -e MCP_SERVICE=metric_server       -e PORT=8001 central-reporting-mcp
docker run -e MCP_SERVICE=po_adherence_server -e PORT=8002 central-reporting-mcp
```

(If the pipeline wants one image per service instead, pass
`--build-arg MCP_SERVICE=po_adherence_server` and tag separately.)

## Service wiring

```
frontend :3000 ── /api/*, /chatkit ──► agent-orchestrator :8000
agent-orchestrator ── MCP_METRIC_URL ──► metric MCP :8001 (path /mcp)
agent-orchestrator ── MCP_PO_ADH_URL ──► order-adherence MCP :8002 (path /mcp)
```

The orchestrator runs each domain's MCP server in its own process, so no
`MCP_*_URL` is needed and no MCP port is exposed. The container listens on
`8001` (`PORT` overrides it).

## Probes — read this before wiring health checks

Probe `GET /api/health` and expect **200**. It is the single route the Entra
middleware leaves public; every other route is bearer-guarded and returns 401
without a token. Do not configure a probe that treats 401 as success, and do
not disable auth to make a probe green.

## Configuration

All configuration is runtime environment (nothing is baked; `.env` is
docker-ignored). See `.env.example` for the full annotated list. The
non-obvious ones:

- **Database**: `DATABASE_MODE=rds` + `RDS_ASYNC_URI` (from Secrets Manager)
  is the only mode this image knows about — the intended EKS mode. A
  developer machine with no VPC path to RDS at all still runs `rds` mode
  here; it develops against real data via an untracked, gitignored
  `local_dev/` helper (never part of any built image) — see the parent
  takeda/CLAUDE.md's "Local DB Access" recipe.
- **AWS credentials**: none in the image — EKS supplies them via IRSA
  (`AWS_PROFILE` is local-dev only).
- **Auth**: `AUTH_MODE=entra` + the `ENTRA_*` values.
- **OpenAI**: `OPENAI_API_KEY` may be blank to resolve from Secrets Manager.
- **Bridge connector**: `BRIDGE_PG_ALLOWED_SCHEMAS` (defaults to
  `gxp_metric,po_adh`; set an explicit list to widen it — `*` is a dev-only
  shortcut) and `BRIDGE_PG_RO_URI` (or its Secrets Manager id).
- **Source Bridge trace agent**: `BRIDGE_AGENT_PROVIDER=openai` (default path,
  no extra runtime deps). `claude` requires the Node-based Claude Code CLI in
  the image — NOT installed; add it only if that provider is turned on.

### Runtime mounts (client content is never baked into images)

| Mount | Purpose |
| --- | --- |
| `/app/var` | Source Bridge upload storage (writable volume) |
| `/app/context_library/<pack_id>/` | Standing reference documents auto-attached to matching ingests (e.g. the PO-adherence Excel) |
| `/app/config/takgen.local.json` | Optional local labels/prompts/assistants config |

## Frontend: container vs the takOS static pattern

takOS's insights-center frontends are **not containerized** — they are static
Nx builds shipped as attested tarballs to per-environment S3 buckets behind
CloudFront (`insights-<env>.man.aws.takeda.io`), with Amplify for PR previews
(verified in the takOS repo `deploy.yml` and via AWS: bucket
`tec-dev-usvga-93479-insights-center-dev2-01`, CloudFront `E1VIA2YFLYXY89`).

This app ships as a **container** because it currently relies on a Node
server: dynamic routes plus `next.config.mjs` rewrites proxying `/api/*` and
`/chatkit` to the orchestrator. Two consequences:

1. `BACKEND_URL` is a **build arg** (rewrites resolve from the build output).
   For build-once/promote-many, route `/api/*` and `/chatkit` to the
   orchestrator at the **ingress** and the baked rewrite target never fires.
2. Converging on the takOS S3+CloudFront pattern later means switching to
   `output: "export"` and moving the proxy to CloudFront behaviors — a
   contained change, but not this deliverable.
