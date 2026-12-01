"""Join the PBIR layout and the semantic model into the `parse_report` payload."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from central_reporting_agent.reports.pbir.dax import (
    DaxReferences,
    ModelNames,
    find_references,
    resolve_measure_tables,
)
from central_reporting_agent.reports.pbir.fields import FieldKind
from central_reporting_agent.reports.pbir.layout import (
    FieldRef,
    Page,
    Visual,
    VisualCategory,
    looks_custom,
)
from central_reporting_agent.reports.pbir.sources import (
    CALCULATED,
    INLINE,
    SourceInfo,
    SourceResolver,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from central_reporting_agent.reports.pbir.bookmarks import Bookmark
    from central_reporting_agent.reports.pbir.model import (
        CalculationGroup,
        ModelColumn,
        ModelMeasure,
        ParameterField,
        SemanticModel,
    )

REPORT_FORMAT: Final[str] = "PBIR"
MAX_EXPRESSION_CHARS: Final[int] = 2000
_AUTO_TABLE_RE: Final = re.compile(r"^(LocalDateTable_|DateTableTemplate_)")
_DATA_TYPES: Final[dict[str, str]] = {
    "string": "string",
    "int64": "integer",
    "float64": "number",
    "decimal": "number",
    # The model reader names Analysis Services decimals as pandas does.
    "decimal.decimal": "number",
    "datetime64[ns]": "datetime",
    "bool": "boolean",
    "boolean": "boolean",
}


class TableKind(StrEnum):
    """How a model table gets its rows."""

    TABLE = "TABLE"
    CALCULATED = "CALCULATED"
    INLINE = "INLINE"
    MEASURES_ONLY = "MEASURES_ONLY"
    AUTO_DATE = "AUTO_DATE"
    # Not tables of data: a field parameter switches a visual between fields, and a
    # calculation group changes how measures compute.
    FIELD_PARAMETER = "FIELD_PARAMETER"
    CALCULATION_GROUP = "CALCULATION_GROUP"


@dataclass(frozen=True)
class ReportIdentity:
    """Which upload the report came from."""

    file_name: str
    upload_id: str
    file_id: str


def is_auto_table(name: str) -> bool:
    """Power BI's generated date tables, which no report author made."""
    return bool(_AUTO_TABLE_RE.match(name))


@dataclass(frozen=True)
class ReportExtras:
    """What the report holds besides its pages: filters on every page, bookmarks, visuals."""

    # PBIR, or LEGACY_LAYOUT for a report read from its single legacy layout part.
    report_format: str = REPORT_FORMAT
    filters: Sequence[dict[str, object]] = ()
    bookmarks: Sequence[Bookmark] = ()
    # Custom visual types the report part lists from AppSource, and those it embeds.
    appsource_visuals: Sequence[str] = ()
    embedded_visuals: Sequence[str] = ()


@dataclass
class _TableUsage:
    visual_count: int = 0
    pages: dict[str, None] = field(default_factory=dict)


