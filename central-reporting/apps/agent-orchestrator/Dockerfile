# syntax=docker/dockerfile:1.4
# Central Reporting agent-orchestrator — the FastAPI + ChatKit runtime
# (chat agent, Source Bridge ingestion, dashboards/canvas APIs).
#
# Build from the REPOSITORY ROOT as context (the uv workspace lockfile and
# the platform-core workspace dependency live there):
#   docker build -f apps/agent-orchestrator/Dockerfile -t central-reporting-agent-orchestrator .
#
# Same containerization pattern as oneTakeda's insight-center-dev-ai-mcp-services
# repo (uv workspace, per-service Dockerfile, repo-root context, pinned uv,
# non-root user, K8s-managed probes/secrets). Debian slim rather than Alpine:
# platform-core pulls numpy/pandas/statsmodels/psycopg, which ship manylinux
# glibc wheels — Alpine/musl would force source builds.

FROM python:3.12-slim-bookworm

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CHAT_HOST=0.0.0.0 \
    PORT=8001

# Pull in latest patched Debian packages (e.g., OpenSSL) at build time.
RUN apt-get update \
  && apt-get upgrade -y \
  && rm -rf /var/lib/apt/lists/*

# Install uv inside the container (pinned via the image tag).
COPY --from=ghcr.io/astral-sh/uv:0.11.18 /uv /uvx /bin/

# Workspace metadata + lockfile for reproducible installs, then the members
# this service needs. The domain packages must be installed, not just present:
# domains are discovered through the ``central_reporting.domains`` entry-point
# group, and their MCP servers (apps/mcp-services) now run inside this process.
COPY pyproject.toml uv.lock ./
COPY packages/python/platform-core/pyproject.toml ./packages/python/platform-core/
COPY packages/python/platform-core/src/ ./packages/python/platform-core/src/
COPY apps/agent-orchestrator/pyproject.toml ./apps/agent-orchestrator/
COPY apps/agent-orchestrator/src/ ./apps/agent-orchestrator/src/
COPY apps/mcp-services/pyproject.toml ./apps/mcp-services/
COPY apps/mcp-services/src/ ./apps/mcp-services/src/
COPY domains/ ./domains/

# Generic (non-client) runtime assets the app reads relative to the repo root.
COPY data/knowledge/ ./data/knowledge/
COPY config/takgen.local.example.json ./config/takgen.local.example.json

# Install from uv.lock and create a non-root user. `var/` collects the
# runtime-writable state (bridge uploads); mount a volume over it in K8s.
# NOTE: client-specific content is deliberately NOT baked into the image —
# config/takgen.local.json and context_library/ (standing reference documents
# for Source Bridge domain packs) are runtime mounts; see docs/deployment.
RUN uv sync --frozen --all-packages --no-dev --no-editable \
  && mkdir -p /app/var /app/context_library \
  && groupadd --system app \
  && useradd --system --gid app --create-home --home-dir /home/app --shell /usr/sbin/nologin app \
  && chown -R app:app /app

EXPOSE 8001

USER app

# dev_server.py is the local hot-reload wrapper; the container runs the ASGI
# app directly. Probes are GET /api/health (liveness) and GET /api/ready
# (readiness, checks the database) — the two routes the Entra middleware leaves
# public. Port 8001 matches the platform Helm chart; local dev stays on 8000
# via CHAT_PORT.
#
# Run the venv's uvicorn directly, not via `uv run`: `uv sync` above already
# installed everything, so re-resolving the workspace at every start just costs
# ~10s of boot and lets a lockfile problem block an otherwise-good image.
CMD ["sh", "-c", "PORT=${PORT:-8001}; exec /app/.venv/bin/uvicorn central_reporting_agent.main:app --host ${CHAT_HOST:-0.0.0.0} --port ${PORT}"]
