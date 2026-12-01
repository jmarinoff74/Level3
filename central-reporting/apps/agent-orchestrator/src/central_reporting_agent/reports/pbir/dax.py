"""Find the model tables and columns a DAX expression references."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

# Strings and comments are matched so they can be skipped; the other groups are references.
_TOKEN_RE = re.compile(
    r'(?P<string>"(?:[^"]|"")*")'
    r"|(?P<comment>//[^\n]*|--[^\n]*|/\*.*?\*/)"
    r"|(?P<quoted>'(?:[^']|'')+')"
    r"|(?P<bracket>\[[^\]]*\])"
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_]*)",
    re.DOTALL,
)


def without_comments(expression: str) -> str:
    """Return `expression` with its comments blanked out; strings and names are kept as written."""
    return _TOKEN_RE.sub(lambda m: " " if m.lastgroup == "comment" else m.group(0), expression)


# Entries folded across all measure groups. A model shaped to make every measure reach
# every table and column stops growing here instead of filling the parse slot.
_MAX_RESOLVED_REFERENCES = 2_000_000


@dataclass(frozen=True)
class DaxReferences:
    """References found directly in one expression, before following measures."""

    tables: tuple[str, ...] = ()
    columns: tuple[tuple[str, str], ...] = ()
    measures: tuple[str, ...] = ()


@dataclass
class _Collector:
    tables: dict[str, None] = field(default_factory=dict)
    columns: dict[tuple[str, str], None] = field(default_factory=dict)
    measures: dict[str, None] = field(default_factory=dict)


@dataclass(frozen=True)
class ModelNames:
    """Case-insensitive lookups of the model's tables, columns and measures."""

    tables: Mapping[str, str]
    columns: Mapping[tuple[str, str], str]
    measures: Mapping[str, str]

    @classmethod
    def build(
        cls,
        *,
        tables: Iterable[str],
        columns: Iterable[tuple[str, str]],
        measures: Iterable[str],
    ) -> ModelNames:
        """Index the model names by their lower-cased form, as DAX resolves them."""
        return cls(
            tables={name.lower(): name for name in tables},
            columns={(table.lower(), name.lower()): name for table, name in columns},
            measures={name.lower(): name for name in measures},
        )


def _unquote(token: str) -> str:
    return token[1:-1].replace("''", "'")


def _record_bracket(
    collector: _Collector,
    names: ModelNames,
    table: str | None,
    inner: str,
    own_table: str | None = None,
) -> None:
    key = inner.lower()
    if table is None and own_table is not None:
        column = names.columns.get((own_table.lower(), key))
        if column is not None:
            collector.tables[own_table] = None
            collector.columns[own_table, column] = None
            return
    if table is not None:
        column = names.columns.get((table.lower(), key))
        if column is not None:
            collector.tables[table] = None
            collector.columns[table, column] = None
            return
    measure = names.measures.get(key)
    if measure is not None:
        collector.measures[measure] = None
    elif table is not None:
        collector.tables[table] = None


def _next_is_open_paren(text: str, end: int) -> bool:
    rest = text[end:].lstrip()
    return rest.startswith("(")


def find_references(expression: str, names: ModelNames, *, own_table: str | None = None) -> DaxReferences:
    """Return the model tables, columns and measures an expression names directly.

    `'Table'[Column]` and `Table[Column]` give a column, a bare `[Name]` gives a
    measure when one has that name, and a bare table name (quoted, or unquoted and
    not called as a function) gives a table. In a calculated column, `own_table`, a
    bare `[Name]` is first that table's column.
    """
    collector = _Collector()
    pending: str | None = None
    pending_end = -1
    for match in _TOKEN_RE.finditer(expression):
        kind = match.lastgroup
        token = match.group()
        adjacent = pending is not None and not expression[pending_end : match.start()].strip()
        if kind == "bracket":
            _record_bracket(collector, names, pending if adjacent else None, token[1:-1], own_table)
            pending = None
            continue
        if pending is not None:
            collector.tables[pending] = None
            pending = None
        if kind == "quoted":
            pending = names.tables.get(_unquote(token).lower())
        elif kind == "name" and not _next_is_open_paren(expression, match.end()):
            pending = names.tables.get(token.lower())
        pending_end = match.end()
    if pending is not None:
        collector.tables[pending] = None
    return DaxReferences(
        tables=tuple(collector.tables),
        columns=tuple(collector.columns),
        measures=tuple(collector.measures),
    )


