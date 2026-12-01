"""Security-boundary tests for central_reporting_core.pg_bridge_connector.

This validator is the one place standing between agent-authored SQL text and
an actual Postgres connection (ADR-0004). Every rejection case here is a case
that must never reach the database.
"""

from __future__ import annotations

import pytest

from central_reporting_core.pg_bridge_connector import query_validator, scope

ALLOWED = ("lims", "public")


def test_plain_select_is_accepted() -> None:
    result = query_validator.validate("SELECT * FROM foo")
    assert result.ok, result.reason
    assert result.sql == f"SELECT * FROM foo LIMIT {query_validator.DEFAULT_ROW_CAP}"


def test_existing_limit_below_cap_is_preserved() -> None:
    result = query_validator.validate("SELECT * FROM foo LIMIT 10")
    assert result.ok, result.reason
    assert "LIMIT 10" in result.sql


def test_existing_limit_above_cap_is_clamped() -> None:
    result = query_validator.validate("SELECT * FROM foo LIMIT 999999999", row_cap=50)
    assert result.ok, result.reason
    assert "LIMIT 50" in result.sql


def test_cte_select_is_accepted() -> None:
    result = query_validator.validate("WITH x AS (SELECT 1 AS a) SELECT * FROM x")
    assert result.ok, result.reason


def test_union_select_is_accepted() -> None:
    result = query_validator.validate("SELECT * FROM t UNION ALL SELECT * FROM u")
    assert result.ok, result.reason


def test_trailing_semicolon_is_accepted() -> None:
    result = query_validator.validate("SELECT * FROM foo;")
    assert result.ok, result.reason


def test_trailing_comment_after_semicolon_is_accepted() -> None:
    result = query_validator.validate("SELECT * FROM foo; -- trailing comment")
    assert result.ok, result.reason


def test_second_statement_after_semicolon_is_rejected() -> None:
    result = query_validator.validate("SELECT * FROM foo; SELECT * FROM bar")
    assert not result.ok
    assert "one SELECT" in result.reason


def test_statement_smuggled_after_comment_is_still_rejected() -> None:
    result = query_validator.validate("SELECT * FROM foo; DROP TABLE bar; --")
    assert not result.ok


def test_delete_is_rejected() -> None:
    result = query_validator.validate("DELETE FROM foo")
    assert not result.ok


def test_drop_is_rejected() -> None:
    result = query_validator.validate("DROP TABLE foo")
    assert not result.ok


def test_insert_is_rejected() -> None:
    result = query_validator.validate("INSERT INTO foo VALUES (1)")
    assert not result.ok


def test_update_is_rejected() -> None:
    result = query_validator.validate("UPDATE foo SET x = 1")
    assert not result.ok


def test_writable_cte_insert_is_rejected() -> None:
    """A CTE whose body is an INSERT ... RETURNING parses with a top-level
    ``Select`` node in sqlglot — the top-level type check alone would miss
    this; only walking the full tree catches the nested Insert."""
    result = query_validator.validate("WITH t AS (INSERT INTO x VALUES (1) RETURNING id) SELECT * FROM t")
    assert not result.ok
    assert "Insert" in result.reason


def test_writable_cte_delete_is_rejected() -> None:
    result = query_validator.validate("WITH t AS (DELETE FROM x RETURNING id) SELECT * FROM t")
    assert not result.ok
    assert "Delete" in result.reason


def test_select_into_is_rejected() -> None:
    result = query_validator.validate("SELECT * INTO newtable FROM foo")
    assert not result.ok
    assert "Into" in result.reason


def test_denylisted_function_pg_sleep_is_rejected() -> None:
    result = query_validator.validate("SELECT pg_sleep(5)")
    assert not result.ok
    assert "pg_sleep" in result.reason


def test_denylisted_function_dblink_is_rejected() -> None:
    result = query_validator.validate("SELECT dblink_exec('conn', 'delete from x')")
    assert not result.ok
    assert "dblink_exec" in result.reason


def test_unparsable_sql_is_rejected() -> None:
    result = query_validator.validate("not even sql (((")
    assert not result.ok


