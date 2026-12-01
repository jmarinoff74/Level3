"""Persistence tests for bridge_question, run against the explicit local
SQLite fallback (never RDS)."""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent.bridge import questions

SESSION_ID = "sess_test"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_questions_test.db")


def test_ask_creates_an_open_question() -> None:
    async def run() -> None:
        created = await questions.ask(SESSION_ID, "my_table", "Which schema should I look in?")

        assert created["status"] == "open"
        assert created["field_id"] == "my_table"
        assert created["answer"] is None

    asyncio.run(run())


def test_open_question_count_before_and_after_answering() -> None:
    async def run() -> None:
        created = await questions.ask(SESSION_ID, "my_table", "Which schema should I look in?")

        assert await questions.open_question_count(SESSION_ID) == 1

        await questions.answer(SESSION_ID, created["id"], "the lims schema")

        assert await questions.open_question_count(SESSION_ID) == 0

    asyncio.run(run())


def test_answer_persists_the_answer_text() -> None:
    async def run() -> None:
        created = await questions.ask(SESSION_ID, "my_table", "Which schema should I look in?")

        answered = await questions.answer(SESSION_ID, created["id"], "the lims schema")

        assert answered["status"] == "answered"
        assert answered["answer"] == "the lims schema"
        assert answered["answered_at"] is not None

    asyncio.run(run())


def test_answer_returns_none_for_missing_question() -> None:
    async def run() -> None:
        result = await questions.answer(SESSION_ID, "q_missing", "anything")

        assert result is None

    asyncio.run(run())


def test_list_questions_filters_by_status() -> None:
    async def run() -> None:
        first = await questions.ask(SESSION_ID, "table_a", "Which schema for table_a?")
        await questions.ask(SESSION_ID, "table_b", "Which schema for table_b?")
        await questions.answer(SESSION_ID, first["id"], "lims")

        open_only = await questions.list_questions(SESSION_ID, status="open")
        answered_only = await questions.list_questions(SESSION_ID, status="answered")

        assert [q["field_id"] for q in open_only] == ["table_b"]
        assert [q["field_id"] for q in answered_only] == ["table_a"]

    asyncio.run(run())


def test_multiple_open_questions_for_different_fields_all_count() -> None:
    async def run() -> None:
        await questions.ask(SESSION_ID, "table_a", "Which schema for table_a?")
        await questions.ask(SESSION_ID, "table_b", "Which schema for table_b?")

        assert await questions.open_question_count(SESSION_ID) == 2

    asyncio.run(run())