@dataclass(frozen=True)
class _ModelIndex:
    names: ModelNames
    measures: dict[tuple[str, str], ModelMeasure]
    measures_by_name: dict[str, ModelMeasure]
    references: dict[str, DaxReferences]
    # Each field parameter's fields, by its table's lower-cased name.
    parameters: dict[str, tuple[ParameterField, ...]] = field(default_factory=dict)
    # The data tables each calculation group's items read, by its table's lower-cased name.
    groups: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # The column each hierarchy level shows, by lower-cased table and level name.
    levels: dict[tuple[str, str], str] = field(default_factory=dict)

    @classmethod
    def build(cls, model: SemanticModel) -> _ModelIndex:
        names = ModelNames.build(
            tables=model.tables,
            columns=((column.table, column.name) for column in model.columns),
            measures=(measure.name for measure in model.measures),
        )
        direct = {measure.name: find_references(measure.expression, names) for measure in model.measures}
        references = resolve_measure_tables(direct)
        return cls(
            names=names,
            measures={(m.table.lower(), m.name.lower()): m for m in model.measures},
            measures_by_name={m.name.lower(): m for m in model.measures},
            references=references,
            parameters={table.lower(): fields for table, fields in model.field_parameters.items()},
            groups={group.table.lower(): _item_tables(group, names, references) for group in model.calculation_groups},
            levels={
                (hierarchy.table.lower(), level.name.lower()): level.column
                for hierarchy in reversed(model.hierarchies)
                for level in hierarchy.levels
            },
        )

    def table(self, name: str) -> str | None:
        return self.names.tables.get(name.lower())

    def measure(self, table: str, name: str) -> ModelMeasure | None:
        return self.measures.get((table.lower(), name.lower())) or self.measures_by_name.get(
            name.lower(),
        )

    def tables_behind(self, ref: FieldRef) -> tuple[str, ...]:
        """Return the data tables a field reads: its own, or those its measure's DAX names.

        A field parameter's column reads the tables behind the fields it can switch to, and
        a calculation group's column the tables its items' DAX reads; neither reads its own
        table, which holds no data.
        """
        if ref.kind is FieldKind.COLUMN:
            table = self.table(ref.table)
            if table is None:
                return ()
            if (offered := self.parameters.get(table.lower())) is not None:
                behind = (t for f in offered for t in self.parameter_field(f)[2])
                return tuple(dict.fromkeys(behind))
            if (items_read := self.groups.get(table.lower())) is not None:
                return items_read
            return (table,)
        measure = self.measure(ref.table, ref.name)
        if measure is None:
            return ()
        return self.references[measure.name].tables

    def parameter_field(self, offered: ParameterField) -> tuple[FieldKind | None, str, tuple[str, ...]]:
        """Return a field parameter's field: column or measure, its table, the tables it reads."""
        table = self.table(offered.table) if offered.table else None
        if table and (table.lower(), offered.name.lower()) in self.names.columns:
            return FieldKind.COLUMN, table, (table,)
        measure = self.measure(offered.table, offered.name)
        if measure is not None:
            return FieldKind.MEASURE, measure.table, self.references[measure.name].tables
        return None, table or offered.table, ()

    def resolve(self, expression: str, *, own_table: str | None = None) -> DaxReferences:
        """Return what an expression reads, folding in the measures it calls."""
        found = find_references(expression, self.names, own_table=own_table)
        tables = dict.fromkeys(found.tables)
        columns = dict.fromkeys(found.columns)
        for measure in found.measures:
            if (called := self.references.get(measure)) is not None:
                tables.update(dict.fromkeys(called.tables))
                columns.update(dict.fromkeys(called.columns))
        return DaxReferences(tuple(tables), tuple(columns), found.measures)

    def column(self, table: str, name: str) -> str:
        """Return the column a visual field names: itself, or the column its hierarchy level shows.

        A level is named by its level name, which need not be its column's (`Quarter` may show
        `Quarter txt`); the first hierarchy of the table with that level decides.
        """
        if (table.lower(), name.lower()) in self.names.columns:
            return name
        return self.levels.get((table.lower(), name.lower()), name)

    def named(self, value: object) -> object:
        """Copy a filter or sort payload, each field's table and column named as in the model."""
        if isinstance(value, list | tuple):
            return [self.named(item) for item in value]
        if not isinstance(value, dict):
            return value
        copied = {key: self.named(item) for key, item in value.items()}
        table, name = copied.get("table"), copied.get("name")
        if "kind" in copied and isinstance(table, str):
            copied["table"] = self.table(table) or table
            if copied["kind"] == FieldKind.COLUMN.value and isinstance(name, str):
                copied["name"] = self.column(table, name)
        return copied


def _item_tables(
    group: CalculationGroup, names: ModelNames, references: Mapping[str, DaxReferences]
) -> tuple[str, ...]:
    """Return the data tables a calculation group's items read, through measures too.

    An item's dynamic format string is DAX as well, and can read a table of its own.
    """
    tables: dict[str, None] = {}
    for item in group.items:
        for expression in (item.expression, item.format_string):
            found = find_references(expression, names)
            tables.update(dict.fromkeys(found.tables))
            for measure in found.measures:
                tables.update(dict.fromkeys(references[measure].tables if measure in references else ()))
    return tuple(tables)


def _merged(*found: DaxReferences) -> DaxReferences:
    """Combine what several expressions read, each table and column once, in order."""
    return DaxReferences(
        tables=tuple(dict.fromkeys(table for refs in found for table in refs.tables)),
        columns=tuple(dict.fromkeys(column for refs in found for column in refs.columns)),
        measures=tuple(dict.fromkeys(measure for refs in found for measure in refs.measures)),
    )


def _text(value: str) -> str | None:
    """Return a text property capped like an expression, or None when the model leaves it unset."""
    return value[:MAX_EXPRESSION_CHARS] or None


def _references_payload(references: DaxReferences) -> dict[str, object]:
    return {
        "tables_referenced": list(references.tables),
        "columns_referenced": [{"table": table, "name": column} for table, column in references.columns],
    }


