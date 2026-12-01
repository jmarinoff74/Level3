from __future__ import annotations

import asyncio

import pytest

from central_reporting_core import employee_identity


@pytest.fixture(autouse=True)
def _clear_cache():
    employee_identity.clear_cache()
    yield
    employee_identity.clear_cache()


def test_resolves_a_matching_username_case_insensitively(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setattr(employee_identity, "use_postgres_dialect", lambda: True)
        captured: list[tuple[str, tuple]] = []

        async def _fake_query(sql: str, params: tuple = ()) -> list[dict]:
            captured.append((sql, params))
            return [{"emp_id": 50384615}]

        monkeypatch.setattr(employee_identity, "query", _fake_query)

        emp_id = await employee_identity.resolve_emp_id("TSI47")

        assert emp_id == 50384615
        assert captured[0][1] == ("tsi47",)

    asyncio.run(run())


def test_returns_none_for_an_unmatched_username(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setattr(employee_identity, "use_postgres_dialect", lambda: True)

        async def _fake_query(sql: str, params: tuple = ()) -> list[dict]:
            return []

        monkeypatch.setattr(employee_identity, "query", _fake_query)

        assert await employee_identity.resolve_emp_id("nobody99") is None

    asyncio.run(run())


def test_returns_none_for_blank_or_missing_username() -> None:
    async def run() -> None:
        assert await employee_identity.resolve_emp_id(None) is None
        assert await employee_identity.resolve_emp_id("   ") is None

    asyncio.run(run())


def test_returns_none_under_a_non_postgres_dialect_without_querying(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setattr(employee_identity, "use_postgres_dialect", lambda: False)

        async def _fail_query(sql: str, params: tuple = ()) -> list[dict]:
            raise AssertionError("query() must not run under a non-Postgres dialect")

        monkeypatch.setattr(employee_identity, "query", _fail_query)

        assert await employee_identity.resolve_emp_id("tsi47") is None

    asyncio.run(run())


def test_caches_a_resolution_and_does_not_requery(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setattr(employee_identity, "use_postgres_dialect", lambda: True)
        calls = 0

        async def _fake_query(sql: str, params: tuple = ()) -> list[dict]:
            nonlocal calls
            calls += 1
            return [{"emp_id": 42}]

        monkeypatch.setattr(employee_identity, "query", _fake_query)

        first = await employee_identity.resolve_emp_id("abc47")
        second = await employee_identity.resolve_emp_id("ABC47")

        assert first == second == 42
        assert calls == 1

    asyncio.run(run())
