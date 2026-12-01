# Dependency remediation

## When to run this

Run for Dependabot alerts or a verified npm advisory affecting `package.json`
or `pnpm-lock.yaml`.

## Steps

1. Inspect live alert metadata and identify direct versus transitive ownership.
2. Use `pnpm why <package>` to find the dependency path.
3. Prefer updating the direct dependency. Use a root `pnpm.overrides` entry
   only when the vulnerable package is transitive and an upgrade would create
   avoidable POC churn.
4. Regenerate and verify the lockfile:

   ```bash
   pnpm install --frozen-lockfile=false
   pnpm audit --prod --audit-level=moderate
   pnpm install --frozen-lockfile
   ```

5. Run the workspace quality gates and confirm Dependabot has no matching open alert.

## Verification

```bash
pnpm why <package>
pnpm exec nx run-many '--targets=lint,typecheck,build,test'
```

Do not treat a version range change alone as proof; verify the resolved version
in `pnpm-lock.yaml` and the live alert state.
