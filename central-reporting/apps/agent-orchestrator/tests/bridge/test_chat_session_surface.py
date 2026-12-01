"""chat_session_surface: the shared write-capable seam the /bridge routes
and the chat BYOP tools both drive."""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent.bridge import chat_session_surface, orchestrator, questions, sessions

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "chat_session_surface_test.db")


@pytest.fixture(autouse=True)
def _no_background_trace(monkeypatch: pytest.MonkeyPatch):
    """The seam schedules real orchestrator turns — stub them and record."""
    launched: dict[str, list[tuple]] = {"start": [], "answer": [], "resolve": [], "note": [], "retry": []}

    async def fake_start(**kwargs):
        launched["start"].append(kwargs)

    async def fake_answer(**kwargs):
        launched["answer"].append(kwargs)

    async def fake_resolution(**kwargs):
        launched["resolve"].append(kwargs)

    async def fake_note(**kwargs):
        launched["note"].append(kwargs)

    async def fake_retry(**kwargs):
        launched["retry"].append(kwargs)

    monkeypatch.setattr(orchestrator, "start_session", fake_start)
    monkeypatch.setattr(orchestrator, "resume_after_answer", fake_answer)
    monkeypatch.setattr(orchestrator, "resume_after_resolution", fake_resolution)
    monkeypatch.setattr(orchestrator, "resume_after_note", fake_note)
    monkeypatch.setattr(orchestrator, "retry_after_failure", fake_retry)
    return launched


async def _drain_tasks() -> None:
    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and t.get_name().startswith("bridge-")]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


def test_start_session_from_bytes_creates_session_and_links_thread(_no_background_trace) -> None:
    async def run() -> None:
        session = await chat_session_surface.start_session_from_bytes(
            OWNER,
            filename="report.pbix",
            content=b"pbix",
            notes=["from chat"],
            chat_thread_id="thr_abc",
        )
        await _drain_tasks()

        assert session["status"] == "uploaded"
        assert (session.get("state") or {}).get("chat_thread_id") == "thr_abc"
        assert _no_background_trace["start"] and _no_background_trace["start"][0]["session_id"] == session["id"]

        docs = await sessions.list_context_docs(session["id"])
        assert any(d["file_kind"] == "note" for d in docs)

    asyncio.run(run())


def test_ownership_is_enforced_everywhere(_no_background_trace) -> None:
    async def run() -> None:
        session = await chat_session_surface.start_session_from_bytes(
            OWNER,
            filename="report.pbix",
            content=b"pbix",
        )
        await _drain_tasks()

        for call in (
            chat_session_surface.session_snapshot("intruder", session["id"]),
            chat_session_surface.answer_question("intruder", session["id"], "q_x", "hi"),
            chat_session_surface.search_tables("intruder", session["id"], "sample"),
            chat_session_surface.run_ingest("intruder", session["id"]),
            chat_session_surface.retry("intruder", session["id"]),
            chat_session_surface.add_note("intruder", session["id"], "note"),
        ):
            with pytest.raises(chat_session_surface.SessionNotFound):
                await call

    asyncio.run(run())


def test_snapshot_shape_and_latest_session_default(_no_background_trace) -> None:
    async def run() -> None:
        session = await chat_session_surface.start_session_from_bytes(
            OWNER,
            filename="report.pbix",
            content=b"pbix",
        )
        await _drain_tasks()
        await questions.ask(session["id"], "Orders", "Which schema holds orders?")

        snapshot = await chat_session_surface.session_snapshot(OWNER)  # no id → latest

        assert snapshot is not None
        assert snapshot["session"]["id"] == session["id"]
        assert {
            "session",
            "coverage",
            "candidates",
            "pending_candidates",
            "questions",
            "open_questions",
            "dashboard_id",
        } <= set(snapshot)
        assert snapshot["open_questions"][0]["question"] == "Which schema holds orders?"

    asyncio.run(run())


def test_answer_question_resumes_trace(_no_background_trace) -> None:
    async def run() -> None:
        session = await chat_session_surface.start_session_from_bytes(
            OWNER,
            filename="report.pbix",
            content=b"pbix",
        )
        await _drain_tasks()
        question = await questions.ask(session["id"], "Orders", "Which schema?")

        answered = await chat_session_surface.answer_question(OWNER, session["id"], question["id"], "po_adh")
        await _drain_tasks()

        assert answered["status"] == "answered"
        assert _no_background_trace["answer"][0]["question_id"] == question["id"]

        with pytest.raises(chat_session_surface.QuestionNotFound):
            await chat_session_surface.answer_question(OWNER, session["id"], "q_nope", "x")

    asyncio.run(run())


def test_retry_requires_failed_status(_no_background_trace) -> None:
    async def run() -> None:
        session = await chat_session_surface.start_session_from_bytes(
            OWNER,
            filename="report.pbix",
            content=b"pbix",
        )
        await _drain_tasks()

        with pytest.raises(ValueError, match="must be 'failed'"):
            await chat_session_surface.retry(OWNER, session["id"])

        await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="failed")
        retried = await chat_session_surface.retry(OWNER, session["id"])
        await _drain_tasks()
        assert retried["id"] == session["id"]
        assert _no_background_trace["retry"]

    asyncio.run(run())
