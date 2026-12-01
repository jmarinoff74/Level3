"""Tests for the session orchestration logic, with a fake agent provider so
these never spawn a real Claude Code CLI subprocess (no network, no API
usage) — only claude_provider.py itself talks to a live agent, and it is
deliberately not exercised by this test suite.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent.bridge import mappings, orchestrator, questions, sessions, uploads
from central_reporting_agent.bridge.activity import registry as activity_registry
from central_reporting_agent.bridge.claude_runtime.provider import BridgeTurnResult
from central_reporting_agent.bridge.pbix.layout_parser import (
    LayoutParseError,
    ParsedLayout,
    ParsedPage,
    ParsedVisual,
    VisualFieldBinding,
)
from central_reporting_agent.bridge.pbix.parser import ParsedColumn, ParsedMeasure, ParsedReport, ParsedTable

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_orchestrator_test.db")


@pytest.fixture(autouse=True)
def _upload_root(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(uploads, "UPLOAD_ROOT", tmp_path / "bridge_uploads")


@pytest.fixture(autouse=True)
def _no_live_crosswalk_introspection(monkeypatch: pytest.MonkeyPatch):
    # Crosswalk behavior has dedicated tests. Orchestration unit tests must
    # not introspect a live PostgreSQL source when recognizing a PO report.
    async def preseed(**_kwargs):
        return {"tables": 0, "measures": 0}

    monkeypatch.setattr(orchestrator.known_mappings, "preseed_verified_mappings", preseed)


class _FakeProvider:
    """Records every call it receives; never touches a subprocess or network."""

    def __init__(self, *, narration: str = "", error: str | None = None, claude_session_id: str = "fake-session-1"):
        self.calls: list[dict] = []
        self._narration = narration
        self._error = error
        self._claude_session_id = claude_session_id

    async def run_turn(self, *, session_id: str, prompt: str, resume_session_id: str | None) -> BridgeTurnResult:
        self.calls.append({"session_id": session_id, "prompt": prompt, "resume_session_id": resume_session_id})
        return BridgeTurnResult(claude_session_id=self._claude_session_id, narration=self._narration, error=self._error)


async def _seed_upload_and_session(*, filename: str, content: bytes) -> tuple[dict, dict]:
    stored = await uploads.save_upload(filename=filename, content=content)
    upload = await sessions.create_upload(OWNER, stored)
    session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
    return upload, session


def _fake_pbix_bytes() -> bytes:
    """A minimal file pbixray will reject — used for the parse-failure path.
    (Building a *valid* .pbix from scratch is out of scope; the happy-path
    parsing behavior is already verified against real sample files in
    test_pbix_parser.py.)"""
    return b"PK\x03\x04not a real pbix"


def _find_sample_pbix() -> Path | None:
    configured = os.getenv("CENTRAL_REPORTING_REFERENCE_ROOT")
    candidates = [Path(configured)] if configured else []
    for parent in Path(__file__).resolve().parents:
        candidates.append(parent / "takgen" / "powerbi_data")
        candidates.append(parent / "central-reporting" / "powerbi_data")
    for root in candidates:
        candidate = root / "Lab Investigation.pbix"
        if candidate.exists():
            return candidate
    return None


_SAMPLE_PBIX = _find_sample_pbix()
_requires_sample = pytest.mark.skipif(
    _SAMPLE_PBIX is None, reason="no PBIX sample file available locally (see docs/reference-data.md)"
)


def test_is_powerbi_internal_table_matches_only_the_guid_suffixed_pattern() -> None:
    assert orchestrator._is_powerbi_internal_table("LocalDateTable_fa2ce5bb-1d77-41d9-8e92-eacbf51f9caf")
    assert orchestrator._is_powerbi_internal_table("DateTableTemplate_fa2ce5bb-1d77-41d9-8e92-eacbf51f9caf")
    assert not orchestrator._is_powerbi_internal_table("LocalDateTable_not_a_guid")
    assert not orchestrator._is_powerbi_internal_table("gmsgq_glims_sample")
    assert not orchestrator._is_powerbi_internal_table("Too much Inventory (Orders)")


@_requires_sample
def test_start_session_invokes_claude_even_when_every_table_looks_non_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    """The core bug this rewrite fixes: previously, if static M-classification
    found zero Postgres-shaped tables, the agent was never invoked at all and
    every real table was punted straight to the human with no investigation.
    Lab Investigation.pbix is 100% Databricks-sourced, so this is exactly that
    scenario — Claude must still run."""

    async def run() -> None:
        content = _SAMPLE_PBIX.read_bytes()
        stored = await uploads.save_upload(filename="Lab Investigation.pbix", content=content)
        upload = await sessions.create_upload(OWNER, stored)
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        fake = _FakeProvider(narration="Investigated every table.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        assert len(fake.calls) == 1
        prompt = fake.calls[0]["prompt"]
        assert "Tables to resolve" in prompt
        # PowerBI's own auto-generated date tables must not appear as things to resolve.
        assert "LocalDateTable_" not in prompt
        assert "DateTableTemplate_" not in prompt

        final = await sessions.get_session(OWNER, session["id"])
        assert final["status"] != "failed"

    asyncio.run(run())


@_requires_sample
def test_start_session_prompt_mentions_attached_context_docs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A supplementary document attached at upload (see context_docs.py) must
    be surfaced in the trace prompt — otherwise the agent has no way to know
    it exists or that read_context_doc is worth calling."""

    async def run() -> None:
        content = _SAMPLE_PBIX.read_bytes()
        stored = await uploads.save_upload(filename="Lab Investigation.pbix", content=content)
        upload = await sessions.create_upload(OWNER, stored)
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
        await sessions.create_context_doc(
            owner_id=OWNER,
            session_id=session["id"],
            stored=uploads.StoredUpload(
                upload_id="up_ctx",
                original_filename="otif-source.xlsx",
                file_kind="xlsx",
                storage_path=Path("/tmp/fake.xlsx"),
                sha256="abc",
                size_bytes=10,
            ),
            extracted_text="Sheet: OTIF\nDays Late",
            extraction_error=None,
        )

        fake = _FakeProvider(narration="Investigated every table.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        prompt = fake.calls[0]["prompt"]
        assert "otif-source.xlsx" in prompt
        assert "read_context_doc" in prompt

    asyncio.run(run())


@_requires_sample
def test_start_session_prompt_omits_context_doc_mention_when_none_attached(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        content = _SAMPLE_PBIX.read_bytes()
        stored = await uploads.save_upload(filename="Lab Investigation.pbix", content=content)
        upload = await sessions.create_upload(OWNER, stored)
        session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])

        fake = _FakeProvider(narration="Investigated every table.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        assert "read_context_doc" not in fake.calls[0]["prompt"]

    asyncio.run(run())


def test_start_session_prompt_leads_with_real_sample_data_over_name_based_hints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The core fix for a real, verified false-lead: the agent's own
    name-based guesses for a table called "On Time" were all wrong (none of
    the 3 candidates had a matching column at all) — but the PBIX's own
    cached data contained the real PO number/batch number/brand values the
    report actually displays. Those must dominate the prompt over the
    Power-Query-hint-based guessing that produced the wrong candidates."""

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parser is faked")

        report = ParsedReport(
            tables=(
                ParsedTable(
                    name="On Time",
                    columns=(ParsedColumn(name="PO Number", data_type="string"),),
                    m_expression='Excel.Workbook(File.Contents("C:\\data.xlsx"), null, true)',
                    sample_rows=({"PO Number": "4501995194", "Brand": "PANTOPRAZOLE", "Status": "Complete"},),
                ),
            ),
            measures=(),
        )
        monkeypatch.setattr(orchestrator, "parse_pbix", lambda _path: report)

        fake = _FakeProvider(narration="Investigated the table.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        prompt = fake.calls[0]["prompt"]
        assert "REAL DATA FIRST" in prompt
        assert "SEMANTIC MODEL AS LAST-RESORT FALLBACK" in prompt
        assert "PO Number='4501995194'" in prompt
        assert "Brand='PANTOPRAZOLE'" in prompt
        # the real-value evidence must appear before the name-based fallback hint in the prompt text
        assert prompt.index("PO Number='4501995194'") < prompt.index("Fallback context")

    asyncio.run(run())


def test_start_session_prompt_omits_sample_values_for_columns_never_shown_in_the_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bug this guards: a real uploaded report's "On Time"/"UD" tables
    carried 26/23 semantic-model columns each, but only 14/15 of those ever
    appeared on a visual — the rest (e.g. real quantity/supply-model-code
    fields) were still fed to the agent as "real sample data" and let it
    match/rank a candidate destination table by columns the report never
    displays at all, producing the exact wrong-table confusion this whole
    report-first design is meant to prevent. Only report-visible columns'
    values may appear as evidence, even though the table itself is legitimately
    traceable (unlike the whole-table skip covered by the sibling test above)."""

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parser is faked")

        report = ParsedReport(
            tables=(
                ParsedTable(
                    name="On Time",
                    columns=(
                        ParsedColumn(name="PO Number", data_type="string"),
                        ParsedColumn(name="Supply Model Category Code", data_type="string"),
                    ),
                    m_expression=None,
                    sample_rows=({"PO Number": "4501995194", "Supply Model Category Code": "VMI-CONSIGNED"},),
                ),
            ),
            measures=(),
        )
        monkeypatch.setattr(orchestrator, "parse_pbix", lambda _path: report)

        layout = ParsedLayout(
            pages=(
                ParsedPage(
                    name="p1",
                    display_name="Page 1",
                    width=1280,
                    height=720,
                    visuals=(
                        _visual(
                            category="table",
                            bindings=(_binding(role="Values", table="On Time", column="PO Number", is_measure=False),),
                        ),
                    ),
                ),
            )
        )
        monkeypatch.setattr(orchestrator, "parse_report_layout", lambda _path: layout)

        fake = _FakeProvider(narration="Investigated the table.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        prompt = fake.calls[0]["prompt"]
        assert "PO Number='4501995194'" in prompt
        assert "Supply Model Category Code" not in prompt
        assert "VMI-CONSIGNED" not in prompt

        final = await sessions.get_session(OWNER, session["id"])
        persisted_rows = final["state"]["table_sample_rows"]["On Time"]
        assert all("Supply Model Category Code" not in row for row in persisted_rows)

    asyncio.run(run())


def test_start_session_prompt_falls_back_to_hint_when_no_sample_data(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parser is faked")

        report = ParsedReport(
            tables=(
                ParsedTable(
                    name="On Time",
                    columns=(ParsedColumn(name="PO Number", data_type="string"),),
                    m_expression=None,
                    sample_rows=(),
                ),
            ),
            measures=(),
        )
        monkeypatch.setattr(orchestrator, "parse_pbix", lambda _path: report)
        fake = _FakeProvider(narration="Investigated the table.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        prompt = fake.calls[0]["prompt"]
        assert "no real sample data available" in prompt

    asyncio.run(run())


def test_start_session_marks_failed_on_unparsable_file() -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        final = await sessions.get_session(OWNER, session["id"])
        assert final["status"] == "failed"
        assert final["error_text"]

    asyncio.run(run())


def test_start_session_returns_quietly_for_a_missing_session() -> None:
    async def run() -> None:
        # Should not raise even though this session id was never created.
        await orchestrator.start_session(owner_id=OWNER, session_id="sess_does_not_exist")

    asyncio.run(run())


def test_resume_after_resolution_calls_the_provider_with_resume_session_id(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="awaiting_human",
            claude_session_id="prior-session-id",
        )
        await mappings.create_candidates(
            session["id"],
            "my_table",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "lims", "table_name": "sample"}],
        )

        fake = _FakeProvider(narration="Continuing trace...")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await mappings.resolve_field(
            session_id=session["id"],
            field_id="my_table",
            resolved_schema="lims",
            resolved_table="sample",
            resolved_column="value",
            confirmed_by=OWNER,
        )
        await orchestrator.resume_after_resolution(owner_id=OWNER, session_id=session["id"], field_id="my_table")

        assert len(fake.calls) == 1
        assert fake.calls[0]["resume_session_id"] == "prior-session-id"
        assert "lims.sample" in fake.calls[0]["prompt"]

        final = await sessions.get_session(OWNER, session["id"])
        assert final["status"] == "resolved"  # the only field was just resolved -> nothing left unresolved
        assert final["claude_session_id"] == "fake-session-1"


def test_settling_to_resolved_publishes_a_refresh_triggering_event_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    """The frontend only re-fetches session/candidate state on specific event
    kinds (bridge-session-state.ts's REFRESH_ON_KINDS) — publishing the
    awaiting_human -> resolved transition under the generic "info" kind meant
    the UI (status stepper, sidebar tag, ingest button) silently never
    reflected that the session had actually finished, looking permanently
    stuck until a full page reload."""

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="awaiting_human",
            claude_session_id="prior-session-id",
        )
        await mappings.create_candidates(
            session["id"],
            "my_table",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "lims", "table_name": "sample"}],
        )
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: _FakeProvider())

        published: list[str] = []
        original_publish = activity_registry.publish

        async def _spy_publish(session_id: str, kind: str, **payload):
            published.append(kind)
            return await original_publish(session_id, kind, **payload)

        monkeypatch.setattr(activity_registry, "publish", _spy_publish)

        await mappings.resolve_field(
            session_id=session["id"],
            field_id="my_table",
            resolved_schema="lims",
            resolved_table="sample",
            resolved_column="value",
            confirmed_by=OWNER,
        )
        await orchestrator.resume_after_resolution(owner_id=OWNER, session_id=session["id"], field_id="my_table")

        assert (await sessions.get_session(OWNER, session["id"]))["status"] == "resolved"
        assert "resolved" in published
        assert "info" not in published

    asyncio.run(run())

    asyncio.run(run())


