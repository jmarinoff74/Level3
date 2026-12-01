"""The PBIX semantic model: names, types and expressions read from its metadata database."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from .datamodel import (
    DataModelError,
    NoDataModelError,
    open_metadata_database,
    open_model_archive,
)
from .dax import without_comments
from .refresh import saved_refresh_labels

NO_EMBEDDED_MODEL = "NO_EMBEDDED_MODEL"
UNREADABLE_PBIX = "UNREADABLE_PBIX"

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from pathlib import Path


@dataclass(frozen=True)
class ModelColumn:
    """One column of a model table, with its type named as pandas would name it.

    Text properties the model leaves unset, or an older schema lacks, are empty.
    """

    table: str
    name: str
    data_type: str
    # DATA, CALCULATED (a DAX column) or CALCULATED_TABLE (a column of a DAX table).
    kind: str = "DATA"
    # A calculated column's DAX.
    expression: str = ""
    hidden: bool = False
    description: str = ""
    display_folder: str = ""
    format_string: str = ""
    data_category: str = ""
    summarize_by: str = ""
    # The column whose order this one sorts by.
    sort_by: str = ""
    # The query column a data column loads; renaming the model column keeps it.
    source_column: str = ""


@dataclass(frozen=True)
class ModelMeasure:
    """One DAX measure and the table that holds it."""

    table: str
    name: str
    expression: str
    hidden: bool = False
    description: str = ""
    display_folder: str = ""
    format_string: str = ""
    # A dynamic format string's DAX, which replaces `format_string` when set.
    format_string_expression: str = ""
    data_category: str = ""


@dataclass(frozen=True)
class ModelTable:
    """A model table's own properties."""

    name: str
    hidden: bool = False
    description: str = ""
    # `Time` marks the model's date table.
    data_category: str = ""
    # A calculated table's DAX.
    expression: str = ""


@dataclass(frozen=True)
class ModelRelationship:
    """One relationship between two model columns."""

    from_table: str
    from_column: str
    to_table: str
    to_column: str
    active: bool
    # ONE or MANY at each end; empty on a schema that does not record it.
    from_cardinality: str = ""
    to_cardinality: str = ""
    # Which way filters flow: SINGLE, BOTH or AUTOMATIC; row-level security: SINGLE, BOTH or NONE.
    cross_filter: str = ""
    security_filter: str = ""


@dataclass(frozen=True)
class HierarchyLevel:
    """One level of a hierarchy and the column it shows."""

    name: str
    column: str
    ordinal: int


@dataclass(frozen=True)
class ModelHierarchy:
    """A hierarchy an author built on a table, such as year, quarter and month."""

    table: str
    name: str
    hidden: bool = False
    description: str = ""
    display_folder: str = ""
    levels: tuple[HierarchyLevel, ...] = ()


@dataclass(frozen=True)
class TableFilter:
    """The DAX filter a security role puts on one table's rows."""

    table: str
    expression: str


@dataclass(frozen=True)
class SecurityRole:
    """A row-level security role; who belongs to it is set in the service, not the file."""

    name: str
    description: str = ""
    # NONE, READ, READ_REFRESH, REFRESH or ADMINISTRATOR.
    permission: str = ""
    table_filters: tuple[TableFilter, ...] = ()


@dataclass(frozen=True)
class CalculationItem:
    """One item of a calculation group: the DAX that stands in for a measure while it is picked."""

    name: str
    expression: str
    ordinal: int
    # The item's dynamic format string expression, empty when it has none.
    format_string: str = ""


@dataclass(frozen=True)
class CalculationGroup:
    """A table whose items change how measures compute, not a table of data."""

    table: str
    precedence: int
    items: tuple[CalculationItem, ...] = ()


@dataclass(frozen=True)
class ParameterField:
    """One field a field parameter offers: its label and the column or measure NAMEOF names."""

    label: str
    # Empty when NAMEOF names a measure without its table.
    table: str
    name: str
    ordinal: int


