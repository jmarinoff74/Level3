"""Tests for pbixray-based static PBIX extraction.

Per docs/reference-data.md, PBIX sample files live only in a sibling repo,
never committed here — these tests run against them when available locally
(``CENTRAL_REPORTING_REFERENCE_ROOT``, or the conventional sibling checkout
path this workspace's other docs reference) and skip cleanly in CI/anywhere
else, since the fixture files can't be committed to this repo.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from central_reporting_agent.bridge.pbix.m_classifier import UNSUPPORTED, classify_origin
from central_reporting_agent.bridge.pbix.parser import PbixParseError, parse_pbix

_SAMPLE_FILENAME = "Lab Investigation.pbix"


def _candidate_roots() -> list[Path]:
    roots = []
    configured = os.getenv("CENTRAL_REPORTING_REFERENCE_ROOT")
    if configured:
        roots.append(Path(configured))
    # Conventional sibling checkout layout referenced throughout this
    # workspace's planning docs: <workspace-parent>/takgen/powerbi_data.
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "takgen" / "powerbi_data"
        if candidate.exists():
            roots.append(candidate)
        candidate = parent / "central-reporting" / "powerbi_data"
        if candidate.exists():
            roots.append(candidate)
    return roots


def _find_sample() -> Path | None:
    for root in _candidate_roots():
        candidate = root / _SAMPLE_FILENAME
        if candidate.exists():
            return candidate
    return None


_SAMPLE = _find_sample()

_requires_sample = pytest.mark.skipif(
    _SAMPLE is None,
    reason="no PBIX sample file available locally (see docs/reference-data.md)",
)


@_requires_sample
def test_parse_pbix_extracts_tables_with_columns() -> None:
    report = parse_pbix(_SAMPLE)

    assert len(report.tables) > 0
    named = report.table("trkw_glbl_lab_investigation_vw")
    assert named is not None
    assert len(named.columns) > 0
    assert named.m_expression is not None


@_requires_sample
def test_parse_pbix_extracts_measures() -> None:
    report = parse_pbix(_SAMPLE)

    assert len(report.measures) > 0
    assert all(m.expression.strip() for m in report.measures)


@_requires_sample
def test_parse_pbix_databricks_sourced_tables_classify_as_unsupported_for_v1() -> None:
    report = parse_pbix(_SAMPLE)
    named = report.table("trkw_glbl_lab_investigation_vw")

    origin = classify_origin(named.m_expression)

    assert origin.origin == UNSUPPORTED
    assert origin.connector_hint == "databricks"


def test_parse_pbix_rejects_a_non_pbix_file(tmp_path: Path) -> None:
    bogus = tmp_path / "not_a_report.pbix"
    bogus.write_bytes(b"this is not a real pbix file")

    with pytest.raises(PbixParseError):
        parse_pbix(bogus)


# --- _sample_real_rows / _cell_to_str: real cached data, not just schema ---
#
# Uses a synthetic pandas DataFrame standing in for pbixray's own
# get_table() output — no real .pbix fixture needed to exercise this logic.
# Modeled directly on a real finding: uploading "Pred Overview.pbix" and
# calling get_table("On Time") returned 14,110 rows where the first ~6,500
# were blank in every meaningful column (some with placeholder separator
# characters like " |  | " rather than true NaN) before real data began.


class _FakeModel:
    def __init__(self, table) -> None:
        self._table = table

    def get_table(self, _name: str):
        return self._table


def _padded_table():
    import pandas as pd

    blank_rows = [{"PO Number": pd.NA, "Brand": pd.NA, "Batch PO Delivery Key": " |  | "} for _ in range(20)]
    real_rows = [
        {"PO Number": "4501995194", "Brand": "PANTOPRAZOLE", "Batch PO Delivery Key": "111|222|333"},
        {"PO Number": "4501995193", "Brand": "PANTOPRAZOLE", "Batch PO Delivery Key": "111|222|444"},
    ]
    return pd.DataFrame(blank_rows + real_rows)


def test_sample_real_rows_skips_a_null_padded_prefix() -> None:
    from central_reporting_agent.bridge.pbix.parser import _sample_real_rows

    samples = _sample_real_rows(_FakeModel(_padded_table()), "On Time")

    assert len(samples) == 2
    assert {s["PO Number"] for s in samples} == {"4501995194", "4501995193"}


def test_sample_real_rows_treats_separator_only_placeholders_as_blank() -> None:
    """A row where every real column is null but a concatenated-key column
    holds ' |  | ' (pipe separators around blank parts) must not be scored
    as richer than a genuinely blank row — the separator characters aren't
    real content."""
    from central_reporting_agent.bridge.pbix.parser import _sample_real_rows

    samples = _sample_real_rows(_FakeModel(_padded_table()), "On Time")

    assert all(s.get("Batch PO Delivery Key") != " |  | " for s in samples)


def test_sample_real_rows_returns_empty_for_an_entirely_blank_table() -> None:
    import pandas as pd

    from central_reporting_agent.bridge.pbix.parser import _sample_real_rows

    blank_table = pd.DataFrame([{"A": pd.NA, "B": " | "} for _ in range(5)])

    assert _sample_real_rows(_FakeModel(blank_table), "Empty") == ()


def test_sample_real_rows_never_raises_when_get_table_fails() -> None:
    from central_reporting_agent.bridge.pbix.parser import _sample_real_rows

    class _BrokenModel:
        def get_table(self, _name: str):
            raise RuntimeError("boom")

    assert _sample_real_rows(_BrokenModel(), "Anything") == ()


def test_cell_to_str_truncates_long_values() -> None:
    from central_reporting_agent.bridge.pbix.parser import _SAMPLE_MAX_VALUE_CHARS, _cell_to_str

    text = _cell_to_str("x" * 200)

    assert text is not None
    assert len(text) == _SAMPLE_MAX_VALUE_CHARS + 1  # + the truncation ellipsis
    assert text.endswith("…")
