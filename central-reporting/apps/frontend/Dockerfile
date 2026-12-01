# syntax=docker/dockerfile:1.4
# Central Reporting frontend — static export served by nginx.
#
# Build from the REPOSITORY ROOT as context (pnpm workspace + lockfile live
# there):
#   docker build -f apps/frontend/Dockerfile -t central-reporting-frontend .
#
# Production routing for /api/* and /chatkit/* is owned by CloudFront/API
# Gateway. The image is retained for local/static-server usage only.

# ---- Build stage -----------------------------------------------------------
FROM node:22-alpine AS build

WORKDIR /repo

ENV NEXT_TELEMETRY_DISABLED=1

RUN corepack enable

# Workspace manifests first for layer-cached installs.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/frontend/package.json ./apps/frontend/
RUN pnpm install --frozen-lockfile --filter @agentic-central-reporting/frontend...

COPY apps/frontend/ ./apps/frontend/
RUN pnpm --dir apps/frontend build

# ---- Runtime stage ---------------------------------------------------------
FROM nginx:1.27-alpine

COPY --from=build /repo/apps/frontend/out /usr/share/nginx/html

EXPOSE 80
