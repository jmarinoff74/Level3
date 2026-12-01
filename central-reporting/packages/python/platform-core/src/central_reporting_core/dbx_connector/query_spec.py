"""Structured, read-only query validator — the connector's security boundary.

There is no SQL text anywhere in this design: every request is a structured
``{table, columns, filters, order, limit}`` spec that gets checked against the
``catalog`` allow-list before it's ever turned into an HTTP request. Because
the only thing a validated spec can become is a PostgREST-style GET request
(filters, not statements), there is no injection surface to parse for — this
is pure allow-list matching, not SQL parsing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, AbstractSet

from central_reporting_core.dbx_connector import catalog

ALLOWED_OPERATORS: frozenset[str] = frozenset({"eq", "neq", "gt", "gte", "lt", "lte", "like", "ilike", "in", "is"})
DEFAULT_LIMIT = 200
MAX_LIMIT = 5000


@dataclass(frozen=True)
class Filter:
    column: str
    operator: str
    value: Any


@dataclass(frozen=True)
class QuerySpec:
    table: str
    columns: tuple[str, ...] | None
    filters: tuple[Filter, ...]
    order_by: str | None
    order_desc: bool
    limit: int


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reason: str | None = None
    spec: QuerySpec | None = None


def validate(raw: dict[str, Any], *, approved: Mapping[str, AbstractSet[str]] | None = None) -> ValidationResult:
    """Validate a raw ``{table, columns?, filters?, order?, limit?}`` dict.

    ``order`` is a string of the form ``"<column>"`` or ``"<column>.desc"``
    (ascending is the default, mirroring PostgREST's own ``order=`` syntax).
    ``approved`` is a trusted server-side catalog snapshot, never query input.
    The legacy connector uses the static catalog when it is omitted.
    """
    table_name = raw.get("table")
    if not isinstance(table_name, str) or not table_name.strip():
        return ValidationResult(ok=False, reason="'table' is required")
    table_name = table_name.strip()

    table_allowed = catalog.get_table(table_name) is not None if approved is None else table_name in approved
    if not table_allowed:
        return ValidationResult(
            ok=False,
            reason=f"table {table_name!r} is not in the approved catalog",
        )

    columns_result = _validate_columns(table_name, raw.get("columns"), approved)
    if columns_result.reason is not None:
        return ValidationResult(ok=False, reason=columns_result.reason)
    columns = columns_result.spec

    filters_result = _validate_filters(table_name, raw.get("filters"), approved)
    if filters_result.reason is not None:
        return ValidationResult(ok=False, reason=filters_result.reason)
    filters = filters_result.filters

    order_by, order_desc, order_reason = _validate_order(table_name, raw.get("order"), approved)
    if order_reason is not None:
        return ValidationResult(ok=False, reason=order_reason)

    limit_result = _validate_limit(raw.get("limit"))
    if limit_result.reason is not None:
        return ValidationResult(ok=False, reason=limit_result.reason)

    spec = QuerySpec(
        table=table_name,
        columns=columns,
        filters=filters,
        order_by=order_by,
        order_desc=order_desc,
        limit=limit_result.limit,
    )
    return ValidationResult(ok=True, spec=spec)


@dataclass(frozen=True)
class _ColumnsResult:
    spec: tuple[str, ...] | None
    reason: str | None = None


def _approved_column(table_name: str, column: str, approved: Mapping[str, AbstractSet[str]] | None) -> bool:
    return catalog.is_approved_column(table_name, column) if approved is None else column in approved.get(table_name, frozenset())


def _validate_columns(table_name: str, raw_columns: Any, approved: Mapping[str, AbstractSet[str]] | None = None) -> _ColumnsResult:
    if raw_columns is None:
        return _ColumnsResult(spec=None)
    if not isinstance(raw_columns, list) or not all(isinstance(c, str) for c in raw_columns):
        return _ColumnsResult(spec=None, reason="'columns' must be a list of strings")
    for column in raw_columns:
        if not _approved_column(table_name, column, approved):
            return _ColumnsResult(
                spec=None,
                reason=f"column {column!r} is not part of the approved schema for {table_name!r}",
            )
    return _ColumnsResult(spec=tuple(raw_columns))


@dataclass(frozen=True)
class _FiltersResult:
    filters: tuple[Filter, ...]
    reason: str | None = None


def _validate_filters(table_name: str, raw_filters: Any, approved: Mapping[str, AbstractSet[str]] | None = None) -> _FiltersResult:
    if raw_filters is None:
        return _FiltersResult(filters=())
    if not isinstance(raw_filters, list):
        return _FiltersResult(filters=(), reason="'filters' must be a list")

    filters: list[Filter] = []
    for raw_filter in raw_filters:
        if not isinstance(raw_filter, dict):
            return _FiltersResult(filters=(), reason="each filter must be an object")
        column = raw_filter.get("column")
        operator = raw_filter.get("operator")
        value = raw_filter.get("value")
        if not isinstance(column, str) or not _approved_column(table_name, column, approved):
            return _FiltersResult(
                filters=(),
                reason=f"filter column {column!r} is not part of the approved schema for {table_name!r}",
            )
        if operator not in ALLOWED_OPERATORS:
            return _FiltersResult(
                filters=(),
                reason=f"operator {operator!r} is not allowed (must be one of {sorted(ALLOWED_OPERATORS)})",
            )
        if operator == "in":
            if not isinstance(value, list) or not all(_is_primitive(v) for v in value):
                return _FiltersResult(filters=(), reason="'in' filter value must be a list of primitives")
        elif not _is_primitive(value):
            return _FiltersResult(filters=(), reason=f"filter value for column {column!r} must be a primitive")
        filters.append(Filter(column=column, operator=operator, value=value))
    return _FiltersResult(filters=tuple(filters))


def _validate_order(table_name: str, raw_order: Any, approved: Mapping[str, AbstractSet[str]] | None = None) -> tuple[str | None, bool, str | None]:
    if raw_order is None:
        return None, False, None
    if not isinstance(raw_order, str) or not raw_order.strip():
        return None, False, "'order' must be a non-empty string"
    raw_order = raw_order.strip()
    desc = raw_order.endswith(".desc")
    column = raw_order[: -len(".desc")] if desc else raw_order.removesuffix(".asc")
    if not _approved_column(table_name, column, approved):
        return None, False, f"order column {column!r} is not part of the approved schema for {table_name!r}"
    return column, desc, None


@dataclass(frozen=True)
class _LimitResult:
    limit: int
    reason: str | None = None


def _validate_limit(raw_limit: Any) -> _LimitResult:
    if raw_limit is None:
        return _LimitResult(limit=DEFAULT_LIMIT)
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
        return _LimitResult(limit=0, reason="'limit' must be an integer")
    if raw_limit <= 0:
        return _LimitResult(limit=0, reason="'limit' must be greater than zero")
    return _LimitResult(limit=min(raw_limit, MAX_LIMIT))


def _is_primitive(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))