def test_resume_after_resolution_marks_failed_on_provider_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        await mappings.create_candidates(
            session["id"],
            "my_table",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "lims", "table_name": "sample"}],
        )
        fake = _FakeProvider(error="the CLI could not be found")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await mappings.resolve_field(
            session_id=session["id"],
            field_id="my_table",
            resolved_schema="lims",
            resolved_table="sample",
            resolved_column=None,
            confirmed_by=OWNER,
        )
        await orchestrator.resume_after_resolution(owner_id=OWNER, session_id=session["id"], field_id="my_table")

        final = await sessions.get_session(OWNER, session["id"])
        assert final["status"] == "failed"
        assert "CLI could not be found" in final["error_text"]

    asyncio.run(run())


def test_resume_after_resolution_persists_claude_session_id_even_on_provider_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """claude_session_id must be saved even when the turn errors (e.g. hitting
    max_turns) — otherwise a later retry loses the SDK-side conversation and
    the agent has to re-investigate from scratch, burning through turns again."""

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        await mappings.create_candidates(
            session["id"],
            "my_table",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "lims", "table_name": "sample"}],
        )
        fake = _FakeProvider(error="hit max_turns", claude_session_id="mid-turn-session-id")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await mappings.resolve_field(
            session_id=session["id"],
            field_id="my_table",
            resolved_schema="lims",
            resolved_table="sample",
            resolved_column=None,
            confirmed_by=OWNER,
        )
        await orchestrator.resume_after_resolution(owner_id=OWNER, session_id=session["id"], field_id="my_table")

        final = await sessions.get_session(OWNER, session["id"])
        assert final["status"] == "failed"
        assert final["claude_session_id"] == "mid-turn-session-id"

    asyncio.run(run())