def test_blank_sql_is_rejected() -> None:
    result = query_validator.validate("   ")
    assert not result.ok


def test_schema_within_allow_list_is_accepted() -> None:
    result = query_validator.validate("SELECT * FROM lims.sample", allowed_schemas=ALLOWED)
    assert result.ok, result.reason


def test_schema_outside_allow_list_is_rejected() -> None:
    result = query_validator.validate("SELECT * FROM takgen_app.saved_dashboard", allowed_schemas=ALLOWED)
    assert not result.ok
    assert "takgen_app" in result.reason


def test_unqualified_table_bypasses_schema_check() -> None:
    # Relies on the connection-level search_path restriction as the second,
    # independent layer — see connection.py's pool `configure` hook.
    result = query_validator.validate("SELECT * FROM sample", allowed_schemas=ALLOWED)
    assert result.ok, result.reason


def test_scope_allowed_schemas_falls_back_to_the_platform_default(monkeypatch) -> None:
    monkeypatch.delenv(scope.ALLOWED_SCHEMAS_ENV_KEY, raising=False)
    assert scope.allowed_schemas() == ("gxp_metric", "po_adh")


def test_scope_rejects_application_state_schemas(monkeypatch) -> None:
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "lims,takgen_app")
    try:
        scope.allowed_schemas()
    except RuntimeError as error:
        assert "takgen_app" in str(error)
    else:
        raise AssertionError("expected RuntimeError when an app-state schema is configured")


def test_scope_is_schema_allowed_denies_app_state_schema_even_if_misconfigured(monkeypatch) -> None:
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "lims")
    assert scope.is_schema_allowed("lims") is True
    assert scope.is_schema_allowed("takgen_app") is False
    assert scope.is_schema_allowed("bridge_app") is False
    assert scope.is_schema_allowed("gxp_gen_ai") is False


@pytest.mark.parametrize("wildcard_value", ["*", "all", "ALL", " * "])
def test_scope_wildcard_mode_is_detected(monkeypatch, wildcard_value: str) -> None:
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, wildcard_value)
    assert scope.is_wildcard_mode() is True


def test_scope_wildcard_mode_allows_arbitrary_business_schemas(monkeypatch) -> None:
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "*")
    assert scope.is_schema_allowed("lims") is True
    assert scope.is_schema_allowed("some_schema_never_configured") is True


def test_scope_wildcard_mode_still_denies_app_state_and_system_schemas(monkeypatch) -> None:
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "*")
    assert scope.is_schema_allowed("takgen_app") is False
    assert scope.is_schema_allowed("bridge_app") is False
    assert scope.is_schema_allowed("gxp_gen_ai") is False
    assert scope.is_schema_allowed("pg_catalog") is False
    assert scope.is_schema_allowed("pg_toast_temp_1") is False
    assert scope.is_schema_allowed("information_schema") is False


def test_scope_allowed_schemas_raises_in_wildcard_mode(monkeypatch) -> None:
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "*")
    with pytest.raises(RuntimeError, match="wildcard mode"):
        scope.allowed_schemas()


def test_scope_search_path_clause_is_none_in_wildcard_mode(monkeypatch) -> None:
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "*")
    assert scope.search_path_clause() is None


def test_query_validator_wildcard_predicate_allows_any_non_excluded_schema(monkeypatch) -> None:
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "*")
    result = query_validator.validate(
        "SELECT * FROM some_schema_never_configured.sample", allowed_schemas=scope.is_schema_allowed
    )
    assert result.ok, result.reason


def test_query_validator_wildcard_predicate_still_rejects_app_state_schema(monkeypatch) -> None:
    monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "*")
    result = query_validator.validate(
        "SELECT * FROM takgen_app.saved_dashboard", allowed_schemas=scope.is_schema_allowed
    )
    assert not result.ok
    assert "takgen_app" in result.reason


# --- validate_scalar_aggregate: the gate between an agent-proposed DAX->SQL
# translation and a human being asked to trust it (see
# docs/adr/0006-...md's follow-up plan for column-level measure lineage). ---

