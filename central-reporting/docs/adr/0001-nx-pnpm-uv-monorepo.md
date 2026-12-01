# ADR-0001: Use Nx orchestration with pnpm and uv workspaces

- Status: Accepted
- Date: 2026-07-10

## Context

The POC contains a Next.js application and multiple Python runtimes. They must
remain independently runnable while sharing one repository and one validation
entry point.

## Decision

Use Nx project targets to orchestrate `frontend`, `agent-orchestrator`,
`mcp-services`, and `platform-core`. Use pnpm for JavaScript dependencies and
uv for the Python workspace. Keep Python package ownership explicit rather
than using application-to-application imports.

## Consequences

One command runs workspace validation, and CI mirrors local checks. The POC
accepts a small amount of project-manifest duplication in return for clear
polyglot boundaries. This ADR does not choose production deployment topology.