def test_retry_after_failure_resumes_with_prior_claude_session_id(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="failed",
            claude_session_id="mid-turn-session-id",
            error_text="hit max_turns",
        )

        fake = _FakeProvider(narration="Picking up where I left off.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.retry_after_failure(owner_id=OWNER, session_id=session["id"])

        assert len(fake.calls) == 1
        assert fake.calls[0]["resume_session_id"] == "mid-turn-session-id"

        final = await sessions.get_session(OWNER, session["id"])
        assert final["status"] == "resolved"  # nothing left unresolved once the retried turn succeeds
        assert final["claude_session_id"] == "fake-session-1"

    asyncio.run(run())


def test_retry_after_failure_is_a_noop_unless_status_is_failed() -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        # Freshly created session is "uploaded", not "failed" — retrying
        # should not touch it or try to invoke a provider.
        await orchestrator.retry_after_failure(owner_id=OWNER, session_id=session["id"])

        final = await sessions.get_session(OWNER, session["id"])
        assert final["status"] == "uploaded"

    asyncio.run(run())


def test_resume_after_answer_feeds_the_answer_back_to_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="awaiting_human",
            claude_session_id="prior-session-id",
        )
        asked = await questions.ask(session["id"], "my_table", "Which schema should I look in?")
        await questions.answer(session["id"], asked["id"], "the lims schema")

        fake = _FakeProvider(narration="Found it in lims.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.resume_after_answer(owner_id=OWNER, session_id=session["id"], question_id=asked["id"])

        assert len(fake.calls) == 1
        prompt = fake.calls[0]["prompt"]
        assert "my_table" in prompt
        assert "the lims schema" in prompt
        assert fake.calls[0]["resume_session_id"] == "prior-session-id"

        final = await sessions.get_session(OWNER, session["id"])
        assert final["status"] == "resolved"  # the only open thing was that question, now answered

    asyncio.run(run())


def test_resume_after_answer_is_a_noop_if_the_question_is_still_open() -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        asked = await questions.ask(session["id"], "my_table", "Which schema should I look in?")

        # Never answered — resuming shouldn't call the provider at all.
        await orchestrator.resume_after_answer(owner_id=OWNER, session_id=session["id"], question_id=asked["id"])

        final = await sessions.get_session(OWNER, session["id"])
        assert final["status"] == "uploaded"  # untouched

    asyncio.run(run())


def test_resume_after_note_feeds_the_note_back_to_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="awaiting_human",
            claude_session_id="prior-session-id",
        )

        fake = _FakeProvider(narration="Found it thanks to the note.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.resume_after_note(
            owner_id=OWNER,
            session_id=session["id"],
            note_text="Days Late = actual minus expected",
        )

        assert len(fake.calls) == 1
        assert "Days Late = actual minus expected" in fake.calls[0]["prompt"]
        assert "read_context_doc" in fake.calls[0]["prompt"]
        assert fake.calls[0]["resume_session_id"] == "prior-session-id"

    asyncio.run(run())


