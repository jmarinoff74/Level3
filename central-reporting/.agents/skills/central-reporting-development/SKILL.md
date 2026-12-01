---
name: central-reporting-development
description: Build or modify the Agentic Central Reporting monorepo across the Next.js frontend, FastAPI agent orchestrator, MCP services, platform-core, Nx targets, persistence, or public contracts. Use for feature work, refactors, API changes, agent/provider changes, canvas/dashboard behavior, workspace placement, and cross-runtime integration work.
---

# Central Reporting Development

Implement changes without breaking the polyglot runtime boundaries or public
contracts.

## Read in order

1. `AGENTS.md`.
2. `docs/architecture/technical-design.md` for a cross-service change.
3. `docs/architecture/contract-map.md` when a browser/API/MCP boundary is affected.
4. `references/ownership.md` to select the correct project.

## Workflow

1. Identify the owning Nx project and relevant public contract before editing.
2. Preserve route, MCP tool/resource, canvas/dashboard wire, and environment-variable compatibility unless the request explicitly authorizes a break.
3. Put code shared by the agent orchestrator and an MCP service in `platform-core`; do not create app-to-app Python imports.
4. Keep browser code behind existing frontend API clients. Do not place credentials or direct DBX access in the frontend.
5. Use the existing provider seam for agent execution. Keep `openai` as the only implemented provider unless the request includes a real Claude implementation.
6. Add or update tests at the owning boundary, then validate all affected Nx targets. Run the local stack for a cross-process contract.

## Required validation

```bash
pnpm nx run-many -t lint,typecheck,build,test
```

For a runtime boundary change, use `docs/runbooks/local-stack.md` and verify
the contract from both sides.
