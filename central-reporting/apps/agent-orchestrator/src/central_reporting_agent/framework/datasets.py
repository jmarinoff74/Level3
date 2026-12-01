"""The query contract every capability speaks.

Canvas, dashboards, note bindings and (next) alerts ask a domain for data
through one shape — ``QuerySpec`` in, ``ResultSet`` out — so none of them has
to know whether the answer came from warehouse SQL, an MCP tool call, or a
governed connector. ``ResultSet.meta`` carries the source identity behind the
number: traceability is a field on the result, not a promise in a slide.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

AGGREGATES = frozenset({"none", "count", "count_distinct", "sum", "avg", "median", "min", "max", "latest"})
OPERATORS = frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "in", "like", "notnull", "isnull"})
GRAINS = frozenset({"day", "week", "month", "quarter", "year"})


class QuerySpecError(ValueError):
    """A malformed query spec — reported to the agent, never raised at a user."""


@dataclass(frozen=True)
class Measure:
    column: str
    agg: str = "sum"
    label: str | None = None
    filters: tuple[Filter, ...] = ()


@dataclass(frozen=True)
class Filter:
    column: str
    op: str = "eq"
    value: Any = None


@dataclass(frozen=True)
class Join:
    dataset: str
    left_key: str
    right_key: str
    columns: tuple[str, ...]
    kind: str = "left"


@dataclass(frozen=True)
class TimeWindow:
    column: str | None = None
    grain: str | None = None
    start: str | None = None
    end: str | None = None


@dataclass(frozen=True)
class QuerySpec:
    """What to read, in domain-neutral terms. ``dataset`` is a domain-local
    name (a table, a curated pack, an MCP resource) — the domain resolves it."""

    dataset: str
    dimensions: tuple[str, ...] = ()
    measures: tuple[Measure, ...] = ()
    filters: tuple[Filter, ...] = ()
    time: TimeWindow | None = None
    order: tuple[str, ...] = ()
    limit: int = 500
    join: Join | None = None

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> QuerySpec:
        """Parse the agent-authored form, rejecting anything a domain would
        otherwise have to guess about."""
        if not isinstance(raw, Mapping):
            raise QuerySpecError("query must be an object")
        dataset = raw.get("dataset")
        if not isinstance(dataset, str) or not dataset.strip():
            raise QuerySpecError("query.dataset is required")
        limit = raw.get("limit", 500)
        if not isinstance(limit, int) or limit < 1:
            raise QuerySpecError("query.limit must be a positive integer")
        return cls(
            dataset=dataset.strip(),
            dimensions=_strings(raw.get("dimensions"), "dimensions"),
            measures=tuple(_measure(item) for item in _sequence(raw.get("measures"), "measures")),
            filters=tuple(_filter(item) for item in _sequence(raw.get("filters"), "filters")),
            time=_time(raw.get("time")),
            order=_strings(raw.get("order"), "order"),
            limit=min(limit, 5000),
            join=_join(raw.get("join")),
        )


@dataclass(frozen=True)
class Column:
    name: str
    type: str = "string"
    label: str | None = None


@dataclass(frozen=True)
class ResultSet:
    columns: tuple[Column, ...] = ()
    rows: tuple[Mapping[str, Any], ...] = ()
    meta: Mapping[str, Any] = field(default_factory=dict)

    @property
    def column_names(self) -> list[str]:
        return [column.name for column in self.columns]

    @classmethod
    def from_rows(
        cls,
        rows: Sequence[Mapping[str, Any]],
        *,
        columns: Sequence[Column] | None = None,
        meta: Mapping[str, Any] | None = None,
    ) -> ResultSet:
        """Build a result from plain dict rows, inferring columns from the
        first row when a domain has no richer schema to offer."""
        materialized = tuple(rows)
        if columns is None:
            names = list(materialized[0].keys()) if materialized else []
            columns = [Column(name=name, type=_infer_type(materialized, name)) for name in names]
        return cls(columns=tuple(columns), rows=materialized, meta=dict(meta or {}))


@dataclass(frozen=True)
class DatasetInfo:
    """What a domain offers to query, for discovery and prompting."""

    name: str
    label: str = ""
    description: str = ""
    columns: tuple[Column, ...] = ()


@runtime_checkable
class DatasetProvider(Protocol):
    """A domain's answer to "what can I read, and what does this query return".

    ``cache_tables`` names the physical tables a spec reads so the shared
    read-through cache can invalidate correctly; return ``()`` when the domain
    has no invalidation contract and only TTL caching is safe.
    """

    async def list_datasets(self) -> Sequence[DatasetInfo]: ...

    async def query(self, spec: QuerySpec) -> ResultSet: ...

    def cache_tables(self, spec: QuerySpec) -> tuple[str, ...]: ...


def _sequence(value: Any, field_name: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise QuerySpecError(f"query.{field_name} must be a list")
    return list(value)


def _strings(value: Any, field_name: str) -> tuple[str, ...]:
    return tuple(str(item) for item in _sequence(value, field_name) if isinstance(item, str) and item.strip())


def _measure(raw: Any) -> Measure:
    if isinstance(raw, str):
        return Measure(column=raw)
    if not isinstance(raw, Mapping) or not isinstance(raw.get("column"), str):
        raise QuerySpecError("each measure needs a 'column'")
    agg = str(raw.get("agg", "sum")).lower()
    if agg not in AGGREGATES:
        raise QuerySpecError(f"measure.agg must be one of {sorted(AGGREGATES)}")
    if agg == "count_distinct" and raw["column"] == "*":
        raise QuerySpecError("count_distinct needs a column")
    label = raw.get("label")
    return Measure(column=raw["column"], agg=agg, label=label if isinstance(label, str) else None,
                   filters=tuple(_filter(item) for item in _sequence(raw.get("filters"), "measure.filters")))


def _join(raw: Any) -> Join | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise QuerySpecError("query.join must be an object")
    names = [raw.get(k) for k in ("dataset", "left_key", "right_key")]
    if any(not isinstance(n, str) or not n.strip() for n in names):
        raise QuerySpecError("join needs dataset, left_key and right_key")
    columns = _strings(raw.get("columns"), "join.columns")
    if not columns or len(columns) > 20 or len(set(columns)) != len(columns):
        raise QuerySpecError("join needs one to twenty distinct columns")
    kind = raw.get("kind", "left")
    if kind not in ("left", "inner"):
        raise QuerySpecError("join.kind must be left or inner")
    return Join(dataset=names[0], left_key=names[1], right_key=names[2], columns=columns, kind=kind)


def _filter(raw: Any) -> Filter:
    if not isinstance(raw, Mapping) or not isinstance(raw.get("column"), str):
        raise QuerySpecError("each filter needs a 'column'")
    op = str(raw.get("op", "eq")).lower()
    if op not in OPERATORS:
        raise QuerySpecError(f"filter.op must be one of {sorted(OPERATORS)}")
    return Filter(column=raw["column"], op=op, value=raw.get("value"))


def _time(raw: Any) -> TimeWindow | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise QuerySpecError("query.time must be an object")
    grain = raw.get("grain")
    if grain is not None and str(grain).lower() not in GRAINS:
        raise QuerySpecError(f"time.grain must be one of {sorted(GRAINS)}")
    return TimeWindow(
        column=_optional_str(raw.get("column")),
        grain=str(grain).lower() if grain else None,
        start=_optional_str(raw.get("start")),
        end=_optional_str(raw.get("end")),
    )


def _optional_str(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _infer_type(rows: Sequence[Mapping[str, Any]], name: str) -> str:
    for row in rows:
        value = row.get(name)
        if value is None:
            continue
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, (int, float)):
            return "number"
        return "string"
    return "string"