def test_resume_after_note_is_a_noop_for_a_terminal_session(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="cancelled")

        fake = _FakeProvider()
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.resume_after_note(owner_id=OWNER, session_id=session["id"], note_text="a note")

        assert len(fake.calls) == 0

    asyncio.run(run())


def test_resume_after_note_returns_quietly_for_a_missing_session() -> None:
    async def run() -> None:
        await orchestrator.resume_after_note(owner_id=OWNER, session_id="sess_does_not_exist", note_text="a note")

    asyncio.run(run())


def test_ingest_session_requires_resolved_status() -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())

        with pytest.raises(orchestrator.OrchestratorError, match="must be 'resolved'"):
            await orchestrator.ingest_session(owner_id=OWNER, session_id=session["id"])

    asyncio.run(run())


def test_ingest_session_requires_at_least_one_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="broken.pbix", content=_fake_pbix_bytes())
        await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="resolved")

        with pytest.raises(orchestrator.OrchestratorError, match="no confirmed mappings"):
            await orchestrator.ingest_session(owner_id=OWNER, session_id=session["id"])

    asyncio.run(run())


def test_ingest_session_builds_a_live_widget_from_confirmed_layout_and_mappings() -> None:
    """End-to-end: a resolved session with a real parsed layout, a confirmed
    table mapping, and a confirmed column binding produces a dashboard whose
    widget is a LIVE bridgeTable — never a frozen staticSnapshot dump. Unlike
    the old preview_confirmed_field-based ingest, build_visual_widgets is
    pure Python, so this doesn't need a real Postgres connection to test."""

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=_fake_pbix_bytes())
        layout_state = {
            "pages": [
                {
                    "visuals": [
                        {
                            "id": "v1",
                            "visual_type": "tableEx",
                            "category": "table",
                            "title": "On Time",
                            "field_ids": ["On Time"],
                            "bindings": [
                                {
                                    "role": "Values",
                                    "table": "On Time",
                                    "column": "brand_nm",
                                    "display_name": "Brand",
                                    "is_measure": False,
                                },
                            ],
                        }
                    ],
                }
            ],
        }
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="resolved",
            state={"report_title": "Pred Overview.pbix", "layout": layout_state},
        )
        await mappings.resolve_field(
            session_id=session["id"],
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_po_dtl",
            resolved_column=None,
            confirmed_by=OWNER,
        )
        await mappings.resolve_measure(
            session_id=session["id"],
            field_id="On Time",
            measure_name="brand_nm",
            resolved_column="brand_nm",
            sql_expression='"brand_nm"',
            confirmed_by=OWNER,
        )

        created = await orchestrator.ingest_session(owner_id=OWNER, session_id=session["id"])

        from central_reporting_agent import saved_dashboards

        dashboard = await saved_dashboards.get_dashboard(OWNER, created["id"])
        widgets = dashboard["dashboard"]["widgets"]
        assert len(widgets) == 1
        assert widgets[0]["kind"] == "bridgeTable"
        assert widgets[0]["schema_name"] == "po_adh"
        assert widgets[0]["table"] == "txn_po_dtl"
        assert widgets[0]["columns"] == ["brand_nm"]

        final_session = await sessions.get_session(OWNER, session["id"])
        assert final_session["status"] == "ingested"

    asyncio.run(run())