def resolve_measure_tables(
    direct: Mapping[str, DaxReferences],
) -> dict[str, DaxReferences]:
    """Fold in what each referenced measure uses, so `[A] / [B]` reaches A's and B's tables.

    Measures that reach each other form one group, and each group is folded once from the
    groups it references, so a long chain or a dense graph of measures costs linear work.
    Past the reference budget a group keeps only its members' own references.
    """
    groups, group_of = _measure_groups(direct)
    folded: list[_Collector] = []
    spent = 0
    for number, group in enumerate(groups):
        collector = _Collector()
        for name in group:
            collector.tables.update(dict.fromkeys(direct[name].tables))
            collector.columns.update(dict.fromkeys(direct[name].columns))
        referenced = dict.fromkeys(
            group_of[measure] for name in group for measure in direct[name].measures if measure in group_of
        )
        for other in referenced:
            if other != number and spent < _MAX_RESOLVED_REFERENCES:
                collector.tables.update(folded[other].tables)
                collector.columns.update(folded[other].columns)
        spent += len(group) * (len(collector.tables) + len(collector.columns))
        folded.append(collector)
    resolved: dict[str, DaxReferences] = {}
    for name, own in direct.items():
        group_refs = folded[group_of[name]]
        resolved[name] = DaxReferences(
            tables=tuple(dict.fromkeys((*own.tables, *group_refs.tables))),
            columns=tuple(dict.fromkeys((*own.columns, *group_refs.columns))),
            measures=own.measures,
        )
    return resolved


def _measure_groups(
    direct: Mapping[str, DaxReferences],
) -> tuple[list[list[str]], dict[str, int]]:
    """Group measures that reach each other, referenced groups first."""
    finder = _GroupFinder(direct)
    for root in direct:
        if root not in finder.order:
            finder.walk(root)
    return finder.groups, finder.group_of


@dataclass
class _GroupFinder:
    """Tarjan's strongly connected components, iterative so a long chain cannot overflow."""

    direct: Mapping[str, DaxReferences]
    order: dict[str, int] = field(default_factory=dict)
    low: dict[str, int] = field(default_factory=dict)
    stack: list[str] = field(default_factory=list)
    on_stack: set[str] = field(default_factory=set)
    groups: list[list[str]] = field(default_factory=list)
    group_of: dict[str, int] = field(default_factory=dict)

    def walk(self, root: str) -> None:
        work = [(root, self._enter(root))]
        while work:
            name, pending = work[-1]
            child = next((m for m in pending if m in self.direct), None)
            if child is None:
                work.pop()
                if work:
                    parent = work[-1][0]
                    self.low[parent] = min(self.low[parent], self.low[name])
                self._close(name)
            elif child not in self.order:
                work.append((child, self._enter(child)))
            elif child in self.on_stack:
                self.low[name] = min(self.low[name], self.order[child])

    def _enter(self, name: str) -> Iterator[str]:
        self.order[name] = self.low[name] = len(self.order)
        self.stack.append(name)
        self.on_stack.add(name)
        return iter(self.direct[name].measures)

    def _close(self, name: str) -> None:
        if self.low[name] != self.order[name]:
            return
        group: list[str] = []
        member = None
        while member != name:
            member = self.stack.pop()
            self.on_stack.discard(member)
            self.group_of[member] = len(self.groups)
            group.append(member)
        self.groups.append(group)