MEASURE_COLUMNS = ("days_late_power_bi", "status", "region")


def test_scalar_aggregate_bare_max_with_numeric_cast_is_accepted() -> None:
    """The real translation of 'On Time'.[Days Late Measure v3]
    (MAXX('On Time', IFERROR(VALUE('On Time'[Days Late Power BI]), BLANK())))."""
    result = query_validator.validate_scalar_aggregate(
        "MAX(days_late_power_bi::numeric)", allowed_columns=MEASURE_COLUMNS
    )
    assert result.ok, result.reason


def test_scalar_aggregate_bare_average_is_accepted() -> None:
    result = query_validator.validate_scalar_aggregate("AVG(days_late_power_bi)", allowed_columns=MEASURE_COLUMNS)
    assert result.ok, result.reason


def test_scalar_aggregate_count_distinct_is_accepted() -> None:
    result = query_validator.validate_scalar_aggregate(
        "COUNT(DISTINCT days_late_power_bi)", allowed_columns=MEASURE_COLUMNS
    )
    assert result.ok, result.reason


def test_scalar_aggregate_with_simple_equality_filter_is_accepted() -> None:
    result = query_validator.validate_scalar_aggregate(
        "COUNT(DISTINCT days_late_power_bi) FILTER (WHERE status = 'Complete')",
        allowed_columns=MEASURE_COLUMNS,
    )
    assert result.ok, result.reason


def test_scalar_aggregate_with_in_filter_is_accepted() -> None:
    result = query_validator.validate_scalar_aggregate(
        "SUM(days_late_power_bi) FILTER (WHERE status IN ('A', 'B'))",
        allowed_columns=MEASURE_COLUMNS,
    )
    assert result.ok, result.reason


def test_scalar_aggregate_with_anded_filter_is_accepted() -> None:
    result = query_validator.validate_scalar_aggregate(
        "SUM(days_late_power_bi) FILTER (WHERE status = 'Complete' AND region = 'US')",
        allowed_columns=MEASURE_COLUMNS,
    )
    assert result.ok, result.reason


def test_scalar_aggregate_requires_exactly_one_aggregate_function() -> None:
    result = query_validator.validate_scalar_aggregate("days_late_power_bi", allowed_columns=MEASURE_COLUMNS)
    assert not result.ok
    assert "aggregate function" in result.reason


def test_scalar_aggregate_rejects_second_statement() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(days_late_power_bi); DROP TABLE foo", allowed_columns=MEASURE_COLUMNS
    )
    assert not result.ok


def test_scalar_aggregate_rejects_subquery() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX((SELECT days_late_power_bi FROM other_table))", allowed_columns=MEASURE_COLUMNS
    )
    assert not result.ok


def test_scalar_aggregate_rejects_table_reference() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(other_table.days_late_power_bi)", allowed_columns=MEASURE_COLUMNS
    )
    assert not result.ok


def test_scalar_aggregate_rejects_column_outside_allowed_set() -> None:
    result = query_validator.validate_scalar_aggregate("MAX(some_other_column)", allowed_columns=MEASURE_COLUMNS)
    assert not result.ok
    assert "some_other_column" in result.reason


def test_scalar_aggregate_rejects_disallowed_function() -> None:
    result = query_validator.validate_scalar_aggregate("PG_SLEEP(days_late_power_bi)", allowed_columns=MEASURE_COLUMNS)
    assert not result.ok


def test_scalar_aggregate_rejects_non_numeric_cast() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(days_late_power_bi::bytea)", allowed_columns=MEASURE_COLUMNS
    )
    assert not result.ok
    assert "CAST" in result.reason


def test_scalar_aggregate_rejects_or_in_filter() -> None:
    """OR widens rather than narrows scope — deliberately out of the safe
    subset for v1 (see the module docstring)."""
    result = query_validator.validate_scalar_aggregate(
        "SUM(days_late_power_bi) FILTER (WHERE status = 'A' OR status = 'B')",
        allowed_columns=MEASURE_COLUMNS,
    )
    assert not result.ok


