---
name: central-reporting-pr-gate
description: Review a Central Reporting branch or pull request before merge. Use for commit/push readiness, pre-merge review, or any change affecting FastAPI, MCP, Next.js, RDS, cache invalidation, authentication, persisted reporting state, or local-artifact policy.
---

# Central Reporting PR Gate

Review only the declared change set and return a clear `PASS` or `FAIL`.

## Workflow

1. Read `AGENTS.md`, then the relevant architecture and contract documents.
2. Establish the review scope with `git status --short`, `git diff --check`,
   `git diff --name-only`, and `git ls-files --others --exclude-standard`.
3. Inspect every changed and untracked file. A generated artifact, secret,
   local database, vector-store ID, PBIX/interview material, or ignored local
   config is a merge blocker.
4. Check the affected boundary:
   - frontend/API/MCP wire contracts remain compatible;
   - shared Python code lives in `platform-core`, not as app-to-app imports;
   - data access remains read-only and allow-listed;
   - ownership is derived from Entra identity, never client input;
   - caches declare their source-table dependencies and invalidation does not
     broaden stale data exposure.
5. Run the required validation for affected projects. Use the full Nx matrix
   before a main-branch push unless a concrete external prerequisite prevents
   it; report that as a blocker rather than claiming readiness.
6. Verify documentation, environment templates, lockfiles, and tests were
   updated with the implementation. Confirm `git check-ignore` for local-only
   artifacts before staging.
7. Stage explicit paths, inspect `git diff --cached --check`, and commit with
   Conventional Commit syntax only after a PASS verdict.

## Verdict format

```text
=== CENTRAL REPORTING PR GATE ===

VERDICT: PASS | FAIL

Merge blockers:
- ...

Validated:
- ...

Follow-ups:
- ...
```

Do not push `main` when any validation fails, a sensitive/local artifact is
present, an untracked file is unexplained, or runtime verification is required
but unavailable.