def _visual_payload(visual: Visual, index: _ModelIndex, custom_types: frozenset[str]) -> dict[str, object]:
    fields = []
    for ref in visual.fields:
        payload = ref.to_dict()
        payload["table"] = index.table(ref.table) or ref.table
        if ref.kind is FieldKind.COLUMN:
            payload["name"] = index.column(ref.table, ref.name)
        fields.append(payload)
    return {
        "visual_id": visual.visual_id,
        "type": visual.type,
        "custom": visual.type in custom_types,
        "category": visual.category.value,
        "title": visual.title,
        "title_field": index.named(visual.title_field),
        "position": visual.position.to_dict(),
        "fields": fields,
        "text": visual.text,
        "hidden": visual.hidden,
        "filters": index.named(visual.filters),
        "sort": index.named(visual.sort),
        **({"action": visual.action} if visual.action else {}),
    }


def _page_payload(page: Page, index: _ModelIndex, custom_types: frozenset[str]) -> dict[str, object]:
    return {
        "page_id": page.page_id,
        "name": page.name,
        "ordinal": page.ordinal,
        "type": page.page_type,
        "hidden": page.hidden,
        "drillthrough": page.drillthrough,
        "drillthrough_fields": index.named(page.drillthrough_fields),
        "width": round(page.width),
        "height": round(page.height),
        "visuals": [_visual_payload(visual, index, custom_types) for visual in page.visuals],
        "filters": index.named(page.filters),
    }


def _table_usage(pages: list[Page], index: _ModelIndex) -> dict[str, _TableUsage]:
    usage: dict[str, _TableUsage] = {}
    for page in pages:
        for visual in page.visuals:
            if visual.category is not VisualCategory.DATA:
                continue
            tables = {table for ref in visual.fields for table in index.tables_behind(ref)}
            for table in tables:
                entry = usage.setdefault(table, _TableUsage())
                entry.visual_count += 1
                entry.pages[page.name] = None
    return usage


def _used_columns(pages: list[Page], model: SemanticModel) -> set[tuple[str, str]]:
    used = {
        (ref.table.lower(), ref.name.lower())
        for page in pages
        for visual in page.visuals
        for ref in visual.fields
        if ref.kind is FieldKind.COLUMN
    }
    for relationship in model.relationships:
        used.add((relationship.from_table.lower(), relationship.from_column.lower()))
        used.add((relationship.to_table.lower(), relationship.to_column.lower()))
    return used


def _model_kind(name: str, model: SemanticModel) -> TableKind | None:
    """Return the kind of a table the model itself marks, or None for an ordinary one."""
    if is_auto_table(name):
        return TableKind.AUTO_DATE
    if name in model.field_parameters:
        return TableKind.FIELD_PARAMETER
    if any(group.table == name for group in model.calculation_groups):
        return TableKind.CALCULATION_GROUP
    return None


def _table_kind(
    name: str,
    *,
    model: SemanticModel,
    source: SourceInfo,
    measure_tables: set[str],
    used_columns: set[tuple[str, str]],
) -> TableKind:
    if marked := _model_kind(name, model):
        return marked
    columns = [column for column in model.columns if column.table == name]
    holds_only_measures = name in measure_tables and not any(
        (name.lower(), column.name.lower()) in used_columns for column in columns
    )
    if holds_only_measures and len(columns) <= 1:
        return TableKind.MEASURES_ONLY
    if name in model.calculated_tables:
        return TableKind.CALCULATED
    if source.type == INLINE:
        return TableKind.INLINE
    return TableKind.TABLE


def _tables_payload(
    pages: list[Page],
    model: SemanticModel,
    index: _ModelIndex,
) -> list[dict[str, object]]:
    usage = _table_usage(pages, index)
    used_columns = _used_columns(pages, model)
    measure_tables = {measure.table for measure in model.measures}
    # A calculation group is written in DAX, like a calculated table.
    dax_tables = model.calculated_tables | {group.table for group in model.calculation_groups}
    resolver = SourceResolver(model.queries)
    rows: list[tuple[int, str, dict[str, object]]] = []
    for name in model.tables:
        source = SourceInfo(CALCULATED, "") if name in dax_tables else resolver.resolve(name)
        entry = usage.get(name, _TableUsage())
        details = model.table_details.get(name)
        expression = details.expression if details and name in model.calculated_tables else ""
        payload: dict[str, object] = {
            "name": name,
            "kind": _table_kind(
                name,
                model=model,
                source=source,
                measure_tables=measure_tables,
                used_columns=used_columns,
            ).value,
            "hidden": details.hidden if details else False,
            "description": _text(details.description) if details else None,
            "data_category": _text(details.data_category) if details else None,
            # A calculated table's DAX, and the tables it reads its rows from.
            "expression": _text(expression),
            **_references_payload(index.resolve(expression) if expression else DaxReferences()),
            "columns": [_column_payload(column, index) for column in model.columns if column.table == name],
            "source": source.to_dict(),
            "visual_count": entry.visual_count,
            "pages": list(entry.pages),
        }
        rows.append((-entry.visual_count, name, payload))
    rows.sort(key=lambda row: (row[0], row[1]))
    return [payload for _count, _name, payload in rows]


