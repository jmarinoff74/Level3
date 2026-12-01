"""Tests for the pure, DB-free parts of pg_bridge_connector.introspection —
the backup/test table name heuristic used to hide noise from search/list
results by default. search_schema()/list_tables() themselves need a live
Postgres connection and aren't exercised here."""

from __future__ import annotations

import pytest

from central_reporting_core.pg_bridge_connector.introspection import is_likely_backup_or_test

BACKUP_OR_TEST_NAMES = [
    "sample_bkp",
    "sample_bkp2",
    "bkp_sample",
    "sample_bak",
    "sample_backup",
    "tst_sample",
    "sample_test",
    "sample_test2",
    "sample_old",
    "sample_old3",
    "sample_temp",
    "sample_tmp",
    "sample_copy",
]

REAL_NAMES = [
    "sample",
    "sample_v2",
    "gmsgq_glims_sample",
    "lot_request_history",
    "testament_records",  # contains "test" but not as a whole token
    "oldsmobile_inventory",  # contains "old" but not as a whole token
]


@pytest.mark.parametrize("name", BACKUP_OR_TEST_NAMES)
def test_backup_or_test_names_are_detected(name: str) -> None:
    assert is_likely_backup_or_test(name)


@pytest.mark.parametrize("name", REAL_NAMES)
def test_real_looking_names_are_not_flagged(name: str) -> None:
    assert not is_likely_backup_or_test(name)


# ---------------------------------------------------------------------------
# Pool connections must leave `configure` outside a transaction. The pool runs
# with autocommit=False, so a bare `SET search_path` opens one and psycopg
# discards the connection ("left in status INTRANS by configure function").
# That silently emptied the pool: every caller timed out after 30s and every
# PO Adherence pack failed, while the unrelated app-state pool kept working.
# ---------------------------------------------------------------------------


class _FakeConn:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def execute(self, sql: str) -> None:
        self.calls.append(f"execute:{sql}")

    async def commit(self) -> None:
        self.calls.append("commit")


def test_search_path_is_committed_so_the_connection_is_not_left_in_a_transaction() -> None:
    import asyncio

    from central_reporting_core.pg_bridge_connector.connection import _apply_search_path

    conn = _FakeConn()
    asyncio.run(_apply_search_path(conn, '"gxp_metric", "po_adh"'))

    assert conn.calls == [
        'execute:SET search_path TO "gxp_metric", "po_adh"',
        "commit",
    ], "the SET must be followed by a commit or psycopg discards the connection"


def test_wildcard_mode_touches_nothing() -> None:
    import asyncio

    from central_reporting_core.pg_bridge_connector.connection import _apply_search_path

    conn = _FakeConn()
    asyncio.run(_apply_search_path(conn, None))

    assert conn.calls == []
