# Architecture Decision Records

ADRs record decisions that are costly to reverse, affect more than one runtime,
or would be unclear from code alone. Do not write ADRs for local refactors.

## Process

1. Copy `template.md` to the next numeric identifier.
2. State the context, decision, and practical consequences.
3. Do not rewrite an accepted ADR. Write a superseding ADR if the decision changes.

## Index

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](./0001-nx-pnpm-uv-monorepo.md) | Use Nx orchestration with pnpm and uv workspaces | Accepted |
| [0002](./0002-governed-read-only-dbx-access.md) | Enforce structural, read-only DBX access | Superseded by 0003 |
| [0003](./0003-defer-databricks-from-central-reporting.md) | Defer Databricks from the Central Reporting runtime | Accepted |
| [0004](./0004-governed-arbitrary-sql-postgres-connector-for-bridge-lineage.md) | Governed, scoped arbitrary-SQL Postgres connector for Source Bridge lineage | Superseded by 0005 |
| [0005](./0005-fold-source-bridge-into-agent-orchestrator.md) | Fold Source Bridge into apps/agent-orchestrator | Accepted |
| [0006](./0006-best-effort-report-layout-wireframe.md) | Best-effort original-report wireframe from Report/Layout | Accepted |
| [0007](./0007-supplementary-context-documents-for-lineage-tracing.md) | Supplementary context documents for lineage tracing | Accepted |
| [0008](./0008-gxp-gen-ai-app-state-schema.md) | Store Central Reporting app-state in the existing `gxp_gen_ai` schema | Accepted |
| [0009](./0009-byop-as-a-chat-experience.md) | BYOP as a chat experience — shared session seam + thread mirror | Accepted |
| [0010](./0010-capabilities-vs-domains.md) | Capabilities are the framework; data domains are plug-ins | Accepted |
