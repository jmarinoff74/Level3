"""Tests for the pure field-coverage/congruency computation."""

from __future__ import annotations

from central_reporting_agent.bridge.coverage import compute_coverage


def _mapping(field_id: str, **overrides) -> dict:
    base = {
        "field_id": field_id,
        "resolved_schema": "gxp_metric",
        "resolved_table": field_id.lower().replace(" ", "_"),
        "resolved_column": None,
    }
    base.update(overrides)
    return base


def _candidate(field_id: str, source_kind: str = "postgres_table") -> dict:
    return {"field_id": field_id, "source_kind": source_kind}


def test_confirmed_needs_input_and_not_reached_buckets() -> None:
    result = compute_coverage(
        traceable_field_ids=["On Time", "UD", "Too Much Inventory"],
        confirmed_mappings=[_mapping("On Time")],
        candidates=[_candidate("UD")],
        open_question_field_ids=[],
    )

    assert result["total"] == 3
    assert result["confirmed"] == 1
    assert result["needs_input"] == 1
    assert result["not_reached"] == 1
    statuses = {f["field_id"]: f["status"] for f in result["fields"]}
    assert statuses == {"On Time": "confirmed", "UD": "needs_input", "Too Much Inventory": "not_reached"}


def test_congruency_pct_is_confirmed_over_total() -> None:
    result = compute_coverage(
        traceable_field_ids=["a", "b", "c", "d"],
        confirmed_mappings=[_mapping("a"), _mapping("b"), _mapping("c")],
        candidates=[],
        open_question_field_ids=[],
    )

    assert result["congruency_pct"] == 75.0


def test_empty_report_has_zero_congruency_not_a_division_error() -> None:
    result = compute_coverage(
        traceable_field_ids=[],
        confirmed_mappings=[],
        candidates=[],
        open_question_field_ids=[],
    )

    assert result["total"] == 0
    assert result["congruency_pct"] == 0.0
    assert result["fields"] == []


def test_open_question_with_no_candidate_yet_counts_as_needs_input() -> None:
    """A field can be awaiting a free-text answer before the agent has ever
    proposed a candidate for it — must still show as needing input, not
    silently as not_reached."""
    result = compute_coverage(
        traceable_field_ids=["On Time"],
        confirmed_mappings=[],
        candidates=[],
        open_question_field_ids=["On Time"],
    )

    assert result["fields"][0]["status"] == "needs_input"


def test_unsupported_source_candidate_is_flagged_even_once_confirmed() -> None:
    """The agent flagging a field unsupported_source doesn't block the human
    from confirming a mapping to it anyway — the unsupported flag is
    informational, orthogonal to status."""
    result = compute_coverage(
        traceable_field_ids=["On Time"],
        confirmed_mappings=[_mapping("On Time")],
        candidates=[_candidate("On Time", source_kind="unsupported_source")],
        open_question_field_ids=[],
    )

    field = result["fields"][0]
    assert field["status"] == "confirmed"
    assert field["unsupported"] is True
    assert result["unsupported_count"] == 1


def test_falls_back_to_touched_fields_when_traceable_field_ids_missing() -> None:
    """Sessions started before this module existed never persisted
    traceable_field_ids — coverage should still render from whatever fields
    have any record, not report zero total."""
    result = compute_coverage(
        traceable_field_ids=[],
        confirmed_mappings=[_mapping("On Time")],
        candidates=[_candidate("UD")],
        open_question_field_ids=["Too Much Inventory"],
    )

    assert result["total"] == 3
    assert {f["field_id"] for f in result["fields"]} == {"On Time", "UD", "Too Much Inventory"}
