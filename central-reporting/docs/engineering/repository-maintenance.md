# Repository maintenance standard

## Purpose

This standard keeps the monorepo understandable, releasable, and safe for both
human contributors and coding agents. It defines ownership, change discipline,
documentation expectations, and evidence required before a change is merged.

## Monorepo boundaries

```mermaid
flowchart TB
  FE["apps/frontend\nNext.js UI and browser state"]
  Agent["apps/agent-orchestrator\nFastAPI, ChatKit and orchestration"]
  MCP["apps/mcp-services\nindependently runnable MCP servers"]
  Core["packages/python/platform-core\nshared data, cache, secrets and persistence"]

  FE -->|"documented HTTP contracts"| Agent
  Agent -->|"MCP protocol"| MCP
  Agent --> Core
  MCP --> Core
```

- Frontend code must not access databases or credentials.
- Agent and MCP applications must not import one another.
- Reusable Python behavior belongs in `platform-core`.
- Cross-boundary communication uses documented HTTP/MCP contracts.
- Environment deployment definitions live in the DevOps repositories, not this
  application repository.

## Change ownership matrix

| Change | Primary location | Required companion evidence |
| --- | --- | --- |
| UI or browser behavior | `apps/frontend` | Typecheck, build, relevant interaction test |
| REST, ChatKit, voice, agent behavior | `apps/agent-orchestrator` | API/stream contract test and local smoke check |
| MCP tool/resource | `apps/mcp-services` | MCP test plus agent-consumer verification |
| Shared database/cache/secrets logic | `packages/python/platform-core` | Unit tests and both consumer test suites |
| Environment variables or Kubernetes workload | `backend-deployment` | Rendered Helm diff and rollout plan |
| AWS/VPC/edge infrastructure | `admin-GMSGQ` | Terraform plan and security review |
| Architectural decision | `docs/adr` | Accepted ADR and updated architecture docs |

## Branch and commit discipline

- Start from the current default branch and keep changes scoped to one concern.
- Use Conventional Commits: `<type>(<scope>): <subject>`.
- Do not mix generated artifacts, local data, dependency churn, and feature work.
- Preserve unrelated working-tree changes; never reset another contributor's
  work to simplify a patch.
- Use immutable image SHAs for deployment. A branch name or mutable tag is not
  sufficient release evidence.

## Pull-request expectations

Every pull request should include:

1. Problem and user impact.
2. Design summary and affected runtime boundaries.
3. Security/data considerations.
4. Tests and commands run, including failures or omitted checks.
5. Screenshots for meaningful UI changes.
6. Deployment, configuration, migration, and rollback notes when applicable.
7. Documentation or ADR updates for changed contracts and decisions.

Reviewers should evaluate behavior, ownership, failure modes, observability,
and rollback—not only syntax.

## Quality gates

The application baseline is:

```bash
pnpm install --frozen-lockfile
uv sync --all-packages --group dev --locked
pnpm exec nx run-many '--targets=lint,typecheck,build,test'
```

Use targeted project commands during development, then run the full affected
matrix before merge. Cross-process changes require a live contract smoke test;
unit tests alone are not sufficient.

Deployment repositories additionally require Helm rendering/lint, blocking
security scanning, Terraform formatting/validation/plan where applicable,
rollout status, and environment smoke checks.

## Documentation governance

Documentation is part of the change, not cleanup after it.

- `README.md` is the concise entry point.
- `docs/architecture` describes current structure and proposed approved designs.
- `docs/adr` records decisions expensive to reverse.
- `docs/onboarding` teaches role-specific development.
- `docs/runbooks` contains repeatable operations with verification and cleanup.
- `docs/engineering` defines quality and maintenance standards.
- Proposed behavior must be labelled clearly and must not be presented as live.
- Commands must be copy-pasteable and paths relative to the repository root.
- Delete stale assertions instead of accumulating contradictory history.

An architecture or contract change must update its documentation in the same
pull request. A new broad decision should use the ADR template.

## Dependency management

- Keep pnpm and uv lockfiles authoritative and reviewed.
- Prefer targeted dependency updates with a stated vulnerability or capability
  reason.
- Run the relevant build/tests after lockfile changes.
- Do not silence audit findings through broad ignores without an expiry,
  justification, and owner.
- Follow the dependency-remediation runbook for security upgrades.

## Security and data hygiene

- Never commit `.env`, database files, transcripts, PBIX files, interview
  material, credentials, or derived private reference data.
- Treat base64 values as plaintext secrets.
- Keep database access read-only unless a separately reviewed application-state
  contract explicitly requires writes.
- Retain the `METRIQ_HUB` scope on metric reporting queries.
- Do not introduce arbitrary SQL or database DDL through application paths,
  except the single narrow, ADR-reviewed exception in
  `central_reporting_core.pg_bridge_connector` (Source Bridge's lineage-tracing
  agent only — see ADR-0004). Any new consumer of that connector requires its
  own ADR amendment.
- Sanitize logs and test fixtures before committing them.

## Release and rollback evidence

A deployable change should be traceable from:

```text
application commit
  -> immutable container/artifact SHA
  -> deployment-repository image value
  -> Helm/Terraform deployment record
  -> environment health and smoke-test result
```

Rollback instructions must identify the previous immutable artifact and any
configuration/infrastructure reversal. Shared resources must never be deleted
manually as an application rollback shortcut.

## Periodic maintenance

At least once per release cycle:

- Verify README and run commands against a clean checkout.
- Review ignored-file rules and repository secret scanning.
- Remove stale feature flags, dead configuration, and obsolete docs.
- Review dependency and container vulnerabilities.
- Check service resource use, restarts, latency, and error rates.
- Revalidate RDS Proxy, Redis, MSK, Entra, MCP, and frontend contract ownership.
- Confirm proposed deployment documentation still matches current DevOps
  repositories before implementation.
