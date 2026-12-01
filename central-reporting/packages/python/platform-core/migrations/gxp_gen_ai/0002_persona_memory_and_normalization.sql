-- Real chat persistence, normalized canvas/dashboard child tables, employee
-- identity resolution, and a per-user persona/memory layer in gxp_gen_ai.
--
-- See docs/adr/0008-gxp-gen-ai-app-state-schema.md and
-- docs/architecture/gxp-gen-ai-data-model.md for the design rationale, and
-- docs/architecture/persona-memory-data-model.md for this migration's own
-- rationale (why emp_id, why chat_thread mirrors gxp_byox_chat, why the
-- interaction-event/persona split).
--
-- Run once per Postgres environment (DEV2, SIT, UAT, PROD) by someone with
-- schema-level CREATE on gxp_gen_ai. Application code never creates these
-- tables itself under the rds/lambda_bridge dialects.
--
-- Idempotent: safe to re-run against an environment that already has these
-- tables/columns (every statement is IF NOT EXISTS; COMMENT ON is always
-- safe to repeat, it just overwrites the description).
--
-- Every COMMENT below is written to be readable from a plain \d+ / psql
-- describe or information_schema.columns.column_comment lookup, without
-- needing this file open — assume that's the only context the reader has.

-- ---------------------------------------------------------------------
-- emp_id: additive identity resolution on every existing owned table.
-- Resolved from the Entra username (the existing *_own_user_id columns)
-- against gxp_uam.ref_emp_info.emp_netw_id at write time — see
-- central_reporting_core.employee_identity.resolve_emp_id. Nullable: a
-- dev/test/service account with no HR record simply has no emp_id, same
-- as gxp_core's own txn_bridge_content_user etc. tolerate for such users.
-- ---------------------------------------------------------------------
ALTER TABLE gxp_gen_ai.txn_canvas ADD COLUMN IF NOT EXISTS emp_id integer;
ALTER TABLE gxp_gen_ai.txn_canvas_hist ADD COLUMN IF NOT EXISTS emp_id integer;
ALTER TABLE gxp_gen_ai.txn_dashboard_poc ADD COLUMN IF NOT EXISTS emp_id integer;
ALTER TABLE gxp_gen_ai.txn_bridge_upload ADD COLUMN IF NOT EXISTS emp_id integer;
ALTER TABLE gxp_gen_ai.txn_bridge_session ADD COLUMN IF NOT EXISTS emp_id integer;
ALTER TABLE gxp_gen_ai.txn_bridge_session_hist ADD COLUMN IF NOT EXISTS emp_id integer;

CREATE INDEX IF NOT EXISTS ix_txn_canvas_emp_id ON gxp_gen_ai.txn_canvas (emp_id);
CREATE INDEX IF NOT EXISTS ix_txn_dashboard_poc_emp_id ON gxp_gen_ai.txn_dashboard_poc (emp_id);

COMMENT ON COLUMN gxp_gen_ai.txn_canvas.emp_id IS
    'Resolved employee identity — FK-by-convention (no enforced FK: this schema does not own gxp_uam) onto gxp_uam.ref_emp_info.emp_id, resolved from canvas_own_user_id via emp_netw_id. NULL for a dev/test/service account with no HR record; the username column remains the source of truth for row ownership/scoping.';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_poc.emp_id IS
    'Resolved employee identity — see txn_canvas.emp_id for the resolution path and nullability rationale.';
COMMENT ON COLUMN gxp_gen_ai.txn_bridge_upload.emp_id IS
    'Resolved employee identity — see txn_canvas.emp_id for the resolution path and nullability rationale.';
COMMENT ON COLUMN gxp_gen_ai.txn_bridge_session.emp_id IS
    'Resolved employee identity — see txn_canvas.emp_id for the resolution path and nullability rationale.';

