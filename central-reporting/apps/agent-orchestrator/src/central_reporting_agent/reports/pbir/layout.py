"""Read the PBIR report layout (pages, visuals, their fields, filters and sort) from a PBIX."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from central_reporting_agent.reports.pbir.bookmarks import BOOKMARKS_PREFIX
from central_reporting_agent.reports.pbir.fields import (
    FieldKind,
    FieldTarget,
    walk_fields,
)
from central_reporting_agent.reports.pbir.fields import as_list as _list
from central_reporting_agent.reports.pbir.fields import as_object as _obj
from central_reporting_agent.reports.pbir.filters import (
    FilterScope,
    read_filter_config,
    read_slicer_selection,
    read_sort,
)

if TYPE_CHECKING:
    import zipfile
    from collections.abc import Iterator, Mapping

DEFINITION_PREFIX: Final[str] = "Report/definition/"
_PAGES_PREFIX: Final[str] = f"{DEFINITION_PREFIX}pages/"
_PAGES_META: Final[str] = f"{_PAGES_PREFIX}pages.json"
# Report-wide settings, including the filters on every page.
_REPORT_PART: Final[str] = f"{DEFINITION_PREFIX}report.json"
_PAGE_RE: Final = re.compile(r"^Report/definition/pages/([^/]+)/page\.json$")
_VISUAL_RE: Final = re.compile(r"^Report/definition/pages/([^/]+)/visuals/([^/]+)/visual\.json$")
# Private custom visuals the report embeds, one folder per visual type.
_CUSTOM_VISUALS_RE: Final = re.compile(r"^Report/CustomVisuals/([^/]+)/")
# Every visual type a custom visual registers ends in its GUID, or in a 13-digit
# timestamp on the oldest ones; no built-in type does.
_CUSTOM_TYPE_RE: Final = re.compile(r"[0-9A-F]{32}|[0-9A-F]{8}(?:_[0-9A-F]{4}){3}_[0-9A-F]{12}|\d{13}$", re.IGNORECASE)
_PAGE_TYPES: Final[dict[str, str]] = {"Drillthrough": "DRILLTHROUGH", "Tooltip": "TOOLTIP"}
# Layout parts are a few KiB; anything far larger is not a layout part.
_MAX_PART_BYTES: Final[int] = 16 * 1024 * 1024
# All page and visual parts together; real reports stay far below this.
_MAX_LAYOUT_BYTES: Final[int] = 64 * 1024 * 1024
# Page and visual parts in all; each decoded part costs far more than its bytes.
_MAX_LAYOUT_PARTS: Final[int] = 10_000
# A legacy `Report/Layout` is UTF-16 without a byte order mark.
_ENCODINGS: Final[tuple[str, ...]] = ("utf-8-sig", "utf-16", "utf-16-le")
_MAX_GROUP_DEPTH: Final[int] = 16
# Real PBIR parts nest about 24 deep; the field walkers recurse once per level.
_MAX_JSON_DEPTH: Final[int] = 128
# ValueError also covers bad text, malformed JSON and a number past Python's digit
# limit; RecursionError is JSON nested past the parser's stack.
_DECODE_ERRORS: Final[tuple[type[Exception], ...]] = (ValueError, RecursionError)
_QUOTED_MIN_LENGTH: Final[int] = 2

_FILTER_TYPES: Final = frozenset(
    {"slicer", "advancedSlicerVisual", "textSlicer", "listSlicer", "buttonSlicer"},
)
_TEXT_TYPES: Final = frozenset({"textbox"})
_DECORATION_TYPES: Final = frozenset(
    {"actionButton", "pageNavigator", "bookmarkNavigator", "shape", "basicShape", "image", "group"},
)


class VisualCategory(StrEnum):
    """What a visual is for, which decides whether it becomes a widget."""

    DATA = "DATA"
    TEXT = "TEXT"
    FILTER = "FILTER"
    DECORATION = "DECORATION"


@dataclass(frozen=True)
class Position:
    """A visual's box in page pixels, made absolute when it sits inside a group."""

    x: float
    y: float
    w: float
    h: float
    z: float

    def to_dict(self) -> dict[str, int]:
        """Return whole pixels, as the contract carries them."""
        return {
            "x": _whole(self.x),
            "y": _whole(self.y),
            "w": _whole(self.w),
            "h": _whole(self.h),
            "z": _whole(self.z),
        }