def test_scalar_aggregate_allows_a_range_comparison_against_a_numeric_literal_in_filter() -> None:
    """See test_filter_allows_a_numeric_range_comparison_against_a_column below
    for why this is allowed — a column-vs-numeric-literal range check, not the
    denylisted OR/LIKE/BETWEEN shapes."""
    result = query_validator.validate_scalar_aggregate(
        "SUM(days_late_power_bi) FILTER (WHERE days_late_power_bi > 0)",
        allowed_columns=MEASURE_COLUMNS,
    )
    assert result.ok, result.reason


def test_scalar_aggregate_rejects_two_expressions() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(days_late_power_bi), SUM(days_late_power_bi)", allowed_columns=MEASURE_COLUMNS
    )
    assert not result.ok


# --- workdays_between(...): a fixed macro (never agent-authored arithmetic)
# for a business-day count between two confirmed date columns — see
# query_validator._WORKDAYS_BETWEEN_TEMPLATE's docstring for how the formula
# itself was derived and verified against real data. These tests cover the
# shape gate (exactly two bare columns) and that the macro actually expands
# rather than reaching Postgres as literal (unexecutable) text. Numeric
# correctness of the formula is exercised end-to-end against a real Postgres
# connection, not re-derived here with a parallel Python implementation that
# could just as easily encode the same mistake twice.

DATE_COLUMNS = ("event_theor_dt", "event_actual_dt", "batch_num")


def test_workdays_between_inside_an_aggregate_is_accepted() -> None:
    result = query_validator.validate_scalar_aggregate(
        "AVG(workdays_between(event_theor_dt, event_actual_dt))", allowed_columns=DATE_COLUMNS
    )
    assert result.ok, result.reason
    # validate_scalar_aggregate deliberately does NOT expand the macro — this
    # is the text a human reviews in MeasureMappingChat, and "workdays_between
    # (expected, actual)" is legible where its ~1KB expansion wouldn't be.
    # See plan_lookup_joins for the separate, execution-time expansion step.
    assert "workdays_between" in result.sql.lower()


def test_plan_lookup_joins_turns_workdays_between_into_real_postgres() -> None:
    validated = query_validator.validate_scalar_aggregate(
        "AVG(workdays_between(event_theor_dt, event_actual_dt))", allowed_columns=DATE_COLUMNS
    )
    assert validated.ok, validated.reason

    joins, [expanded] = query_validator.plan_lookup_joins([validated.sql])

    # the macro name must never survive into the executed SQL — Postgres has
    # no such function, only this validator understands it
    assert "workdays_between" not in expanded.lower()
    assert "SIGN(" in expanded
    assert "EXTRACT(ISODOW" in expanded
    assert joins == []


def test_plan_lookup_joins_leaves_ordinary_aggregates_unchanged_in_meaning() -> None:
    validated = query_validator.validate_scalar_aggregate(
        "MAX(days_late_power_bi::numeric)", allowed_columns=MEASURE_COLUMNS
    )
    assert validated.ok, validated.reason
    joins, [expanded] = query_validator.plan_lookup_joins([validated.sql])
    assert expanded == validated.sql
    assert joins == []


def test_workdays_between_requires_exactly_two_arguments() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(workdays_between(event_theor_dt))", allowed_columns=DATE_COLUMNS
    )
    assert not result.ok
    assert "two plain column arguments" in result.reason


def test_workdays_between_rejects_a_literal_argument() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(workdays_between(event_theor_dt, '2026-01-01'))", allowed_columns=DATE_COLUMNS
    )
    assert not result.ok
    assert "two plain column arguments" in result.reason


def test_workdays_between_rejects_a_nested_expression_argument() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(workdays_between(event_theor_dt, event_actual_dt::date))", allowed_columns=DATE_COLUMNS
    )
    assert not result.ok
    assert "two plain column arguments" in result.reason


def test_workdays_between_still_enforces_the_confirmed_column_allowlist() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(workdays_between(event_theor_dt, some_other_column))", allowed_columns=DATE_COLUMNS
    )
    assert not result.ok
    assert "some_other_column" in result.reason