# --- _charted_measures: scoping which DAX measures actually need
# column-level confirmation (only ones bound to a chart/card/pivot's value
# role somewhere in the parsed layout) ---


def _measure(table: str, name: str, expression: str = "SUM(1)") -> ParsedMeasure:
    return ParsedMeasure(table=table, name=name, expression=expression, display_folder=None)


def _binding(*, role: str, table: str, column: str, is_measure: bool) -> VisualFieldBinding:
    return VisualFieldBinding(role=role, table=table, column=column, display_name=column, is_measure=is_measure)


def _visual(
    *,
    category: str,
    bindings: tuple[VisualFieldBinding, ...],
    visual_type: str = "clusteredColumnChart",
    title: str | None = None,
    field_ids: tuple[str, ...] | None = None,
) -> ParsedVisual:
    return ParsedVisual(
        id="v1",
        visual_type=visual_type,
        category=category,
        x=0,
        y=0,
        width=100,
        height=100,
        title=title,
        field_ids=field_ids if field_ids is not None else tuple(dict.fromkeys(b.table for b in bindings)),
        bindings=bindings,
    )


def _report(measures: list[ParsedMeasure]) -> ParsedReport:
    return ParsedReport(tables=(ParsedTable(name="On Time", columns=(), m_expression=None),), measures=tuple(measures))


def test_charted_measures_finds_a_measure_bound_to_a_charts_value_role() -> None:
    report = _report([_measure("On Time", "Days Late Measure v3")])
    layout = ParsedLayout(
        pages=(
            ParsedPage(
                name="p1",
                display_name="Page",
                width=1280,
                height=720,
                visuals=(
                    _visual(
                        category="chart",
                        bindings=(
                            _binding(role="Y", table="On Time", column="Days Late Measure v3", is_measure=True),
                            _binding(
                                role="Category", table="On Time", column="Batch PO Delivery Key", is_measure=False
                            ),
                        ),
                    ),
                ),
            ),
        )
    )

    charted = orchestrator._charted_measures(report, layout)

    assert list(charted.keys()) == ["On Time"]
    assert charted["On Time"][0].name == "Days Late Measure v3"


def test_charted_measures_ignores_measures_bound_only_to_category_role() -> None:
    """A measure would be unusual on a Category/Series axis, but if it
    happens to be, it's not a plotted *value* and doesn't need confirmation."""
    report = _report([_measure("On Time", "Some Grouping Measure")])
    layout = ParsedLayout(
        pages=(
            ParsedPage(
                name="p1",
                display_name="Page",
                width=1280,
                height=720,
                visuals=(
                    _visual(
                        category="chart",
                        bindings=(
                            _binding(role="Category", table="On Time", column="Some Grouping Measure", is_measure=True),
                        ),
                    ),
                ),
            ),
        )
    )

    assert orchestrator._charted_measures(report, layout) == {}


def test_charted_measures_ignores_measures_never_bound_to_any_visual() -> None:
    """Most measures in a real report are formatting helpers (conditional
    colors) that never appear as a plotted value at all."""
    report = _report([_measure("On Time", "% On Time Colour"), _measure("On Time", "Days Late Measure v3")])
    layout = ParsedLayout(
        pages=(
            ParsedPage(
                name="p1",
                display_name="Page",
                width=1280,
                height=720,
                visuals=(
                    _visual(
                        category="chart",
                        bindings=(_binding(role="Y", table="On Time", column="Days Late Measure v3", is_measure=True),),
                    ),
                ),
            ),
        )
    )

    charted = orchestrator._charted_measures(report, layout)

    names = {m.name for m in charted["On Time"]}
    assert names == {"Days Late Measure v3"}


def test_charted_measures_deduplicates_across_pages() -> None:
    report = _report([_measure("On Time", "Days Late Measure v3")])
    visual = _visual(
        category="chart",
        bindings=(_binding(role="Y", table="On Time", column="Days Late Measure v3", is_measure=True),),
    )
    layout = ParsedLayout(
        pages=(
            ParsedPage(name="p1", display_name="Page 1", width=1280, height=720, visuals=(visual,)),
            ParsedPage(name="p2", display_name="Page 2", width=1280, height=720, visuals=(visual,)),
        )
    )

    charted = orchestrator._charted_measures(report, layout)

    assert len(charted["On Time"]) == 1


def test_charted_measures_returns_empty_when_layout_is_unavailable() -> None:
    report = _report([_measure("On Time", "Days Late Measure v3")])
    assert orchestrator._charted_measures(report, None) == {}


# --- _report_context_by_table: report-first tracing context (real visual
# titles/column labels from Report/Layout, fed into the trace prompt ahead of
# the semantic model's own names) ---


def test_report_context_by_table_returns_empty_when_layout_is_unavailable() -> None:
    assert orchestrator._report_context_by_table(None) == {}


def test_report_context_by_table_includes_visual_title_and_column_labels() -> None:
    layout = ParsedLayout(
        pages=(
            ParsedPage(
                name="p1",
                display_name="LTFF - Usage Decision",
                width=1280,
                height=720,
                visuals=(
                    _visual(
                        category="chart",
                        title="Days Late Per Batch (Workdays)",
                        bindings=(
                            _binding(role="Y", table="UD", column="Days Late", is_measure=True),
                            _binding(role="Category", table="UD", column="Batch number", is_measure=False),
                        ),
                    ),
                ),
            ),
        )
    )

    context = orchestrator._report_context_by_table(layout)

    assert list(context.keys()) == ["UD"]
    entry = context["UD"][0]
    assert "LTFF - Usage Decision" in entry
    assert "Days Late Per Batch (Workdays)" in entry
    assert "Days Late" in entry
    assert "Batch number" in entry


