"""Read a Power BI measure's DAX into the query the report service can run.

Covers the shapes report measures mostly have, and says when it approximates:

- ``SUM('T'[c])``, ``AVERAGE``, ``MIN``, ``MAX``, ``COUNT``, ``COUNTA``,
  ``COUNTROWS(T)``; ``DISTINCTCOUNT`` uses a distinct count and remains approximate
  because SQL and DAX can differ in their treatment of blank values.
- ``[Other measure]`` follows the reference.
- ``DIVIDE(a, b)`` and ``a / b`` of two readable parts become a ratio.
- ``CALCULATE(x, T[c] = "v", T[c] IN {"a", "b"}, ...)`` keeps the simple
  equality and IN filters; unsupported filter arguments leave it unresolved.

Anything else (iterators, time intelligence, variables) is not read, and the
BYOP assistant asks the user which column and aggregation to use instead. The
orchestrator's BYOP planner did the same with its first-aggregate rule; this
reads a little more of the expression.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_AGGREGATES = {
    "SUM": "sum",
    "AVERAGE": "avg",
    "MIN": "min",
    "MAX": "max",
    "COUNT": "count",
    "COUNTA": "count",
    "COUNTX": None,
    "DISTINCTCOUNT": "count_distinct",
}
_COMMENT = re.compile(r"//[^\n]*|--[^\n]*|/\*.*?\*/", re.S)
_COLUMN_REF = r"(?:'(?P<qt>(?:[^']|'')+)'|(?P<t>[A-Za-z_][\w ]*?))?\s*\[(?P<c>[^\]]+)\]"
_MAX_DEPTH = 6
_LEADING_COMMENTS = re.compile(r"\A(?:\s+|//[^\n]*(?:\n|$)|--[^\n]*(?:\n|$)|/\*.*?\*/)*", re.S)


def literal_text(expression: str) -> str | None:
    """Return only a complete DAX string literal, including escaped double quotes."""
    clean = _LEADING_COMMENTS.sub("", expression).strip()
    match = re.fullmatch(r'"((?:[^"]|"")*)"', clean)
    return match[1].replace('""', '"') if match else None


def _split_args(body: str) -> list[str]:
    """Top-level comma split, ignoring commas inside brackets, braces, parentheses and strings."""
    args, depth, current, quote = [], 0, [], ""
    for ch in body:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            args.append("".join(current).strip())
            current = []
            continue
        current.append(ch)
    if current:
        args.append("".join(current).strip())
    return args


def _call(expr: str) -> tuple[str, str] | None:
    """``FN( ... )`` spanning the whole expression, as (FN, body)."""
    match = re.match(r"^([A-Za-z]+)\s*\((.*)\)$", expr, re.S)
    if not match:
        return None
    depth = 0
    for index, ch in enumerate(expr):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0 and index != len(expr) - 1:
                return None
    return match.group(1).upper(), match.group(2)


def _column(text: str) -> tuple[str | None, str] | None:
    match = re.fullmatch(_COLUMN_REF, text.strip())
    if not match:
        return None
    table = match.group("qt") or match.group("t")
    return (table.replace("''", "'").strip() if table else None), match.group("c").strip()


def _filter(text: str) -> dict[str, Any] | None:
    equal = re.fullmatch(
        _COLUMN_REF + r"\s*=\s*(?P<v>\"(?:[^\"]|\"\")*\"|-?\d+(?:\.\d+)?|TRUE\(\)|FALSE\(\))", text.strip(), re.S
    )
    if equal:
        table = equal.group("qt") or equal.group("t")
        raw = equal.group("v")
        value: Any = (
            raw[1:-1].replace('""', '"')
            if raw.startswith('"')
            else (
                True
                if raw.upper() == "TRUE()"
                else False
                if raw.upper() == "FALSE()"
                else float(raw)
                if "." in raw
                else int(raw)
            )
        )
        return {
            "table": table.strip() if table else None,
            "column": equal.group("c").strip(),
            "op": "eq",
            "value": value,
        }
    within = re.fullmatch(_COLUMN_REF + r"\s+IN\s*\{(?P<vs>[^}]*)\}", text.strip(), re.S | re.I)
    if within:
        table = within.group("qt") or within.group("t")
        values: list[Any] = []
        for raw in _split_args(within.group("vs")):
            raw = raw.strip()
            if re.fullmatch(r'"(?:[^"]|"")*"', raw):
                values.append(raw[1:-1].replace('""', '"'))
            elif re.fullmatch(r'-?\d+(?:\.\d+)?', raw):
                values.append(float(raw) if "." in raw else int(raw))
            elif raw.upper() in ("TRUE()", "FALSE()"):
                values.append(raw.upper() == "TRUE()")
            else:
                return None  # expressions and BLANK need DAX semantics, not a guessed literal
        if not values:
            return None
        return {
            "table": table.strip() if table else None,
            "column": within.group("c").strip(),
            "op": "in",
            "value": values,
        }
    return None


def read(name: str, measures: Mapping[str, Mapping[str, Any]], depth: int = 0) -> dict[str, Any] | None:
    """The measure as ``{kind: simple|ratio, ...}`` over Power BI tables and columns, or None."""
    measure = measures.get(name)
    if measure is None or depth > _MAX_DEPTH:
        return None
    return _expr(_COMMENT.sub(" ", str(measure.get("expression") or "")).strip(), measure, measures, depth)


def _expr(
    expr: str, measure: Mapping[str, Any], measures: Mapping[str, Mapping[str, Any]], depth: int
) -> dict[str, Any] | None:
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")") and _call("X" + expr):
        expr = expr[1:-1].strip()
    if re.fullmatch(r"\[[^\]]+\]", expr):
        return read(expr[1:-1], measures, depth + 1)
    call = _call(expr)
    if call is None:
        parts = _split_division(expr)
        if parts:
            return _ratio(parts[0], parts[1], measure, measures, depth)
        return None
    function, body = call
    args = _split_args(body)
    if function == "DIVIDE" and len(args) == 2:
        return _ratio(args[0], args[1], measure, measures, depth)
    if function == "CALCULATE" and args:
        inner = _expr(args[0], measure, measures, depth + 1)
        if inner is None or inner["kind"] != "simple":
            return None
        filters, approximate = list(inner.get("filters", [])), inner.get("approximate", False)
        for arg in args[1:]:
            parsed = _filter(arg)
            if parsed is None:
                return None
            else:
                filters.append({**parsed, "table": parsed["table"] or inner.get("table")})
        return {**inner, "filters": filters, "approximate": approximate}
    if function == "COUNTROWS" and len(args) == 1:
        # Only a plain table: COUNTROWS(FILTER(...)) and other table expressions are not read.
        named = re.fullmatch(r"'((?:[^']|'')+)'|([A-Za-z_][\w ]*)", args[0].strip())
        if not named:
            return None
        table = (named.group(1) or named.group(2)).replace("''", "'").strip()
        return {"kind": "simple", "table": table, "column": None, "agg": "count", "approximate": False}
    if function in _AGGREGATES and len(args) == 1 and _AGGREGATES[function]:
        ref = _column(args[0])
        if ref is None:
            return None
        table = ref[0] or str(measure.get("table") or "")
        return {
            "kind": "simple",
            "table": table,
            "column": ref[1],
            "agg": _AGGREGATES[function],
            "approximate": function == "DISTINCTCOUNT",
        }
    return None


def _split_division(expr: str) -> tuple[str, str] | None:
    depth = 0
    for index, ch in enumerate(expr):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "/" and depth == 0:
            return expr[:index].strip(), expr[index + 1 :].strip()
    return None


def _ratio(
    left: str, right: str, measure: Mapping[str, Any], measures: Mapping[str, Mapping[str, Any]], depth: int
) -> dict[str, Any] | None:
    top = _expr(left, measure, measures, depth + 1)
    bottom = _expr(right, measure, measures, depth + 1)
    if not top or not bottom or top["kind"] != "simple" or bottom["kind"] != "simple":
        return None
    return {
        "kind": "ratio",
        "numerator": top,
        "denominator": bottom,
        "approximate": bool(top.get("approximate") or bottom.get("approximate")),
    }


def referenced_columns(spec: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """The (table, column) pairs a read measure needs mapped."""
    if not spec:
        return []
    if spec["kind"] == "ratio":
        return referenced_columns(spec["numerator"]) + referenced_columns(spec["denominator"])
    out = [(spec["table"], spec["column"])] if spec.get("column") else []
    return out + [(f["table"], f["column"]) for f in spec.get("filters", []) if f.get("table")]


def referenced_tables(spec: Mapping[str, Any] | None) -> set[str]:
    """Every table a read measure counts or aggregates over."""
    if not spec:
        return set()
    if spec["kind"] == "ratio":
        return referenced_tables(spec["numerator"]) | referenced_tables(spec["denominator"])
    return {spec["table"]} if spec.get("table") else set()
