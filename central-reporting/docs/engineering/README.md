# Engineering standards

These documents define the evidence and maintenance discipline expected for
changes to the monorepo and its future deployment.

| Document | Use it for |
| --- | --- |
| [`quality-gates.md`](./quality-gates.md) | Local/CI validation and additional evidence by change type |
| [`configuration-management.md`](./configuration-management.md) | Environment-variable ownership, secret classification and injection |
| [`repository-maintenance.md`](./repository-maintenance.md) | Boundaries, PRs, dependencies, documentation, releases and periodic maintenance |

When standards conflict with a repository-specific implementation constraint,
record the deliberate exception in the pull request and create an ADR if the
exception becomes a lasting architectural choice.
