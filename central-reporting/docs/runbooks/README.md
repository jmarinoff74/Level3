# Runbooks

Runbooks are repeatable operations that need ordered commands, verification,
and recovery guidance.

| Runbook | Use when |
| --- | --- |
| [`local-stack.md`](./local-stack.md) | Starting, stopping, or validating local frontend/agent/MCP services |
| [`demo-fixtures.md`](./demo-fixtures.md) | Generating and reusing disposable GSQ SQLite demo data at API startup |
| [`dependency-remediation.md`](./dependency-remediation.md) | Addressing Dependabot/npm alerts without broad dependency churn |
| [`local-development.md`](./local-development.md) | Performing first-time local setup |
| [`metric-dashboard-index.md`](./metric-dashboard-index.md) | Restoring fast cold dashboard reads for the `METRIQ_HUB` RDS subset |

Every new runbook must state: trigger, preconditions, steps, verification,
rollback/cleanup, and related documentation.

The proposed DEV topology and its future rollout/rollback sequence are design
material, not an executable runbook yet. See
[`../architecture/dev-deployment-design.md`](../architecture/dev-deployment-design.md).