def _column_payload(column: ModelColumn, index: _ModelIndex) -> dict[str, object]:
    references = index.resolve(column.expression, own_table=column.table) if column.expression else DaxReferences()
    return {
        "name": column.name,
        "data_type": _DATA_TYPES.get(column.data_type.lower(), column.data_type),
        "kind": column.kind,
        "hidden": column.hidden,
        "description": _text(column.description),
        "display_folder": _text(column.display_folder),
        "format_string": _text(column.format_string),
        "data_category": _text(column.data_category),
        "summarize_by": _text(column.summarize_by),
        "sort_by": _text(column.sort_by),
        "source_column": _text(column.source_column),
        "expression": _text(column.expression),
        **_references_payload(references),
    }


def _measures_payload(model: SemanticModel, index: _ModelIndex) -> list[dict[str, object]]:
    payload: list[dict[str, object]] = []
    for measure in model.measures:
        references = index.references[measure.name]
        payload.append(
            {
                "table": measure.table,
                "name": measure.name,
                "expression": measure.expression[:MAX_EXPRESSION_CHARS],
                "hidden": measure.hidden,
                "description": _text(measure.description),
                "display_folder": _text(measure.display_folder),
                "format_string": _text(measure.format_string),
                "format_string_expression": _text(measure.format_string_expression),
                "data_category": _text(measure.data_category),
                **_references_payload(references),
            },
        )
    return payload


def _field_parameters_payload(model: SemanticModel, index: _ModelIndex) -> list[dict[str, object]]:
    payload: list[dict[str, object]] = []
    for table, offered in model.field_parameters.items():
        fields: list[dict[str, object]] = []
        for item in offered:
            kind, owner, _tables = index.parameter_field(item)
            fields.append(
                {
                    "label": item.label,
                    "table": owner,
                    "name": item.name,
                    # Null when the model has no such column or measure any more.
                    "kind": kind.value if kind else None,
                    "ordinal": item.ordinal,
                },
            )
        payload.append({"table": table, "fields": fields})
    return payload


def _calculation_groups_payload(model: SemanticModel, index: _ModelIndex) -> list[dict[str, object]]:
    payload: list[dict[str, object]] = []
    for group in model.calculation_groups:
        items: list[dict[str, object]] = []
        for item in group.items:
            references = _merged(index.resolve(item.expression), index.resolve(item.format_string))
            items.append(
                {
                    "name": item.name,
                    "ordinal": item.ordinal,
                    "expression": item.expression[:MAX_EXPRESSION_CHARS],
                    "format_string_expression": item.format_string[:MAX_EXPRESSION_CHARS] or None,
                    **_references_payload(references),
                },
            )
        payload.append({"table": group.table, "precedence": group.precedence, "items": items})
    return payload


def _relationships_payload(model: SemanticModel) -> list[dict[str, object]]:
    return [
        {
            "from_table": relationship.from_table,
            "from_column": relationship.from_column,
            "to_table": relationship.to_table,
            "to_column": relationship.to_column,
            "active": relationship.active,
            "from_cardinality": relationship.from_cardinality or None,
            "to_cardinality": relationship.to_cardinality or None,
            "cross_filter": relationship.cross_filter or None,
            "security_filter": relationship.security_filter or None,
        }
        for relationship in model.relationships
        if not (is_auto_table(relationship.from_table) or is_auto_table(relationship.to_table))
    ]


def _hierarchies_payload(model: SemanticModel) -> list[dict[str, object]]:
    return [
        {
            "table": hierarchy.table,
            "name": hierarchy.name,
            "hidden": hierarchy.hidden,
            "description": _text(hierarchy.description),
            "display_folder": _text(hierarchy.display_folder),
            "levels": [
                {"name": level.name, "column": level.column, "ordinal": level.ordinal} for level in hierarchy.levels
            ],
        }
        for hierarchy in model.hierarchies
    ]


