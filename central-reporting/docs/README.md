# Central Reporting documentation

This directory is the durable operating memory of Central Reporting. It is
written for contributors, operators, reviewers, and coding agents arriving
without prior conversation context.

## Documentation map

```mermaid
flowchart TB
  Root["README\nproduct and quick start"]
  Architecture["architecture\ncurrent design, contracts, proposed deployment"]
  Onboarding["onboarding\nrole-specific first-day guides"]
  Runbooks["runbooks\nrepeatable operations and recovery"]
  Engineering["engineering\nquality, configuration and maintenance"]
  ADR["adr\nimportant durable decisions"]
  Migration["migration\nTakGen parity and transition record"]
  Reference["reference-data.md\ndata and artifact policy"]

  Root --> Architecture
  Root --> Onboarding
  Root --> Runbooks
  Root --> Engineering
  Architecture --> ADR
  Architecture --> Migration
  Onboarding --> Reference
```

## Start here

| Goal | Read |
| --- | --- |
| Understand the product and run it | [`../README.md`](../README.md) |
| Identify frontend, backend, MCP, data, and toolchain technologies | [`architecture/technical-design.md#technology-stack`](./architecture/technical-design.md#technology-stack) |
| Understand runtime components and trust boundaries | [`architecture/technical-design.md`](./architecture/technical-design.md) |
| Review cross-process contracts | [`architecture/contract-map.md`](./architecture/contract-map.md) |
| Review the proposed enterprise DEV deployment | [`architecture/dev-deployment-design.md`](./architecture/dev-deployment-design.md) |
| Make a first change | [`onboarding/README.md`](./onboarding/README.md) |
| Configure Entra login/API authorization | [`onboarding/entra-authentication.md`](./onboarding/entra-authentication.md) |
| Work with RDS or local data | [`onboarding/data-and-local-artifacts.md`](./onboarding/data-and-local-artifacts.md) |
| Start, stop, or diagnose services | [`runbooks/README.md`](./runbooks/README.md) |
| Add or change environment variables | [`engineering/configuration-management.md`](./engineering/configuration-management.md) |
| Understand validation and CI | [`engineering/quality-gates.md`](./engineering/quality-gates.md) |
| Prepare or review a maintainable change | [`engineering/repository-maintenance.md`](./engineering/repository-maintenance.md) |
| Change an architectural rule | [`adr/README.md`](./adr/README.md) |
| See the programme roadmap and stream ownership | [`program/central-reporting-roadmap.html`](./program/central-reporting-roadmap.html) |

## Directory responsibilities

```text
docs/
├── adr/             Decisions that are expensive or broad to reverse
├── architecture/    Current topology, contracts, data flow and proposed designs
├── engineering/     Quality, configuration and repository standards
├── migration/       TakGen source-parity and transition records
├── onboarding/      First-day and subsystem-specific development guides
├── program/         Programme roadmap and capability ownership across streams
├── runbooks/        Repeatable operations, verification and recovery
└── reference-data.md
```

## Current versus proposed behavior

Architecture documents must state their lifecycle explicitly:

- **Current** describes behavior available in this repository now.
- **Proposed** describes an agreed implementation design that is not live yet.
- **Deprecated** identifies behavior that remains temporarily but must not be
  copied into new work.

The DEV deployment is currently **proposed**. Terraform, Helm, and deployment
workflow details belong to their DevOps repositories when implemented.

## Documentation standard

- Explain the reason for a boundary or rule; source remains authoritative for
  implementation detail.
- Keep commands copy-pasteable from the repository root and include a
  verification step.
- Update documentation in the same change as a public contract, command,
  configuration, or architectural decision.
- Use Mermaid for diagrams that materially clarify flow, ownership, sequence,
  or trust boundaries.
- Never paste credentials, private source material, decoded Secrets, or live
  connection strings containing users/passwords.
- Link to the authoritative document instead of duplicating rules in several
  places.
- Correct or delete stale guidance rather than preserving conflicting history.
- Use an ADR when a choice is expensive to reverse or affects several runtime
  boundaries.

## Review checklist

- Are links relative and valid?
- Does the document distinguish current and proposed behavior?
- Do commands match the current Nx targets and ports?
- Are ownership and source-of-truth repositories named?
- Are security, failure, verification, and rollback considerations included?
- Is sensitive or internal-only material excluded?