def test_report_context_by_table_falls_back_to_field_ids_without_resolved_bindings() -> None:
    """A slicer or an unrecognized visual type still attributes to its
    table(s) via field_ids, just without column labels."""
    layout = ParsedLayout(
        pages=(
            ParsedPage(
                name="p1",
                display_name="Page",
                width=1280,
                height=720,
                visuals=(_visual(category="filter", title="Brand filter", bindings=(), field_ids=("On Time",)),),
            ),
        )
    )

    context = orchestrator._report_context_by_table(layout)

    assert "On Time" in context
    assert "Brand filter" in context["On Time"][0]
    assert "columns shown" not in context["On Time"][0]


def test_report_context_by_table_caps_entries_per_table() -> None:
    visuals = tuple(
        _visual(
            category="chart",
            title=f"Chart {i}",
            bindings=(_binding(role="Y", table="On Time", column="X", is_measure=False),),
        )
        for i in range(5)
    )
    layout = ParsedLayout(pages=(ParsedPage(name="p1", display_name="Page", width=1280, height=720, visuals=visuals),))

    context = orchestrator._report_context_by_table(layout, max_visuals_per_table=3)

    assert len(context["On Time"]) == 3


def test_start_session_prompt_includes_report_context_ahead_of_semantic_model_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole point of report-first tracing: the prompt should describe a
    table the way the report's own visuals label it, not just the model's
    raw table/column names — and that context must appear before the
    semantic-model fallback hint, matching the new numbered priority order."""

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parser is faked")

        report = ParsedReport(
            tables=(
                ParsedTable(name="UD", columns=(ParsedColumn(name="Days Late", data_type="int"),), m_expression=None),
            ),
            measures=(),
        )
        monkeypatch.setattr(orchestrator, "parse_pbix", lambda _path: report)

        layout = ParsedLayout(
            pages=(
                ParsedPage(
                    name="p1",
                    display_name="LTFF - Usage Decision",
                    width=1280,
                    height=720,
                    visuals=(
                        _visual(
                            category="chart",
                            title="Days Late Per Batch (Workdays)",
                            bindings=(_binding(role="Y", table="UD", column="Days Late", is_measure=False),),
                        ),
                    ),
                ),
            )
        )
        monkeypatch.setattr(orchestrator, "parse_report_layout", lambda _path: layout)

        fake = _FakeProvider(narration="Investigated the table.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        prompt = fake.calls[0]["prompt"]
        assert "REPORT CONTEXT SECOND" in prompt
        assert "Appears in the report as" in prompt
        assert "Days Late Per Batch (Workdays)" in prompt
        assert prompt.index("Appears in the report as") < prompt.index("Fallback context")

    asyncio.run(run())


def test_start_session_skips_semantic_model_tables_never_used_by_any_report_visual(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bug this guards: a real uploaded report had 17 semantic-model
    tables but only 2 ("On Time", "UD") were ever bound to a visual on any
    page — the other 15 (12 PowerBI-internal date tables plus 3 genuine
    business tables left over from an earlier report iteration) were being
    traced anyway, surfacing pointless HITL prompts for tables the report
    never displays and no ingested widget could ever use."""

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parser is faked")

        report = ParsedReport(
            tables=(
                ParsedTable(
                    name="On Time", columns=(ParsedColumn(name="Brand", data_type="string"),), m_expression=None
                ),
                ParsedTable(name="UD", columns=(ParsedColumn(name="Brand", data_type="string"),), m_expression=None),
                ParsedTable(
                    name="Too Much Inventory",
                    columns=(ParsedColumn(name="Brand", data_type="string"),),
                    m_expression=None,
                ),
            ),
            measures=(),
        )
        monkeypatch.setattr(orchestrator, "parse_pbix", lambda _path: report)

        layout = ParsedLayout(
            pages=(
                ParsedPage(
                    name="p1",
                    display_name="Page 1",
                    width=1280,
                    height=720,
                    visuals=(
                        _visual(
                            category="table",
                            bindings=(_binding(role="Values", table="On Time", column="Brand", is_measure=False),),
                        ),
                        _visual(
                            category="table",
                            bindings=(_binding(role="Values", table="UD", column="Brand", is_measure=False),),
                        ),
                    ),
                ),
            )
        )
        monkeypatch.setattr(orchestrator, "parse_report_layout", lambda _path: layout)

        fake = _FakeProvider(narration="Investigated.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        final = await sessions.get_session(OWNER, session["id"])
        assert set(final["state"]["traceable_field_ids"]) == {"On Time", "UD"}
        assert "Too Much Inventory" not in final["state"]["traceable_field_ids"]
        prompt = fake.calls[0]["prompt"]
        assert "Too Much Inventory" not in prompt

    asyncio.run(run())


def test_start_session_traces_every_table_when_layout_parsing_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """No layout at all (parse failure, or a report with zero visuals) means
    we don't know what's actually used — fall back to tracing every
    semantic-model table rather than silently tracing nothing."""

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parser is faked")

        report = ParsedReport(
            tables=(
                ParsedTable(
                    name="On Time", columns=(ParsedColumn(name="Brand", data_type="string"),), m_expression=None
                ),
                ParsedTable(
                    name="Orphan Table", columns=(ParsedColumn(name="X", data_type="string"),), m_expression=None
                ),
            ),
            measures=(),
        )
        monkeypatch.setattr(orchestrator, "parse_pbix", lambda _path: report)

        def _raise_layout_error(_path):
            raise LayoutParseError("could not parse")

        monkeypatch.setattr(orchestrator, "parse_report_layout", _raise_layout_error)

        fake = _FakeProvider(narration="Investigated.")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        final = await sessions.get_session(OWNER, session["id"])
        assert set(final["state"]["traceable_field_ids"]) == {"On Time", "Orphan Table"}

    asyncio.run(run())


# --- resume_after_resolution's measure-column prompt extension ---


def test_resume_after_resolution_extends_the_prompt_with_pending_charted_measures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parsers are faked")
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="awaiting_human",
            claude_session_id="prior-session-id",
            # start_session computes and persists this once at parse time —
            # resume_after_resolution reads it back rather than re-parsing.
            state={
                "charted_measures": {
                    "On Time": [
                        {
                            "name": "Days Late Measure v3",
                            "expression": "MAXX('On Time', IFERROR(VALUE('On Time'[Days Late Power BI]), BLANK()))",
                        },
                    ]
                }
            },
        )
        await mappings.create_candidates(
            session["id"],
            "On Time",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "po_adh", "table_name": "txn_event_dtl_glbl"}],
        )

        fake = _FakeProvider(narration="Continuing trace...")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await mappings.resolve_field(
            session_id=session["id"],
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_event_dtl_glbl",
            resolved_column=None,
            confirmed_by=OWNER,
        )
        await orchestrator.resume_after_resolution(owner_id=OWNER, session_id=session["id"], field_id="On Time")

        # This fake provider never actually calls propose_measure_sql, so the
        # measure stays pending after every turn — _settle_status_after_turn's
        # completeness retry (see orchestrator._MAX_COLUMN_CONFIRMATION_RETRIES)
        # nudges the agent to finish it up to the retry cap before giving up,
        # hence more than just this one resume call.
        assert len(fake.calls) == 1 + orchestrator._MAX_COLUMN_CONFIRMATION_RETRIES
        prompt = fake.calls[0]["prompt"]
        assert "Days Late Measure v3" in prompt
        assert "propose_measure_sql" in prompt
        assert "MAXX(" in prompt  # the actual DAX expression is included, not just the name

    asyncio.run(run())