-- ---------------------------------------------------------------------
-- txn_canvas_section: one row per section instead of one JSON blob for the
-- whole canvas. txn_canvas/txn_canvas_hist keep tracking title/thread/report
-- params (and, transitionally, the legacy whole-list blob); this table lets
-- an individual section be added/reordered/removed without rewriting every
-- other section, and its own audit columns without duplicating a per-
-- section _hist (txn_canvas_hist's whole-canvas snapshot is the audit trail
-- for section-list changes; a second layer of history at the row level
-- would just double-book the same fact).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_canvas_section (
    section_id character varying PRIMARY KEY,
    canvas_id character varying NOT NULL,
    section_seq_num integer NOT NULL,
    section_type_cd character varying NOT NULL,
    section_title_nm character varying,
    section_spec_json_obj text NOT NULL DEFAULT '{}',
    section_crt_dtz timestamptz NOT NULL DEFAULT now(),
    section_upd_dtz timestamptz NOT NULL DEFAULT now(),
    section_del_dtz timestamptz,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_canvas_section_canvas_id ON gxp_gen_ai.txn_canvas_section (canvas_id, section_seq_num);

COMMENT ON TABLE gxp_gen_ai.txn_canvas_section IS
    'One row per Studio canvas section (a chart/table/card/note the agent added to a canvas), children of txn_canvas.canvas_id. Normalizes what used to be one JSON array in txn_canvas.canvas_sections_json_obj so a single section can be added/reordered/deleted without rewriting the whole list. No _hist companion: txn_canvas_hist''s whole-canvas snapshot already is the audit trail for section-list changes.';
COMMENT ON COLUMN gxp_gen_ai.txn_canvas_section.section_id IS 'Surrogate key, app-generated (e.g. "sec_" + random hex), not derived from any business key.';
COMMENT ON COLUMN gxp_gen_ai.txn_canvas_section.canvas_id IS 'Parent canvas — FK-by-convention onto txn_canvas.canvas_id (no enforced FK; deletes are handled at the application layer via section_del_dtz, not ON DELETE CASCADE).';
COMMENT ON COLUMN gxp_gen_ai.txn_canvas_section.section_seq_num IS 'Display order within the canvas, 0-based. Reordering a canvas rewrites this column on the affected rows, not the whole section list.';
COMMENT ON COLUMN gxp_gen_ai.txn_canvas_section.section_type_cd IS 'What kind of section this is (e.g. "chart", "table", "card", "note") — mirrors the widget "kind" vocabulary used elsewhere in this app (see canvas_builder.py).';
COMMENT ON COLUMN gxp_gen_ai.txn_canvas_section.section_title_nm IS 'Human-facing title shown above the section; NULL means the renderer falls back to a default derived from the spec (e.g. the metric name).';
COMMENT ON COLUMN gxp_gen_ai.txn_canvas_section.section_spec_json_obj IS 'The section''s own chart/table/card spec (bindings, chart type, pack id, filters) as JSON text. Deliberately still one blob per SECTION (not per canvas) because a section''s shape genuinely varies by section_type_cd — a card has almost none of a chart''s fields — unlike the canvas-level list this table replaces.';
COMMENT ON COLUMN gxp_gen_ai.txn_canvas_section.section_del_dtz IS 'Soft-delete timestamp; NULL means the section is live. A deleted section''s row is kept (not hard-deleted) so canvas_seq_num history and any future undo stay possible.';

-- ---------------------------------------------------------------------
-- txn_dashboard_widget / txn_dashboard_filter: normalized children of
-- txn_dashboard_poc, same "no _hist" rationale as the parent (replace-on-save,
-- not an audited entity) — position/size/kind are real columns since
-- they're genuinely scalar and queried/sorted on; only each widget's
-- kind-specific remainder stays JSON (a chart's bindings vary by kind, a
-- card's don't have most of a chart's fields at all).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_dashboard_widget (
    widget_id character varying PRIMARY KEY,
    dashboard_id character varying NOT NULL,
    widget_kind_cd character varying NOT NULL,
    widget_title_nm character varying,
    widget_pos_x_num integer NOT NULL DEFAULT 0,
    widget_pos_y_num integer NOT NULL DEFAULT 0,
    widget_w_num integer NOT NULL DEFAULT 1,
    widget_h_num integer NOT NULL DEFAULT 1,
    widget_def_json_obj text NOT NULL DEFAULT '{}',
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_dashboard_widget_dashboard_id ON gxp_gen_ai.txn_dashboard_widget (dashboard_id);

COMMENT ON TABLE gxp_gen_ai.txn_dashboard_widget IS
    'One row per Sandbox dashboard widget, children of txn_dashboard_poc.dashboard_id. Normalizes what used to live inside one JSON blob in txn_dashboard_poc.dashboard_def_json_obj. No _hist, matching the parent table''s own "replace-on-save, not an audited entity" convention.';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_widget.widget_id IS 'Surrogate key, app-generated, not derived from any business key.';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_widget.dashboard_id IS 'Parent dashboard — FK-by-convention onto txn_dashboard_poc.dashboard_id (no enforced FK).';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_widget.widget_kind_cd IS 'Widget kind (e.g. "bridgeChart", "bridgeTable", "bridgeCard", "bridgeMatrix", "dbxChart" — see WidgetRenderer.tsx''s kind switch on the frontend).';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_widget.widget_pos_x_num IS 'Grid column position (0-based). Real column, not JSON, because layout position is genuinely scalar and gets sorted/compared on (auto-arrange, collision detection).';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_widget.widget_pos_y_num IS 'Grid row position (0-based). See widget_pos_x_num.';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_widget.widget_w_num IS 'Grid width in columns.';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_widget.widget_h_num IS 'Grid height in rows.';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_widget.widget_def_json_obj IS 'The widget''s kind-specific remainder as JSON text (bindings, chart options, pack id, columns) — everything that genuinely varies by widget_kind_cd and isn''t one of the real columns above.';

CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_dashboard_filter (
    dashboard_id character varying NOT NULL,
    filter_key_cd character varying NOT NULL,
    filter_val_tx character varying NOT NULL,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE',
    PRIMARY KEY (dashboard_id, filter_key_cd)
);

COMMENT ON TABLE gxp_gen_ai.txn_dashboard_filter IS
    'One row per active dashboard-level filter chip (e.g. brand=X, site=Y), children of txn_dashboard_poc.dashboard_id. A plain key/value pair never warranted JSON at all — this replaces the "filters" object that used to live inside txn_dashboard_poc.dashboard_def_json_obj.';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_filter.filter_key_cd IS 'Which filter slot this is (e.g. "brand", "site", "period", "dateStart") — the dashboard''s own filter vocabulary, see sandbox-store.ts''s DashboardFilters shape.';
COMMENT ON COLUMN gxp_gen_ai.txn_dashboard_filter.filter_val_tx IS 'The selected value for that slot, as text regardless of the filter''s logical type (dates included) — parsed back to its real type by the application layer, same as every other *_tx column on this platform.';

-- ---------------------------------------------------------------------
-- txn_chat_thread / txn_chat_thread_item / txn_chat_attachment: real
-- ChatKit persistence, replacing store.py's in-memory dicts. Column shape
-- mirrors the platform's own existing gxp_byox_chat.chat_threads/
-- chat_thread_items/chat_attachments (a working reference already proven
-- for this exact ChatKit Store contract) inside gxp_gen_ai per this app's
-- own ADR-0008 schema ownership, rather than writing into another app's
-- schema. ``data`` stays JSONB (not the platform's usual audit-column
-- text convention) to match that reference and because ChatKit's own SDK
-- objects are genuinely semi-structured/version-varying — the one
-- deliberate exception, not a default to reach for elsewhere.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_chat_thread (
    thread_own_user_id character varying NOT NULL,
    thread_id character varying NOT NULL,
    emp_id integer,
    thread_title_nm text NOT NULL DEFAULT '',
    thread_crt_dtz timestamptz NOT NULL DEFAULT now(),
    thread_last_item_epoch_num bigint NOT NULL DEFAULT 0,
    thread_data_json_obj jsonb,
    thread_client_id character varying,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE',
    PRIMARY KEY (thread_own_user_id, thread_id)
);
CREATE INDEX IF NOT EXISTS ix_txn_chat_thread_emp_id ON gxp_gen_ai.txn_chat_thread (emp_id);

COMMENT ON TABLE gxp_gen_ai.txn_chat_thread IS
    'One row per ChatKit thread (a chat conversation) — replaces central_reporting_agent.store.InMemoryStore''s in-memory dict, so chat history now survives a backend restart. Column shape mirrors gxp_byox_chat.chat_threads, an existing working reference for this exact ChatKit Store contract elsewhere on this platform. Composite PK on (thread_own_user_id, thread_id): thread_id alone is only unique per owner, matching how ChatKit itself scopes threads to a user/context.';
COMMENT ON COLUMN gxp_gen_ai.txn_chat_thread.thread_own_user_id IS 'Owning user''s Entra/AD username, extracted from the ChatKit request context (the "x-takgen-user" key) — the source of truth for row scoping, independent of whether emp_id resolved.';
COMMENT ON COLUMN gxp_gen_ai.txn_chat_thread.thread_id IS 'ChatKit''s own thread identifier (e.g. "thr_..."), assigned by the application, not this table.';
COMMENT ON COLUMN gxp_gen_ai.txn_chat_thread.thread_last_item_epoch_num IS 'Millisecond epoch of the most recently added item in this thread — lets a caller sort/page threads by recent activity without a join to txn_chat_thread_item.';
COMMENT ON COLUMN gxp_gen_ai.txn_chat_thread.thread_data_json_obj IS 'The full ChatKit ThreadMetadata object (id, title, status, custom metadata) serialized via Pydantic''s model_dump(mode="json"). JSONB (not this platform''s usual TEXT-blob convention) because ChatKit''s own SDK schema is semi-structured and version-varying release to release — the one deliberate exception here, not a pattern to copy elsewhere in this schema.';
COMMENT ON COLUMN gxp_gen_ai.txn_chat_thread.thread_client_id IS 'Optional client-supplied correlation id (e.g. a browser tab session token) — passed through from ChatKit, not generated here.';

CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_chat_thread_item (
    thread_own_user_id character varying NOT NULL,
    thread_id character varying NOT NULL,
    item_id character varying NOT NULL,
    item_type_cd character varying,
    item_crt_dtz timestamptz NOT NULL DEFAULT now(),
    item_crt_epoch_num bigint NOT NULL,
    item_data_json_obj jsonb NOT NULL,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE',
    PRIMARY KEY (thread_own_user_id, thread_id, item_id)
);
CREATE INDEX IF NOT EXISTS ix_txn_chat_thread_item_thread
    ON gxp_gen_ai.txn_chat_thread_item (thread_own_user_id, thread_id, item_crt_epoch_num);

COMMENT ON TABLE gxp_gen_ai.txn_chat_thread_item IS
    'One row per ChatKit thread item — a single user message, assistant message, tool call, or widget rendered inside a thread. Children of txn_chat_thread (same owner/thread_id pair). This is where the actual conversation content lives; txn_chat_thread only carries metadata.';
COMMENT ON COLUMN gxp_gen_ai.txn_chat_thread_item.item_type_cd IS 'ChatKit''s discriminator for which item subtype this is (e.g. "user_message", "assistant_message", "client_tool_call") — mirrors the "type" field on chatkit.types.ThreadItem''s union.';
COMMENT ON COLUMN gxp_gen_ai.txn_chat_thread_item.item_crt_epoch_num IS 'Millisecond epoch at write time — the real ordering key for a thread''s items (item_crt_dtz alone can tie at second/sub-second granularity under rapid tool-call sequences).';
COMMENT ON COLUMN gxp_gen_ai.txn_chat_thread_item.item_data_json_obj IS 'The full ChatKit ThreadItem object serialized via Pydantic''s model_dump(mode="json"). JSONB — see txn_chat_thread.thread_data_json_obj''s comment for why this table is the exception to the platform''s usual TEXT-blob convention.';

CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_chat_attachment (
    attachment_id character varying PRIMARY KEY,
    attachment_own_user_id character varying NOT NULL,
    attachment_data_json_obj jsonb NOT NULL,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_chat_attachment_own_user_id ON gxp_gen_ai.txn_chat_attachment (attachment_own_user_id);

COMMENT ON TABLE gxp_gen_ai.txn_chat_attachment IS
    'One row per file/image a user attached to a ChatKit conversation. Not scoped to a single thread_id (ChatKit attachments are uploaded independently of a specific thread, then referenced by whichever items use them).';
COMMENT ON COLUMN gxp_gen_ai.txn_chat_attachment.attachment_data_json_obj IS 'The full ChatKit Attachment object (FileAttachment | ImageAttachment) serialized via Pydantic''s model_dump(mode="json"); the actual file bytes live in blob storage, referenced from inside this JSON, not here.';

-- ---------------------------------------------------------------------
-- txn_user_interaction_event: append-only fact log of every meaningful
-- interaction (canvas saved, dashboard saved, chat query, BYOP ingest).
-- schema_touched/domain_touched/pack_used are real columns because
-- "which data/schema patterns does this user work with" is a GROUP BY over
-- this table, not something to parse back out of a blob. No _hist — the
-- table is already immutable/append-only by construction.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_user_interaction_event (
    event_id character varying PRIMARY KEY,
    own_user_id character varying NOT NULL,
    emp_id integer,
    event_type_cd character varying NOT NULL,
    entity_id character varying,
    schema_touched_nm character varying,
    domain_touched_nm character varying,
    pack_used_cd character varying,
    event_detail_json_obj text NOT NULL DEFAULT '{}',
    event_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_user_interaction_event_own_user_id
    ON gxp_gen_ai.txn_user_interaction_event (own_user_id, event_dtz DESC);
CREATE INDEX IF NOT EXISTS ix_txn_user_interaction_event_emp_id
    ON gxp_gen_ai.txn_user_interaction_event (emp_id, event_dtz DESC);
CREATE INDEX IF NOT EXISTS ix_txn_user_interaction_event_type
    ON gxp_gen_ai.txn_user_interaction_event (event_type_cd, event_dtz DESC);

COMMENT ON TABLE gxp_gen_ai.txn_user_interaction_event IS
    'Append-only fact log: one row per meaningful thing a user did with this app (saved a canvas, saved a dashboard, asked a chat question, ingested a BYOP report). This is the raw signal txn_user_persona''s summary gets derived FROM — "what schema/domain does this user work in" is answered by GROUP BY over this table, never by parsing a blob. Rows are never updated or deleted (no _hist needed — the table is already immutable by construction).';
COMMENT ON COLUMN gxp_gen_ai.txn_user_interaction_event.own_user_id IS 'Entra/AD username of the user who performed the interaction — the same identity key used by every other *_own_user_id column in this schema.';
COMMENT ON COLUMN gxp_gen_ai.txn_user_interaction_event.event_type_cd IS 'What kind of interaction this is: "canvas_created", "canvas_updated", "dashboard_created", "dashboard_updated", "chat_query", "byop_ingested" — the app''s own fixed vocabulary, not a DB-enforced enum (kept extensible without a migration per new event type).';
COMMENT ON COLUMN gxp_gen_ai.txn_user_interaction_event.entity_id IS 'The canvas_id / dashboard_id / thread_id / bridge session_id this event is about, whichever applies to event_type_cd. Not a single FK by design, since it points at a different table depending on the row.';
COMMENT ON COLUMN gxp_gen_ai.txn_user_interaction_event.schema_touched_nm IS 'Which Postgres schema the interaction''s underlying query/dataset came from (e.g. "po_adh", "gxp_metric") — the core signal for "which kind of data does this user work with".';
COMMENT ON COLUMN gxp_gen_ai.txn_user_interaction_event.domain_touched_nm IS 'Which business domain the interaction relates to (e.g. "po_adherence", "metric_warehouse") — coarser-grained than schema_touched_nm, useful when several schemas serve one domain.';
COMMENT ON COLUMN gxp_gen_ai.txn_user_interaction_event.pack_used_cd IS 'If the interaction ran a curated adherence pack (see central_reporting_agent.bridge.canvas.adherence_packs), which pack id — NULL for interactions that didn''t use one (e.g. a raw bridge fetch, a metric-warehouse query).';
COMMENT ON COLUMN gxp_gen_ai.txn_user_interaction_event.event_detail_json_obj IS 'Small free-form context that doesn''t warrant its own column yet (e.g. the literal chat question text, or the filter values used) — kept as an escape hatch, not the primary place pattern-detection reads from (that''s the real columns above).';

-- ---------------------------------------------------------------------
-- txn_user_persona (+ txn_user_persona_hist): one evolving summary row per
-- user, derived periodically from txn_user_interaction_event — mirrors
-- gxp_core.txn_user_pref's proven "emp_id + one JSONB preference blob"
-- shape for this class of loosely-structured, evolving-over-time data.
-- History kept (unlike txn_user_pref) since persona drift over time is
-- itself a useful signal, and the SCD2 pattern is already established by
-- txn_canvas_hist/txn_bridge_mapping_hist elsewhere in this schema.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_user_persona (
    own_user_id character varying PRIMARY KEY,
    emp_id integer,
    persona_summary_json_obj text NOT NULL DEFAULT '{}',
    persona_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_user_persona_emp_id ON gxp_gen_ai.txn_user_persona (emp_id);

COMMENT ON TABLE gxp_gen_ai.txn_user_persona IS
    'One current row per user: the derived, evolving summary of "what kind of user is this" — preferred schemas/domains, common filters, question style — used to personalize the homepage, ChatKit''s recommended prompts, dashboard/chart suggestions, and BYOP context. Derived periodically FROM txn_user_interaction_event, never written directly by a user action; mirrors gxp_core.txn_user_pref''s proven "emp_id + one JSONB-shaped blob" shape for this class of data. Unlike txn_user_pref this one keeps history (txn_user_persona_hist) since persona drift over time is itself a useful signal.';
COMMENT ON COLUMN gxp_gen_ai.txn_user_persona.own_user_id IS 'Entra/AD username — primary key. A user with no interactions yet simply has no row here (never a row of empty/default JSON).';
COMMENT ON COLUMN gxp_gen_ai.txn_user_persona.persona_summary_json_obj IS 'The derived summary object: e.g. {"top_schemas": [...], "top_domains": [...], "common_filters": {...}, "query_style": "..."}. Shape is intentionally not fixed by the schema (it''s an agent-maintained, evolving summary, not a transactional record) — anything a caller wants to GROUP BY/filter on reliably belongs in txn_user_interaction_event''s real columns instead, with this blob summarizing the derived conclusion.';
COMMENT ON COLUMN gxp_gen_ai.txn_user_persona.persona_upd_dtz IS 'When the summary was last recomputed — lets a caller judge staleness before trusting it for personalization.';

CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_user_persona_hist (
    own_user_id character varying NOT NULL,
    emp_id integer,
    persona_summary_json_obj text NOT NULL,
    persona_upd_dtz timestamptz NOT NULL,
    rec_ver_num integer NOT NULL,
    rec_eff_start_dtz timestamptz NOT NULL,
    rec_eff_end_dtz timestamptz,
    scd_curr_ind_flg boolean NOT NULL,
    actv_type_cd character varying NOT NULL,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE',
    PRIMARY KEY (own_user_id, rec_ver_num)
);

COMMENT ON TABLE gxp_gen_ai.txn_user_persona_hist IS
    'SCD2 history of txn_user_persona — one row per past version of a user''s persona summary, same pattern as txn_canvas_hist/txn_bridge_mapping_hist elsewhere in this schema (rec_ver_num/rec_eff_start_dtz/rec_eff_end_dtz/scd_curr_ind_flg). Lets "how has this user''s persona evolved" be answered without re-deriving it from raw interaction events.';
COMMENT ON COLUMN gxp_gen_ai.txn_user_persona_hist.actv_type_cd IS 'What kind of change produced this version — "INSERT" (first-ever summary) or "UPDATE" (a recompute); persona rows are never soft-deleted, so "DELETE" does not apply here.';