@dataclass(frozen=True)
class FieldRef:
    """One field a visual binds, with the query role it fills."""

    table: str
    name: str
    kind: FieldKind
    role: str
    aggregation: str | None
    # The name the visual shows when its author renamed the field there.
    label: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Return the contract payload."""
        return {
            "table": self.table,
            "name": self.name,
            "kind": self.kind.value,
            "role": self.role,
            "aggregation": self.aggregation,
            "label": self.label,
        }


@dataclass(frozen=True)
class Visual:
    """One visual container on a page."""

    visual_id: str
    type: str
    category: VisualCategory
    title: str | None
    position: Position
    fields: tuple[FieldRef, ...]
    text: str | None
    hidden: bool
    filters: tuple[dict[str, object], ...] = ()
    sort: dict[str, object] | None = None
    # The measure (or column) a title comes from when its text is not typed in.
    title_field: dict[str, object] | None = None
    action: dict[str, str] | None = None


@dataclass(frozen=True)
class Page:
    """One report page and its visuals, in reading order."""

    page_id: str
    name: str
    ordinal: int
    hidden: bool
    width: float
    height: float
    visuals: tuple[Visual, ...]
    filters: tuple[dict[str, object], ...] = ()
    # A drill-through page shows one item at a time, picked on another page.
    drillthrough: bool = False
    # DEFAULT, DRILLTHROUGH or TOOLTIP, as the page is set up.
    page_type: str = "DEFAULT"
    # The fields another page drills through on to reach this one.
    drillthrough_fields: tuple[dict[str, object], ...] = ()


def _num(value: object) -> float:
    # JSON allows NaN and Infinity; a box or page size has no use for either.
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    try:
        number = float(value)
    except OverflowError:
        return 0.0
    return number if math.isfinite(number) else 0.0


def _whole(value: float) -> int:
    """Round a pixel value; group offsets can still add up past a float's range."""
    return round(value) if math.isfinite(value) else 0


def decode_json(raw: bytes | str) -> object | None:
    """Decode a JSON part, or a JSON string inside one; None if not JSON or nested too deep."""
    for text in (raw,) if isinstance(raw, str) else _texts(raw):
        try:
            decoded = json.loads(text)
        except _DECODE_ERRORS:
            continue
        return decoded if _depth(decoded) <= _MAX_JSON_DEPTH else None
    return None


def _texts(raw: bytes) -> Iterator[str]:
    for encoding in _ENCODINGS:
        try:
            yield raw.decode(encoding)
        except ValueError:
            continue


def _depth(value: object) -> int:
    """Return how deeply `value` nests, without recursing: the walkers below do recurse."""
    deepest, stack = 0, [(value, 1)]
    while stack:
        item, level = stack.pop()
        deepest = max(deepest, level)
        if level > _MAX_JSON_DEPTH:
            break
        if isinstance(item, dict):
            stack.extend((child, level + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, level + 1) for child in item)
    return deepest


class LayoutTooLargeError(ValueError):
    """The decompressed layout parts exceed the total this service reads."""


class LayoutUnreadableError(ValueError):
    """A page or visual part is too large or not JSON, so the layout would be incomplete."""


def has_report_definition(archive: zipfile.ZipFile) -> bool:
    """Whether the PBIX carries the PBIR layout; older files only have `Report/Layout`."""
    return any(info.filename.startswith(DEFINITION_PREFIX) for info in archive.infolist())


