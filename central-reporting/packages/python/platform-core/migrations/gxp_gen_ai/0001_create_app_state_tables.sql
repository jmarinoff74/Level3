-- Central Reporting app-state tables in gxp_gen_ai.
--
-- See docs/adr/0008-gxp-gen-ai-app-state-schema.md and
-- docs/architecture/gxp-gen-ai-data-model.md for the design rationale.
--
-- Run once per Postgres environment (DEV2, SIT, UAT, PROD) by someone with
-- schema-level CREATE on gxp_gen_ai. Application code never creates these
-- tables itself under the rds/lambda_bridge dialects — see
-- central_reporting_core.db.use_postgres_dialect() call sites, which now
-- assume these tables already exist.
--
-- Idempotent: safe to re-run against an environment that already has these
-- tables (every statement is IF NOT EXISTS).

-- ---------------------------------------------------------------------
-- txn_canvas (+ txn_canvas_hist)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_canvas (
    canvas_id character varying PRIMARY KEY,
    canvas_own_user_id character varying NOT NULL,
    canvas_title_nm character varying NOT NULL DEFAULT '',
    canvas_sections_json_obj text NOT NULL DEFAULT '[]',
    canvas_report_params_json_obj text NOT NULL DEFAULT '{}',
    thread_id character varying,
    canvas_crt_dtz timestamptz NOT NULL DEFAULT now(),
    canvas_upd_dtz timestamptz NOT NULL DEFAULT now(),
    canvas_last_opened_dtz timestamptz,
    canvas_del_dtz timestamptz,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_canvas_own_user_id ON gxp_gen_ai.txn_canvas (canvas_own_user_id);

CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_canvas_hist (
    canvas_id character varying NOT NULL,
    canvas_own_user_id character varying NOT NULL,
    canvas_title_nm character varying NOT NULL,
    canvas_sections_json_obj text NOT NULL,
    canvas_report_params_json_obj text NOT NULL,
    thread_id character varying,
    canvas_crt_dtz timestamptz NOT NULL,
    canvas_upd_dtz timestamptz NOT NULL,
    canvas_last_opened_dtz timestamptz,
    canvas_del_dtz timestamptz,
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
    PRIMARY KEY (canvas_id, rec_ver_num)
);

-- ---------------------------------------------------------------------
-- txn_dashboard_poc (no _hist — whole-definition replace-on-save)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_dashboard_poc (
    dashboard_id character varying PRIMARY KEY,
    dashboard_own_user_id character varying NOT NULL,
    dashboard_title_nm character varying NOT NULL DEFAULT '',
    dashboard_subtitle_nm character varying,
    dashboard_def_json_obj text NOT NULL DEFAULT '{}',
    dashboard_crt_dtz timestamptz NOT NULL DEFAULT now(),
    dashboard_upd_dtz timestamptz NOT NULL DEFAULT now(),
    dashboard_last_opened_dtz timestamptz,
    dashboard_del_dtz timestamptz,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_dashboard_poc_own_user_id ON gxp_gen_ai.txn_dashboard_poc (dashboard_own_user_id);

-- ---------------------------------------------------------------------
-- txn_dashboard_readiness_run (shared infra record, no owner)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_dashboard_readiness_run (
    run_id character varying PRIMARY KEY,
    run_dt date NOT NULL UNIQUE,
    run_status_cd character varying NOT NULL,
    run_started_dtz timestamptz NOT NULL,
    run_finished_dtz timestamptz,
    run_result_json_obj text NOT NULL DEFAULT '{}',
    run_error_tx text,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL DEFAULT 'SYSTEM',
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);

-- ---------------------------------------------------------------------
-- txn_bridge_upload
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_bridge_upload (
    upload_id character varying PRIMARY KEY,
    upload_own_user_id character varying NOT NULL,
    upload_orig_file_nm character varying NOT NULL,
    upload_file_type_cd character varying NOT NULL,
    upload_stg_obj_key_cd character varying NOT NULL,
    upload_sha256_cd character varying NOT NULL,
    upload_size_byte_qty bigint NOT NULL,
    upload_crt_dtz timestamptz NOT NULL DEFAULT now(),
    upload_del_dtz timestamptz,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_bridge_upload_own_user_id ON gxp_gen_ai.txn_bridge_upload (upload_own_user_id);

-- ---------------------------------------------------------------------
-- txn_bridge_session (+ txn_bridge_session_hist)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_bridge_session (
    session_id character varying PRIMARY KEY,
    session_own_user_id character varying NOT NULL,
    upload_id character varying NOT NULL,
    session_status_cd character varying NOT NULL,
    session_claude_session_id character varying,
    session_state_json_obj text NOT NULL DEFAULT '{}',
    session_error_tx text,
    session_crt_dtz timestamptz NOT NULL DEFAULT now(),
    session_upd_dtz timestamptz NOT NULL DEFAULT now(),
    session_del_dtz timestamptz,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_bridge_session_own_user_id ON gxp_gen_ai.txn_bridge_session (session_own_user_id);
CREATE INDEX IF NOT EXISTS ix_txn_bridge_session_upload_id ON gxp_gen_ai.txn_bridge_session (upload_id);

CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_bridge_session_hist (
    session_id character varying NOT NULL,
    session_own_user_id character varying NOT NULL,
    upload_id character varying NOT NULL,
    session_status_cd character varying NOT NULL,
    session_claude_session_id character varying,
    session_state_json_obj text NOT NULL,
    session_error_tx text,
    session_crt_dtz timestamptz NOT NULL,
    session_upd_dtz timestamptz NOT NULL,
    session_del_dtz timestamptz,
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
    PRIMARY KEY (session_id, rec_ver_num)
);

-- ---------------------------------------------------------------------
-- txn_bridge_context_doc
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_bridge_context_doc (
    doc_id character varying PRIMARY KEY,
    session_id character varying NOT NULL,
    doc_own_user_id character varying NOT NULL,
    doc_orig_file_nm character varying NOT NULL,
    doc_file_type_cd character varying NOT NULL,
    doc_stg_obj_key_cd character varying,
    doc_extracted_tx text,
    doc_extraction_err_tx text,
    doc_crt_dtz timestamptz NOT NULL DEFAULT now(),
    doc_del_dtz timestamptz,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_bridge_context_doc_session_id ON gxp_gen_ai.txn_bridge_context_doc (session_id);

-- ---------------------------------------------------------------------
-- txn_bridge_lineage_candidate
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_bridge_lineage_candidate (
    candidate_id character varying PRIMARY KEY,
    session_id character varying NOT NULL,
    field_id character varying NOT NULL,
    measure_nm character varying NOT NULL DEFAULT '',
    candidate_dax_expr_tx text,
    candidate_rank_num integer NOT NULL DEFAULT 0,
    candidate_src_type_cd character varying NOT NULL,
    candidate_schema_nm character varying,
    candidate_table_nm character varying,
    candidate_column_nm character varying,
    candidate_confidence_pct double precision,
    candidate_evidence_json_obj text NOT NULL DEFAULT '{}',
    candidate_status_cd character varying NOT NULL DEFAULT 'proposed',
    candidate_crt_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_bridge_lineage_candidate_session_field
    ON gxp_gen_ai.txn_bridge_lineage_candidate (session_id, field_id);

-- ---------------------------------------------------------------------
-- txn_bridge_mapping (+ txn_bridge_mapping_hist)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_bridge_mapping (
    mapping_id character varying PRIMARY KEY,
    session_id character varying NOT NULL,
    field_id character varying NOT NULL,
    measure_nm character varying NOT NULL DEFAULT '',
    mapping_resolved_schema_nm character varying NOT NULL,
    mapping_resolved_table_nm character varying NOT NULL,
    mapping_resolved_column_nm character varying,
    mapping_sql_expr_tx text,
    candidate_id character varying,
    mapping_confirmed_by_user_id character varying NOT NULL,
    mapping_notes_tx text,
    mapping_confirmed_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE',
    UNIQUE (session_id, field_id, measure_nm)
);

CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_bridge_mapping_hist (
    mapping_id character varying NOT NULL,
    session_id character varying NOT NULL,
    field_id character varying NOT NULL,
    measure_nm character varying NOT NULL,
    mapping_resolved_schema_nm character varying NOT NULL,
    mapping_resolved_table_nm character varying NOT NULL,
    mapping_resolved_column_nm character varying,
    mapping_sql_expr_tx text,
    candidate_id character varying,
    mapping_confirmed_by_user_id character varying NOT NULL,
    mapping_notes_tx text,
    mapping_confirmed_dtz timestamptz NOT NULL,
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
    PRIMARY KEY (mapping_id, rec_ver_num)
);

-- ---------------------------------------------------------------------
-- txn_bridge_question
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_bridge_question (
    question_id character varying PRIMARY KEY,
    session_id character varying NOT NULL,
    field_id character varying NOT NULL,
    question_tx text NOT NULL,
    question_status_cd character varying NOT NULL DEFAULT 'open',
    question_answer_tx text,
    question_asked_dtz timestamptz NOT NULL DEFAULT now(),
    question_answered_dtz timestamptz,
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_bridge_question_session_id ON gxp_gen_ai.txn_bridge_question (session_id);

-- ---------------------------------------------------------------------
-- txn_bridge_query_audit (was bridge_app.bridge_query_audit — schema change)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gxp_gen_ai.txn_bridge_query_audit (
    audit_id character varying PRIMARY KEY,
    session_id character varying NOT NULL,
    audit_sql_hash_cd character varying NOT NULL,
    audit_sql_tx text NOT NULL,
    audit_row_qty integer NOT NULL,
    audit_truncated_flg boolean NOT NULL,
    audit_duration_ms_qty double precision NOT NULL,
    audit_ok_flg boolean NOT NULL,
    audit_error_tx text,
    audit_executed_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_dtz timestamptz NOT NULL DEFAULT now(),
    aud_upd_dtz timestamptz NOT NULL DEFAULT now(),
    aud_load_user_id character varying NOT NULL,
    aud_src_sys_id character varying NOT NULL DEFAULT 'CENTRAL_REPORTING',
    aud_batch_load_key character varying NOT NULL DEFAULT 'ONLINE',
    aud_file_nm character varying NOT NULL DEFAULT 'ONLINE'
);
CREATE INDEX IF NOT EXISTS ix_txn_bridge_query_audit_session_id ON gxp_gen_ai.txn_bridge_query_audit (session_id);
