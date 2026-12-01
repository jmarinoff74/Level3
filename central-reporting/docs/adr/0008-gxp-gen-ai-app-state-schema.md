# ADR-0008: Store Central Reporting app-state in the existing `gxp_gen_ai` schema

- Status: Accepted
- Date: 2026-07-21

> **2026-07-31 update:** `DATABASE_MODE=lambda_bridge` described below no
> longer exists as an application setting — `central_reporting_core.db` only
> ever knows `rds`/`sqlite`. The exact same technique (routing queries
> through `lambda_query_gateway_dev2` for a machine with no VPN route to the
> DEV2 VPC) now lives entirely in this repo's untracked, gitignored
> `local_dev/` helper, which monkeypatches the connection layer before the
> app is imported (see the parent takeda/CLAUDE.md's "Local DB Access"
> recipe). Every finding below about the Lambda's DB role, permissions, and
> behavior is still accurate; only the "how it's selected" mechanism changed.

## Context

Under `DATABASE_MODE=lambda_bridge` (the dev-only path that routes queries
through `lambda_query_gateway_dev2` when a machine has no VPN route to the
DEV2 VPC — see `MIGRATION_LOCAL_SETUP.md`), the DB role the Lambda connects as
(`lambda_gxp_gen_ai_svc`) can read every schema but write only to
`gxp_gen_ai`. It does **not** have database-level `CREATE` — confirmed live:
`CREATE SCHEMA IF NOT EXISTS` fails with "permission denied for database
gmsgq_ic_app" even when the target schema (`takgen_app`, `bridge_app`)
already exists, because Postgres checks the database-level privilege for
that statement regardless of whether the schema is already there.

Seven modules currently call `CREATE SCHEMA IF NOT EXISTS` as part of their
idempotent bootstrap (`ensure_table()`/`ensure_tables()`):
`saved_canvases.py`, `saved_dashboards.py`, `dashboard_readiness.py`,
`bridge/sessions.py`, `bridge/questions.py`, `bridge/mappings.py`, and
`pg_bridge_connector/audit.py`. This call had never actually executed
against real DEV2 Postgres before this session — the `rds`-mode path this
app normally runs under uses a database/role where those schemas already
exist and the bootstrap call is a silent no-op. `lambda_bridge` was the
first mode to exercise this code path for real, and it surfaced that the
statement itself, not just its outcome, is disallowed for this role.

Re-granting database-level `CREATE` to `lambda_gxp_gen_ai_svc` was
considered and rejected: it would widen this role's privileges beyond the
single schema it was deliberately scoped to, for a statement (`CREATE
SCHEMA`) that only ever needs to run once, by someone with the right
privileges, not on every request from every app process.

`gxp_gen_ai` is not our schema — it already exists, actively used by another
Takeda product (a chat/thread/agent-recommendation backend, same AWS
account). But `lambda_gxp_gen_ai_svc` already has full read/write/schema-level
`CREATE TABLE` rights on it, and its existing 31 tables have a rich, applied
house style (`ref_`/`txn_` prefixes, `_hist` SCD2 companions, a universal
audit-column block, soft-delete via nullable `_del_dtz`, `_json_obj` naming
for JSON payloads) that our own future tables can follow rather than invent
from scratch. Our `_json_obj` columns are typed `text`, not `jsonb` like the
sibling schema's own — `tools/lambda-db-bridge`'s Lambda handler doesn't
decode a jsonb column's auto-parsed `dict`/`list` correctly, so `jsonb` would
silently corrupt data read back through `lambda_bridge` (see the data-model
doc for detail). Naming stays consistent; only the physical type differs.

A related open question was how to identify the owner of a canvas/session
row. The sibling product's own `emp_id`-named columns
(`gxp_core.txn_bridge_content_user.emp_id`,
`gxp_gen_ai.txn_msg.prompt_emp_id`) are populated with genuine numeric
Takeda employee numbers, sourced from a completely separate `App_auth_token`
/ `AUTHORIZER_SECRET_KEY` service this app does not have (see
`insight-center-dev-gen-ai-serverless`). Our own auth
(`central_reporting_core.auth.AuthenticatedIdentity`) only ever gives an
Entra `subject` (oid), `username` (`preferred_username`/`upn`/`email`
fallback chain), and `display_name` — never a numeric employee number.

## Decision

Never call `CREATE SCHEMA` anywhere in this codebase. Route every new
Central Reporting app-state table into `gxp_gen_ai`, using the same
`gxp_gen_ai`/`gxp_core` house style, verified against the live schema rather
than assumed:

