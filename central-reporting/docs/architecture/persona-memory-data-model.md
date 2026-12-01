# Persona/memory data model, chat persistence, and canvas/dashboard normalization

- Lifecycle: Implemented (2026-07-30); write side wired in 2026-07-31; persona
  onboarding + read side wired in 2026-08-01 — see Consequences below
- Migrations:
  `packages/python/platform-core/migrations/gxp_gen_ai/0002_persona_memory_and_normalization.sql`,
  `0003_persona_declared_comments.sql` (COMMENT-only: declared/derived envelope)
- Builds on
  [gxp-gen-ai-data-model.md](gxp-gen-ai-data-model.md)/[ADR-0008](../adr/0008-gxp-gen-ai-app-state-schema.md);
  strategic context in
  [platform-vision-and-roadmap.md](platform-vision-and-roadmap.md)

## Why this exists

Three gaps, found by inspecting the live schema and codebase rather than
assuming:

1. **Chat history is in-memory only.** `central_reporting_agent.store.
   InMemoryStore` is three plain Python dicts — nothing survives a restart.
2. **Canvas/dashboard content is one JSON blob each.** `txn_canvas.
   canvas_sections_json_obj` is the whole section list; `txn_dashboard_poc.
   dashboard_def_json_obj` is the whole widget/filter/mode definition. Adding
   one section means rewriting all of them.
3. **No per-user behavioral memory exists anywhere.** Every `*_own_user_id`
   column is a bare identity key for row scoping; nothing accumulates across
   a user's canvases/dashboards/chat turns/BYOP ingests into something the
   homepage, ChatKit's recommended prompts, or BYOP context could read for
   personalization.

## What already exists elsewhere on this platform (why this design looks the way it does)

Checked live against DEV2 rather than guessed:

- **`gxp_uam.ref_emp_info`** (271k rows) is the canonical employee dimension —
  `emp_id integer` surrogate key, `emp_netw_id` the AD/Entra login (e.g.
  `abc47`). Every real per-user table already on this platform
  (`gxp_core.txn_user_pref`, `txn_bridge_content_user`,
  `txn_bridge_user_preset`, `txn_bridge_app_user`) references its owner via
  `emp_id`, never a denormalized username column alone.
- **`gxp_byox_chat.chat_threads`/`chat_thread_items`/`chat_attachments`** is a
  working ChatKit-shaped store already proven elsewhere on this platform —
  the reference this migration's `txn_chat_thread`/`txn_chat_thread_item`/
  `txn_chat_attachment` mirror.
- **`gxp_core.txn_user_pref`** (`emp_id` + one JSONB preference blob) is the
  platform's own precedent for "one evolving, loosely-structured blob per
  user" — the shape `txn_user_persona` follows.
- **`gxp_gen_ai` is not exclusive to this app.** It already holds substantial,
  clearly-unrelated production data from other apps sharing the schema:
  `txn_conv`/`txn_msg` (15,911/20,148 rows, `emp_id`-keyed), `txn_threads`/
  `txn_items` (473/1,913 rows), `txn_prompt`/`txn_observation`,
  `txn_ingestion_log`. None of this migration's new table names collide with
  any of them, but it means "one persona per employee, shared across every
  app on this schema" is a real, live option, not a hypothetical — flagged
  as an open question below rather than decided unilaterally.

## New tables

All in `gxp_gen_ai`, all following the existing house style (`ref_`/`txn_`
prefix, `character varying` app-generated PKs, the universal audit block,
`COMMENT ON TABLE`/`COMMENT ON COLUMN` on every one — see the migration file
itself, which is the authoritative column-by-column reference; this doc
covers the *why*, not a duplicate of the *what*).

| Table | Purpose | History? |
| --- | --- | --- |
| `txn_canvas_section` | One row per Studio canvas section, replacing the whole-list blob | No — parent's `txn_canvas_hist` snapshot already covers it |
| `txn_dashboard_widget` | One row per Sandbox dashboard widget (real pos/size/kind columns) | No — matches parent's replace-on-save convention |
| `txn_dashboard_filter` | One row per active filter chip (plain key/value, never needed JSON) | No |
| `txn_chat_thread` / `txn_chat_thread_item` / `txn_chat_attachment` | Real ChatKit persistence | No — mirrors `gxp_byox_chat`'s own shape |
| `txn_user_interaction_event` | Append-only fact log of every meaningful interaction | N/A — already immutable |
| `txn_user_persona` (+ `_hist`) | One evolving summary row per user, derived from the event log | Yes — persona drift over time is itself a useful signal |