def read_definition_parts(archive: zipfile.ZipFile) -> dict[str, object]:
    """Return every page-level and bookmark JSON part and the report part, decoded.

    A part that is too large or not JSON fails the whole read: a layout missing a
    page or a visual would still look complete to the caller.
    """
    members = [
        info
        for info in archive.infolist()
        if (info.filename.startswith((_PAGES_PREFIX, BOOKMARKS_PREFIX)) and info.filename.endswith(".json"))
        or info.filename == _REPORT_PART
    ]
    if len(members) > _MAX_LAYOUT_PARTS:
        message = "the report layout has more parts than this service reads"
        raise LayoutTooLargeError(message)
    parts: dict[str, object] = {}
    budget = _MAX_LAYOUT_BYTES
    for info in members:
        name = info.filename
        if info.file_size > _MAX_PART_BYTES:
            message = f"layout part {name} is larger than this service reads"
            raise LayoutUnreadableError(message)
        budget -= info.file_size
        if budget < 0:
            message = "the report layout is larger than this service reads"
            raise LayoutTooLargeError(message)
        decoded = decode_json(archive.read(info))
        if not isinstance(decoded, dict):
            message = f"layout part {name} is not a readable JSON object"
            raise LayoutUnreadableError(message)
        parts[name] = decoded
    _check_complete(parts)
    return parts


def _check_complete(parts: Mapping[str, object]) -> None:
    """Refuse a definition missing its page manifest or a page it uses.

    A page left out of a damaged archive would otherwise just vanish, and the
    report would still look whole to the caller.
    """
    manifest = parts.get(_PAGES_META)
    if not isinstance(manifest, dict):
        message = "the report definition has no page manifest"
        raise LayoutUnreadableError(message)
    pages = {match.group(1) for path in parts if (match := _PAGE_RE.match(path))}
    used = {match.group(1) for path in parts if (match := _VISUAL_RE.match(path))}
    used.update(page for page in _list(manifest.get("pageOrder")) if isinstance(page, str))
    if not pages or not used <= pages:
        message = "the report definition is missing page definitions"
        raise LayoutUnreadableError(message)


def _visual_fields(visual: dict[str, object]) -> tuple[FieldRef, ...]:
    query_state = _obj(_obj(visual.get("query")).get("queryState"))
    fields: dict[FieldRef, None] = {}
    for role, spec in query_state.items():
        for projection in _list(_obj(spec).get("projections")):
            refs: list[FieldTarget] = []
            walk_fields(_obj(projection).get("field"), refs)
            shown = _obj(projection).get("displayName")
            label = shown.strip() or None if isinstance(shown, str) else None
            for table, name, kind, aggregation in refs:
                fields[FieldRef(table, name, kind, role, aggregation, label)] = None
    return tuple(fields)


def _literal_text(value: object) -> str | None:
    literal = _obj(_obj(_obj(value).get("expr")).get("Literal")).get("Value")
    if not isinstance(literal, str):
        return None
    text = literal
    # PBIR wraps string literals in single quotes.
    if len(text) >= _QUOTED_MIN_LENGTH and text[0] == text[-1] == "'":
        text = text[1:-1].replace("''", "'")
    return text.strip() or None


def _visual_title(raw: dict[str, object], visual: dict[str, object]) -> str | None:
    container = _obj(visual.get("visualContainerObjects"))
    for entry in _list(container.get("title")):
        title = _literal_text(_obj(_obj(entry).get("properties")).get("text"))
        if title:
            return title
    group_name = _obj(raw.get("visualGroup")).get("displayName")
    return group_name.strip() or None if isinstance(group_name, str) else None


def _button_action(visual: dict[str, object]) -> dict[str, str] | None:
    container = _obj(visual.get("visualContainerObjects"))
    for entry in _list(container.get("visualLink")):
        props = _obj(_obj(entry).get("properties"))
        if _literal_text(props.get("show")) != "true":
            continue
        kind = _literal_text(props.get("type"))
        target = _literal_text(props.get("navigationSection"))
        bookmark = _literal_text(props.get("bookmark"))
        text = _list(_obj(visual.get("objects")).get("text"))
        label = next(
            (value for item in text if (value := _literal_text(_obj(_obj(item).get("properties")).get("text")))),
            None,
        )
        label = label or _literal_text(props.get("tooltip"))
        if kind == "PageNavigation" and target:
            action = {"type": "navigate", "page_id": target}
        elif kind == "Back":
            action = {"type": "back"}
        elif kind == "Bookmark" and bookmark:
            action = {"type": "bookmark", "bookmark_id": bookmark}
        else:
            action = {"type": "unsupported", "reason": "This Power BI button action is not supported in My Reports."}
        if label:
            action["label"] = label
        return action
    return None


