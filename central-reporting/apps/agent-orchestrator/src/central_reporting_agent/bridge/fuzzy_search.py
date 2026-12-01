"""Typo-tolerant table/column search backing the conversational mapping UI.

Pure client-side matching (stdlib ``difflib``, no new dependency) against the
already-governed, allow-listed schema introspection — deliberately not a
Postgres-side fuzzy match (``pg_trgm``/``fuzzystrmatch``), since those
extensions may not be installed on a given target RDS instance and installing
one would be DDL. This runs entirely off ``list_all_tables``/``describe_table``,
which are already parameterized, allow-list-scoped reads.

The user describes a table/column in plain language, typos and all (e.g. "the
samle table in lims"); this ranks every real table (and, for the closest
table matches, every real column) by string similarity so the conversational
UI can offer real candidates instead of requiring an exact identifier.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher

from central_reporting_core.pg_bridge_connector import introspection

MAX_CANDIDATES = 8
MAX_TABLES_TO_CHECK_COLUMNS_ON = 5
MIN_TABLE_SCORE = 0.3
MIN_COLUMN_SCORE = 0.55


@dataclass(frozen=True)
class Match:
    schema_name: str
    table_name: str
    column_name: str | None
    score: float


def _similarity(term: str, candidate: str) -> float:
    return SequenceMatcher(None, term.lower(), candidate.lower()).ratio()


async def search(term: str, *, limit: int = MAX_CANDIDATES) -> list[Match]:
    term = term.strip()
    if not term:
        return []

    tables = await introspection.list_all_tables()
    ranked_tables = sorted(
        ((max(_similarity(term, t.name), _similarity(term, f"{t.schema}.{t.name}")), t) for t in tables),
        key=lambda pair: pair[0],
        reverse=True,
    )

    matches = [
        Match(schema_name=t.schema, table_name=t.name, column_name=None, score=score)
        for score, t in ranked_tables
        if score >= MIN_TABLE_SCORE
    ]

    # The user may have described a *column* ("the deviation count field")
    # rather than a table — check columns on the closest table matches too.
    for _score, table in ranked_tables[:MAX_TABLES_TO_CHECK_COLUMNS_ON]:
        try:
            columns = await introspection.describe_table(table.schema, table.name)
        except ValueError:
            continue
        for column in columns:
            column_score = _similarity(term, column.name)
            if column_score >= MIN_COLUMN_SCORE:
                matches.append(
                    Match(schema_name=table.schema, table_name=table.name, column_name=column.name, score=column_score)
                )

    matches.sort(key=lambda m: m.score, reverse=True)
    seen: set[tuple[str, str, str | None]] = set()
    deduped: list[Match] = []
    for match in matches:
        key = (match.schema_name, match.table_name, match.column_name)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(match)
    return deduped[:limit]
