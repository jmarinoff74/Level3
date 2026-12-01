"""Read what narrows a visual's data: report, page and visual filters, slicer picks, sort, Top N.

Filter conditions come out as a small tree (`op` plus operands) so a caller can rebuild
the same query over other tables. A condition this reader does not know stays in the
tree as `{"op": "OTHER", "kind": ...}`, so it is never silently dropped.
"""

from __future__ import annotations

import math
import re
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from central_reporting_agent.reports.pbir.fields import (
    FieldTarget,
    as_list,
    as_object,
    walk_fields,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

Json = dict[str, object]
_Subqueries = dict[str, Json]


class FilterScope(StrEnum):
    """Where a filter applies."""

    REPORT = "REPORT"
    PAGE = "PAGE"
    VISUAL = "VISUAL"
    SLICER = "SLICER"


# PBIR `ComparisonKind` and `TimeUnit` ids.
_COMPARISONS: Final[dict[int, str]] = {0: "EQ", 1: "GT", 2: "GTE", 3: "LT", 4: "LTE"}
_TIME_UNITS: Final[dict[int, str]] = {
    0: "DAY",
    1: "WEEK",
    2: "MONTH",
    3: "YEAR",
    4: "DECADE",
    5: "SECOND",
    6: "MINUTE",
    7: "HOUR",
}
_SORT_DIRECTIONS: Final[dict[str, str]] = {"Ascending": "ASC", "Descending": "DESC"}
# A subquery's `OrderBy.Direction`: 2 sorts descending, so its `Top` keeps the largest.
_DESCENDING: Final[int] = 2
# `howCreated` as bookmarks and legacy layouts number it; PBIR parts name it, and leave
# out an automatic filter's, so 0 is left out here too. 0 and 1 are confirmed by matching
# the same filters in both forms; the rest follow Power BI's enum order.
_HOW_CREATED_CODES: Final[dict[int, str]] = {
    1: "User",
    2: "Drilling",
    3: "Include",
    4: "Exclude",
    5: "Drillthrough",
}
_SELECTION: Final[str] = "SELECTION"
_OTHER: Final[str] = "OTHER"
_QUOTED_MIN_LENGTH: Final[int] = 2
_DATETIME_PREFIX: Final[str] = "datetime'"
# Typed numbers: `24L` integer, `2.4D` double, `2.4M` decimal; bounded so int() stays cheap.
_NUMBER_RE: Final = re.compile(r"^(-?\d{1,30}(?:\.\d{1,30})?(?:[eE][-+]?\d{1,3})?)([LDM])$")
_CAMEL_RE: Final = re.compile(r"(?<=[a-z])(?=[A-Z])")


def _field(node: object) -> Json | None:
    refs: list[FieldTarget] = []
    walk_fields(node, refs)
    if not refs:
        return None
    table, name, kind, aggregation = refs[0]
    return {"table": table, "name": name, "kind": kind.value, "aggregation": aggregation}


def _number(text: str, suffix: str) -> int | float | None:
    if suffix == "L" and "." not in text and "e" not in text.lower():
        return int(text)
    number = float(text)
    return number if math.isfinite(number) else None


def _literal(text: str) -> object:
    """Decode a PBIR literal: `'text'`, `24L`, `2.4D`, `true`, `null`, `datetime'...'`."""
    simple: dict[str, object] = {"null": None, "true": True, "false": False}
    if text in simple:
        return simple[text]
    if text.startswith(_DATETIME_PREFIX) and text.endswith("'"):
        return text[len(_DATETIME_PREFIX) : -1]
    if len(text) >= _QUOTED_MIN_LENGTH and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    match = _NUMBER_RE.match(text)
    if match is None:
        return text
    number = _number(match.group(1), match.group(2))
    # A number past a float's range stays as Power BI wrote it.
    return text if number is None else number


def _unit(body: Json) -> str:
    unit = body.get("TimeUnit")
    return _TIME_UNITS.get(unit, _OTHER) if isinstance(unit, int) else _OTHER


def _date_add(body: Json) -> object:
    amount = body.get("Amount")
    return {
        "date_add": {
            "amount": amount if isinstance(amount, int | float) else None,
            "unit": _unit(body),
            "of": _value(body.get("Expression")),
        },
    }


def _date_span(body: Json) -> object:
    return {"date_span": {"unit": _unit(body), "of": _value(body.get("Expression"))}}


_VALUES: Final[dict[str, Callable[[Json], object]]] = {
    "Now": lambda _body: {"now": True},
    "DateAdd": _date_add,
    "DateSpan": _date_span,
}


def _value(node: object) -> object:
    """Decode a condition operand: a literal, a relative date, or another field."""
    expression = as_object(node)
    literal = as_object(expression.get("Literal")).get("Value")
    if isinstance(literal, str):
        return _literal(literal)
    for key, read in _VALUES.items():
        if key in expression:
            return read(as_object(expression.get(key)))
    field = _field(expression)
    if field is not None:
        return {"field": field}
    return {"other": next(iter(expression), "")}


def _binary(op: str) -> Callable[[Json, _Subqueries], Json]:
    def read(body: Json, subqueries: _Subqueries) -> Json:
        sides = (body.get("Left"), body.get("Right"))
        return {"op": op, "of": [_condition(side, subqueries) for side in sides]}

    return read


def _matching(op: str) -> Callable[[Json, _Subqueries], Json]:
    def read(body: Json, _subqueries: _Subqueries) -> Json:
        return {"op": op, "field": _field(body.get("Left")), "value": _value(body.get("Right"))}

    return read


def _not(body: Json, subqueries: _Subqueries) -> Json:
    return {"op": "NOT", "of": _condition(body.get("Expression"), subqueries)}


def _comparison(body: Json, _subqueries: _Subqueries) -> Json:
    kind = body.get("ComparisonKind")
    op = _COMPARISONS.get(kind) if isinstance(kind, int) else None
    if op is None:
        return {"op": _OTHER, "kind": "Comparison"}
    return {"op": op, "field": _field(body.get("Left")), "value": _value(body.get("Right"))}


def _between(body: Json, _subqueries: _Subqueries) -> Json:
    return {
        "op": "BETWEEN",
        "field": _field(body.get("Expression")),
        "low": _value(body.get("LowerBound")),
        "high": _value(body.get("UpperBound")),
    }


def _top_n(fields: list[Json | None], query: Json) -> Json:
    order = as_object(next(iter(as_list(query.get("OrderBy"))), None))
    top = query.get("Top")
    return {
        "op": "TOP_N",
        "fields": fields,
        "count": int(top) if isinstance(top, int | float) and math.isfinite(top) else None,
        "direction": "TOP" if order.get("Direction") == _DESCENDING else "BOTTOM",
        "by": _field(order.get("Expression")),
    }


def _in(body: Json, subqueries: _Subqueries) -> Json:
    fields = [_field(item) for item in as_list(body.get("Expressions"))]
    table = as_object(as_object(body.get("Table")).get("SourceRef")).get("Source")
    if isinstance(table, str):
        # A Top N filter keeps the rows of a subquery that sorts and cuts the table.
        query = subqueries.get(table)
        if query is not None and "Top" in query:
            return _top_n(fields, query)
        return {"op": _OTHER, "kind": "In"}
    values = [[_value(item) for item in as_list(row)] for row in as_list(body.get("Values"))]
    return {"op": "IN", "fields": fields, "values": values}


def _visual_top_n(body: Json, _subqueries: _Subqueries) -> Json:
    count = body.get("ItemCount")
    return {"op": "VISUAL_TOP_N", "count": count if isinstance(count, int) else None}


_CONDITIONS: Final[dict[str, Callable[[Json, _Subqueries], Json]]] = {
    "And": _binary("AND"),
    "Or": _binary("OR"),
    "Not": _not,
    "Comparison": _comparison,
    "Between": _between,
    "In": _in,
    "Contains": _matching("CONTAINS"),
    "StartsWith": _matching("STARTS_WITH"),
    "VisualTopN": _visual_top_n,
}


def _condition(node: object, subqueries: _Subqueries) -> Json:
    expression = as_object(node)
    for key, read in _CONDITIONS.items():
        body = expression.get(key)
        if isinstance(body, dict):
            return read(body, subqueries)
    return {"op": _OTHER, "kind": next(iter(expression), "")}


def _resolve(node: object, aliases: Mapping[str, str]) -> object:
    """Name each `SourceRef.Source` alias by its table, as visual queries already do.

    Only table aliases are rewritten. A subquery's name is not among them, so a Top N's
    `Table: {SourceRef: {Source: <subquery>}}` stays as it is for `_in` to find.
    """
    if isinstance(node, list):
        return [_resolve(item, aliases) for item in node]
    if not isinstance(node, dict):
        return node
    source = as_object(node.get("SourceRef")).get("Source")
    if isinstance(source, str) and source in aliases:
        return {**node, "SourceRef": {"Entity": aliases[source]}}
    return {key: _resolve(value, aliases) for key, value in node.items()}


def _sources(sources: object) -> tuple[dict[str, str], _Subqueries]:
    """Split a `From` list into table aliases and subqueries (each resolved in its own scope)."""
    aliases: dict[str, str] = {}
    subqueries: _Subqueries = {}
    for raw in as_list(sources):
        source = as_object(raw)
        name = source.get("Name")
        if not isinstance(name, str):
            continue
        table = source.get("Entity")
        subquery = as_object(as_object(source.get("Expression")).get("Subquery"))
        query = as_object(subquery.get("Query"))
        if isinstance(table, str) and table:
            aliases[name] = table
        elif query:
            inner, _nested = _sources(query.get("From"))
            subqueries[name] = as_object(_resolve(query, inner))
    return aliases, subqueries


def _definition(definition: Json) -> Json | None:
    """Return the condition a filter definition applies, or None when it narrows nothing."""
    aliases, subqueries = _sources(definition.get("From"))
    conditions = [
        _condition(_resolve(as_object(where).get("Condition"), aliases), subqueries)
        for where in as_list(definition.get("Where"))
    ]
    if not conditions:
        return None
    return conditions[0] if len(conditions) == 1 else {"op": "AND", "of": conditions}


def _type_name(kind: object) -> str:
    """`TopN` becomes `TOP_N`, `RelativeDate` becomes `RELATIVE_DATE`."""
    return _CAMEL_RE.sub("_", kind).upper() if isinstance(kind, str) and kind else _OTHER


def _how_created(how: object) -> str | None:
    """Return `USER`, `AUTO` or `DRILLTHROUGH`; a drill-through filter holds the last item."""
    if isinstance(how, int) and not isinstance(how, bool):
        how = _HOW_CREATED_CODES.get(how)
    return _type_name(how) if isinstance(how, str) and how else None


def with_tables(node: object, sources: object) -> object:
    """Return `node` with the aliases of a query's `From` (`sources`) named by their tables."""
    aliases, _subqueries = _sources(sources)
    return _resolve(node, aliases)


def read_filter_config(config: object, *, scope: FilterScope) -> tuple[Json, ...]:
    """Return the filters of a `filterConfig` that narrow the data.

    A filter card with nothing picked has no condition and is left out.
    """
    filters: list[Json] = []
    for raw in as_list(as_object(config).get("filters")):
        container = as_object(raw)
        condition = _definition(as_object(container.get("filter")))
        if condition is None:
            continue
        filters.append(
            {
                "scope": scope.value,
                "type": _type_name(container.get("type")),
                # Bookmarks and legacy layouts name the field `expression`.
                "field": _field(container.get("field", container.get("expression"))),
                "condition": condition,
                "hidden": container.get("isHiddenInViewMode") is True,
                "how_created": _how_created(container.get("howCreated")),
            },
        )
    return tuple(filters)


def read_slicer_selection(visual: Json) -> tuple[Json, ...]:
    """Return what a slicer has picked, as saved with the report."""
    filters: list[Json] = []
    for general in as_list(as_object(visual.get("objects")).get("general")):
        properties = as_object(as_object(general).get("properties"))
        condition = _definition(as_object(as_object(properties.get("filter")).get("filter")))
        if condition is not None:
            filters.append(
                {
                    "scope": FilterScope.SLICER.value,
                    "type": _SELECTION,
                    "field": None,
                    "condition": condition,
                    "hidden": False,
                    "how_created": None,
                },
            )
    return tuple(filters)


def read_sort(visual: Json) -> Json | None:
    """Return the fields a visual sorts by, in order, or None when it sets no sort."""
    definition = as_object(as_object(visual.get("query")).get("sortDefinition"))
    fields: list[Json] = []
    for raw in as_list(definition.get("sort")):
        entry = as_object(raw)
        field = _field(entry.get("field"))
        direction = _SORT_DIRECTIONS.get(str(entry.get("direction")))
        if field is not None and direction is not None:
            fields.append({**field, "direction": direction})
    if not fields:
        return None
    # Power BI may change a default sort when the visual changes; a user's sort it keeps.
    return {"fields": fields, "is_default": definition.get("isDefaultSort") is True}