- **Table names**: `txn_canvas(+_hist)`, `txn_dashboard_poc`,
  `txn_dashboard_readiness_run`, `txn_bridge_upload`,
  `txn_bridge_session(+_hist)`, `txn_bridge_context_doc`,
  `txn_bridge_lineage_candidate`, `txn_bridge_mapping(+_hist)`,
  `txn_bridge_question`, `txn_bridge_query_audit` — checked against all 31
  existing `gxp_gen_ai` table names; no collisions. Full column-level DDL is
  in
  [`docs/architecture/gxp-gen-ai-data-model.md`](../architecture/gxp-gen-ai-data-model.md).
  The POC table was renamed from `txn_dashboard` by migration 0004;
  `gxp_gen_ai.txn_dashboard` belongs to Central Reporting (insight-center-dev-central-reporting). The POC never reads or writes it.
- **Ownership identity**: name ownership columns `*_own_user_id`, populated
  from `AuthenticatedIdentity.username` (Entra UPN/email) — **not** `oid`,
  and **not** an `_emp_id`-style column. This was checked against the live
  database, not assumed:
  - `gxp_gen_ai.txn_threads.user_id` / `txn_observation.*_by_user_id` (a
    second, coexisting identity convention already active in this same
    schema, `text` typed) are populated with exactly this shape of value
    today — real rows read back as `sagar-sanjay.gaigawale@takeda.com`,
    `venkatesh.ravi@takeda.com`, and a `"SYSTEM"` sentinel for
    non-interactive/automated writers.
  - Every `_emp_id`-named column with real data (`txn_msg.prompt_emp_id`,
    `gxp_core.txn_bridge_content_user.emp_id`) holds an 8-digit numeric
    Takeda employee number, sourced from the sibling product's separate
    Authorizer service. We have no such number, so naming our column
    `_emp_id` would misdescribe its content.
  - A grep across both schemas for `oid`/`azure`/`entra`/`upn`-named columns
    turned up nothing — there is no existing precedent for storing the Entra
    `oid` anywhere in this database, so we don't either.
  - Type as `character varying`, matching the newest structurally-closest
    sibling tables (`txn_thread`/`txn_item`/`txn_attachment`'s
    `*_own_emp_id` columns are `character varying`, not `bigint`, unlike the
    older `txn_conv`/`txn_msg`) over Style B's plain `text` — functionally
    identical in Postgres, kept for consistency with the schema's majority
    convention.
  - Adopt the `"SYSTEM"` sentinel for rows written by a non-interactive actor
    — directly applicable to `dashboard_readiness`'s scheduler-driven run
    rows, which have no logged-in user.
  - Keep the universal `aud_load_user_id` audit-trail column on every table
    as a **separate**, orthogonal field (every table in both schemas that has
    a real ownership column also has this one, never conflated) — it
    records who/what loaded the row for ETL/audit purposes, not who owns it.
  - `canvas_owner()` (`main.py`) and `_owner()` (`bridge/routes.py`) now
    return `identity.username`, not `identity.subject` (oid), so the stored
    value matches what the column name and the rest of the schema promise.
    The unrelated `x-takgen-user` ChatKit context header (a separate
    persistence layer, not part of this migration) still uses `subject`.
- **History tables**: populated at the application layer on every
  insert/update/soft-delete — not a DB trigger. We have not verified
  `lambda_gxp_gen_ai_svc` has `CREATE TRIGGER` privilege on `gxp_gen_ai`, and
  there's no need to find out: the calling code already knows exactly when a
  row changes.
- **Deletes**: soft-delete via nullable `*_del_dtz`, never `DELETE FROM`, for
  `txn_canvas`, `txn_dashboard_poc`, `txn_bridge_upload`, `txn_bridge_session`,
  and `txn_bridge_context_doc` — matching `gxp_gen_ai`'s existing convention
  (`txn_thread`, `txn_item`, `txn_attachment`). A behavior change from today's
  `delete_canvas`/`delete_session`, which hard-delete. `txn_bridge_mapping`
  and `txn_bridge_lineage_candidate` have no `_del_dtz` column and remain
  hard-deleted on session deletion — `txn_bridge_mapping_hist` permanently
  retains what was confirmed regardless, and a candidate has no standalone
  value once its session is gone, so soft-delete there would add a column
  nothing ever reads.
- **`bridge_query_audit`** moves from its own separate `bridge_app` schema
  into `gxp_gen_ai` alongside everything else — one schema now governs all
  Central Reporting app-state, not two.
