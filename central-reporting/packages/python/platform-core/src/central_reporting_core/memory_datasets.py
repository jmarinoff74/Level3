"""Answer ``QuerySpec`` from in-memory rows.

A domain whose data is a fixed set of dicts — a demo domain, a small reference
set, a fixture — should not have to write its own filter/aggregate/sort loop to
earn the generic canvas kinds. It supplies the rows; this answers the platform's
query contract over them.

Domain-neutral on purpose: it knows nothing about any particular domain, and
domains may not import each other (ADR-0010), so shared machinery belongs here.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

_NUMERIC_OPS = frozenset({"gt", "gte", "lt", "lte"})


def infer_type(rows: Sequence[Mapping[str, Any]], key: str) -> str:
    for row in rows:
        value = row.get(key)
        if value is None:
            continue
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, (int, float)):
            return "number"
        return "string"
    return "string"


def to_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _equal(actual: Any, expected: Any) -> bool:
    if isinstance(actual, str) and isinstance(expected, str):
        return actual.strip().lower() == expected.strip().lower()
    return actual == expected


def matches(row: Mapping[str, Any], column: str, op: str, expected: Any) -> bool:
    actual = row.get(column)
    if op == "isnull":
        return actual is None
    if op == "notnull":
        return actual is not None
    if actual is None:
        return False
    if op == "in":
        values = expected if isinstance(expected, (list, tuple, set)) else [expected]
        return any(_equal(actual, value) for value in values)
    if op == "like":
        return str(expected).strip("%").lower() in str(actual).lower()
    if op == "eq":
        return _equal(actual, expected)
    if op == "ne":
        return not _equal(actual, expected)
    if op in _NUMERIC_OPS:
        left, right = to_number(actual), to_number(expected)
        if left is None or right is None:
            # ISO dates are strings, so lexical comparison is chronological.
            left, right = str(actual), str(expected)
        return {"gt": left > right, "gte": left >= right, "lt": left < right, "lte": left <= right}[op]
    return True


def apply_aggregate(agg: str, values: list[Any]) -> Any:
    if agg == "count":
        return sum(1 for value in values if value is not None)
    if agg == "count_distinct":
        return len({value for value in values if value is not None})
    if agg == "latest":
        return next((value for value in reversed(values) if value is not None), None)
    numbers = [n for n in (to_number(value) for value in values) if n is not None]
    if not numbers:
        return None
    if agg == "sum":
        return round(sum(numbers), 2)
    if agg == "avg":
        return round(sum(numbers) / len(numbers), 2)
    if agg == "min":
        return min(numbers)
    if agg == "max":
        return max(numbers)
    return None


def sort_key(value: Any) -> tuple[int, float, str]:
    if value is None:
        return (1, 0.0, "")
    number = to_number(value)
    return (0, number, "") if number is not None else (0, 0.0, str(value).lower())


def order_rows(rows: list[dict[str, Any]], order: Sequence[str]) -> list[dict[str, Any]]:
    for term in reversed(list(order)):
        column = term.strip()
        descending = column.startswith("-")
        if descending:
            column = column[1:]
        column = column.removesuffix(" desc").removesuffix(" asc").strip()
        rows = sorted(rows, key=lambda row: sort_key(row.get(column)), reverse=descending)
    return rows
