"""Tests for Power Query M source classification.

The Postgres cases use synthetic M text modeled on Power Query's documented
``PostgreSQL.Database`` navigation shape — there is no real Postgres-sourced
``.pbix`` available in this workspace to verify against (see the caveat in
m_classifier.py's module docstring). The Databricks/unsupported cases are
exercised against real M source in test_pbix_parser.py, when the sample
files are available.
"""

from __future__ import annotations

from central_reporting_agent.bridge.pbix.m_classifier import POSTGRES, UNSUPPORTED, classify_origin


def test_blank_expression_is_unsupported() -> None:
    result = classify_origin(None)

    assert result.origin == UNSUPPORTED
    assert result.connector_hint is None


def test_empty_string_expression_is_unsupported() -> None:
    assert classify_origin("   ").origin == UNSUPPORTED


def test_databricks_expression_is_unsupported_with_a_connector_hint() -> None:
    m = (
        "let\n"
        '    Origine = Databricks.Catalogs("host", "/sql/1.0/warehouses/abc", [Catalog=null]),\n'
        '    db = Origine{[Name="mydb",Kind="Database"]}[Data]\n'
        "in\n"
        "    db"
    )

    result = classify_origin(m)

    assert result.origin == UNSUPPORTED
    assert result.connector_hint == "databricks"


def test_excel_expression_is_unsupported_with_a_connector_hint() -> None:
    m = 'let\n    Source = Excel.Workbook(File.Contents("C:\\report.xlsx"), null, true)\nin\n    Source'

    result = classify_origin(m)

    assert result.origin == UNSUPPORTED
    assert result.connector_hint == "excel"


def test_postgres_single_step_navigation_extracts_schema_and_table() -> None:
    m = (
        "let\n"
        '    Source = PostgreSQL.Database("pg.example.com", "mydb"),\n'
        '    public_sample = Source{[Schema="lims",Item="sample"]}[Data]\n'
        "in\n"
        "    public_sample"
    )

    result = classify_origin(m)

    assert result.origin == POSTGRES
    assert result.schema_hint == "lims"
    assert result.table_hint == "sample"


def test_postgres_navigation_with_flipped_field_order_still_extracts() -> None:
    m = 'Source = PostgreSQL.Database("pg.example.com", "mydb"),\nSource{[Item="sample",Schema="lims"]}[Data]'

    result = classify_origin(m)

    assert result.origin == POSTGRES
    assert result.schema_hint == "lims"
    assert result.table_hint == "sample"


def test_postgres_native_query_extracts_first_from_table() -> None:
    m = (
        "let\n"
        '    Source = PostgreSQL.Database("pg.example.com", "mydb"),\n'
        '    Query = Value.NativeQuery(Source, "SELECT * FROM lims.sample s '
        'JOIN lims.lot l ON l.lot_id = s.lot_id")\n'
        "in\n"
        "    Query"
    )

    result = classify_origin(m)

    assert result.origin == POSTGRES
    assert result.schema_hint == "lims"
    assert result.table_hint == "sample"


def test_postgres_with_no_extractable_navigation_still_reports_postgres_origin() -> None:
    m = 'let\n    Source = PostgreSQL.Database("pg.example.com", "mydb")\nin\n    Source'

    result = classify_origin(m)

    assert result.origin == POSTGRES
    assert result.schema_hint is None
    assert result.table_hint is None
