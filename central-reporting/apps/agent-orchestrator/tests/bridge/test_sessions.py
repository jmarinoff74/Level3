"""Persistence tests for bridge_upload / bridge_session, run against the
explicit local SQLite fallback (never RDS) — same DATABASE_MODE=sqlite
opt-in used throughout this workspace's Python tests. Async bodies are run
via ``asyncio.run()``, matching this repo's convention (no pytest-asyncio
dependency) — see apps/agent-orchestrator/tests/test_canvas_cache.py.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent.bridge import mappings, questions, sessions
from central_reporting_agent.bridge.uploads import StoredUpload

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    # central_reporting_core.db.DB_PATH is a module-level constant resolved once
    # at import time — setting TAKGEN_DB via monkeypatch.setenv() has no effect
    # after the first import in the test session, so the module attribute
    # itself must be patched per test to get an isolated database file.
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_test.db")


def _stored_upload(upload_id: str = "up_test") -> StoredUpload:
    return StoredUpload(
        upload_id=upload_id,
        original_filename="Lab Investigation.pbix",
        file_kind="pbix",
        storage_path=Path("/tmp/fake.pbix"),
        sha256="abc123",
        size_bytes=1024,
    )


def test_create_and_get_upload() -> None:
    async def run() -> None:
        created = await sessions.create_upload(OWNER, _stored_upload())
        fetched = await sessions.get_upload(OWNER, created["id"])

        assert fetched is not None
        assert fetched["original_filename"] == "Lab Investigation.pbix"
        assert fetched["sha256"] == "abc123"

    asyncio.run(run())


def test_get_upload_is_scoped_to_owner() -> None:
    async def run() -> None:
        created = await sessions.create_upload(OWNER, _stored_upload())

        assert await sessions.get_upload("someone-else", created["id"]) is None

    asyncio.run(run())


def test_create_session_starts_in_uploaded_status() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        assert session["status"] == "uploaded"
        assert session["state"] == {}
        assert session["claude_session_id"] is None

    asyncio.run(run())


def test_update_session_status_and_state_round_trips() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        updated = await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="awaiting_human",
            claude_session_id="claude-sess-1",
            state={"parsed_tables": 3},
        )

        assert updated is not None
        assert updated["status"] == "awaiting_human"
        assert updated["claude_session_id"] == "claude-sess-1"
        assert updated["state"] == {"parsed_tables": 3}

    asyncio.run(run())


def test_update_session_rejects_unknown_status() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        with pytest.raises(ValueError, match="unknown bridge session status"):
            await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="bogus")

    asyncio.run(run())


def test_terminal_status_cannot_transition_further() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="ingested")

        with pytest.raises(ValueError, match="terminal status"):
            await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="tracing")

    asyncio.run(run())


def test_cancelled_status_cannot_transition_further() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="cancelled")

        with pytest.raises(ValueError, match="terminal status"):
            await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="tracing")

    asyncio.run(run())


def test_failed_status_is_recoverable_not_terminal() -> None:
    """A turn ending in error (e.g. hitting max_turns mid-investigation) must
    not permanently lock the session out of ever reaching resolved/ingested —
    resolving a still-open mapping or answering a still-open question resumes
    the Claude session, and the status must be able to move forward again."""

    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="failed",
            error_text="boom",
        )

        updated = await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="awaiting_human")
        assert updated is not None
        assert updated["status"] == "awaiting_human"

        resolved = await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="resolved")
        assert resolved is not None
        assert resolved["status"] == "resolved"

    asyncio.run(run())


def test_update_session_returns_none_for_missing_session() -> None:
    async def run() -> None:
        result = await sessions.update_session(owner_id=OWNER, session_id="sess_missing", status="tracing")

        assert result is None

    asyncio.run(run())


def test_list_sessions_orders_by_most_recently_updated() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        first = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        second = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        await sessions.update_session(owner_id=OWNER, session_id=first["id"], status="extracting")

        listed = await sessions.list_sessions(OWNER)

        assert [s["id"] for s in listed][:1] == [first["id"]]
        assert {s["id"] for s in listed} == {first["id"], second["id"]}

    asyncio.run(run())


def test_delete_session_removes_it_and_its_cascaded_state() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        await mappings.create_candidates(
            session["id"],
            "my_table",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "lims", "table_name": "sample"}],
        )
        await questions.ask(session["id"], "my_table", "Which schema?")

        deleted = await sessions.delete_session(OWNER, session["id"])

        assert deleted is True
        assert await sessions.get_session(OWNER, session["id"]) is None
        assert await sessions.get_upload(OWNER, upload["id"]) is None
        assert await mappings.list_candidates(session["id"]) == []
        assert await questions.list_questions(session["id"]) == []

    asyncio.run(run())


def test_delete_session_returns_false_for_unknown_session() -> None:
    async def run() -> None:
        deleted = await sessions.delete_session(OWNER, "sess_missing")

        assert deleted is False

    asyncio.run(run())


def test_delete_session_is_scoped_to_owner() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        deleted = await sessions.delete_session("someone-else", session["id"])

        assert deleted is False
        assert await sessions.get_session(OWNER, session["id"]) is not None

    asyncio.run(run())


def test_delete_session_keeps_upload_if_another_session_still_references_it() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        first = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        second = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        await sessions.delete_session(OWNER, first["id"])

        assert await sessions.get_session(OWNER, second["id"]) is not None
        assert await sessions.get_upload(OWNER, upload["id"]) is not None

    asyncio.run(run())


def _stored_context_doc(upload_id: str = "up_ctx", filename: str = "data-dictionary.xlsx") -> StoredUpload:
    return StoredUpload(
        upload_id=upload_id,
        original_filename=filename,
        file_kind=Path(filename).suffix.removeprefix("."),
        storage_path=Path("/tmp/fake-ctx-doc"),
        sha256="def456",
        size_bytes=512,
    )


def test_create_and_list_context_docs() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        created = await sessions.create_context_doc(
            owner_id=OWNER,
            session_id=session["id"],
            stored=_stored_context_doc(),
            extracted_text="Sheet: OTIF\nDays Late | Status",
            extraction_error=None,
        )

        assert created["original_filename"] == "data-dictionary.xlsx"
        assert created["extracted_text"] == "Sheet: OTIF\nDays Late | Status"
        assert created["extraction_error"] is None

        listed = await sessions.list_context_docs(session["id"])
        assert [d["id"] for d in listed] == [created["id"]]

        fetched = await sessions.get_context_doc(session["id"], created["id"])
        assert fetched is not None
        assert fetched["file_kind"] == "xlsx"

    asyncio.run(run())


def test_get_context_doc_returns_none_for_unknown_id() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        assert await sessions.get_context_doc(session["id"], "cdoc_missing") is None

    asyncio.run(run())


def test_create_context_doc_persists_an_extraction_error() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        created = await sessions.create_context_doc(
            owner_id=OWNER,
            session_id=session["id"],
            stored=_stored_context_doc(filename="scan.pdf"),
            extracted_text=None,
            extraction_error="could not extract text from scan.pdf: password protected",
        )

        assert created["extracted_text"] is None
        assert "password protected" in created["extraction_error"]

    asyncio.run(run())


def test_delete_session_removes_its_context_docs() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        await sessions.create_context_doc(
            owner_id=OWNER,
            session_id=session["id"],
            stored=_stored_context_doc(),
            extracted_text="some text",
            extraction_error=None,
        )

        await sessions.delete_session(OWNER, session["id"])

        assert await sessions.list_context_docs(session["id"]) == []

    asyncio.run(run())


def test_create_context_note_numbers_notes_in_order() -> None:
    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        first = await sessions.create_context_note(owner_id=OWNER, session_id=session["id"], text="first note")
        second = await sessions.create_context_note(owner_id=OWNER, session_id=session["id"], text="second note")

        assert first["original_filename"] == "Note 1"
        assert second["original_filename"] == "Note 2"
        assert first["file_kind"] == "note"
        assert first["extracted_text"] == "first note"

    asyncio.run(run())


def test_create_context_note_does_not_collide_with_uploaded_documents() -> None:
    """Notes and uploaded documents share the same ordinal-free numbering —
    only file_kind == "note" rows count toward "Note N", so attaching a
    document first must not skip "Note 1"."""

    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        await sessions.create_context_doc(
            owner_id=OWNER,
            session_id=session["id"],
            stored=_stored_context_doc(),
            extracted_text="a document",
            extraction_error=None,
        )

        note = await sessions.create_context_note(owner_id=OWNER, session_id=session["id"], text="a note")

        assert note["original_filename"] == "Note 1"

    asyncio.run(run())


def test_delete_session_removes_notes_without_touching_the_filesystem() -> None:
    """A note has no storage_path on disk — delete_session's cleanup must
    skip it rather than trying (and failing) to unlink an empty path."""

    async def run() -> None:
        upload = await sessions.create_upload(OWNER, _stored_upload())
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        await sessions.create_context_note(owner_id=OWNER, session_id=session["id"], text="a note")

        deleted = await sessions.delete_session(OWNER, session["id"])

        assert deleted is True
        assert await sessions.list_context_docs(session["id"]) == []

    asyncio.run(run())
