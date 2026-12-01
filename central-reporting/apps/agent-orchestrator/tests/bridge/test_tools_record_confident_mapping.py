"""Tests for the record_confident_mapping tool handler — specifically that
resolving a table this way (no human involved) still triggers the same "now
confirm each individual column/measure" follow-up the human-resolve route
triggers via orchestrator.resume_after_resolution. See column_confirmation.py
for the real session this guards against: a table resolved entirely through
record_confident_mapping ("no human review needed") ended up with zero
confirmed columns/measures at all, and the ingested dashboard was pages of
"still waiting on a confirmed mapping" notes instead of any live widget.
"""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent.bridge import column_confirmation, sessions, uploads
from central_reporting_agent.bridge.claude_runtime.tools import build_tools

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_record_confident_mapping_test.db")


@pytest.fixture(autouse=True)
def _upload_root(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(uploads, "UPLOAD_ROOT", tmp_path / "bridge_uploads")


async def _seed_session(state: dict | None = None) -> str:
    stored = await uploads.save_upload(filename="report.pbix", content=b"irrelevant for this test")
    upload = await sessions.create_upload(OWNER, stored)
    session = await sessions.create_session(owner_id=OWNER, upload_id=upload["id"])
    if state is not None:
        await sessions.update_session(owner_id=OWNER, session_id=session["id"], status="tracing", state=state)
    return session["id"]


def _get_tool(tools, name: str):
    return next(t for t in tools if t.name == name)


def test_record_confident_mapping_prompts_for_pending_column_bindings_in_its_own_result() -> None:
    async def run() -> None:
        session_id = await _seed_session(
            {
                "column_bindings": {
                    "On Time": [
                        {"column": "Brand", "display_name": "Brand", "agg_hint": None},
                        {"column": "Batch number", "display_name": "Batch No", "agg_hint": None},
                    ],
                },
                "charted_measures": {},
                "table_sample_rows": {"On Time": [{"Brand": "PANTOPRAZOLE"}]},
            }
        )
        tool = _get_tool(build_tools(session_id), "record_confident_mapping")

        result = await tool.handler(
            {
                "field_id": "On Time",
                "resolved_schema": "po_adh",
                "resolved_table": "ref_po_dtl_glbl",
                "notes": "Verified against real sample values.",
            }
        )

        assert result["is_error"] is False
        text = result["content"][0]["text"]
        assert "Recorded: On Time -> po_adh.ref_po_dtl_glbl." in text
        assert "plain (non-DAX) columns" in text
        assert "source column 'Brand' (displayed to users as 'Brand')" in text
        assert "source column 'Batch number' (displayed to users as 'Batch No')" in text
        # the real cached sample row must also be included, matching the
        # human-resolve path's evidence-first prompt
        assert "PANTOPRAZOLE" in text

    asyncio.run(run())


def test_record_confident_mapping_prompts_for_pending_charted_measures_too() -> None:
    async def run() -> None:
        session_id = await _seed_session(
            {
                "column_bindings": {},
                "charted_measures": {
                    "On Time": [{"name": "Days Late Measure v3", "expression": "MAXX(...)"}],
                },
                "table_sample_rows": {},
            }
        )
        tool = _get_tool(build_tools(session_id), "record_confident_mapping")

        result = await tool.handler(
            {
                "field_id": "On Time",
                "resolved_schema": "po_adh",
                "resolved_table": "ref_po_dtl_glbl",
            }
        )

        text = result["content"][0]["text"]
        assert "DAX measures" in text
        assert "Days Late Measure v3" in text
        assert "MAXX(...)" in text

    asyncio.run(run())


def test_record_confident_mapping_has_no_follow_up_when_nothing_is_pending() -> None:
    async def run() -> None:
        session_id = await _seed_session()
        tool = _get_tool(build_tools(session_id), "record_confident_mapping")

        result = await tool.handler(
            {
                "field_id": "Some Lookup Table",
                "resolved_schema": "po_adh",
                "resolved_table": "ref_lookup",
            }
        )

        assert result["is_error"] is False
        assert result["content"][0]["text"] == "Recorded: Some Lookup Table -> po_adh.ref_lookup."

    asyncio.run(run())


def test_declined_measures_are_not_re_prompted_on_a_later_sweep() -> None:
    """See orchestrator.py's completeness retry: it re-sweeps every resolved
    table for anything still untouched. A measure the agent already declined
    (via decline_measure) must not look untouched to that sweep — otherwise
    it gets nudged again every retry, right back to the flooding this whole
    three-outcome design (confirm/propose/decline) exists to prevent."""

    async def run() -> None:
        session_id = await _seed_session(
            {
                "column_bindings": {},
                "charted_measures": {
                    "On Time": [{"name": "Total Batches", "expression": "COUNTROWS(...)"}],
                },
                "table_sample_rows": {},
            }
        )
        tools = build_tools(session_id)
        record_tool = _get_tool(tools, "record_confident_mapping")
        decline_tool = _get_tool(tools, "decline_measure")

        first = await record_tool.handler(
            {
                "field_id": "On Time",
                "resolved_schema": "po_adh",
                "resolved_table": "ref_po_dtl_glbl",
            }
        )
        assert "Total Batches" in first["content"][0]["text"]

        declined = await decline_tool.handler(
            {
                "field_id": "On Time",
                "measure_name": "Total Batches",
                "reason": "Uses ISFILTERED/SELECTEDVALUE dynamic branching over a derived Status field.",
            }
        )
        assert declined["is_error"] is False

        session = await sessions.get_session(OWNER, session_id)
        pending = await column_confirmation.pending_charted_measures(session=session, field_id="On Time")
        assert pending == []

    asyncio.run(run())