Plus an additive `emp_id integer` column on every existing owned table
(`txn_canvas`, `txn_dashboard_poc`, `txn_bridge_upload`, `txn_bridge_session`),
resolved from the existing `*_own_user_id` Entra username via
`central_reporting_core.employee_identity.resolve_emp_id` — nullable
everywhere (a dev/test/service account with no HR record just has no
`emp_id`, same as `gxp_core`'s own tables tolerate).

## The jsonb round-trip bug found and fixed along the way

`txn_chat_thread`/`txn_chat_thread_item`/`txn_chat_attachment` are the first
tables on this platform's local-dev Lambda-bridge technique to actually use a
native `jsonb` column (every other `_json_obj` column here stays `text`, per
`gxp-gen-ai-data-model.md`'s existing documented workaround for exactly this
class of bug). Building them surfaced a real one:
`tools/lambda-db-bridge/src/lambda_db_bridge_app/handler.py`'s `_json_safe()`
had no case for a `dict`/`list` (what psycopg2 auto-decodes a jsonb column
to), so it fell through to `str(value)` — a Python repr (`"{'a': 1}"`,
single-quoted), not valid JSON, silently corrupting every jsonb column read
through the bridge. Fixed at the source (pass `dict`/`list` through
unchanged, letting the Lambda runtime's own outer `json.dumps` serialize it
correctly), covered by a new regression test in the handler's own test
suite, and redeployed to `lambda_query_gateway_dev2` — live-verified against
real `txn_chat_thread` rows before and after. This is a strict, additive
correctness fix (nothing before this migration ever exercised a jsonb column
through this bridge), not a behavior change any existing caller could
depend on.

## How the persona pipeline works

The summary blob is an envelope — `declared` (what the user told the
onboarding interview: role, site, team, owned_processes, watchlist with
personal thresholds, escalation, working_hours, language, detail_level,
risk_tolerance, channels, data_sources), `derived` (recomputed from the
event log; a recompute never touches `declared`), and `onboarding`
(`{status, source, completed_at}`). Legacy flat blobs are normalized into
`{"derived": {...}}` on read.

```
onboarding interview (ChatKit "Get Started" assistant, or POST /api/persona/declared)
        │
        ▼
persona.merge_declared(...) / mark_onboarded(...)   — seeds "declared"
        │
user does something (canvas save, dashboard save, chat query, BYOP ingest)
        │
        ▼
interaction_events.record_event(...)          — one append-only fact row,
        │                                        then persona.rederive_after_event
        ▼  (debounced 300s per user, backgrounded under Postgres, never raises)
persona.derive_persona_from_events(owner_id)  — GROUP BY over the fact log,
        │                                        replaces only "derived"
        ▼
persona.update_persona_summary(...)           — upserts txn_user_persona,
                                                 appends txn_user_persona_hist
        │
        ▼
GET /api/persona (homepage chips/nudge, ChatKit start prompts) ·
persona_context.persona_system_line (per-turn agent context) ·
bridge.orchestrator.start_session (BYOP source-map hint)
```

`schema_touched_nm`/`domain_touched_nm`/`pack_used_cd` are real columns on
the event log specifically so "which kind of data/schema does this user
work with" is a `GROUP BY`, never something parsed back out of a blob after
the fact — that was the explicit ask this design is answering.

## Consequences

- **Fully wired in as of 2026-08-01.** `DbChatStore` backs ChatKit;
  `interaction_events.record_event` fires from `saved_canvases`/
  `saved_dashboards`/the chat turn path/`orchestrator.ingest_session` and
  triggers a debounced background `derive_persona_from_events`; the
  onboarding assistant + `/api/persona` routes write `declared`; the
  homepage, ChatKit start prompts, per-turn agent context
  (`persona_context.py`), and BYOP tracing prompt all read the persona,
  degrading gracefully to defaults when none exists.
- **Canvas/dashboard normalization is schema-only so far.** `txn_canvas_section`/
  `txn_dashboard_widget`/`txn_dashboard_filter` exist and are ready, but
  `saved_canvases.py`/`saved_dashboards.py` still read/write the legacy
  whole-blob columns exclusively. A follow-up migration step needs to: (1)
  backfill the new child tables by exploding existing blobs, (2) switch the
  application layer to dual-write during a transition window, (3) drop the
  blob columns only once nothing reads them — the same pattern ADR-0008
  itself used for the `takgen_app`/`bridge_app` → `gxp_gen_ai` move.
- **Open question, not decided here: app-scoped or platform-wide persona?**
  `gxp_gen_ai` already hosts other apps' chat/conversation tables
  (`txn_conv`/`txn_msg`, `txn_threads`/`txn_items`) sharing the same
  `emp_id` identity concept this migration adopns. `txn_user_persona` is
  keyed by `own_user_id` (this app's identity column) with `emp_id` resolved
  alongside it — deliberately compatible with a future "one persona per
  employee, shared across every GenAI app on this schema" design, without
  presuming that's wanted. Flagging it, not deciding it.
- **`emp_id` resolution is best-effort, not a hard requirement.** Every
  storage of it is nullable; nothing in this design requires a real HR
  record to function — a dev/test/service account degrades gracefully to
  "no employee-directory enrichment available", never a write failure.
