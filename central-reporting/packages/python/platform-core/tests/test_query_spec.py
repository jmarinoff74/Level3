"""Security-boundary tests for central_reporting_core.dbx_connector.query_spec.

This is the one place in the DBX connector that stands between an
LLM-generated request and an actual HTTP call to the EDB gateway — every
rejection case here is a case that must never reach the network.
"""

from __future__ import annotations

from central_reporting_core.dbx_connector import query_spec

APPROVED_TABLE = "trkw_glbl_lab_investigation_vw"
APPROVED_COLUMN = "Status_Name"


def test_valid_minimal_spec_is_accepted() -> None:
    result = query_spec.validate({"table": APPROVED_TABLE})
    assert result.ok
    assert result.spec is not None
    assert result.spec.table == APPROVED_TABLE
    assert result.spec.limit == query_spec.DEFAULT_LIMIT


def test_valid_full_spec_is_accepted() -> None:
    result = query_spec.validate(
        {
            "table": APPROVED_TABLE,
            "columns": ["pr_id", "Title", APPROVED_COLUMN],
            "filters": [
                {"column": APPROVED_COLUMN, "operator": "eq", "value": "Open"},
                {"column": "Owning Group", "operator": "ilike", "value": "*Rieti*"},
            ],
            "order": "opened_dt.desc",
            "limit": 50,
        }
    )
    assert result.ok, result.reason
    assert result.spec is not None
    assert result.spec.columns == ("pr_id", "Title", APPROVED_COLUMN)
    assert len(result.spec.filters) == 2
    assert result.spec.order_by == "opened_dt"
    assert result.spec.order_desc is True
    assert result.spec.limit == 50


def test_in_operator_accepts_a_list_value() -> None:
    result = query_spec.validate(
        {
            "table": APPROVED_TABLE,
            "filters": [{"column": APPROVED_COLUMN, "operator": "in", "value": ["Open", "Closed"]}],
        }
    )
    assert result.ok, result.reason


def test_missing_table_is_rejected() -> None:
    result = query_spec.validate({})
    assert not result.ok
    assert "table" in (result.reason or "")


def test_unapproved_table_is_rejected() -> None:
    result = query_spec.validate({"table": "hive_metastore.information_schema.tables"})
    assert not result.ok
    assert "approved catalog" in (result.reason or "")


def test_unapproved_column_selection_is_rejected() -> None:
    result = query_spec.validate({"table": APPROVED_TABLE, "columns": ["pr_id", "not_a_real_column"]})
    assert not result.ok
    assert "not_a_real_column" in (result.reason or "")


def test_unapproved_filter_column_is_rejected() -> None:
    result = query_spec.validate(
        {"table": APPROVED_TABLE, "filters": [{"column": "made_up_column", "operator": "eq", "value": "x"}]}
    )
    assert not result.ok
    assert "made_up_column" in (result.reason or "")


def test_disallowed_operator_is_rejected() -> None:
    # No SQL-injection-shaped operator smuggling — only the fixed PostgREST
    # operator vocabulary is ever accepted.
    for bad_operator in ("DROP TABLE", "; DELETE", "exec", "raw_sql", ""):
        result = query_spec.validate(
            {
                "table": APPROVED_TABLE,
                "filters": [{"column": APPROVED_COLUMN, "operator": bad_operator, "value": "x"}],
            }
        )
        assert not result.ok, f"operator {bad_operator!r} should have been rejected"


def test_in_operator_requires_a_list_value() -> None:
    result = query_spec.validate(
        {"table": APPROVED_TABLE, "filters": [{"column": APPROVED_COLUMN, "operator": "in", "value": "Open"}]}
    )
    assert not result.ok


def test_non_primitive_filter_value_is_rejected() -> None:
    result = query_spec.validate(
        {
            "table": APPROVED_TABLE,
            "filters": [{"column": APPROVED_COLUMN, "operator": "eq", "value": {"nested": "object"}}],
        }
    )
    assert not result.ok


def test_order_on_unapproved_column_is_rejected() -> None:
    result = query_spec.validate({"table": APPROVED_TABLE, "order": "not_a_real_column.desc"})
    assert not result.ok


def test_zero_or_negative_limit_is_rejected() -> None:
    for bad_limit in (0, -1, -100):
        result = query_spec.validate({"table": APPROVED_TABLE, "limit": bad_limit})
        assert not result.ok, f"limit {bad_limit} should have been rejected"


def test_non_integer_limit_is_rejected() -> None:
    for bad_limit in ("100", 12.5, True):
        result = query_spec.validate({"table": APPROVED_TABLE, "limit": bad_limit})
        assert not result.ok, f"limit {bad_limit!r} should have been rejected"


def test_over_cap_limit_is_clamped_not_rejected() -> None:
    result = query_spec.validate({"table": APPROVED_TABLE, "limit": 1_000_000})
    assert result.ok
    assert result.spec is not None
    assert result.spec.limit == query_spec.MAX_LIMIT


def test_filters_must_be_a_list() -> None:
    result = query_spec.validate({"table": APPROVED_TABLE, "filters": {"column": APPROVED_COLUMN}})
    assert not result.ok


def test_columns_must_be_a_list_of_strings() -> None:
    result = query_spec.validate({"table": APPROVED_TABLE, "columns": "pr_id"})
    assert not result.ok


def test_server_catalog_snapshot_is_scoped_to_supplied_tables_and_columns() -> None:
    approved = {"served_l3": frozenset({"batch_id"})}
    assert query_spec.validate({"table": "served_l3", "columns": ["batch_id"]}, approved=approved).ok
    assert not query_spec.validate({"table": "served_l3", "columns": ["secret"]}, approved=approved).ok
    assert not query_spec.validate({"table": "other_l3"}, approved=approved).ok
    assert not query_spec.validate({"table": "served_l3"}).ok