def test_resume_after_resolution_measure_prompt_mentions_context_docs_when_attached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parsers are faked")
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="awaiting_human",
            claude_session_id="prior-session-id",
            state={"charted_measures": {"On Time": [{"name": "Days Late Measure v3", "expression": "MAXX(...)"}]}},
        )
        await mappings.create_candidates(
            session["id"],
            "On Time",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "po_adh", "table_name": "txn_event_dtl_glbl"}],
        )
        await sessions.create_context_doc(
            owner_id=OWNER,
            session_id=session["id"],
            stored=uploads.StoredUpload(
                upload_id="up_ctx",
                original_filename="otif-source.xlsx",
                file_kind="xlsx",
                storage_path=Path("/tmp/fake.xlsx"),
                sha256="abc",
                size_bytes=10,
            ),
            extracted_text="Days Late = actual - expected",
            extraction_error=None,
        )

        fake = _FakeProvider(narration="Continuing trace...")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await mappings.resolve_field(
            session_id=session["id"],
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_event_dtl_glbl",
            resolved_column=None,
            confirmed_by=OWNER,
        )
        await orchestrator.resume_after_resolution(owner_id=OWNER, session_id=session["id"], field_id="On Time")

        prompt = fake.calls[0]["prompt"]
        assert "read_context_doc" in prompt
        assert "pre-computed upstream" in prompt

    asyncio.run(run())