@dataclass(frozen=True)
class SemanticModel:
    """What the parser needs from the model."""

    tables: tuple[str, ...]
    columns: tuple[ModelColumn, ...] = ()
    measures: tuple[ModelMeasure, ...] = ()
    relationships: tuple[ModelRelationship, ...] = ()
    calculated_tables: frozenset[str] = frozenset()
    # Loaded tables' M expressions, plus shared queries a table can start from.
    queries: Mapping[str, str] = field(default_factory=dict)
    calculation_groups: tuple[CalculationGroup, ...] = ()
    # Each field parameter table, with the fields a reader can switch between, in order.
    field_parameters: Mapping[str, tuple[ParameterField, ...]] = field(default_factory=dict)
    # Each table's own properties, by its name.
    table_details: Mapping[str, ModelTable] = field(default_factory=dict)
    hierarchies: tuple[ModelHierarchy, ...] = ()
    roles: tuple[SecurityRole, ...] = ()
    snapshot_refresh: Mapping[str, Mapping[str, str]] = field(default_factory=dict)


class ModelUnavailableError(Exception):
    """The PBIX has no model the parser can read; `reason` is the contract code."""

    def __init__(self, reason: str) -> None:
        """Keep the reason code returned to the caller."""
        self.reason = reason
        super().__init__(reason)


class ModelReader(Protocol):
    """Reads the semantic model of a PBIX file on disk."""

    def read(self, path: Path) -> SemanticModel:
        """Return the model; raise ModelUnavailableError when there is none to read."""
        raise NotImplementedError


