"""po_adh reads come from their own source database; app state never moves."""

import asyncio

import pytest

from central_reporting_core import db
from central_reporting_core.pg_bridge_connector import connection
from central_reporting_core.query_cache import QueryCache


@pytest.fixture
def rds(monkeypatch):
    monkeypatch.setenv("DATABASE_MODE", "rds")
    monkeypatch.delenv(db.PO_ADH_SOURCE_URI_ENV_KEY, raising=False)
    monkeypatch.delenv(db.PO_ADH_SOURCE_SECRET_ID_ENV_KEY, raising=False)
    monkeypatch.setattr(db, "_PO_ADH_URI_CACHE", {})


def test_po_adh_defaults_to_the_source_secret(rds):
    assert db.po_adh_source_id() == "secret:cr_poc_po_adh_uri"
    assert not db.po_adh_uses_app_database()


def test_po_adh_can_be_pointed_back_at_the_app_database(rds, monkeypatch):
    monkeypatch.setenv(db.PO_ADH_SOURCE_SECRET_ID_ENV_KEY, "app")
    assert db.po_adh_uses_app_database()
    assert connection.source_for_sql("SELECT * FROM po_adh.ref_batch_dtl_glbl") == "app"


def test_sqlite_mode_never_splits(monkeypatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    assert db.po_adh_uses_app_database()
    assert isinstance(db.po_adh_connect(), db._SQLiteAsyncConnection)


@pytest.mark.parametrize(
    ("sql", "source"),
    [
        ("SELECT * FROM po_adh.ref_batch_dtl_glbl", "po_adh"),
        ("WITH b AS (SELECT * FROM po_adh.a) SELECT * FROM b JOIN po_adh.c ON true", "po_adh"),
        ("SELECT * FROM gxp_metric.ref_metric", "app"),
        ("SELECT * FROM gxp_gen_ai.saved_canvases", "app"),
        ("SELECT * FROM po_adh.a JOIN gxp_metric.b ON true", "app"),
        ("SELECT * FROM ref_metric", "app"),
        ("SELECT 1", "app"),
    ],
)
def test_only_pure_po_adh_reads_leave_the_app_database(rds, sql, source):
    assert connection.source_for_sql(sql) == source


def test_source_uri_prefers_the_env_then_reads_the_secret_uri_key(rds, monkeypatch):
    seen = {}

    def fake_load_secret(secret_id, *, extra_json_keys=()):
        seen["secret_id"], seen["keys"] = secret_id, extra_json_keys
        return "postgresql://u:p@source-host:5442/d"

    monkeypatch.setattr(db, "load_secret", fake_load_secret)
    assert asyncio.run(db.resolve_po_adh_source_uri()) == "postgresql://u:p@source-host:5442/d"
    assert seen["secret_id"] == "cr_poc_po_adh_uri"
    assert "uri" in seen["keys"]

    monkeypatch.setenv(db.PO_ADH_SOURCE_URI_ENV_KEY, "postgresql://override/x")
    assert asyncio.run(db.resolve_po_adh_source_uri()) == "postgresql://override/x"


def test_missing_source_secret_fails_loudly_instead_of_falling_back(rds, monkeypatch):
    monkeypatch.setattr(db, "load_secret", lambda *a, **kw: None)
    with pytest.raises(RuntimeError, match="po_adh source URI"):
        asyncio.run(db.resolve_po_adh_source_uri())


def test_po_adh_sessions_are_read_only():
    assert "default_transaction_read_only=on" in db.PO_ADH_SESSION_OPTIONS


def test_cache_entries_are_scoped_to_the_po_adh_source(rds, monkeypatch):
    split = QueryCache._key("adherence-pack:v6", {"pack": "pred_signals"})
    monkeypatch.setenv(db.PO_ADH_SOURCE_SECRET_ID_ENV_KEY, "app")
    shared = QueryCache._key("adherence-pack:v6", {"pack": "pred_signals"})
    assert split != shared