def test_charted_measures_state_survives_the_real_start_to_resume_call_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unlike the two tests above (which hand-seed ``state.charted_measures``
    to isolate the prompt-building logic), this drives the real sequence a
    live session goes through: start_session persists the map, several more
    update_session calls happen in between (claude_session_id write,
    _settle_status_after_turn's status flip) with no ``state=`` of their own,
    and resume_after_resolution must still read back what start_session
    wrote. Guards against a future update_session call rebuilding ``state``
    without preserving this key — session.py's ``state=None`` default
    preserves it today, but nothing stops a new call from passing a partial
    literal dict instead."""

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parsers are faked")

        report = _report(
            [_measure("On Time", "Days Late Measure v3", "MAXX('On Time', VALUE('On Time'[Days Late Power BI]))")]
        )
        report = ParsedReport(
            tables=(
                ParsedTable(
                    name="On Time",
                    columns=(ParsedColumn(name="Days Late Power BI", data_type="int64"),),
                    m_expression=None,
                ),
            ),
            measures=report.measures,
        )
        layout = ParsedLayout(
            pages=(
                ParsedPage(
                    name="p1",
                    display_name="Page",
                    width=1280,
                    height=720,
                    visuals=(
                        _visual(
                            category="chart",
                            bindings=(
                                _binding(role="Y", table="On Time", column="Days Late Measure v3", is_measure=True),
                            ),
                        ),
                    ),
                ),
            )
        )
        monkeypatch.setattr(orchestrator, "parse_pbix", lambda _path: report)
        monkeypatch.setattr(orchestrator, "parse_report_layout", lambda _path: layout)

        fake = _FakeProvider(narration="Investigated the table.", claude_session_id="turn-1-session")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.start_session(owner_id=OWNER, session_id=session["id"])

        mid_session = await sessions.get_session(OWNER, session["id"])
        assert mid_session["state"]["charted_measures"]["On Time"][0]["name"] == "Days Late Measure v3"

        await mappings.create_candidates(
            session["id"],
            "On Time",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "po_adh", "table_name": "txn_event_dtl_glbl"}],
        )
        await mappings.resolve_field(
            session_id=session["id"],
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_event_dtl_glbl",
            resolved_column=None,
            confirmed_by=OWNER,
        )
        await orchestrator.resume_after_resolution(owner_id=OWNER, session_id=session["id"], field_id="On Time")

        # start_session's trace turn, then this resume turn, then the
        # completeness retry's continuation turns (this fake never actually
        # confirms the measure, so it retries up to the cap before settling).
        assert len(fake.calls) == 2 + orchestrator._MAX_COLUMN_CONFIRMATION_RETRIES
        prompt = fake.calls[1]["prompt"]
        assert "Days Late Measure v3" in prompt
        assert "propose_measure_sql" in prompt

    asyncio.run(run())


def test_resume_after_resolution_does_not_re_prompt_an_already_proposed_measure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parsers are faked")
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="awaiting_human",
            claude_session_id="prior-session-id",
            state={"charted_measures": {"On Time": [{"name": "Days Late Measure v3", "expression": "SUM(1)"}]}},
        )
        await mappings.create_candidates(
            session["id"],
            "On Time",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "po_adh", "table_name": "txn_event_dtl_glbl"}],
        )

        await mappings.resolve_field(
            session_id=session["id"],
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_event_dtl_glbl",
            resolved_column=None,
            confirmed_by=OWNER,
        )
        # Already proposed (e.g. by a prior turn) — must not be re-prompted.
        await mappings.create_candidates(
            session["id"],
            "On Time",
            dax_expression=None,
            candidates=[
                {
                    "source_kind": "postgres_table",
                    "schema_name": "po_adh",
                    "table_name": "txn_event_dtl_glbl",
                    "column_name": "days_late_power_bi",
                }
            ],
            measure_name="Days Late Measure v3",
        )

        fake = _FakeProvider(narration="Continuing trace...")
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await orchestrator.resume_after_resolution(owner_id=OWNER, session_id=session["id"], field_id="On Time")

        assert "Days Late Measure v3" not in fake.calls[0]["prompt"]

    asyncio.run(run())


def test_settle_after_turn_stops_retrying_once_a_nudged_measure_gets_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The completeness retry (``orchestrator._MAX_COLUMN_CONFIRMATION_RETRIES``)
    exists to nudge an agent that abandoned a pending column/measure list
    partway through — but it must stop as soon as that nudge actually works,
    not burn through its full retry budget regardless. A provider stub whose
    second call records a candidate for the still-pending measure (simulating
    the agent finally calling propose_measure_sql in response to the nudge)
    should see exactly one retry, not the full cap."""

    class _RespondsToNudgeProvider:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def run_turn(self, *, session_id: str, prompt: str, resume_session_id: str | None) -> BridgeTurnResult:
            self.calls.append({"session_id": session_id, "prompt": prompt, "resume_session_id": resume_session_id})
            if len(self.calls) == 2:
                await mappings.create_candidates(
                    session_id,
                    "On Time",
                    dax_expression=None,
                    candidates=[
                        {
                            "source_kind": "postgres_table",
                            "schema_name": "po_adh",
                            "table_name": "txn_event_dtl_glbl",
                            "column_name": "days_late_power_bi",
                        }
                    ],
                    measure_name="Days Late Measure v3",
                )
            return BridgeTurnResult(claude_session_id="resolved-session", narration="", error=None)

    async def run() -> None:
        _, session = await _seed_upload_and_session(filename="report.pbix", content=b"irrelevant, parsers are faked")
        await sessions.update_session(
            owner_id=OWNER,
            session_id=session["id"],
            status="awaiting_human",
            claude_session_id="prior-session-id",
            state={"charted_measures": {"On Time": [{"name": "Days Late Measure v3", "expression": "SUM(1)"}]}},
        )
        await mappings.create_candidates(
            session["id"],
            "On Time",
            dax_expression=None,
            candidates=[{"source_kind": "ambiguous", "schema_name": "po_adh", "table_name": "txn_event_dtl_glbl"}],
        )

        fake = _RespondsToNudgeProvider()
        monkeypatch.setattr(orchestrator, "create_bridge_agent_provider", lambda: fake)

        await mappings.resolve_field(
            session_id=session["id"],
            field_id="On Time",
            resolved_schema="po_adh",
            resolved_table="txn_event_dtl_glbl",
            resolved_column=None,
            confirmed_by=OWNER,
        )
        await orchestrator.resume_after_resolution(owner_id=OWNER, session_id=session["id"], field_id="On Time")

        # call 1: the resume turn itself (measure still pending after it, per
        # this stub). call 2: the completeness-retry nudge, which resolves
        # the measure as a side effect — no third call should follow.
        assert len(fake.calls) == 2
        assert "Days Late Measure v3" in fake.calls[1]["prompt"]
        final_session = await sessions.get_session(OWNER, session["id"])
        assert final_session["status"] == "resolved"

    asyncio.run(run())