def test_workdays_between_rejects_a_qualified_column_argument() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(workdays_between(t.event_theor_dt, event_actual_dt))", allowed_columns=DATE_COLUMNS
    )
    assert not result.ok


def test_workdays_between_without_a_wrapping_aggregate_is_still_rejected() -> None:
    """workdays_between is a value expression, not itself an aggregate — the
    "exactly one aggregate function" rule still applies around it."""
    result = query_validator.validate_scalar_aggregate(
        "workdays_between(event_theor_dt, event_actual_dt)", allowed_columns=DATE_COLUMNS
    )
    assert not result.ok
    assert "aggregate function" in result.reason


# --- lookup_value(...): a fixed macro (never an agent-authored JOIN) for a
# value that lives on a genuinely DIFFERENT table from the field's confirmed
# one, reachable by a single equality join — see
# query_validator._LOOKUP_VALUE_FUNCTION_NAME's docstring for the real
# session that surfaced this need (Brand/Material Description living on a
# batch dimension table, joined on batch_num). validate_scalar_aggregate only
# checks the *shape* here (one column + four string literals) — it has no DB
# access, so whether the named join table/columns are real is checked
# separately by extract_lookup_value_targets's caller (propose_measure_sql).
# Real-Postgres correctness of the expansion (a real join returning the
# report's actual Brand values) is exercised end-to-end outside this test
# file, not re-derived here with a parallel implementation.

BATCH_COLUMNS = ("batch_num", "po_num")


def test_lookup_value_inside_an_aggregate_is_accepted() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert result.ok, result.reason
    # deliberately unexpanded here too — a human should be able to read
    # "lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', ...)" in
    # MeasureMappingChat, not its subquery expansion.
    assert "lookup_value" in result.sql.lower()


def test_plan_lookup_joins_turns_lookup_value_into_a_real_join() -> None:
    validated = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert validated.ok, validated.reason

    joins, [expanded] = query_validator.plan_lookup_joins([validated.sql])

    assert "lookup_value" not in expanded.lower()
    assert len(joins) == 1
    join = joins[0]
    assert (join.schema, join.table, join.join_key_col, join.local_col) == (
        "po_adh",
        "ref_batch_dtl_glbl",
        "batch_num",
        "batch_num",
    )
    assert join.target_cols == ("glbl_brand_nm",)
    assert expanded == f'MAX({query_validator.quote_ident(join.alias)}."glbl_brand_nm")'

    join_sql = join.join_sql()
    assert '"po_adh"."ref_batch_dtl_glbl"' in join_sql
    assert "DISTINCT ON" in join_sql
    # Both sides of the correlation must be qualified — see
    # test_plan_lookup_joins_correlates_correctly_even_when_the_join_key_shares_its_name_with_the_outer_column
    # for why qualifying only the lookup side is not enough.
    assert (
        f".{query_validator.quote_ident(join.join_key_col)} = {query_validator.OUTER_ROW_ALIAS}.batch_num" in join_sql
    )


def test_plan_lookup_joins_deduplicates_two_targets_off_the_same_join() -> None:
    """Two aggregates pulling different columns off the SAME join (e.g.
    Brand and Material Description both off ref_batch_dtl_glbl by
    batch_num — a real ingested widget's own shape) share one join, not
    two — avoiding a second, redundant deduplicated-subquery join for
    something the query already joined once."""
    validated_a = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
        allowed_columns=BATCH_COLUMNS,
    )
    validated_b = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'mat_desc'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert validated_a.ok and validated_b.ok

    joins, [expanded_a, expanded_b] = query_validator.plan_lookup_joins([validated_a.sql, validated_b.sql])

    assert len(joins) == 1
    assert joins[0].target_cols == ("glbl_brand_nm", "mat_desc")
    alias = query_validator.quote_ident(joins[0].alias)
    assert expanded_a == f'MAX({alias}."glbl_brand_nm")'
    assert expanded_b == f'MAX({alias}."mat_desc")'