def _text(value: object) -> str:
    """Coerce a database value to text; a missing value becomes empty text."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return str(value)


def _flag(value: object) -> bool:
    text = _text(value).strip().lower()
    return text not in {"", "0", "false"}


def _names(values: Iterable[object]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_text(value) for value in values if _text(value)))


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    try:
        return int(_text(value))
    except ValueError:
        return 0


def _code(names: Mapping[int, str], value: object) -> str:
    """Name an enum code; an unknown or missing code becomes empty text."""
    return names.get(value, "") if isinstance(value, int) else ""


# Column.Type (Column.BindingType on old schemas) 1, 2 and 4 are data, calculated
# and calculated-table columns; 3, the internal row number, is left out.
# Table.SystemFlags bit 1 marks the engine's internal tables (H$, R$, U$); bit 2
# marks user tables such as a measures table, a calculated or an auto date table.
# Analysis Services data type codes, named as pandas would name them.
_DATA_TYPES: dict[int, str] = {
    2: "string",
    6: "Int64",
    8: "Float64",
    9: "datetime64[ns]",
    10: "decimal.Decimal",
    11: "bool",
    17: "bytes",
}
# Tabular Object Model enum codes, by the metadata column that holds them.
_COLUMN_KINDS: dict[int, str] = {1: "DATA", 2: "CALCULATED", 4: "CALCULATED_TABLE"}
_SUMMARIZE_BY: dict[int, str] = {
    1: "DEFAULT",
    2: "NONE",
    3: "SUM",
    4: "MIN",
    5: "MAX",
    6: "COUNT",
    7: "AVERAGE",
    8: "DISTINCT_COUNT",
}
_CARDINALITIES: dict[int, str] = {1: "ONE", 2: "MANY"}
_CROSS_FILTERS: dict[int, str] = {1: "SINGLE", 2: "BOTH", 3: "AUTOMATIC"}
_SECURITY_FILTERS: dict[int, str] = {1: "SINGLE", 2: "BOTH", 3: "NONE"}
_MODEL_PERMISSIONS: dict[int, str] = {
    1: "NONE",
    2: "READ",
    3: "READ_REFRESH",
    4: "REFRESH",
    5: "ADMINISTRATOR",
}
# Partition.Type: 2 a calculated (DAX) table, 4 a Power Query (M) table.
_CALCULATED_PARTITION = 2
_M_PARTITION = 4
# ExtendedProperty.ObjectType 4 is a column. Power BI marks the column of a field
# parameter with `ParameterMetadata` of kind 2; a what-if parameter has another kind.
_COLUMN_OBJECT = 4
_FIELD_PARAMETER_KIND = 2
# One row of a field parameter's DAX: ("Label", NAMEOF('Table'[Field]), 0, ...). The
# table is optional, since NAMEOF([Measure]) names a measure on its own.
_PARAMETER_ROW = re.compile(
    r'\(\s*"(?P<label>(?:[^"]|"")*)"\s*,\s*NAMEOF\s*\(\s*'
    r"(?:'(?P<quoted>(?:[^']|'')*)'|(?P<bare>[^\s'\[\]()]+))?\s*"
    r"\[(?P<name>(?:[^\]]|\]\])*)\]\s*\)\s*,\s*(?P<ordinal>-?\d+)",
    re.IGNORECASE,
)


def _table(name: str, *columns: str) -> sa.TableClause:
    """Return a metadata table by name with the columns a query reads; nothing is reflected."""
    return sa.table(name, *(sa.column(column) for column in columns))


# The slice of the Analysis Services metadata schema the queries read. Older schemas
# lack some of these columns or tables, so each query checks what exists first.
_TABLE = _table("Table", "ID", "Name", "SystemFlags", "IsHidden", "Description", "DataCategory")
_COLUMN = _table(
    "Column",
    "ID",
    "TableID",
    "ExplicitName",
    "InferredName",
    "ExplicitDataType",
    "InferredDataType",
    "Type",
    "BindingType",
    "ColumnStorageID",
    "Expression",
    "IsHidden",
    "Description",
    "DisplayFolder",
    "FormatString",
    "DataCategory",
    "SummarizeBy",
    "SortByColumnID",
    "SourceColumn",
)
_COLUMN_STORAGE = _table("ColumnStorage", "ID", "StoragePosition")
_HIERARCHY = _table("AttributeHierarchy", "ColumnID", "AttributeHierarchyStorageID")
_HIERARCHY_STORAGE = _table("AttributeHierarchyStorage", "ID")
_COLUMN_PARTITION_STORAGE = _table("ColumnPartitionStorage", "ColumnStorageID", "StorageFileID", "PartitionStorageID")
_STORAGE_FILE = _table("StorageFile", "ID")
_PARTITION_STORAGE = _table("PartitionStorage", "ID", "StoragePosition")
_PARTITION = _table("Partition", "TableID", "Type", "QueryDefinition")
_EXPRESSION = _table("Expression", "Name", "Expression")
_MEASURE = _table(
    "Measure",
    "TableID",
    "Name",
    "Expression",
    "IsHidden",
    "Description",
    "DisplayFolder",
    "FormatString",
    "FormatStringDefinitionID",
    "DataCategory",
)
# Older schemas name the endpoints FromEndTableID, FromEndColumnID and so on.
_RELATIONSHIP = _table(
    "Relationship",
    "IsActive",
    "FromTableID",
    "FromColumnID",
    "ToTableID",
    "ToColumnID",
    "FromEndTableID",
    "FromEndColumnID",
    "ToEndTableID",
    "ToEndColumnID",
    "FromCardinality",
    "ToCardinality",
    "CrossFilteringBehavior",
    "SecurityFilteringBehavior",
)
_USER_HIERARCHY = _table("Hierarchy", "ID", "TableID", "Name", "IsHidden", "Description", "DisplayFolder")
_LEVEL = _table("Level", "HierarchyID", "Ordinal", "Name", "ColumnID")
_ROLE = _table("Role", "ID", "Name", "Description", "ModelPermission")
_TABLE_PERMISSION = _table("TablePermission", "RoleID", "TableID", "FilterExpression")
_CALCULATION_GROUP = _table("CalculationGroup", "ID", "TableID", "Precedence")
_CALCULATION_ITEM = _table(
    "CalculationItem",
    "CalculationGroupID",
    "FormatStringDefinitionID",
    "Name",
    "Expression",
    "Ordinal",
)
# Schemas before dynamic format strings have no FormatStringDefinition table.
_FORMAT_STRING = _table("FormatStringDefinition", "ID", "Expression")
_EXTENDED_PROPERTY = _table("ExtendedProperty", "ObjectID", "ObjectType", "Name", "Value")
# Column.Type kinds the parser lists: data, calculated and calculated-table columns.
_LISTED_COLUMN_KINDS = (1, 2, 4)
_SYSTEM_TABLE_FLAG = 1

# Power BI's auto date tables, one per date column: their relationships are noise
# (195 in one sample report), so they are left out.
_AUTO_DATE_PREFIXES = ("LocalDateTable_", "DateTableTemplate_")
# Rows one metadata query may return; real reports stay near 3,000.
_MAX_QUERY_ROWS = 200_000


class _Queries:
    """The handful of metadata queries the parser needs, tolerant of older schemas."""

    def __init__(self, connection: sa.Connection) -> None:
        self._db = connection
        self._inspector = sa.inspect(connection)
        self._columns: dict[str, set[str]] = {}

    def _has(self, table: str, column: str) -> bool:
        if table not in self._columns:
            self._columns[table] = (
                {str(found["name"]) for found in self._inspector.get_columns(table)}
                if self._inspector.has_table(table)
                else set()
            )
        return column in self._columns[table]

    def _maybe(self, table: str, *columns: sa.ColumnClause[Any]) -> list[sa.Label[Any]]:
        """Return each column labelled by its name, or a NULL where the schema lacks it."""
        return [(column if self._has(table, column.name) else sa.null()).label(column.name) for column in columns]

    @staticmethod
    def _capped[T](rows: Sequence[T]) -> list[T]:
        if len(rows) > _MAX_QUERY_ROWS:
            message = "the model's metadata has more rows than any Power BI report writes"
            raise DataModelError(message)
        return list(rows)

    def _rows(self, statement: sa.Select[Any]) -> list[tuple[object, ...]]:
        # The joins' row counts come from the uploaded file: stop one row past the cap
        # instead of materialising every row first.
        rows = self._capped(self._db.execute(statement).fetchmany(_MAX_QUERY_ROWS + 1))
        return [tuple(row) for row in rows]

    def _records(self, statement: sa.Select[Any]) -> list[sa.RowMapping]:
        """Return rows as `_rows` does, each keyed by its column labels."""
        return self._capped(self._db.execute(statement).mappings().fetchmany(_MAX_QUERY_ROWS + 1))

    def tables(self) -> list[ModelTable]:
        t = _TABLE.c
        statement = sa.select(
            t.Name.label("name"), *self._maybe("Table", t.IsHidden, t.Description, t.DataCategory)
        ).where(t.SystemFlags.bitwise_and(_SYSTEM_TABLE_FLAG) == 0)
        return [
            ModelTable(
                name=_text(row["name"]),
                hidden=_flag(row["IsHidden"]),
                description=_text(row["Description"]),
                data_category=_text(row["DataCategory"]),
            )
            for row in self._records(statement)
        ]

    def columns(self) -> list[ModelColumn]:
        c, t = _COLUMN.c, _TABLE.c
        kind = c.Type if self._has("Column", "Type") else c.BindingType
        # Automatic (1) takes the type Power BI inferred, where the schema records it.
        data_type = (
            sa.case((c.ExplicitDataType == 1, c.InferredDataType), else_=c.ExplicitDataType)
            if self._has("Column", "InferredDataType")
            else c.ExplicitDataType
        )
        sorts = self._has("Column", "SortByColumnID")
        sort = _COLUMN.alias("sort_by_column")
        sort_name = sa.func.coalesce(sort.c.ExplicitName, sort.c.InferredName) if sorts else sa.null()
        statement = (
            sa.select(
                t.Name.label("table"),
                sa.func.coalesce(c.ExplicitName, c.InferredName).label("name"),
                data_type.label("data_type"),
                kind.label("kind"),
                *self._maybe(
                    "Column",
                    c.Expression,
                    c.IsHidden,
                    c.Description,
                    c.DisplayFolder,
                    c.FormatString,
                    c.DataCategory,
                    c.SummarizeBy,
                    c.SourceColumn,
                ),
                sort_name.label("sort_by"),
            )
            .select_from(_COLUMN)
            .join(_TABLE, c.TableID == t.ID)
            .join(_COLUMN_STORAGE, c.ColumnStorageID == _COLUMN_STORAGE.c.ID)
            .join(_HIERARCHY, _HIERARCHY.c.ColumnID == c.ID)
            .join(
                _HIERARCHY_STORAGE,
                _HIERARCHY.c.AttributeHierarchyStorageID == _HIERARCHY_STORAGE.c.ID,
            )
            .join(
                _COLUMN_PARTITION_STORAGE,
                _COLUMN_PARTITION_STORAGE.c.ColumnStorageID == _COLUMN_STORAGE.c.ID,
            )
            .join(_STORAGE_FILE, _COLUMN_PARTITION_STORAGE.c.StorageFileID == _STORAGE_FILE.c.ID)
            .join(
                _PARTITION_STORAGE,
                _COLUMN_PARTITION_STORAGE.c.PartitionStorageID == _PARTITION_STORAGE.c.ID,
            )
            .where(
                kind.in_(_LISTED_COLUMN_KINDS),
                t.SystemFlags.bitwise_and(_SYSTEM_TABLE_FLAG) == 0,
            )
            .order_by(t.Name, _COLUMN_STORAGE.c.StoragePosition, _PARTITION_STORAGE.c.StoragePosition)
        )
        if sorts:
            statement = statement.outerjoin(sort, c.SortByColumnID == sort.c.ID)
        # One row per column and partition, in storage order; the first row of
        # each column is kept, the way Power BI lists them.
        seen: dict[tuple[str, str], ModelColumn] = {}
        for row in self._records(statement):
            key = (_text(row["table"]), _text(row["name"]))
            if key in seen:
                continue
            code = row["data_type"]
            column_kind = _code(_COLUMN_KINDS, row["kind"]) or "DATA"
            seen[key] = ModelColumn(
                table=key[0],
                name=key[1],
                data_type=_DATA_TYPES.get(code, "object") if isinstance(code, int) else "object",
                kind=column_kind,
                expression=_text(row["Expression"]) if column_kind == "CALCULATED" else "",
                hidden=_flag(row["IsHidden"]),
                description=_text(row["Description"]),
                display_folder=_text(row["DisplayFolder"]),
                format_string=_text(row["FormatString"]),
                data_category=_text(row["DataCategory"]),
                summarize_by=_code(_SUMMARIZE_BY, row["SummarizeBy"]),
                sort_by=_text(row["sort_by"]),
                source_column=_text(row["SourceColumn"]) if column_kind == "DATA" else "",
            )
        return list(seen.values())

    def partitions(self, partition_type: int) -> list[tuple[str, str]]:
        if not self._has("Partition", "Type"):
            return []
        p = _PARTITION.c
        statement = (
            sa.select(_TABLE.c.Name, p.QueryDefinition)
            .select_from(_PARTITION)
            .join(_TABLE, p.TableID == _TABLE.c.ID)
            .where(p.Type == partition_type)
        )
        return [(_text(table), _text(expression)) for table, expression in self._rows(statement)]

    def expressions(self) -> list[tuple[str, str]]:
        statement = sa.select(_EXPRESSION.c.Name, _EXPRESSION.c.Expression)
        return [(_text(name), _text(expr)) for name, expr in self._rows(statement)]

    def measures(self) -> list[ModelMeasure]:
        m = _MEASURE.c
        dynamic = self._has("Measure", "FormatStringDefinitionID") and self._has("FormatStringDefinition", "Expression")
        statement = (
            sa.select(
                _TABLE.c.Name.label("table"),
                m.Name.label("name"),
                m.Expression.label("expression"),
                *self._maybe(
                    "Measure",
                    m.IsHidden,
                    m.Description,
                    m.DisplayFolder,
                    m.FormatString,
                    m.DataCategory,
                ),
                (_FORMAT_STRING.c.Expression if dynamic else sa.null()).label("dynamic_format"),
            )
            .select_from(_MEASURE)
            .join(_TABLE, m.TableID == _TABLE.c.ID)
        )
        if dynamic:
            statement = statement.outerjoin(_FORMAT_STRING, m.FormatStringDefinitionID == _FORMAT_STRING.c.ID)
        return [
            ModelMeasure(
                table=_text(row["table"]),
                name=_text(row["name"]),
                expression=_text(row["expression"]),
                hidden=_flag(row["IsHidden"]),
                description=_text(row["Description"]),
                display_folder=_text(row["DisplayFolder"]),
                format_string=_text(row["FormatString"]),
                format_string_expression=_text(row["dynamic_format"]),
                data_category=_text(row["DataCategory"]),
            )
            for row in self._records(statement)
        ]

    def calculation_groups(self) -> list[CalculationGroup]:
        if not self._has("CalculationGroup", "TableID"):
            return []
        cg, ci = _CALCULATION_GROUP.c, _CALCULATION_ITEM.c
        with_format = self._has("FormatStringDefinition", "Expression")
        statement = (
            sa.select(
                _TABLE.c.Name,
                cg.Precedence,
                ci.Name,
                ci.Expression,
                ci.Ordinal,
                _FORMAT_STRING.c.Expression if with_format else sa.null(),
            )
            .select_from(_CALCULATION_GROUP)
            .join(_TABLE, cg.TableID == _TABLE.c.ID)
            .outerjoin(_CALCULATION_ITEM, ci.CalculationGroupID == cg.ID)
        )
        if with_format:
            statement = statement.outerjoin(_FORMAT_STRING, ci.FormatStringDefinitionID == _FORMAT_STRING.c.ID)
        statement = statement.order_by(_TABLE.c.Name, ci.Ordinal, ci.Name)
        groups: dict[str, CalculationGroup] = {}
        for table, precedence, name, expression, ordinal, format_string in self._rows(statement):
            key = _text(table)
            group = groups.setdefault(key, CalculationGroup(key, _int(precedence)))
            if _text(name):
                item = CalculationItem(
                    name=_text(name),
                    expression=_text(expression),
                    ordinal=_int(ordinal),
                    format_string=_text(format_string),
                )
                groups[key] = CalculationGroup(key, group.precedence, (*group.items, item))
        return list(groups.values())

    def field_parameter_tables(self) -> set[str]:
        if not self._has("ExtendedProperty", "ObjectType"):
            return set()
        ep = _EXTENDED_PROPERTY.c
        statement = (
            sa.select(_TABLE.c.Name, ep.Value)
            .select_from(_EXTENDED_PROPERTY)
            .join(_COLUMN, ep.ObjectID == _COLUMN.c.ID)
            .join(_TABLE, _COLUMN.c.TableID == _TABLE.c.ID)
            .where(ep.ObjectType == _COLUMN_OBJECT, ep.Name == "ParameterMetadata")
        )
        tables: set[str] = set()
        for table, value in self._rows(statement):
            try:
                metadata = json.loads(_text(value))
            except ValueError:
                continue
            if isinstance(metadata, dict) and metadata.get("kind") == _FIELD_PARAMETER_KIND:
                tables.add(_text(table))
        return tables

    def relationships(self) -> list[ModelRelationship]:
        r = _RELATIONSHIP.c
        ends = (
            (r.FromTableID, r.FromColumnID, r.ToTableID, r.ToColumnID)
            if self._has("Relationship", "FromColumnID")
            else (r.FromEndTableID, r.FromEndColumnID, r.ToEndTableID, r.ToEndColumnID)
        )
        from_table_id, from_column_id, to_table_id, to_column_id = ends
        ft, tt = _TABLE.alias("ft"), _TABLE.alias("tt")
        fc, tc = _COLUMN.alias("fc"), _COLUMN.alias("tc")
        statement = (
            sa.select(
                ft.c.Name.label("from_table"),
                sa.func.coalesce(fc.c.ExplicitName, fc.c.InferredName).label("from_column"),
                tt.c.Name.label("to_table"),
                sa.func.coalesce(tc.c.ExplicitName, tc.c.InferredName).label("to_column"),
                r.IsActive.label("active"),
                *self._maybe(
                    "Relationship",
                    r.FromCardinality,
                    r.ToCardinality,
                    r.CrossFilteringBehavior,
                    r.SecurityFilteringBehavior,
                ),
            )
            .select_from(_RELATIONSHIP)
            .outerjoin(ft, from_table_id == ft.c.ID)
            .outerjoin(fc, from_column_id == fc.c.ID)
            .outerjoin(tt, to_table_id == tt.c.ID)
            .outerjoin(tc, to_column_id == tc.c.ID)
            .where(
                ft.c.SystemFlags.bitwise_and(_SYSTEM_TABLE_FLAG) == 0,
                tt.c.SystemFlags.bitwise_and(_SYSTEM_TABLE_FLAG) == 0,
            )
        )
        return [
            ModelRelationship(
                from_table=_text(row["from_table"]),
                from_column=_text(row["from_column"]),
                to_table=_text(row["to_table"]),
                to_column=_text(row["to_column"]),
                active=_flag(row["active"]),
                from_cardinality=_code(_CARDINALITIES, row["FromCardinality"]),
                to_cardinality=_code(_CARDINALITIES, row["ToCardinality"]),
                cross_filter=_code(_CROSS_FILTERS, row["CrossFilteringBehavior"]),
                security_filter=_code(_SECURITY_FILTERS, row["SecurityFilteringBehavior"]),
            )
            for row in self._records(statement)
            if not _text(row["from_table"]).startswith(_AUTO_DATE_PREFIXES)
            and not _text(row["to_table"]).startswith(_AUTO_DATE_PREFIXES)
        ]

    def hierarchies(self) -> list[ModelHierarchy]:
        if not (self._has("Hierarchy", "TableID") and self._has("Level", "HierarchyID")):
            return []
        h, level, c = _USER_HIERARCHY.c, _LEVEL.c, _COLUMN.c
        statement = (
            sa.select(
                _TABLE.c.Name.label("table"),
                h.ID.label("id"),
                h.Name.label("name"),
                *self._maybe("Hierarchy", h.IsHidden, h.Description, h.DisplayFolder),
                level.Name.label("level"),
                level.Ordinal.label("ordinal"),
                sa.func.coalesce(c.ExplicitName, c.InferredName).label("column"),
            )
            .select_from(_USER_HIERARCHY)
            .join(_TABLE, h.TableID == _TABLE.c.ID)
            .outerjoin(_LEVEL, level.HierarchyID == h.ID)
            .outerjoin(_COLUMN, level.ColumnID == c.ID)
            .where(_TABLE.c.SystemFlags.bitwise_and(_SYSTEM_TABLE_FLAG) == 0)
            .order_by(_TABLE.c.Name, h.Name, level.Ordinal)
        )
        heads: dict[object, ModelHierarchy] = {}
        levels: dict[object, list[HierarchyLevel]] = {}
        for row in self._records(statement):
            # Each auto date table carries its own Date Hierarchy: noise, like its relationships.
            if _text(row["table"]).startswith(_AUTO_DATE_PREFIXES):
                continue
            key = row["id"]
            if key not in heads:
                heads[key] = ModelHierarchy(
                    table=_text(row["table"]),
                    name=_text(row["name"]),
                    hidden=_flag(row["IsHidden"]),
                    description=_text(row["Description"]),
                    display_folder=_text(row["DisplayFolder"]),
                )
                levels[key] = []
            if _text(row["level"]):
                levels[key].append(HierarchyLevel(_text(row["level"]), _text(row["column"]), _int(row["ordinal"])))
        return [replace(head, levels=tuple(levels[key])) for key, head in heads.items()]

    def roles(self) -> list[SecurityRole]:
        if not self._has("Role", "Name"):
            return []
        r, p = _ROLE.c, _TABLE_PERMISSION.c
        filters = self._has("TablePermission", "FilterExpression")
        statement = sa.select(
            r.ID.label("id"),
            r.Name.label("name"),
            *self._maybe("Role", r.Description, r.ModelPermission),
            (_TABLE.c.Name if filters else sa.null()).label("table"),
            (p.FilterExpression if filters else sa.null()).label("filter"),
        ).select_from(_ROLE)
        if filters:
            statement = (
                statement.outerjoin(_TABLE_PERMISSION, p.RoleID == r.ID)
                .outerjoin(_TABLE, p.TableID == _TABLE.c.ID)
                .order_by(r.Name, _TABLE.c.Name)
            )
        heads: dict[object, SecurityRole] = {}
        table_filters: dict[object, list[TableFilter]] = {}
        for row in self._records(statement):
            key = row["id"]
            if key not in heads:
                heads[key] = SecurityRole(
                    name=_text(row["name"]),
                    description=_text(row["Description"]),
                    permission=_code(_MODEL_PERMISSIONS, row["ModelPermission"]),
                )
                table_filters[key] = []
            # A permission without a filter only sets object-level security, which is not read.
            if _text(row["table"]) and _text(row["filter"]).strip():
                table_filters[key].append(TableFilter(_text(row["table"]), _text(row["filter"])))
        return [replace(head, table_filters=tuple(table_filters[key])) for key, head in heads.items()]


def parameter_fields(expression: str) -> tuple[ParameterField, ...]:
    """Return the fields a field parameter's DAX table constructor lists, in its order.

    A row commented out (`//`, `--` or `/* */`) is not a field the parameter offers.
    """
    fields = [
        ParameterField(
            label=row["label"].replace('""', '"'),
            table=(row["quoted"] or "").replace("''", "'") or (row["bare"] or ""),
            name=row["name"].replace("]]", "]"),
            # Bounded: an ordinal past Python's digit limit reads as 0 instead of raising.
            ordinal=_int(row["ordinal"]),
        )
        for row in _PARAMETER_ROW.finditer(without_comments(expression))
    ]
    return tuple(sorted(fields, key=lambda f: f.ordinal))


def read_model(connection: sqlite3.Connection) -> SemanticModel:
    """Read the parser's model from an open metadata database."""
    # The database is already open, read-only and defensive: SQLAlchemy reuses that
    # one connection rather than opening its own.
    engine = sa.create_engine("sqlite://", creator=lambda: connection, poolclass=sa.StaticPool)
    with engine.connect() as db:
        queries = _Queries(db)
        columns = queries.columns()
        measures = queries.measures()
        calculated_partitions = queries.partitions(_CALCULATED_PARTITION)
        calculated = [table for table, _ in calculated_partitions]
        groups = queries.calculation_groups()
        parameter_tables = queries.field_parameter_tables()
        parameters = {
            table: parameter_fields(expression)
            for table, expression in calculated_partitions
            if table in parameter_tables
        }
        named = dict(queries.expressions())
        named.update(dict(queries.partitions(_M_PARTITION)))
        details = {table.name: table for table in queries.tables()}
        for table, expression in calculated_partitions:
            if table in details:
                details[table] = replace(details[table], expression=expression)
        # Tables in the order their columns are stored, then any that own measures or
        # are calculated but store no column, such as a table that holds only measures.
        tables = _names(
            [
                *(column.table for column in columns),
                *(measure.table for measure in measures),
                *calculated,
                *(group.table for group in groups),
            ]
        )
        return SemanticModel(
            tables=tables,
            columns=tuple(columns),
            measures=tuple(measures),
            relationships=tuple(queries.relationships()),
            calculated_tables=frozenset(calculated),
            queries=named,
            calculation_groups=tuple(groups),
            field_parameters=parameters,
            table_details=details,
            hierarchies=tuple(queries.hierarchies()),
            roles=tuple(queries.roles()),
        )


class MetadataModelReader:
    """Reads the model's metadata database; blocking, so call it off the event loop."""

    def __init__(self, *, max_model_bytes: int) -> None:
        """Keep the cap on the decompressed model's size."""
        self._max_model_bytes = max_model_bytes

    def read(self, path: Path) -> SemanticModel:
        """Return the model of the PBIX at `path`."""
        try:
            with (
                open_model_archive(path, max_model_bytes=self._max_model_bytes) as archive,
                open_metadata_database(archive.metadata()) as connection,
            ):
                model = read_model(connection)
                return replace(model, snapshot_refresh=saved_refresh_labels(connection, archive, model.queries))
        except NoDataModelError as exc:
            raise ModelUnavailableError(NO_EMBEDDED_MODEL) from exc
        except (DataModelError, sqlite3.Error, SQLAlchemyError) as exc:
            raise ModelUnavailableError(UNREADABLE_PBIX) from exc
