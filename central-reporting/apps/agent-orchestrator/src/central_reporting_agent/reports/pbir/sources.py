"""Classify a Power Query (M) expression by the data source it reads."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final
from urllib.parse import unquote

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

DATABRICKS: Final[str] = "Databricks (database)"
SQL_SERVER: Final[str] = "SQL Server database"
EXCEL_SHAREPOINT: Final[str] = "Excel on SharePoint"
SHAREPOINT_LIST: Final[str] = "SharePoint list"
SHAREPOINT_FILE: Final[str] = "SharePoint (file)"
EXCEL_FILE: Final[str] = "Excel file"
CSV_FILE: Final[str] = "CSV file"
INLINE: Final[str] = "Inline hardcoded"
ODATA: Final[str] = "OData feed"
DATAVERSE: Final[str] = "Dataverse"
DATAFLOW: Final[str] = "Power BI dataflow"
WEB: Final[str] = "Web"
FILE: Final[str] = "File"
OTHER_CONNECTOR: Final[str] = "Other connector"
# No data source: a parameter's value, or rows Power Query builds itself (a date list, now).
PARAMETER: Final[str] = "Parameter"
GENERATED: Final[str] = "Generated in Power Query"
DERIVED: Final[str] = "Derived (query reference)"
CALCULATED: Final[str] = "Calculated (DAX)"
UNKNOWN: Final[str] = "Other / unknown"

_DATABRICKS_RE = re.compile(r"Databricks\w*\.(?:Catalogs|Query|Contents)")
_NAV_RE = re.compile(r'\[Name="([^"]+)",\s*Kind="(Database|Schema|Table|View)"\]')
_SQL_RE = re.compile(r'Sql\.Database\("([^"]+)"\s*,\s*"([^"]+)"')
_URL_RE = re.compile(r'(?:SharePoint\.\w+|Web\.Contents|File\.Contents|OData\.\w+)\("([^"]+)"')
_LIST_ID_RE = re.compile(r'\[Id="([^"]+)"\]')
_QUERY_OR_FRAGMENT_RE = re.compile(r"[?#]")
_PATH_SEPARATOR_RE = re.compile(r"[/\\]")
_SHEET_RE = re.compile(r'\[Item="([^"]+)",\s*Kind="(?:Sheet|Table)"\]')
_ITEM_RE = re.compile(r'Item="([^"]+)"')
_DATAVERSE_RE = re.compile(r"\b(?:CommonDataService|Dataverse|Cds)\.\w+\s*\(")
_DATAFLOW_RE = re.compile(r'(?:dataflowName|entity)="([^"]+)"')
_PARAMETER_RE = re.compile(r"IsParameterQuery\s*=\s*true", re.IGNORECASE)
_GENERATED_RE = re.compile(
    r"#table\s*\(|\bList\.(?:Dates|DateTimes|Times|Numbers|Generate|Random)\s*\("
    r"|\bDateTime(?:Zone)?\.(?:Local|FixedLocal|Utc|FixedUtc)Now\s*\("
)
_CALL_RE = re.compile(r"\b([A-Z][A-Za-z0-9]*)\.([A-Z][A-Za-z0-9]*)\s*\(")
# Power Query's own library: calls into these read no data source.
_LIBRARY: Final = frozenset(
    {
        "Action",
        "Binary",
        "BinaryEncoding",
        "BinaryFormat",
        "Byte",
        "Character",
        "Combiner",
        "Comparer",
        "Compression",
        "Csv",
        "Cube",
        "Culture",
        "Currency",
        "Date",
        "DateTime",
        "DateTimeZone",
        "Day",
        "Decimal",
        "Diagnostics",
        "Double",
        "Duration",
        "Error",
        "Expression",
        "ExtraValues",
        "Function",
        "GroupKind",
        "Guid",
        "Int16",
        "Int32",
        "Int64",
        "Int8",
        "JoinAlgorithm",
        "JoinKind",
        "JoinSide",
        "Json",
        "Lines",
        "List",
        "Logical",
        "MissingField",
        "Number",
        "Occurrence",
        "Order",
        "Percentage",
        "Precision",
        "QuoteStyle",
        "Record",
        "RelativePosition",
        "Replacer",
        "RoundingMode",
        "Single",
        "Splitter",
        "Table",
        "Text",
        "TextEncoding",
        "Time",
        "Type",
        "Uri",
        "Value",
        "Variable",
        "Xml",
    }
)
# Strings, comments and `[field]` accesses are skipped; the other groups are names.
_M_TOKEN_RE = re.compile(
    r'(?P<string>"(?:[^"]|"")*")'
    r"|(?P<comment>//[^\n]*|/\*.*?\*/)"
    r"|(?P<field>\[[^\]]*\])"
    r'|(?P<quoted>#"(?:[^"]|"")*")'
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_.]*)",
    re.DOTALL,
)
_DEFINES_RE = re.compile(r"\s*=(?![=>])")
# Queries followed from one table; a real model chains a handful.
_MAX_QUERIES_FOLLOWED = 256
# Not a source of data: what a query is when it reads none of its own.
_NO_SOURCE = frozenset({DERIVED, UNKNOWN, PARAMETER, GENERATED})


@dataclass(frozen=True)
class SourceInfo:
    """The connector family a table's query reads, and the object it names."""

    type: str
    object: str
    # Every source the query reads in the end, through the queries it references.
    sources: tuple[SourceInfo, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Return the contract payload."""
        return {
            "type": self.type,
            "object": self.object,
            "sources": [{"type": found.type, "object": found.object} for found in self.sources],
        }


def _databricks(expression: str) -> SourceInfo:
    parts: dict[str, str] = {}
    for name, kind in _NAV_RE.findall(expression):
        key = "Table" if kind == "View" else kind
        parts.setdefault(key, name)
    path = [parts[kind] for kind in ("Database", "Schema", "Table") if kind in parts]
    return SourceInfo(DATABRICKS, ".".join(path) if path else "(native query)")


def _last_url_segment(expression: str) -> str:
    """Return the file or object name a URL or path ends in, never its query or fragment.

    The result reaches the caller, and a query string can carry a SAS or access token.
    """
    match = _URL_RE.search(expression)
    if not match:
        return ""
    path = _QUERY_OR_FRAGMENT_RE.split(match.group(1), maxsplit=1)[0]
    return unquote(_PATH_SEPARATOR_RE.split(path.rstrip("/\\"))[-1])


def _sql_server(expression: str) -> SourceInfo:
    match = _SQL_RE.search(expression)
    return SourceInfo(SQL_SERVER, f"{match.group(1)}/{match.group(2)}" if match else "")


def _excel(expression: str, kind: str) -> SourceInfo:
    sheet = _SHEET_RE.search(expression)
    name = _last_url_segment(expression)
    parts = [part for part in (name, sheet.group(1) if sheet else "") if part]
    return SourceInfo(kind, " | ".join(parts))


def _sharepoint_list(expression: str) -> SourceInfo:
    match = _LIST_ID_RE.search(expression)
    return SourceInfo(SHAREPOINT_LIST, match.group(1) if match else "")


def _is_sharepoint(expression: str) -> bool:
    return "SharePoint." in expression or "sharepoint" in expression.lower()


def _first(pattern: re.Pattern[str], expression: str) -> str:
    return " | ".join(dict.fromkeys(pattern.findall(expression)))


def _connector(expression: str) -> str | None:
    """Return the first call outside Power Query's own library, such as `Oracle.Database`."""
    for namespace, function in _CALL_RE.findall(expression):
        if namespace not in _LIBRARY:
            return f"{namespace}.{function}"
    return None


_CLASSIFIERS: Final[tuple[tuple[Callable[[str], bool], Callable[[str], SourceInfo]], ...]] = (
    (lambda e: bool(_PARAMETER_RE.search(e)), lambda _e: SourceInfo(PARAMETER, "")),
    (lambda e: bool(_DATABRICKS_RE.search(e)), _databricks),
    (lambda e: "Sql.Database" in e, _sql_server),
    (
        lambda e: _is_sharepoint(e) and "Excel.Workbook" in e,
        lambda e: _excel(e, EXCEL_SHAREPOINT),
    ),
    (lambda e: "SharePoint.Tables" in e, _sharepoint_list),
    (_is_sharepoint, lambda e: SourceInfo(SHAREPOINT_FILE, _last_url_segment(e))),
    (lambda e: "Excel.Workbook" in e, lambda e: _excel(e, EXCEL_FILE)),
    (lambda e: "Csv.Document" in e, lambda e: SourceInfo(CSV_FILE, _last_url_segment(e))),
    (lambda e: "Table.FromRows" in e, lambda _e: SourceInfo(INLINE, "")),
    (lambda e: "OData." in e, lambda e: SourceInfo(ODATA, _last_url_segment(e))),
    (
        lambda e: bool(_DATAVERSE_RE.search(e)),
        lambda e: SourceInfo(DATAVERSE, _first(_ITEM_RE, e)),
    ),
    (
        lambda e: ".Dataflows(" in e,
        lambda e: SourceInfo(DATAFLOW, _first(_DATAFLOW_RE, e)),
    ),
    (lambda e: "Web.Contents" in e, lambda e: SourceInfo(WEB, _last_url_segment(e))),
    (lambda e: "File.Contents" in e, lambda e: SourceInfo(FILE, _last_url_segment(e))),
    (
        lambda e: _connector(e) is not None,
        lambda e: SourceInfo(OTHER_CONNECTOR, _connector(e) or ""),
    ),
    (lambda e: bool(_GENERATED_RE.search(e)), lambda _e: SourceInfo(GENERATED, "")),
    (
        lambda e: "Table.Combine" in e or "Table.NestedJoin" in e,
        lambda _e: SourceInfo(DERIVED, ""),
    ),
)


def classify_source(expression: str) -> SourceInfo:
    """Return the source family of one M expression, judged by its connector calls."""
    for matches, build in _CLASSIFIERS:
        if matches(expression):
            return build(expression)
    return SourceInfo(UNKNOWN, "")


def _names_in(expression: str) -> tuple[tuple[str, ...], frozenset[str]]:
    """Return the names an M expression uses, in order, and the step names it defines."""
    used: dict[str, None] = {}
    defined: set[str] = set()
    for match in _M_TOKEN_RE.finditer(expression):
        kind = match.lastgroup
        if kind not in {"quoted", "name"}:
            continue
        token = match.group()
        name = token[2:-1].replace('""', '"') if kind == "quoted" else token
        if _DEFINES_RE.match(expression, match.end()):
            defined.add(name)
        else:
            used[name] = None
    return tuple(used), frozenset(defined)


class SourceResolver:
    """Follow each table's query through the queries it reads to the sources at their end."""

    def __init__(self, queries: Mapping[str, str]) -> None:
        """Keep the model's queries; each is read once, however many tables reach it."""
        self._queries = queries
        self._classified: dict[str, SourceInfo] = {}
        self._references: dict[str, tuple[str, ...]] = {}

    def _classify(self, name: str) -> SourceInfo:
        if name not in self._classified:
            self._classified[name] = classify_source(self._queries[name])
        return self._classified[name]

    def references(self, name: str) -> tuple[str, ...]:
        """Return the other queries a query reads, in the order it names them.

        A step of the query's own `let` shadows a query of the same name.
        """
        if name not in self._references:
            used, defined = _names_in(self._queries.get(name, ""))
            self._references[name] = tuple(
                other for other in used if other in self._queries and other != name and other not in defined
            )
        return self._references[name]

    def _ends(self, name: str) -> tuple[list[SourceInfo], bool]:
        """Return the sources the queries `name` references read, in the order they are named.

        Also whether any query on the way builds rows of its own, like a date table.
        """
        found: dict[SourceInfo, None] = {}
        generated = False
        stack = list(reversed(self.references(name)))
        seen = {name}
        while stack and len(seen) <= _MAX_QUERIES_FOLLOWED:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            source = self._classify(current)
            if source.type not in _NO_SOURCE:
                found[source] = None
                continue
            generated = generated or source.type == GENERATED
            stack.extend(other for other in reversed(self.references(current)) if other not in seen)
        return list(found), generated

    def resolve(self, name: str) -> SourceInfo:
        """Return the source of a table's query: its own connector, or what it reads.

        A table often starts from shared queries that hold the connector, so its own
        expression names none; one source is reported as itself, several as `DERIVED`
        with each listed in `sources`.
        """
        if name not in self._queries:
            return SourceInfo(UNKNOWN, "")
        own = self._classify(name)
        ends, generated = self._ends(name)
        # A query with its own connector can still append or merge other queries' rows.
        found = list(dict.fromkeys([own, *ends])) if own.type not in _NO_SOURCE else ends
        if len(found) == 1:
            return replace(found[0], sources=(found[0],))
        direct = ", ".join(self.references(name))
        if found:
            return SourceInfo(DERIVED, direct, tuple(found))
        if generated or own.type == GENERATED:
            return SourceInfo(GENERATED, "")
        # A parameter, or a reference that ends nowhere this service can follow.
        return SourceInfo(DERIVED, direct) if direct else own


def resolve_source(name: str, queries: Mapping[str, str]) -> SourceInfo:
    """Return one table's source; `SourceResolver` reads a model's queries only once."""
    return SourceResolver(queries).resolve(name)