def test_plan_lookup_joins_qualifies_bare_columns_in_a_sibling_expression_with_no_lookup_of_its_own() -> None:
    """Regression test for a real, silent bug found live against real data:
    once ANY expression in the batch introduces a join, a DIFFERENT sibling
    expression with no lookup_value(...) call of its own can still become
    ambiguous, because every expression in the batch shares one FROM clause.
    A real ingested widget paired ``COUNT(DISTINCT batch_num) FILTER (WHERE
    event_nm = 'qa_usage_decision' AND NOT event_actual_dt IS NULL)`` (no
    lookup at all) with a sibling ``MAX(lookup_value(batch_num, ...,
    'batch_stg_cd'))`` — the join's own deduplicated subquery selects
    ``batch_num`` under its real name to join on, so the first expression's
    bare ``batch_num`` broke with 'column reference "batch_num" is
    ambiguous' the moment both ran in the same query."""
    validated_count = query_validator.validate_scalar_aggregate(
        "COUNT(DISTINCT batch_num) FILTER (WHERE po_num = 1)",
        allowed_columns=(*BATCH_COLUMNS,),
    )
    validated_lookup = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'batch_stg_cd'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert validated_count.ok and validated_lookup.ok

    joins, [expanded_count, expanded_lookup] = query_validator.plan_lookup_joins(
        [validated_count.sql, validated_lookup.sql]
    )

    assert len(joins) == 1
    alias = query_validator.OUTER_ROW_ALIAS
    # The lookup-free sibling's own bare columns must be qualified too.
    assert f"COUNT(DISTINCT {alias}.batch_num)" in expanded_count
    assert f"{alias}.po_num" in expanded_count
    assert "DISTINCT batch_num" not in expanded_count
    # And the lookup expression itself is unaffected by this pass.
    lookup_alias = query_validator.quote_ident(joins[0].alias)
    assert expanded_lookup == f'MAX({lookup_alias}."batch_stg_cd")'


def test_plan_lookup_joins_correlates_correctly_even_when_the_join_key_shares_its_name_with_the_outer_column() -> None:
    """Regression test for a real, silent bug found live against real data:
    when the outer table's local column and the lookup table's join-key
    column share the same name (the overwhelmingly common case for a natural
    key like `batch_num`/`po_num`), a bare (unqualified) local reference
    inside a nested scope does NOT correlate to the outer row. Postgres
    resolves an unqualified name to the INNERMOST scope first if a column of
    that name exists there AT ALL — and it does, since the lookup table has
    its own column of that same name — regardless of whether that inner
    table happens to be aliased elsewhere in the query. Aliasing a table
    never hides its own columns from unqualified reference; it only adds an
    alternative qualified spelling. So merely aliasing the LOOKUP table (an
    earlier, insufficient version of this fix) still left the join condition
    a same-table self-tautology (`batch_num = batch_num`, always true) —
    confirmed live: every single row of a 928,540-row table returned the
    exact same constant value, not a per-row lookup. The real fix requires
    qualifying the OUTER reference too, with the reserved alias every
    wrapping query commits to using (``OUTER_ROW_ALIAS``)."""
    validated = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(po_num, 'po_adh', 'ref_po_dtl_glbl', 'po_num', 'po_actl_flg'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert validated.ok, validated.reason

    joins, [expanded] = query_validator.plan_lookup_joins([validated.sql])
    join_sql = joins[0].join_sql()

    # The join-key side must be qualified by the lookup alias; the local
    # (outer) side must be qualified by OUTER_ROW_ALIAS — a bare, unqualified
    # local reference is exactly the bug this test guards against.
    alias = query_validator.quote_ident(joins[0].alias)
    assert f'ON {alias}."po_num" = {query_validator.OUTER_ROW_ALIAS}.po_num' in join_sql
    assert 'ON "po_num" = po_num' not in join_sql


def test_extract_lookup_value_targets_reads_back_the_literal_arguments() -> None:
    validated = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert validated.ok, validated.reason

    targets = query_validator.extract_lookup_value_targets(validated.sql)

    assert targets == [("po_adh", "ref_batch_dtl_glbl", "batch_num", "glbl_brand_nm")]


def test_lookup_value_requires_exactly_five_arguments() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl'))", allowed_columns=BATCH_COLUMNS
    )
    assert not result.ok
    assert "four string literals" in result.reason


