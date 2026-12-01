"""Classify a table's Power Query M source expression by connector, and pull
out a schema/table hint when it's Postgres.

A scoped-down adaptation of ``classify_origin``/``_relational_tables``/
``sql_tables`` from the sibling ``central-reporting`` repo's
``report_tagged_map.py`` — but only the Postgres branch is fully handled here
per the v1 scope (see docs/adr for the Source Bridge rollout plan); every
other connector is bucketed into a single ``"unsupported"`` origin so the
door stays open for a Databricks/Excel/Dataverse classifier later without
having built it prematurely.

CAVEAT: the two real sample reports available in this workspace
(``takgen/powerbi_data/*.pbix``) are both Databricks-sourced — there is no
real Postgres-sourced ``.pbix`` on hand to verify the Postgres regex against.
The pattern below follows Power Query's documented ``PostgreSQL.Database``
navigation shape (``Source{[Schema="..",Item=".."]}[Data]``, the same
"relational nav table" shape ``Sql.Database`` uses), verified only by
inspection, not against a real exported file — validate against a real
Postgres-backed report before trusting this in production.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

POSTGRES = "postgres"
UNSUPPORTED = "unsupported"

_CONNECTOR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (POSTGRES, re.compile(r"PostgreSQL\.Database\s*\(", re.IGNORECASE)),
    ("databricks", re.compile(r"Databricks\.(?:Catalogs|Query)\s*\(", re.IGNORECASE)),
    ("sql_server", re.compile(r"Sql\.Databases?\s*\(", re.IGNORECASE)),
    ("snowflake", re.compile(r"Snowflake\.Databases\s*\(", re.IGNORECASE)),
    ("excel", re.compile(r"Excel\.(?:Workbook|CurrentWorkbook)\s*\(", re.IGNORECASE)),
    ("sharepoint", re.compile(r"SharePoint\.(?:Files|Contents)\s*\(", re.IGNORECASE)),
    ("dataverse", re.compile(r"CommonDataService\.Database\s*\(|Dataverse\.", re.IGNORECASE)),
    ("web", re.compile(r"Web\.(?:Contents|Page)\s*\(", re.IGNORECASE)),
    ("odbc", re.compile(r"Odbc\.(?:Query|DataSource)\s*\(", re.IGNORECASE)),
)

# A single Sql.Database-family navigation step names both the schema and the
# item in one brace: Source{[Schema="public",Item="mytable"]}[Data]. Field
# order isn't guaranteed, so both are matched with lookaheads rather than a
# fixed sequence.
_SCHEMA_ITEM_RE = re.compile(
    r'\{\[(?=[^\]}]*Schema\s*=\s*"(?P<schema>[^"]+)")(?=[^\]}]*(?:Item|Name)\s*=\s*"(?P<item>[^"]+)")[^\]}]*\]\}'
)

_NATIVE_QUERY_RE = re.compile(r'Value\.NativeQuery\s*\([^,]+,\s*"((?:[^"\\]|\\.)*)"', re.IGNORECASE | re.DOTALL)
_SQL_TABLE_REF_RE = re.compile(r'\b(?:FROM|JOIN)\s+"?([a-zA-Z_][\w]*)"?\."?([a-zA-Z_][\w]*)"?', re.IGNORECASE)


@dataclass(frozen=True)
class ClassifiedOrigin:
    origin: str  # "postgres" | "unsupported"
    connector_hint: str | None  # which connector kind matched, e.g. "databricks", for diagnostics
    schema_hint: str | None
    table_hint: str | None


def classify_origin(m_expression: str | None) -> ClassifiedOrigin:
    if not m_expression or not m_expression.strip():
        return ClassifiedOrigin(origin=UNSUPPORTED, connector_hint=None, schema_hint=None, table_hint=None)

    matched_kind: str | None = None
    for kind, pattern in _CONNECTOR_PATTERNS:
        if pattern.search(m_expression):
            matched_kind = kind
            break

    if matched_kind != POSTGRES:
        return ClassifiedOrigin(origin=UNSUPPORTED, connector_hint=matched_kind, schema_hint=None, table_hint=None)

    nav_match = _SCHEMA_ITEM_RE.search(m_expression)
    if nav_match:
        return ClassifiedOrigin(
            origin=POSTGRES,
            connector_hint=POSTGRES,
            schema_hint=nav_match.group("schema"),
            table_hint=nav_match.group("item"),
        )

    # Fall back to a native SQL query embedded via Value.NativeQuery, if any.
    query_match = _NATIVE_QUERY_RE.search(m_expression)
    if query_match:
        table_match = _SQL_TABLE_REF_RE.search(query_match.group(1))
        if table_match:
            return ClassifiedOrigin(
                origin=POSTGRES,
                connector_hint=POSTGRES,
                schema_hint=table_match.group(1),
                table_hint=table_match.group(2),
            )

    # Recognized as Postgres but no schema/table could be extracted from the
    # M text — still worth tracing (the agent can ask the human), just
    # without a starting hint.
    return ClassifiedOrigin(origin=POSTGRES, connector_hint=POSTGRES, schema_hint=None, table_hint=None)