def _title_field(visual: dict[str, object]) -> dict[str, object] | None:
    """Return the field a title's text is bound to, such as a measure that builds the title."""
    container = _obj(visual.get("visualContainerObjects"))
    for entry in _list(container.get("title")):
        text = _obj(_obj(entry).get("properties")).get("text")
        if _literal_text(text) is not None:
            return None
        refs: list[FieldTarget] = []
        walk_fields(_obj(text).get("expr"), refs)
        if refs:
            table, name, kind, _aggregation = refs[0]
            return {"table": table, "name": name, "kind": kind.value}
    return None


def _textbox_text(visual: dict[str, object]) -> str | None:
    paragraphs: list[str] = []
    for general in _list(_obj(visual.get("objects")).get("general")):
        for paragraph in _list(_obj(_obj(general).get("properties")).get("paragraphs")):
            runs = _list(_obj(paragraph).get("textRuns"))
            line = "".join(str(_obj(run).get("value") or "") for run in runs)
            paragraphs.append(line)
    text = "\n".join(paragraphs).strip()
    return text or None


def categorize(visual_type: str, *, has_fields: bool) -> VisualCategory:
    """Decide what a visual is for from its type and whether it binds any field."""
    if visual_type in _TEXT_TYPES:
        return VisualCategory.TEXT
    if visual_type in _FILTER_TYPES:
        return VisualCategory.FILTER
    if visual_type in _DECORATION_TYPES or not visual_type or not has_fields:
        return VisualCategory.DECORATION
    return VisualCategory.DATA


def _relative_box(raw: dict[str, object]) -> Position:
    box = _obj(raw.get("position"))
    return Position(
        x=_num(box.get("x")),
        y=_num(box.get("y")),
        w=_num(box.get("width")),
        h=_num(box.get("height")),
        z=_num(box.get("z")),
    )


def _absolute_box(name: str, raws: Mapping[str, dict[str, object]]) -> Position:
    """Add each enclosing group's offset; PBIR stores a grouped visual relative to its group."""
    own = _relative_box(raws[name])
    x, y = own.x, own.y
    parent = raws[name].get("parentGroupName")
    seen = {name}
    while isinstance(parent, str) and parent in raws and parent not in seen:
        if len(seen) > _MAX_GROUP_DEPTH:
            break
        seen.add(parent)
        group = _relative_box(raws[parent])
        x, y = x + group.x, y + group.y
        parent = raws[parent].get("parentGroupName")
    return Position(x=x, y=y, w=own.w, h=own.h, z=own.z)


def _build_visual(name: str, raws: Mapping[str, dict[str, object]]) -> Visual:
    raw = raws[name]
    visual = _obj(raw.get("visual"))
    visual_type = visual.get("visualType")
    if not isinstance(visual_type, str) or not visual_type:
        visual_type = "group" if "visualGroup" in raw else ""
    fields = _visual_fields(visual)
    filters = read_filter_config(raw.get("filterConfig"), scope=FilterScope.VISUAL)
    if visual_type in _FILTER_TYPES:
        filters += read_slicer_selection(visual)
    return Visual(
        visual_id=name,
        type=visual_type,
        category=categorize(visual_type, has_fields=bool(fields)),
        title=_visual_title(raw, visual),
        title_field=_title_field(visual),
        action=_button_action(visual) if visual_type == "actionButton" else None,
        position=_absolute_box(name, raws),
        fields=fields,
        text=_textbox_text(visual) if visual_type in _TEXT_TYPES else None,
        hidden=bool(raw.get("isHidden")),
        filters=filters,
        sort=read_sort(visual),
    )