def test_lookup_value_rejects_a_column_as_one_of_the_join_target_arguments() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, po_num, 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert not result.ok
    assert "four string literals" in result.reason


def test_lookup_value_rejects_a_non_column_local_key() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value('12345', 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert not result.ok
    assert "four string literals" in result.reason


def test_lookup_value_still_enforces_the_confirmed_column_allowlist_on_the_local_key() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(some_other_column, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert not result.ok
    assert "some_other_column" in result.reason


def test_lookup_value_without_a_wrapping_aggregate_is_still_rejected() -> None:
    result = query_validator.validate_scalar_aggregate(
        "lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm')",
        allowed_columns=BATCH_COLUMNS,
    )
    assert not result.ok
    assert "aggregate function" in result.reason


# --- lookup_value's own join column pinned to a fixed value in a FILTER —
# a real session made this exact mistake repeatedly: it verified a join by
# checking ONE real batch (e.g. batch_num = '12899249'), then embedded that
# SAME batch's identifying value into the "confirmed" SQL's own FILTER, as
# if it were a general rule. Confirmed that way, the widget would show one
# frozen batch's value for every row, never a real per-row lookup.


def test_lookup_value_rejects_a_filter_that_pins_its_own_join_column() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_po_dtl_glbl', 'batch_num', 'plant_id')) "
        "FILTER (WHERE batch_num = '12899249')",
        allowed_columns=BATCH_COLUMNS,
    )
    assert not result.ok
    assert "batch_num" in result.reason
    assert "one row you verified against" in result.reason


def test_lookup_value_rejects_an_in_filter_that_pins_its_own_join_column() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_po_dtl_glbl', 'batch_num', 'plant_id')) "
        "FILTER (WHERE batch_num IN ('12899249', '12899250'))",
        allowed_columns=BATCH_COLUMNS,
    )
    assert not result.ok


def test_lookup_value_allows_a_filter_on_a_genuine_category_column() -> None:
    """A FILTER on a column that ISN'T lookup_value's own join key is a
    legitimate category condition (e.g. a status flag) — never rejected."""
    result = query_validator.validate_scalar_aggregate(
        "MAX(lookup_value(batch_num, 'po_adh', 'ref_po_dtl_glbl', 'batch_num', 'plant_id')) "
        "FILTER (WHERE po_num = 'X')",
        allowed_columns=(*BATCH_COLUMNS, "po_num"),
    )
    assert result.ok, result.reason


def test_filter_allows_a_numeric_range_comparison_against_a_column() -> None:
    """A real session needed this: excluding stock-transfer-order rows from a
    numeric po_num range mixed into the same event table as genuine purchase
    orders — a legitimate SAP number-range document-type split, not
    expressible as equality/IN."""
    result = query_validator.validate_scalar_aggregate(
        "MAX(po_num) FILTER (WHERE po_num > 1000000000)", allowed_columns=BATCH_COLUMNS
    )
    assert result.ok, result.reason


def test_filter_allows_a_numeric_range_comparison_with_literal_on_the_left() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(po_num) FILTER (WHERE 1000000000 < po_num)", allowed_columns=BATCH_COLUMNS
    )
    assert result.ok, result.reason


def test_filter_rejects_a_range_comparison_between_two_columns() -> None:
    result = query_validator.validate_scalar_aggregate(
        "MAX(po_num) FILTER (WHERE po_num > batch_num)", allowed_columns=BATCH_COLUMNS
    )
    assert not result.ok


def test_filter_rejects_a_range_comparison_against_a_string_literal() -> None:
    """No date/string-range backdoor — only a bare numeric literal."""
    result = query_validator.validate_scalar_aggregate(
        "MAX(po_num) FILTER (WHERE po_num > '1000000000')", allowed_columns=BATCH_COLUMNS
    )
    assert not result.ok