def _roles_payload(model: SemanticModel, index: _ModelIndex) -> list[dict[str, object]]:
    return [
        {
            "name": role.name,
            "description": _text(role.description),
            "permission": role.permission or None,
            "table_filters": [
                {
                    "table": table_filter.table,
                    "expression": table_filter.expression[:MAX_EXPRESSION_CHARS],
                    # A bare `[column]` in a row filter is the filtered table's.
                    **_references_payload(index.resolve(table_filter.expression, own_table=table_filter.table)),
                }
                for table_filter in role.table_filters
            ],
        }
        for role in model.roles
    ]


def _bookmarks_payload(bookmarks: Sequence[Bookmark], pages: list[Page], index: _ModelIndex) -> list[dict[str, object]]:
    page_names = {page.page_id: page.name for page in pages}
    return [
        {
            "bookmark_id": bookmark.bookmark_id,
            "name": bookmark.name,
            "group": bookmark.group,
            "page_id": bookmark.page_id,
            "page": page_names.get(bookmark.page_id or ""),
            "target_visuals": (list(bookmark.target_visuals) if bookmark.target_visuals is not None else None),
            "hidden_visuals": list(bookmark.hidden_visuals),
            "filters": index.named(bookmark.filters),
            "captures_data": bookmark.captures_data,
            "captures_display": bookmark.captures_display,
            "captures_page": bookmark.captures_page,
        }
        for bookmark in bookmarks
    ]


def _custom_visuals_payload(
    pages: list[Page], appsource: Sequence[str], embedded: Sequence[str]
) -> list[dict[str, object]]:
    """List every custom visual the report lists, embeds or uses, and how many visuals use it."""
    listed = {*appsource, *embedded}
    counts: dict[str, int] = {}
    for page in pages:
        for visual in page.visuals:
            if visual.type in listed or looks_custom(visual.type):
                counts[visual.type] = counts.get(visual.type, 0) + 1
    # Used but neither listed nor embedded: most likely one of the organization's visuals.
    sources = {
        **dict.fromkeys(counts, "UNLISTED"),
        **dict.fromkeys(appsource, "APPSOURCE"),
        **dict.fromkeys(embedded, "EMBEDDED"),
    }
    return [
        {"type": name, "source": source, "visual_count": counts.get(name, 0)}
        for name, source in sorted(sources.items())
    ]


def build_report(
    *,
    identity: ReportIdentity,
    pages: list[Page],
    model: SemanticModel,
    extras: ReportExtras | None = None,
) -> dict[str, object]:
    """Return the `parse_report` payload for a PBIR report and its model."""
    extras = extras or ReportExtras()
    index = _ModelIndex.build(model)
    tables = _tables_payload(pages, model, index)
    relationships = _relationships_payload(model)
    custom_visuals = _custom_visuals_payload(pages, extras.appsource_visuals, extras.embedded_visuals)
    custom_types = frozenset(str(visual["type"]) for visual in custom_visuals)
    visuals = [visual for page in pages for visual in page.visuals]
    fingerprint = {
        "pages": len(pages),
        "visuals": len(visuals),
        "data_visuals": sum(visual.category is VisualCategory.DATA for visual in visuals),
        "model_tables": sum(table["kind"] != TableKind.AUTO_DATE.value for table in tables),
        "relationships": len(relationships),
        "measures": len(model.measures),
    }
    return {
        "supported": True,
        "report": {
            "file_name": identity.file_name,
            "upload_id": identity.upload_id,
            "file_id": identity.file_id,
            "format": extras.report_format,
            "fingerprint": fingerprint,
        },
        "filters": index.named(extras.filters),
        "pages": [_page_payload(page, index, custom_types) for page in pages],
        "tables": tables,
        "measures": _measures_payload(model, index),
        "relationships": relationships,
        "field_parameters": _field_parameters_payload(model, index),
        "calculation_groups": _calculation_groups_payload(model, index),
        "hierarchies": _hierarchies_payload(model),
        "roles": _roles_payload(model, index),
        "bookmarks": _bookmarks_payload(extras.bookmarks, pages, index),
        "custom_visuals": custom_visuals,
    }


def unsupported_report(
    identity: ReportIdentity,
    *,
    reason: str,
    report_format: str,
) -> dict[str, object]:
    """Return the payload for a file the parser cannot read, with every list empty."""
    return {
        "supported": False,
        "reason": reason,
        "report": {
            "file_name": identity.file_name,
            "upload_id": identity.upload_id,
            "file_id": identity.file_id,
            "format": report_format,
            "fingerprint": None,
        },
        "filters": [],
        "pages": [],
        "tables": [],
        "measures": [],
        "relationships": [],
        "field_parameters": [],
        "calculation_groups": [],
        "hierarchies": [],
        "roles": [],
        "bookmarks": [],
        "custom_visuals": [],
    }
