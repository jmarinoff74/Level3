# Quality gates

## Local and CI contract

GitHub Actions runs the same locked installation and Nx target matrix expected
locally. It validates only; this application repository currently has no
deployment workflow. The proposed multi-repository delivery model is documented
in [`../architecture/dev-deployment-design.md`](../architecture/dev-deployment-design.md).

```bash
pnpm install --frozen-lockfile
uv sync --all-packages --group dev --locked
pnpm exec nx run-many '--targets=lint,typecheck,build,test'
```

| Target | What it proves |
| --- | --- |
| `lint` | Frontend ESLint and Python Ruff baseline compliance |
| `typecheck` | TypeScript and Python Pyright baseline checks |
| `build` | Next.js production build and Python compilation |
| `test` | DBX query-spec and note-binding regression tests |

## Required additional evidence

- For a data-governance change, prove an invalid table/column/operator is rejected.
- For a public API/MCP change, run the local stack and prove both sides of the contract.
- For a dependency fix, run `pnpm audit` and inspect the live Dependabot state.
- For a local-artifact change, use `git check-ignore` to prove it cannot be staged accidentally.

Do not weaken the lockfile, ignore rules, DBX tests, or API contracts merely to
make a validation command pass.

## Documentation gate

Changes to ports, commands, environment variables, runtime ownership, public
routes, MCP tools/resources, cache behavior, or deployment assumptions must
update the corresponding README, architecture, configuration, or runbook in the
same pull request. Proposed behavior must remain visibly labelled until it is
implemented and verified.

Use the review and release evidence defined in
[`repository-maintenance.md`](./repository-maintenance.md).
