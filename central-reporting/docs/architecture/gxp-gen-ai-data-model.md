# `gxp_gen_ai` app-state data model

- Lifecycle: Implemented (2026-07-21) — see
  [ADR-0008](../adr/0008-gxp-gen-ai-app-state-schema.md) for the decision

This document specifies the column-level design for the ten tables Central
Reporting writes into the existing `gxp_gen_ai` Postgres schema, replacing
the former `takgen_app`/`bridge_app` tables (which required `CREATE SCHEMA`, a
privilege the local-dev Lambda-bridge technique's read-only DB role does not
have — see ADR-0008). It also
walks through what actually happens, table by table, in three concrete
scenarios: a user's first app load, saving a canvas, and a full Source Bridge
session lifecycle.

Scope note: this document covers the `rds` (real Postgres) shape only —
including a developer machine using the local-dev Lambda-bridge technique
(see CLAUDE.md / AGENTS.md), which is the same real Postgres underneath.
SQLite remains an explicit, disposable, per-developer fallback (see
`docs/reference-data.md`) with its own simple `CREATE TABLE IF NOT EXISTS`
DDL, using the same column names as the real schema so every query is
dialect-agnostic — unchanged by this migration.

Two corrections from the original design, found during implementation and
verified live against DEV2 before shipping:

- **`_json_obj` columns are `text`, not `jsonb`** — despite matching
  `gxp_gen_ai`'s own naming convention, native `jsonb` broke under the
  local-dev Lambda-bridge technique specifically: `tools/lambda-db-bridge`'s
  `handler._json_safe()` had no case for a `dict`/`list` (which is what
  psycopg2 auto-decodes a jsonb column to), so it fell through to `str()`
  and returned a Python-repr string (single-quoted) instead of valid JSON —
  since fixed at the source (see `persona-memory-data-model.md`). At the
  time these ten tables were designed, rather than patch the Lambda handler
  and add dual-shape (dict-or-string) parsing to every module, these columns
  stayed `text` with the existing, already-proven `json.dumps`/`json.loads`
  pattern this codebase already uses everywhere. The `_json_obj` naming is
  kept for house-style consistency; only the physical type differs from the
  sibling schema's own jsonb columns.
- **`txn_bridge_lineage_candidate` and `txn_bridge_mapping` have no
  `_del_dtz` column** and are hard-deleted when their session is deleted
  (`txn_bridge_mapping_hist` permanently retains what was confirmed
  regardless). Candidates are ephemeral per-session working data with no
  standalone value once the session is gone; mappings' current-state row
  disappearing while the audit trail survives is the correct trade-off, not
  an oversight.

## House style, inherited from `gxp_gen_ai`/`gxp_core`

Verified against the live schema (`lambda_query_gateway_dev2`), not assumed:

| Convention | Rule | Example already in `gxp_gen_ai` |
| --- | --- | --- |
| Table prefix | `txn_` for mutable/event tables, `ref_` for reference/lookup tables | `txn_thread`, `ref_agent` |
| Primary key | App-generated `character varying`, not a native `uuid`/serial, for high-traffic tables | `txn_thread.thread_id`, `txn_item.item_id` |
| Ownership column | `<entity>_own_user_id`, `character varying`, populated with the owning user's identity | pattern established by `txn_thread.thread_own_emp_id` (this ADR renames the suffix — see below) |
| JSON payload | `<name>_json_obj`, `NOT NULL DEFAULT '{}'`/`'[]'` | `txn_item.item_data_json_obj` |
| Boolean | `<name>_flg` | `txn_thread_hist.scd_curr_ind_flg` |
| Soft delete | Nullable `<entity>_del_dtz`, never `DELETE FROM` | `txn_thread.thread_del_dtz` |
| History companion | `<table>_hist` — same business columns plus `rec_ver_num`, `rec_eff_start_dtz`, `rec_eff_end_dtz`, `scd_curr_ind_flg`, `actv_type_cd` | `txn_thread_hist` |
| Universal audit block | `aud_load_dtz`, `aud_upd_dtz`, `aud_load_user_id`, `aud_src_sys_id`, `aud_batch_load_key`, `aud_file_nm` | present on every table in both schemas |