- **`emp_id`/Authorizer gap**: explicitly **not** a blocker. If this app ever
  integrates with the sibling product's Authorizer service (or Takeda gets a
  numeric employee directory lookup some other way), a real `*_own_emp_id`
  column can be added later as an additive column, backfilled from
  `*_own_user_id` via a directory lookup. Shipping now on Entra
  `username`/`oid` — already reliably available from `auth.py` on every
  authenticated request — is preferred over blocking this fix on a service
  integration with no committed timeline.

## Consequences

- `/api/canvases` and `/api/bridge/sessions` (previously 500ing under
  `lambda_bridge` from the `CREATE SCHEMA` permission denial) work end to
  end under `lambda_bridge` — verified live against DEV2: full
  create/update/render/soft-delete canvas lifecycle, and full
  upload/session/candidate/mapping/question/delete Source Bridge lifecycle,
  with no database-level `CREATE` ever required for this role.
- All 7 modules identified above had their `ensure_table()`/`ensure_tables()`
  rewritten: under Postgres dialects (`rds`/`lambda_bridge`) they are now a
  no-op (the tables are assumed to pre-exist); SQLite's branch still creates
  its own disposable local tables, using the same column names as the real
  schema so every query is dialect-agnostic. `_hist` companions were added
  for `txn_canvas`, `txn_bridge_session`, `txn_bridge_mapping` and verified
  to append a correctly-versioned SCD2 row (`INSERT`→`UPDATE`→`DELETE`,
  `scd_curr_ind_flg` closing out the prior row) on every write.
- `pg_bridge_connector/scope.py`'s `NON_CONFIGURABLE_EXCLUDED_SCHEMAS` (the
  guardrail that keeps Source Bridge's arbitrary-SQL connector away from this
  platform's own control-plane tables) now also excludes `gxp_gen_ai`
  wholesale, not just our own tables within it — a real gap this migration
  would otherwise have opened, since the schema also holds an unrelated
  product's legitimate business tables that become unreachable through
  Source Bridge as a result. Judged an acceptable trade-off: this module only
  supports schema-level allow/deny, not table-level, and leaking our own
  audit/mapping/session rows is a worse failure mode than a rare, currently
  unobserved lineage target becoming unreachable.
- Existing rows in `takgen_app`/`bridge_app` (real under `rds` mode) still
  need a one-time migration into `gxp_gen_ai`'s new tables, including
  translating each row's `owner_id` (currently an Entra `oid`) into the Entra
  `username` it maps to — this requires either a live Entra lookup per
  distinct oid or, more simply, accepting that historic rows keep their oid
  value in the renamed column until next touched (acceptable: canvases/
  sessions are scoped by owner match on read, and a decode-time fallback can
  treat either shape as the same user if needed). Not yet done — this ADR
  covers the schema/code migration for new writes, not a backfill of
  pre-existing `rds`-mode data.
- The real `rds`-mode (EKS) database role's write grants on `gxp_gen_ai` have
  **not** been verified from this environment — only `lambda_gxp_gen_ai_svc`
  (lambda_bridge-only) was checked. This must be confirmed before the
  migration ships to `rds` mode; if that role lacks the grant, it needs to be
  added by whoever administers that schema (not this team) before rollout.
- `dashboard_readiness.SchedulerSettings.from_environment()`'s auto-enable
  defaults changed from `use_rds()` to `use_postgres_dialect()` — the
  readiness scheduler now auto-starts under `lambda_bridge` too, since its
  table lives in `gxp_gen_ai` (writable there) rather than the old
  `takgen_app`. Its advisory-lock coordination (`_single_runner`) is
  unaffected and correctly remains `use_rds()`-gated for a separate reason
  (lambda_bridge's stateless per-invoke connections can't hold a Postgres
  advisory lock across acquire/release) — it falls back to a local
  `asyncio.Lock`, which is fine since lambda_bridge is a single-process local
  dev workaround, never a real multi-pod deployment.
- Going forward, no module in this codebase may call `CREATE SCHEMA`. Any
  future new app-state table is added to `gxp_gen_ai` following this same
  house style, provisioned via a new file in
  `packages/python/platform-core/migrations/gxp_gen_ai/`.
- Live verification of this migration under `lambda_bridge` surfaced one
  more latent bug, now fixed: `db.py`'s `_LambdaBridgeAsyncConnection.execute()`
  JSON-serializes the whole invoke payload, which fails on a raw Python
  `datetime`/`Decimal` bind parameter (direct psycopg connections accept
  these natively; the Lambda path has never had to before, since
  `dashboard_readiness` never previously ran under `lambda_bridge` — it
  defaulted disabled there). Fixed by a new `_json_safe_param()` coercion
  (ISO string / float) applied to every outgoing parameter, mirroring the
  existing `_json_safe`/`_normalize_value` conventions used on the read side.
