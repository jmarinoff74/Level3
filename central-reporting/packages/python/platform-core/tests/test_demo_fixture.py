from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest

from central_reporting_core.demo_fixture import DemoFixture

ROWS = ({"id": 1, "enabled": True, "amount": 2.75, "date": "2026-09-09", "optional": None},)


@pytest.fixture(autouse=True)
def _storage(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DATA_STORAGE", "sqlite")
    monkeypatch.setenv("DEMO_DATA_DIR", str(tmp_path / "data"))


def fixture(version="1", generate=lambda name: ROWS):
    return DemoFixture("example", version, ("items",), generate)


def test_creates_typed_rows_and_reuses_database_without_generating_again():
    first = fixture()
    path = first.initialize()
    assert path is not None
    before = (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes())
    assert first.table("items") == list(ROWS)
    assert first.table("items")[0]["enabled"] is True

    def must_not_generate(name):
        raise AssertionError("existing version must be reused")

    second = fixture(generate=must_not_generate)
    assert second.initialize() == path
    assert second.table("items") == list(ROWS)
    assert before == (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes())


def test_new_version_keeps_old_version_readable():
    old = fixture()
    old_path = old.initialize()
    new = fixture("2", lambda name: ({**ROWS[0], "id": 2},))
    assert new.initialize() != old_path
    assert new.table("items")[0]["id"] == 2
    assert old.table("items")[0]["id"] == 1


def test_simultaneous_independent_workers_publish_one_complete_database():
    workers = [fixture() for _ in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        paths = list(pool.map(lambda worker: worker.initialize(), workers))
    assert len(set(paths)) == 1
    assert all(worker.table("items") == list(ROWS) for worker in workers)
    assert paths[0] is not None
    assert len(list(paths[0].parent.iterdir())) == 1


def test_failed_generation_leaves_no_published_or_temporary_database(tmp_path):
    def broken(name):
        raise RuntimeError("generator failed")

    with pytest.raises(RuntimeError, match="generator failed"):
        fixture(generate=broken).initialize()
    assert not list((tmp_path / "data").iterdir())
    assert fixture().table("items") == list(ROWS)


def test_corrupt_database_is_reported_without_overwriting_it():
    path = fixture().initialize()
    assert path is not None
    path.write_bytes(b"unrelated data")
    with pytest.raises(RuntimeError, match="move it aside"):
        fixture().initialize()
    assert path.read_bytes() == b"unrelated data"


def test_unknown_tables_cannot_be_used_as_sql():
    with pytest.raises(ValueError, match="unknown dataset"):
        fixture().table('items"; DROP TABLE items; --')


def test_memory_mode_creates_no_files(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DATA_STORAGE", "memory")
    assert fixture().initialize() is None
    assert fixture().table("items") == ROWS
    assert not (tmp_path / "data").exists()


def test_typo_in_mode_fails_instead_of_silently_using_memory(monkeypatch):
    monkeypatch.setenv("DEMO_DATA_STORAGE", "sqltie")
    with pytest.raises(ValueError, match="DEMO_DATA_STORAGE"):
        fixture().initialize()


def test_relative_directory_uses_workspace_root_not_process_cwd(tmp_path, monkeypatch):
    monkeypatch.setenv("CENTRAL_REPORTING_ROOT", str(tmp_path))
    monkeypatch.setenv("DEMO_DATA_DIR", "data/demo")
    monkeypatch.chdir(tmp_path.parent)
    assert fixture().initialize() == tmp_path / "data/demo/example-v1.sqlite3"


def test_reading_a_fixture_uses_read_only_connection(monkeypatch):
    store = fixture()
    store.initialize()
    connect = sqlite3.connect

    def read_only(database, **kwargs):
        assert str(database).endswith("?mode=ro")
        connection = connect(database, **kwargs)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("DELETE FROM items")
        return connection

    monkeypatch.setattr(sqlite3, "connect", read_only)
    assert store.table("items") == list(ROWS)


def test_sparse_rows_preserve_missing_keys_and_explicit_nulls():
    rows = ({"id": 1, "optional": None}, {"id": 2, "extra": "later column"})
    store = fixture(generate=lambda name: rows)
    assert store.table("items") == list(rows)