**Ownership identity — the one deliberate departure from a literal copy of
`txn_thread`'s naming.** `gxp_gen_ai` already has two coexisting identity
conventions, checked by reading actual row data, not just column names:

- `*_emp_id` (`txn_msg.prompt_emp_id`, `gxp_core.*.emp_id`) — real 8-digit
  Takeda employee numbers (`50373036`, `50277574`, ...), sourced from a
  separate Authorizer service this app doesn't have.
- `*_user_id` / `*_by_user_id` (`txn_threads.user_id`,
  `txn_observation.validation_by_user_id`) — Takeda UPN/email strings
  (`venkatesh.ravi@takeda.com`) and a `"SYSTEM"` sentinel for automated
  writers.

Our own auth (`central_reporting_core.auth.AuthenticatedIdentity`) gives
`subject` (Entra `oid`), `username` (`preferred_username`/`upn`/`email`
fallback), and `display_name` — never a numeric employee number. So every new
ownership column here is named `*_own_user_id` and populated from
`AuthenticatedIdentity.username`, matching the second, already-populated
convention — typed `character varying` (matching the newest sibling tables'
choice over that convention's plain `text`). `aud_load_user_id` remains a
separate, orthogonal ETL/audit column on every table, never reused as the
ownership field — exactly as `gxp_gen_ai` already does throughout.

History tables are populated at the application layer (an explicit insert
into the `_hist` table alongside every insert/update/soft-delete to the base
table), not by a DB trigger — `lambda_gxp_gen_ai_svc`'s `CREATE TRIGGER`
privilege on `gxp_gen_ai` has not been verified, and the calling code already
knows exactly when a row changes.

## Tables

### `txn_canvas` (+ `txn_canvas_hist`)

Replaces `takgen_app.saved_canvas`. A Studio canvas's persisted state: the
agent-authored section specs and the small `report_params` dict (from/till
date + enterprise filters) — never the rendered widget tree, which is always
rebuilt live (see `canvas_builder.build_canvas`).

| Column | Type | Notes |
| --- | --- | --- |
| `canvas_id` | `character varying` PK | unchanged value shape (`"can_" + uuid4().hex[:18]`) |
| `canvas_own_user_id` | `character varying NOT NULL` | was `owner_id` (oid) → Entra `username` |
| `canvas_title_nm` | `character varying NOT NULL DEFAULT ''` | was `title` |
| `canvas_sections_json_obj` | `text NOT NULL DEFAULT '[]'` | was `sections_json` |
| `canvas_report_params_json_obj` | `text NOT NULL DEFAULT '{}'` | was nested in `metadata_json` |
| `thread_id` | `character varying` NULL | unchanged — ChatKit thread link |
| `canvas_crt_dtz` | `timestamptz NOT NULL DEFAULT now()` | was `created_at` |
| `canvas_upd_dtz` | `timestamptz NOT NULL DEFAULT now()` | was `updated_at` |
| `canvas_last_opened_dtz` | `timestamptz` NULL | was `last_opened_at` |
| `canvas_del_dtz` | `timestamptz` NULL | **new** — soft delete replaces today's hard `DELETE` |
| `aud_load_dtz`, `aud_upd_dtz`, `aud_load_user_id`, `aud_src_sys_id`, `aud_batch_load_key`, `aud_file_nm` | — | universal audit block; `aud_src_sys_id` defaults `'CENTRAL_REPORTING'`, `aud_batch_load_key`/`aud_file_nm` default `'ONLINE'` |

`txn_canvas_hist`: same business columns + `rec_ver_num`, `rec_eff_start_dtz`,
`rec_eff_end_dtz`, `scd_curr_ind_flg`, `actv_type_cd` (`'INSERT'`/`'UPDATE'`/
`'DELETE'`). A row is appended here on every `create_canvas`/`update_canvas`/
soft-delete — an audit trail of every title/section/report-param change,
which `takgen_app.saved_canvas` had no way to answer before.

### `txn_dashboard_poc`

`gxp_gen_ai.txn_dashboard` belongs to Central Reporting (insight-center-dev-central-reporting). The POC never reads or writes it.

Replaces `takgen_app.saved_dashboard`. No `_hist` companion — a Sandbox
dashboard's full definition (widgets, filters, mode, watch config) is
replaced wholesale on every save; the value of a change history here is low
relative to canvas/session/mapping, which is why those three get one and
this doesn't.

| Column | Type | Notes |
| --- | --- | --- |
| `dashboard_id` | `character varying` PK | unchanged value shape (`"dash_" + uuid4().hex[:18]`) |
| `dashboard_own_user_id` | `character varying NOT NULL` | was `owner_id` |
| `dashboard_title_nm` | `character varying NOT NULL` | was `title` |
| `dashboard_subtitle_nm` | `character varying` NULL | was `subtitle` |
| `dashboard_def_json_obj` | `text NOT NULL` | was `dashboard_json` — widgets/filters/mode/watch |
| `dashboard_crt_dtz` / `dashboard_upd_dtz` / `dashboard_last_opened_dtz` | `timestamptz` | was `created_at`/`updated_at`/`last_opened_at` |
| `dashboard_del_dtz` | `timestamptz` NULL | **new** — soft delete |
| audit block | — | same as `txn_canvas` |

### `txn_dashboard_readiness_run`

Replaces `takgen_app.dashboard_readiness_run`. A shared, cluster-wide record
(no owner — see `dashboard_readiness.py`'s "coordinate across pods" design);
`aud_load_user_id` on this table is populated `'SYSTEM'`, matching
`gxp_gen_ai`'s own sentinel convention exactly, since no interactive user is
ever attached to a scheduler run.

| Column | Type | Notes |
| --- | --- | --- |
| `run_id` | `character varying` PK | unchanged (`"dr_" + uuid4().hex[:18]`) |
| `run_dt` | `date NOT NULL UNIQUE` | was `run_date` (text ISO string) — native `date` now that this schema is Postgres-only |
| `run_status_cd` | `character varying NOT NULL` | `'running'`/`'ready'`/`'attention'`/`'error'` |
| `run_started_dtz` | `timestamptz NOT NULL` | was `started_at` |
| `run_finished_dtz` | `timestamptz` NULL | was `finished_at` |
| `run_result_json_obj` | `text NOT NULL DEFAULT '{}'` | was `result_json` |
| `run_error_tx` | `text` NULL | was `error_text` |
| audit block | — | `aud_load_user_id = 'SYSTEM'` |

### `txn_bridge_upload`

Replaces `takgen_app.bridge_upload`. The raw `.pbix`/`.dax` file a user
uploaded to start a Source Bridge session.

| Column | Type | Notes |
| --- | --- | --- |
| `upload_id` | `character varying` PK | unchanged value shape |
| `upload_own_user_id` | `character varying NOT NULL` | was `owner_id` |
| `upload_orig_file_nm` | `character varying NOT NULL` | was `original_filename` |
| `upload_file_type_cd` | `character varying NOT NULL` | was `file_kind` |
| `upload_stg_obj_key_cd` | `character varying NOT NULL` | was `storage_path` — renamed to match `txn_attachment.attach_stg_obj_key_cd` |
| `upload_sha256_cd` | `character varying NOT NULL` | was `sha256` |
| `upload_size_byte_qty` | `bigint NOT NULL` | was `size_bytes` |
| `upload_crt_dtz` | `timestamptz NOT NULL DEFAULT now()` | was `uploaded_at` |
| `upload_del_dtz` | `timestamptz` NULL | **new** — today's `delete_session` hard-deletes an orphaned upload; becomes soft-delete |
| audit block | — | |

### `txn_bridge_session` (+ `txn_bridge_session_hist`)

Replaces `takgen_app.bridge_session`. The Source Bridge ingestion
session — status, the Claude Agent SDK session id, and free-form state.

| Column | Type | Notes |
| --- | --- | --- |
| `session_id` | `character varying` PK | unchanged (`"sess_" + uuid4().hex[:20]`) |
| `session_own_user_id` | `character varying NOT NULL` | was `owner_id` |
| `upload_id` | `character varying NOT NULL` | FK to `txn_bridge_upload.upload_id` |
| `session_status_cd` | `character varying NOT NULL` | `sessions.STATUSES` (`uploaded`, `extracting`, `tracing`, `awaiting_human`, `resolved`, `ingesting`, `ingested`, `failed`, `cancelled`) |
| `session_claude_session_id` | `character varying` NULL | was `claude_session_id` |
| `session_state_json_obj` | `text NOT NULL DEFAULT '{}'` | was `state_json` |
| `session_error_tx` | `text` NULL | was `error_text` |
| `session_crt_dtz` / `session_upd_dtz` | `timestamptz` | was `created_at`/`updated_at` |
| `session_del_dtz` | `timestamptz` NULL | **new** — soft delete |
| audit block | — | |

`txn_bridge_session_hist`: a row appended on every status transition — a
session moves through up to nine statuses over its life, and knowing exactly
when each transition happened (not just the current status) is genuinely
useful audit trail, unlike `txn_dashboard_poc`'s wholesale replace-on-save shape.

### `txn_bridge_context_doc`

Replaces `takgen_app.bridge_context_doc`. A supplementary document (or typed
note) attached to a session — see ADR-0007. No `_hist`: rows are append-only
(created once, only ever soft-deleted, never edited).

| Column | Type | Notes |
| --- | --- | --- |
| `doc_id` | `character varying` PK | unchanged (`"cdoc_" + uuid4().hex[:20]`) |
| `session_id` | `character varying NOT NULL` | FK to `txn_bridge_session.session_id` |
| `doc_own_user_id` | `character varying NOT NULL` | was `owner_id` |
| `doc_orig_file_nm` | `character varying NOT NULL` | was `original_filename` (or `"Note N"` for typed notes) |
| `doc_file_type_cd` | `character varying NOT NULL` | was `file_kind` (includes `'note'`) |
| `doc_stg_obj_key_cd` | `character varying` NULL | was `storage_path` (empty for typed notes) |
| `doc_extracted_tx` | `text` NULL | was `extracted_text` |
| `doc_extraction_err_tx` | `text` NULL | was `extraction_error` |
| `doc_crt_dtz` | `timestamptz NOT NULL DEFAULT now()` | was `created_at` |
| `doc_del_dtz` | `timestamptz` NULL | **new** — soft delete |
| audit block | — | |

### `txn_bridge_lineage_candidate`

Replaces `takgen_app.bridge_lineage_candidate`. Ranked lineage guesses the
agent proposes per field/measure; no owner column (belongs to the session,
agent-authored) and no `_hist` (its own `candidate_status_cd` transition —
`proposed`→`confirmed`/`rejected` — is the full lifecycle; the confirming
mapping row in `txn_bridge_mapping` is the durable record of what was
decided).

| Column | Type | Notes |
| --- | --- | --- |
| `candidate_id` | `character varying` PK | unchanged (`"cand_" + uuid4().hex[:20]`) |
| `session_id` | `character varying NOT NULL` | |
| `field_id` | `character varying NOT NULL` | |
| `measure_nm` | `character varying NOT NULL DEFAULT ''` | empty string = table-level row (NULL can't be used in the uniqueness key — see `mappings._measure_key`) |
| `candidate_dax_expr_tx` | `text` NULL | was `dax_expression` |
| `candidate_rank_num` | `integer NOT NULL DEFAULT 0` | was `candidate_rank` |
| `candidate_src_type_cd` | `character varying NOT NULL` | was `source_kind` |
| `candidate_schema_nm` / `candidate_table_nm` / `candidate_column_nm` | `character varying` NULL | was `schema_name`/`table_name`/`column_name` |
| `candidate_confidence_pct` | `double precision` NULL | was `confidence` |
| `candidate_evidence_json_obj` | `text NOT NULL DEFAULT '{}'` | was `evidence_json` |
| `candidate_status_cd` | `character varying NOT NULL DEFAULT 'proposed'` | was `status` |
| `candidate_crt_dtz` | `timestamptz NOT NULL DEFAULT now()` | was `created_at` |
| audit block | — | |

### `txn_bridge_mapping` (+ `txn_bridge_mapping_hist`)

Replaces `takgen_app.bridge_mapping`. The human-confirmed source of truth
`canvas.widget_mapper` reads from.

| Column | Type | Notes |
| --- | --- | --- |
| `mapping_id` | `character varying` PK | unchanged (`"map_" + uuid4().hex[:20]`) |
| `session_id` | `character varying NOT NULL` | |
| `field_id` | `character varying NOT NULL` | |
| `measure_nm` | `character varying NOT NULL DEFAULT ''` | |
| `mapping_resolved_schema_nm` | `character varying NOT NULL` | was `resolved_schema` |
| `mapping_resolved_table_nm` | `character varying NOT NULL` | was `resolved_table` |
| `mapping_resolved_column_nm` | `character varying` NULL | was `resolved_column` |
| `mapping_sql_expr_tx` | `text` NULL | was `sql_expression` |
| `candidate_id` | `character varying` NULL | |
| `mapping_confirmed_by_user_id` | `character varying NOT NULL` | was `confirmed_by` — already an identity column in disguise; renamed to match convention. Matches `gxp_gen_ai.txn_observation`'s own `primary_corrected_by_user_id`/`validation_by_user_id` precedent for correction/confirmation-tracking columns |
| `mapping_notes_tx` | `text` NULL | was `notes` |
| `mapping_confirmed_dtz` | `timestamptz NOT NULL DEFAULT now()` | was `confirmed_at` |
| — | `UNIQUE (session_id, field_id, measure_nm)` | unchanged constraint shape |
| audit block | — | |

`txn_bridge_mapping_hist`: every re-confirmation (a human changing their mind
about a field's source table, or re-approving a measure's SQL) appends a row
— directly mirrors why `gxp_gen_ai.txn_observation` itself tracks
`primary_corrected_by_user_id` separately from `secondary_corrected_by_user_id`:
corrections to a resolved value are worth keeping a trail of, not just the
latest state.

### `txn_bridge_question`

Replaces `takgen_app.bridge_question`. The agent's free-text questions to the
human. No owner column (belongs to the session) and no `_hist` (a question is
asked once, answered once, terminal).

| Column | Type | Notes |
| --- | --- | --- |
| `question_id` | `character varying` PK | unchanged (`"q_" + uuid4().hex[:20]`) |
| `session_id` | `character varying NOT NULL` | |
| `field_id` | `character varying NOT NULL` | |
| `question_tx` | `text NOT NULL` | was `question` |
| `question_status_cd` | `character varying NOT NULL DEFAULT 'open'` | was `status` |
| `question_answer_tx` | `text` NULL | was `answer` |
| `question_asked_dtz` | `timestamptz NOT NULL DEFAULT now()` | was `asked_at` |
| `question_answered_dtz` | `timestamptz` NULL | was `answered_at` |
| audit block | — | |

### `txn_bridge_query_audit`

Replaces `bridge_app.bridge_query_audit` — note this one moves **schemas**
(`bridge_app` → `gxp_gen_ai`), not just naming, consolidating all Central
Reporting app-state into one schema. The audit trail for every arbitrary-SQL
execution through `pg_bridge_connector` (ADR-0004).

| Column | Type | Notes |
| --- | --- | --- |
| `audit_id` | `character varying` PK | unchanged (`"bqa_" + uuid4().hex[:20]`) |
| `session_id` | `character varying NOT NULL` | |
| `audit_sql_hash_cd` | `character varying NOT NULL` | was `sql_hash` |
| `audit_sql_tx` | `text NOT NULL` | was `sql_text` |
| `audit_row_qty` | `integer NOT NULL` | was `row_count` |
| `audit_truncated_flg` | `boolean NOT NULL` | was `truncated` |
| `audit_duration_ms_qty` | `double precision NOT NULL` | was `duration_ms` |
| `audit_ok_flg` | `boolean NOT NULL` | was `ok` |
| `audit_error_tx` | `text` NULL | was `error_text` |
| `audit_executed_dtz` | `timestamptz NOT NULL DEFAULT now()` | was `executed_at` |
| audit block | — | |

## Scenario walkthroughs

### First app load

A user opens the app for the first time. The frontend completes an Entra
redirect login via MSAL and calls an authenticated route (e.g.
`GET /api/canvases`). `EntraTokenValidator` validates the access token and
returns an `AuthenticatedIdentity` with `subject` (oid) and `username`
(their `@takeda.com` UPN). The route calls `canvas_owner(request)`, now
returning `identity.username` instead of `identity.subject`.
`saved_canvases.list_canvases(owner_id=identity.username)` runs
`SELECT ... FROM gxp_gen_ai.txn_canvas WHERE canvas_own_user_id = ? AND
canvas_del_dtz IS NULL` — an empty list, since this user has never saved a
canvas. No `CREATE SCHEMA`/`CREATE TABLE` calls happen on this path in
steady state; `ensure_table()` still runs its idempotent `CREATE TABLE IF NOT
EXISTS`, which is a no-op once the table exists (created ahead of time as
part of the migration, not lazily on a random user's first request — see
Consequences in ADR-0008).

### Saving a canvas

The user asks the ChatKit agent something that produces a canvas, then clicks
save with a title. `POST /api/canvases` calls
`saved_canvases.create_canvas(owner_id=identity.username, title=..., sections=[...])`.
This inserts one row into `txn_canvas` (`canvas_own_user_id =
identity.username`, `canvas_report_params_json_obj = '{}'`) and one
corresponding row into `txn_canvas_hist` (`actv_type_cd = 'INSERT'`,
`rec_ver_num = 1`, `scd_curr_ind_flg = true`). The user then opens the
report-generator popover and sets a from/till date range — `PATCH
/api/canvases/{id}` calls `update_canvas(report_params={...})`, which updates
`txn_canvas.canvas_report_params_json_obj` and `canvas_upd_dtz`, closes out
the prior `txn_canvas_hist` row (`rec_eff_end_dtz = now()`,
`scd_curr_ind_flg = false`), and inserts a new current one
(`actv_type_cd = 'UPDATE'`, `rec_ver_num = 2`). Every subsequent render
(`GET /api/canvases/{id}/render`) reads the persisted `report_params` and
calls `build_canvas` live — no widget tree is ever stored.

### Source Bridge session lifecycle

A user uploads `Pred Overview.pbix`. `POST /api/bridge/uploads` calls
`sessions.create_upload` — one row into `txn_bridge_upload`
(`upload_own_user_id = identity.username`). Calling `create_session` inserts
`txn_bridge_session` (`session_status_cd = 'uploaded'`) plus a matching
`txn_bridge_session_hist` row. As `bridge/orchestrator.py` drives the Claude
Agent SDK session through extraction and tracing, `update_session` transitions
`session_status_cd` through `extracting` → `tracing`, each transition
appending a new `txn_bridge_session_hist` row. When the agent proposes lineage
guesses for an ambiguous field, `mappings.create_candidates` inserts ranked
rows into `txn_bridge_lineage_candidate`; when it has no guess at all,
`questions.ask` inserts a `txn_bridge_question` row instead, and the session
status becomes `awaiting_human`. The user answers the question or picks a
candidate; `mappings.resolve_field` inserts the confirmed row into
`txn_bridge_mapping` (`mapping_confirmed_by_user_id = identity.username`)
plus a `txn_bridge_mapping_hist` row, and marks the chosen candidate
`confirmed`/others `rejected` in `txn_bridge_lineage_candidate`. Once every
field resolves, status becomes `resolved`, then `ingesting` while
`canvas.widget_mapper` reads the confirmed `txn_bridge_mapping` rows to build
the live-SQL widget tree, then `ingested` — terminal. If the user deletes the
session afterward: `txn_bridge_session` and its `txn_bridge_context_doc` rows
are soft-deleted (`*_del_dtz` set); `txn_bridge_mapping` and
`txn_bridge_lineage_candidate` rows are hard-deleted (no `_del_dtz` column on
either — `txn_bridge_mapping_hist` permanently retains what was confirmed
regardless, and a candidate has no standalone value once its session is
gone). The underlying upload file is only deleted from disk once no other
session references it — same logic as today's `delete_session`, just
non-destructive at the session/context-doc row level.

## Migration consequences not covered above

See ADR-0008's Consequences section for the full list (existing-row
migration, the unverified `rds`-mode write grant, SQLite being out of scope).
