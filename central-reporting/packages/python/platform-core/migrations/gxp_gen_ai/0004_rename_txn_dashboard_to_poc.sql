-- 0004_rename_txn_dashboard_to_poc.sql
--
-- Frees the name gxp_gen_ai.txn_dashboard for the Central Reporting page table
-- (insight-center-dev-central-reporting, Alembic chain alembic_version_central_reporting).
-- The POC's Sandbox dashboards keep their shape, rows and owner model; only the
-- table and its three indexes are renamed. Index names are unique per schema, so
-- txn_dashboard_pkey must move too, or the new table cannot be created.
--
-- Idempotent and guarded: it renames only a table that still has the POC's
-- dashboard_def_json_obj column, so running it again, or after the new
-- txn_dashboard exists, changes nothing.

DO $$
BEGIN
  IF to_regclass('gxp_gen_ai.txn_dashboard_poc') IS NULL
     AND EXISTS (
       SELECT 1 FROM information_schema.columns
       WHERE table_schema = 'gxp_gen_ai' AND table_name = 'txn_dashboard'
         AND column_name = 'dashboard_def_json_obj')
  THEN
    ALTER TABLE gxp_gen_ai.txn_dashboard RENAME TO txn_dashboard_poc;
    ALTER INDEX IF EXISTS gxp_gen_ai.txn_dashboard_pkey RENAME TO txn_dashboard_poc_pkey;
    ALTER INDEX IF EXISTS gxp_gen_ai.ix_txn_dashboard_own_user_id RENAME TO ix_txn_dashboard_poc_own_user_id;
    ALTER INDEX IF EXISTS gxp_gen_ai.ix_txn_dashboard_emp_id RENAME TO ix_txn_dashboard_poc_emp_id;
  END IF;
END $$;
