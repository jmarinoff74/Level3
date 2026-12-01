-- 0003_persona_declared_comments.sql
--
-- COMMENT-only migration (no DDL): persona onboarding splits the persona
-- summary blob into a declared/derived envelope, so the 0002 comments that
-- said the summary is "never written directly by a user action" are no
-- longer the whole truth. Keeps psql-visible documentation aligned with
-- the app-level contract in central_reporting_agent/persona.py.
--
-- Idempotent by nature (COMMENT ON overwrites), safe to re-run.

COMMENT ON TABLE gxp_gen_ai.txn_user_persona IS
    'One current row per user: the evolving profile of "what kind of user is this", used to personalize the homepage, ChatKit''s recommended prompts, per-turn agent context, dashboard/chart suggestions, and BYOP source-matching. The summary blob is an envelope: "declared" (written by the onboarding interview / persona API — role, site, team, owned_processes, watchlist with personal thresholds, escalation, working_hours, language, detail_level, risk_tolerance, channels, data_sources), "derived" (recomputed FROM txn_user_interaction_event, never written by a user action; a recompute never touches "declared"), and "onboarding" ({status, source, completed_at}). Mirrors gxp_core.txn_user_pref''s proven "emp_id + one JSON-shaped blob" shape; unlike txn_user_pref this one keeps history (txn_user_persona_hist) since persona drift over time is itself a useful signal.';

COMMENT ON COLUMN gxp_gen_ai.txn_user_persona.persona_summary_json_obj IS
    'The persona envelope: {"declared": {...}, "derived": {"top_schemas": [...], "top_domains": [...], "top_packs": [...], "interaction_count": n, "recent_focus": [...]}, "onboarding": {"status", "source", "completed_at"}}. Legacy rows may still hold the derived keys flat at the top level — the app normalizes on read. Shape is intentionally not fixed by the schema — anything a caller wants to GROUP BY/filter on reliably belongs in txn_user_interaction_event''s real columns instead.';

COMMENT ON COLUMN gxp_gen_ai.txn_user_persona.persona_upd_dtz IS
    'When the persona was last written (declared merge, onboarding marker, or derived recompute) — lets a caller judge staleness before trusting it for personalization.';

COMMENT ON COLUMN gxp_gen_ai.txn_user_interaction_event.event_type_cd IS
    'What kind of interaction this is: "canvas_created", "canvas_updated", "dashboard_created", "dashboard_updated", "chat_query", "byop_ingested", "onboarding_completed", "persona_updated" — the app''s own fixed vocabulary (central_reporting_agent.interaction_events.EVENT_TYPES), not a DB-enforced enum (kept extensible without a migration per new event type).';
