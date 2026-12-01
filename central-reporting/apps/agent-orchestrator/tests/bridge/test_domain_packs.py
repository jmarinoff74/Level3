"""Tests for auto-attaching built-in domain knowledge (see domain_packs.py's
module docstring) to a session whose PBIX matches a known report family —
this is what lets a fresh BYOP retrace skip re-explaining "Days Late"/"On
Time" style measures from scratch."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent.bridge import domain_packs, sessions
from central_reporting_agent.bridge.pbix.layout_parser import ParsedLayout, ParsedPage, ParsedVisual, VisualFieldBinding
from central_reporting_agent.bridge.pbix.parser import ParsedColumn, ParsedMeasure, ParsedReport, ParsedTable
from central_reporting_agent.bridge.uploads import StoredUpload

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_domain_packs_test.db")
    # Hermetic: the real context_library/ (which carries the client's standing
    # Excel) must not leak into these tests — library behavior gets its own
    # explicitly-seeded test below.
    monkeypatch.setattr(domain_packs, "CONTEXT_LIBRARY_ROOT", tmp_path / "context_library")


async def _seed_session() -> dict:
    upload = await sessions.create_upload(
        OWNER,
        StoredUpload(
            upload_id="up_test",
            original_filename="Pred Overview.pbix",
            file_kind="pbix",
            storage_path=Path("/tmp/fake.pbix"),
            sha256="abc",
            size_bytes=10,
        ),
    )
    return await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])


def _po_adherence_report() -> ParsedReport:
    return ParsedReport(
        tables=(
            ParsedTable(
                name="On Time",
                columns=(ParsedColumn(name="Requested delivery date", data_type="dateTime"),),
                m_expression=None,
            ),
        ),
        measures=(
            ParsedMeasure(
                table="On Time", name="Days Late Measure v3", expression="=[Actual] - [Requested]", display_folder=None
            ),
            ParsedMeasure(
                table="On Time", name="Batch PO Delivery Key", expression="=CONCATENATE(...)", display_folder=None
            ),
        ),
    )


def _po_adherence_layout() -> ParsedLayout:
    binding = VisualFieldBinding(
        role="Y",
        table="On Time",
        column="Days Late Measure v3",
        display_name="Days Late",
        is_measure=True,
    )
    visual = ParsedVisual(
        id="v1",
        visual_type="columnChart",
        category="chart",
        x=0,
        y=0,
        width=400,
        height=300,
        title="On Time Delivery",
        field_ids=("On Time",),
        bindings=(binding,),
    )
    page = ParsedPage(name="ReportSection1", display_name="On Time", width=1280, height=720, visuals=(visual,))
    return ParsedLayout(pages=(page,))


def _unrelated_report() -> ParsedReport:
    return ParsedReport(
        tables=(
            ParsedTable(
                name="Sales",
                columns=(ParsedColumn(name="Revenue", data_type="double"),),
                m_expression=None,
            ),
        ),
        measures=(
            ParsedMeasure(table="Sales", name="Total Revenue", expression="=SUM(Sales[Revenue])", display_folder=None),
        ),
    )


def test_injects_the_po_adherence_pack_when_the_report_matches() -> None:
    async def run() -> None:
        session = await _seed_session()

        injected = await domain_packs.inject_matching_packs(
            owner_id=OWNER,
            session_id=session["id"],
            report=_po_adherence_report(),
            layout=_po_adherence_layout(),
        )

        assert injected == ["po_adherence"]
        docs = await sessions.list_context_docs(session["id"])
        assert len(docs) == 1
        assert docs[0]["file_kind"] == "note"
        assert "po_actl_flg" in docs[0]["extracted_text"]

    asyncio.run(run())


def test_does_not_inject_for_an_unrelated_report() -> None:
    async def run() -> None:
        session = await _seed_session()

        injected = await domain_packs.inject_matching_packs(
            owner_id=OWNER,
            session_id=session["id"],
            report=_unrelated_report(),
            layout=None,
        )

        assert injected == []
        assert await sessions.list_context_docs(session["id"]) == []

    asyncio.run(run())


def test_is_idempotent_across_repeated_calls() -> None:
    async def run() -> None:
        session = await _seed_session()
        report, layout = _po_adherence_report(), _po_adherence_layout()

        first = await domain_packs.inject_matching_packs(
            owner_id=OWNER,
            session_id=session["id"],
            report=report,
            layout=layout,
        )
        second = await domain_packs.inject_matching_packs(
            owner_id=OWNER,
            session_id=session["id"],
            report=report,
            layout=layout,
        )

        assert first == ["po_adherence"]
        assert second == []
        assert len(await sessions.list_context_docs(session["id"])) == 1

    asyncio.run(run())


def test_pack_carries_verified_measure_translations() -> None:
    """The v3 pack must teach the trace agent the whole-measure translations
    that used to stop for human review — including the completed-only
    IS NOT NULL guard whose omission overcounts released batches."""
    content = domain_packs._PO_ADHERENCE_CONTENT
    assert "confirm_measure_sql" in content
    assert "AND event_actual_dt IS NOT NULL" in content
    assert "NOT ISBLANK" in content
    assert "ROUND" in content and "DROP it" in content


def test_context_library_documents_attach_with_the_pack(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        library = tmp_path / "context_library" / "po_adherence"
        library.mkdir(parents=True)
        (library / "logic-notes.md").write_text("Days Late is a WORKDAY count.", encoding="utf-8")
        monkeypatch.setattr(domain_packs, "CONTEXT_LIBRARY_ROOT", tmp_path / "context_library")

        session = await _seed_session()
        report, layout = _po_adherence_report(), _po_adherence_layout()

        first = await domain_packs.inject_matching_packs(
            owner_id=OWNER,
            session_id=session["id"],
            report=report,
            layout=layout,
        )
        second = await domain_packs.inject_matching_packs(
            owner_id=OWNER,
            session_id=session["id"],
            report=report,
            layout=layout,
        )

        assert first == ["po_adherence", "po_adherence:logic-notes.md"]
        assert second == []  # idempotent for the library docs too
        docs = await sessions.list_context_docs(session["id"])
        assert len(docs) == 2
        library_doc = next(d for d in docs if "logic-notes.md" in (d.get("extracted_text") or ""))
        assert "WORKDAY count" in library_doc["extracted_text"]

    asyncio.run(run())


def test_a_single_matching_term_is_not_enough_to_trigger_a_pack() -> None:
    """Only one signal term ("on time" in the page title) present — the
    min-match threshold exists precisely to avoid a false positive from one
    generic, possibly-coincidental term."""

    async def run() -> None:
        session = await _seed_session()
        report = ParsedReport(
            tables=(
                ParsedTable(
                    name="Shipping", columns=(ParsedColumn(name="Carrier", data_type="text"),), m_expression=None
                ),
            ),
            measures=(),
        )
        layout = ParsedLayout(
            pages=(ParsedPage(name="s1", display_name="On Time", width=1280, height=720, visuals=()),)
        )

        injected = await domain_packs.inject_matching_packs(
            owner_id=OWNER,
            session_id=session["id"],
            report=report,
            layout=layout,
        )

        assert injected == []

    asyncio.run(run())