def _page_type(page: dict[str, object]) -> str:
    binding = _obj(page.get("pageBinding")).get("type")
    for kind in (page.get("type"), binding):
        if isinstance(kind, str) and kind in _PAGE_TYPES:
            return _PAGE_TYPES[kind]
    return "DEFAULT"


def _drillthrough_fields(page: dict[str, object]) -> tuple[dict[str, object], ...]:
    refs: list[FieldTarget] = []
    for parameter in _list(_obj(page.get("pageBinding")).get("parameters")):
        walk_fields(_obj(parameter).get("fieldExpr"), refs)
    found = {(table, name, kind): None for table, name, kind, _aggregation in refs}
    return tuple({"table": table, "name": name, "kind": kind.value} for table, name, kind in found)


def _page_order(parts: Mapping[str, object], page_ids: list[str]) -> list[str]:
    declared = [page for page in _list(_obj(parts.get(_PAGES_META)).get("pageOrder")) if isinstance(page, str)]
    ordered = [page for page in declared if page in page_ids]
    return ordered + sorted(page for page in page_ids if page not in ordered)


def parse_layout(parts: Mapping[str, object]) -> list[Page]:
    """Decode the PBIR page parts into pages and visuals."""
    pages: dict[str, dict[str, object]] = {}
    visuals: dict[str, dict[str, dict[str, object]]] = {}
    for path, payload in parts.items():
        if page_match := _PAGE_RE.match(path):
            pages[page_match.group(1)] = _obj(payload)
        elif visual_match := _VISUAL_RE.match(path):
            page_id, visual_id = visual_match.groups()
            raw = _obj(payload)
            visuals.setdefault(page_id, {})[str(raw.get("name") or visual_id)] = raw

    result: list[Page] = []
    page_ids = sorted(set(pages) | set(visuals))
    for ordinal, page_id in enumerate(_page_order(parts, page_ids)):
        page = pages.get(page_id, {})
        raws = visuals.get(page_id, {})
        built = sorted(
            (_build_visual(name, raws) for name in raws),
            key=lambda item: (item.position.y, item.position.x, item.visual_id),
        )
        display = page.get("displayName")
        result.append(
            Page(
                page_id=page_id,
                name=display if isinstance(display, str) and display else page_id,
                ordinal=ordinal,
                hidden=page.get("visibility") == "HiddenInViewMode",
                width=_num(page.get("width")),
                height=_num(page.get("height")),
                visuals=tuple(built),
                filters=read_filter_config(page.get("filterConfig"), scope=FilterScope.PAGE),
                drillthrough=_obj(page.get("pageBinding")).get("type") == "Drillthrough",
                page_type=_page_type(page),
                drillthrough_fields=_drillthrough_fields(page),
            ),
        )
    return result


def parse_report_filters(parts: Mapping[str, object]) -> tuple[dict[str, object], ...]:
    """Return the filters on the whole report, from its report part when it has one."""
    report = _obj(parts.get(_REPORT_PART))
    return read_filter_config(report.get("filterConfig"), scope=FilterScope.REPORT)


def embedded_custom_visuals(archive: zipfile.ZipFile) -> tuple[str, ...]:
    """Return the visual types of the private custom visuals the PBIX carries."""
    found = (_CUSTOM_VISUALS_RE.match(info.filename) for info in archive.infolist())
    return tuple(sorted({match.group(1) for match in found if match}))


def appsource_custom_visuals(parts: Mapping[str, object]) -> tuple[str, ...]:
    """Return the AppSource visual types the report part lists."""
    listed = _list(_obj(parts.get(_REPORT_PART)).get("publicCustomVisuals"))
    return tuple(dict.fromkeys(name for name in listed if isinstance(name, str) and name))


def looks_custom(visual_type: str) -> bool:
    """Whether a visual type is a custom visual's, even one the report does not list."""
    return bool(_CUSTOM_TYPE_RE.search(visual_type))
