# syntax=docker/dockerfile:1.4
# Central Reporting MCP services — ONE image, TWO deployables. The package
# ships two FastMCP servers as modules; pick one per container:
#
#   metric_server        → takgen-metric-mcp        (default PORT 8001)
#   po_adherence_server  → order-adherence-mcp      (PORT 8002)
#
# Build from the REPOSITORY ROOT as context:
#   docker build -f apps/mcp-services/Dockerfile -t central-reporting-mcp .
# Run either service from the same image (12-factor: config over rebuild):
#   docker run -e MCP_SERVICE=metric_server        -e PORT=8001 central-reporting-mcp
#   docker run -e MCP_SERVICE=po_adherence_server  -e PORT=8002 central-reporting-mcp
# Or bake per-service images if the pipeline prefers one image per service:
#   docker build -f apps/mcp-services/Dockerfile --build-arg MCP_SERVICE=po_adherence_server \
#     -t central-reporting-oa-mcp .
#
# Debian slim (not Alpine): the metric server's modeling path pulls
# numpy/pandas/statsmodels via platform-core — glibc manylinux wheels.

FROM python:3.12-slim-bookworm

WORKDIR /app

ARG MCP_SERVICE=metric_server

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MCP_SERVICE=${MCP_SERVICE} \
    MCP_HOST=0.0.0.0 \
    PORT=8001

# Pull in latest patched Debian packages (e.g., OpenSSL) at build time.
RUN apt-get update \
  && apt-get upgrade -y \
  && rm -rf /var/lib/apt/lists/*

# Install uv inside the container (pinned via the image tag).
COPY --from=ghcr.io/astral-sh/uv:0.11.18 /uv /uvx /bin/

# Workspace metadata + lockfile, then only this service package and its one
# workspace dependency (platform-core).
COPY pyproject.toml uv.lock ./
COPY packages/python/platform-core/pyproject.toml ./packages/python/platform-core/
COPY packages/python/platform-core/src/ ./packages/python/platform-core/src/
COPY apps/mcp-services/pyproject.toml ./apps/mcp-services/
COPY apps/mcp-services/src/ ./apps/mcp-services/src/

RUN uv sync --frozen --package central-reporting-mcp-services --no-dev --no-editable \
  && groupadd --system app \
  && useradd --system --gid app --create-home --home-dir /home/app --shell /usr/sbin/nologin app \
  && chown -R app:app /app

EXPOSE 8001 8002

USER app

# Each server binds MCP_*_HOST || MCP_HOST (0.0.0.0 here) and its own
# MCP_*_PORT || PORT. Serves MCP over Streamable HTTP at /mcp.
CMD ["sh", "-c", "SERVICE=${MCP_SERVICE:-metric_server}; case \"$SERVICE\" in metric_server) export MCP_METRIC_PORT=${PORT:-8001} ;; po_adherence_server) export MCP_PO_ADH_PORT=${PORT:-8002} ;; esac; exec uv run --frozen --package central-reporting-mcp-services python -m central_reporting_mcp.${SERVICE}"]
