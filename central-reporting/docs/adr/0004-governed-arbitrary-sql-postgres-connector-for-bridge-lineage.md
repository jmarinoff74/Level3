# ADR-0004: Governed, scoped arbitrary-SQL Postgres connector for Source Bridge lineage

- Status: Superseded by [0005](./0005-fold-source-bridge-into-agent-orchestrator.md)
- Date: 2026-07-14

## Context

Source Bridge lets a team upload a PowerBI report (`.pbix`/`.dax`) and asks an
agent to trace each visual/measure back to the Postgres table/column that
backs it. The closed allow-list pattern from ADR-0002 (`dbx_connector`) does
not fit this problem: that pattern requires the catalogue of tables to be
known in advance, but the whole point of lineage tracing is discovering
tables and columns the agent has never seen, then disambiguating candidates
by querying the database itself (e.g. testing whether a candidate join or
column actually contains matching values). A closed catalogue can't answer
"what tables exist that look like this" or "run this candidate join to check
row overlap" without already knowing the answer.

## Decision

Add `central_reporting_core.pg_bridge_connector` to `platform-core`. It is
used **only** by `apps/powerbi-bridge-service`, is never imported by
`apps/agent-orchestrator` or `apps/mcp-services`, is never registered as an
MCP tool, and is never reachable from the main chat agent. This is a narrow,
reviewed exception to the repository's standing rule against arbitrary SQL
(`docs/engineering/repository-maintenance.md`), scoped exclusively to
ingestion-time lineage resolution.

The connector allows free-text SQL text, but only after all of the following
guardrails pass:

- **Statement-shape enforcement (`query_validator.py`, sqlglot-based):** the
  text must parse to exactly one statement; that statement must be a
  `SELECT` or a `WITH ... SELECT`; the full AST is walked and any
  `INSERT`/`UPDATE`/`DELETE`/`DROP`/`ALTER`/`CREATE`/`MERGE`/`GRANT`/`INTO`/
  generic `Command` node anywhere in the tree is rejected; a denylist of
  dangerous functions (`pg_sleep`, `pg_terminate_backend`, `pg_read_file`,
  `dblink*`, `copy_from_program`, etc.) is rejected; a `LIMIT` cap is injected
  via AST edit (never string concatenation) when the query lacks one.
- **Dedicated credential:** a Postgres role with `SELECT`-only grants,
  resolved from a connector-specific environment variable or Secrets Manager
  secret (env-first, then Secrets Manager, matching `db.py`) — never the
  application's `RDS_ASYNC_URI`. Blast radius from a compromised or
  misconfigured caller is limited to what this role can read.
- **Session-level enforcement:** every connection issues
  `SET TRANSACTION READ ONLY` and a bounded `statement_timeout` before the
  validated query runs, as a second layer independent of the role's grants.
- **Row caps:** enforced both server-side (AST-injected `LIMIT`) and
  client-side (the cursor never reads past the cap regardless of what the
  server returns).
- **Schema scoping:** the connection is confined to the schema(s) registered
  for this feature; it must not be able to wander into unrelated
  application-state schemas (e.g. `takgen_app`). `BRIDGE_PG_ALLOWED_SCHEMAS`
  also accepts a wildcard (`*`/`all`) as an explicit dev/sandbox opt-in —
  every schema on the instance is allowed except the hard-excluded
  application-state ones, which stay blocked even in wildcard mode. This is
  a deliberate escape hatch for environments where enumerating real schemas
  up front isn't worth the friction, not a relaxation of the exclusion list
  itself.
- **Full audit:** every execution is logged (query text, hash, row count,
  duration, session id) to `bridge_query_audit`.
- **CI-enforced isolation:** a CI check verifies that no source file outside
  `apps/powerbi-bridge-service` imports
  `central_reporting_core.pg_bridge_connector`, so the isolation boundary is
  testable, not just a review convention.

## Consequences

- Adding any new consumer of this connector (a second app, an MCP tool, an
  agent-callable chat tool) requires a new ADR amendment — this decision
  covers Source Bridge's ingestion flow only.
- `docs/architecture/contract-map.md` and `docs/architecture/technical-design.md`
  are updated in the same change to record this as a documented exception
  rather than a silent contradiction of the no-raw-SQL rule.
- Every arbitrary-SQL execution is auditable after the fact via
  `bridge_query_audit`, independent of code review.
- This does not reopen raw SQL for Databricks/EDB access (ADR-0002/ADR-0003
  are unaffected) or for the Metric Warehouse path.
