"""Find the model columns and measures a PBIR expression names, with their aggregation."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

# PBIR `Aggregation.Function` ids.
AGGREGATIONS: Final[dict[int, str]] = {
    0: "SUM",
    1: "AVG",
    2: "DISTINCT_COUNT",
    3: "MIN",
    4: "MAX",
    5: "COUNT",
    6: "MEDIAN",
    7: "STDDEV",
    8: "VAR",
    9: "COUNT_NON_NULL",
}


class FieldKind(StrEnum):
    """Whether a visual field binds a model column or a measure."""

    COLUMN = "COLUMN"
    MEASURE = "MEASURE"


# One reference: table, column or measure name, kind, and the aggregation around it.
FieldTarget = tuple[str, str, FieldKind, str | None]


def as_object(value: object) -> dict[str, object]:
    """Return `value` when it is a JSON object, else an empty one."""
    return value if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    """Return `value` when it is a JSON array, else an empty one."""
    return value if isinstance(value, list) else []


def entity(node: object) -> str:
    """Return the first `SourceRef.Entity` under an expression node."""
    if isinstance(node, list):
        for item in node:
            found = entity(item)
            if found:
                return found
        return ""
    mapping = as_object(node)
    name = as_object(mapping.get("SourceRef")).get("Entity")
    if isinstance(name, str) and name:
        return name
    for value in mapping.values():
        found = entity(value)
        if found:
            return found
    return ""


def _field_target(key: str, ref: dict[str, object]) -> tuple[str, str]:
    expression = as_object(ref.get("Expression"))
    variation = as_object(expression.get("PropertyVariationSource"))
    if key == "Column" and variation:
        # A date hierarchy over an auto date table: the base column is the real field.
        return entity(variation), str(variation.get("Property") or "")
    if key == "HierarchyLevel":
        hierarchy = as_object(as_object(expression.get("Hierarchy")).get("Expression"))
        dated = as_object(hierarchy.get("PropertyVariationSource"))
        if dated:
            # A level of an auto date hierarchy (Year, Month) shows the date column it varies.
            return entity(dated), str(dated.get("Property") or "")
        return entity(expression), str(ref.get("Level") or "")
    return entity(expression), str(ref.get("Property") or "")


_REF_KINDS: Final[tuple[tuple[str, FieldKind], ...]] = (
    ("Column", FieldKind.COLUMN),
    ("Measure", FieldKind.MEASURE),
    ("HierarchyLevel", FieldKind.COLUMN),
)


def walk_fields(
    node: object,
    out: list[FieldTarget],
    aggregation: str | None = None,
) -> None:
    """Collect every column or measure reference in a PBIR expression tree."""
    if isinstance(node, list):
        for item in node:
            walk_fields(item, out, aggregation)
        return
    mapping = as_object(node)
    wrapped = mapping.get("Aggregation")
    if isinstance(wrapped, dict):
        function = wrapped.get("Function")
        name = AGGREGATIONS.get(function) if isinstance(function, int) else None
        walk_fields(wrapped.get("Expression"), out, name)
        return
    for key, kind in _REF_KINDS:
        ref = mapping.get(key)
        if isinstance(ref, dict):
            table, name = _field_target(key, ref)
            if name:
                out.append((table, name, kind, aggregation))
            return
    for value in mapping.values():
        walk_fields(value, out, aggregation)
