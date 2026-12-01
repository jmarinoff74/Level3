# Architecture

Architecture documentation describes component ownership, runtime contracts,
trust boundaries, and designs that affect more than one project.

| Document | Lifecycle | Purpose |
| --- | --- | --- |
| [`technical-design.md`](./technical-design.md) | Current | Logical architecture, request flow, security boundaries and quality attributes |
| [`contract-map.md`](./contract-map.md) | Current + clearly labelled proposed contracts | Producer/consumer boundaries and cross-process verification |
| [`dev-deployment-design.md`](./dev-deployment-design.md) | Proposed | Detailed DEV AWS, Kubernetes, environment, delivery and rollback design |
| [`capability-framework.md`](./capability-framework.md) | Current | The capability/domain boundary: what belongs to the framework, what a data domain plugs in, and how a new domain is added |
| [`gxp-gen-ai-data-model.md`](./gxp-gen-ai-data-model.md) | Current | Column-level design for Central Reporting's app-state tables in `gxp_gen_ai`, with scenario walkthroughs |
| [`persona-memory-data-model.md`](./persona-memory-data-model.md) | Current | Persona/memory data model, chat persistence, interaction-event pipeline |
| [`platform-vision-and-roadmap.md`](./platform-vision-and-roadmap.md) | Current (mirrors external decks, 2026-08) | EDA operating model, agent architecture, persona onboarding phases, authority model, consolidated roadmap |

Use an [ADR](../adr/README.md) when changing a decision that is expensive to
reverse. Update the contract map whenever a producer, consumer, route, protocol,
or verification method changes.
