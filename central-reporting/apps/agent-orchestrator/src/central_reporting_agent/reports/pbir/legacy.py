"""Rewrite a legacy report layout (`Report/Layout`) as the PBIR parts the layout reader reads.

Before PBIR, Power BI Desktop saved every page, visual, filter and bookmark in this one
JSON part, most of them as JSON strings inside it. PBIR holds the same objects split into
parts, so each is moved to where a PBIR part keeps it; the readers then read both alike.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from central_reporting_agent.reports.pbir.bookmarks import BOOKMARKS_PREFIX
from central_reporting_agent.reports.pbir.fields import as_list as _list
from central_reporting_agent.reports.pbir.fields import as_object as _obj
from central_reporting_agent.reports.pbir.filters import with_tables
from central_reporting_agent.reports.pbir.layout import (
    DEFINITION_PREFIX,
    LayoutTooLargeError,
    LayoutUnreadableError,
    decode_json,
)

if TYPE_CHECKING:
    import zipfile

LEGACY_LAYOUT_PART: Final[str] = "Report/Layout"
_PAGES: Final[str] = f"{DEFINITION_PREFIX}pages"
# The whole layout is one part, so it gets the budget PBIR's parts share.
_MAX_LAYOUT_BYTES: Final[int] = 64 * 1024 * 1024
_MAX_VISUALS: Final[int] = 10_000
# Legacy `visibility` 1 is a page hidden in view mode; `OrderBy` direction 2 is descending.
_HIDDEN_PAGE: Final[int] = 1
_DESCENDING: Final[int] = 2
_SELECT_NAMES: Final = frozenset({"Name", "NativeReferenceName"})

Json = dict[str, object]


def has_legacy_layout(archive: zipfile.ZipFile) -> bool:
    """Whether the PBIX keeps its layout in the single legacy part."""
    return any(info.filename == LEGACY_LAYOUT_PART for info in archive.infolist())


def _decoded(value: object) -> object:
    """Decode one of the layout's embedded JSON strings; damage fails the whole read."""
    if value is None or value == "":
        return None
    decoded = decode_json(value) if isinstance(value, str) else value
    if not isinstance(decoded, dict | list):
        message = "the legacy layout holds a part that is not readable JSON"
        raise LayoutUnreadableError(message)
    return decoded


def _filter_config(value: object) -> Json:
    return {"filters": _list(_decoded(value))}


def _query(single: Json) -> Json:
    """Return PBIR's `query`: each role's projections with their fields, and the sort."""
    prototype = _obj(single.get("prototypeQuery"))
    sources = prototype.get("From")
    selects = {}
    for raw in _list(prototype.get("Select")):
        select = _obj(raw)
        name = select.get("Name")
        if isinstance(name, str):
            field = {key: value for key, value in select.items() if key not in _SELECT_NAMES}
            selects[name] = with_tables(field, sources)
    # A field renamed in the visual keeps its name here, where PBIR puts it on the projection.
    renamed = {ref: _obj(props).get("displayName") for ref, props in _obj(single.get("columnProperties")).items()}
    state: Json = {}
    for role, projections in _obj(single.get("projections")).items():
        listed = [_obj(item) for item in _list(projections)]
        state[role] = {
            "projections": [
                {
                    "field": selects[ref],
                    "queryRef": ref,
                    "active": item.get("active") is True,
                    "displayName": renamed.get(ref),
                }
                for item in listed
                if isinstance(ref := item.get("queryRef"), str) and ref in selects
            ],
        }
    sort = [
        {
            "field": with_tables(_obj(raw).get("Expression"), sources),
            "direction": ("Descending" if _obj(raw).get("Direction") == _DESCENDING else "Ascending"),
        }
        for raw in _list(prototype.get("OrderBy"))
    ]
    query: Json = {"queryState": state}
    if sort:
        query["sortDefinition"] = {
            "sort": sort,
            "isDefaultSort": single.get("hasDefaultSort") is True,
        }
    return query


def _visual(container: Json, index: int) -> tuple[str, Json]:
    config = _obj(_decoded(container.get("config")))
    name = config.get("name") or container.get("id")
    visual_id = str(name) if isinstance(name, str | int) and str(name) else f"visual-{index}"
    single = _obj(config.get("singleVisual"))
    # A legacy box is already in page pixels, so no `parentGroupName` is carried over: the
    # reader would add the group's offset a second time.
    raw: Json = {
        "name": visual_id,
        "position": {
            "x": container.get("x"),
            "y": container.get("y"),
            "z": container.get("z"),
            "width": container.get("width"),
            "height": container.get("height"),
        },
        "filterConfig": _filter_config(container.get("filters")),
        "isHidden": _obj(single.get("display")).get("mode") == "hidden",
    }
    group = config.get("singleVisualGroup")
    if isinstance(group, dict):
        raw["visualGroup"] = {"displayName": _obj(group).get("displayName")}
    if single:
        raw["visual"] = {
            "visualType": single.get("visualType"),
            "query": _query(single),
            "objects": _obj(single.get("objects")),
            "visualContainerObjects": _obj(single.get("vcObjects")),
        }
    return visual_id, raw


def _page(section: Json, page_id: str) -> Json:
    config = _obj(_decoded(section.get("config")))
    page: Json = {
        "name": page_id,
        "displayName": section.get("displayName"),
        "width": section.get("width"),
        "height": section.get("height"),
        "filterConfig": _filter_config(section.get("filters")),
    }
    if config.get("visibility") == _HIDDEN_PAGE:
        page["visibility"] = "HiddenInViewMode"
    binding = config.get("pageBinding")
    if isinstance(binding, dict):
        page["pageBinding"] = binding
    return page


def _bookmarks(config: Json) -> Json:
    """Return the bookmark parts: the pane's order and groups, and one part per bookmark."""
    parts: Json = {}
    items: list[Json] = []
    for raw in _list(config.get("bookmarks")):
        entry = _obj(raw)
        children = [_obj(child) for child in _list(entry.get("children"))]
        bookmarks = children if "children" in entry else [entry]
        for bookmark in bookmarks:
            if isinstance(bookmark.get("name"), str):
                parts[f"{BOOKMARKS_PREFIX}{bookmark['name']}.bookmark.json"] = bookmark
        if "children" in entry:
            names = [b["name"] for b in children if isinstance(b.get("name"), str)]
            items.append(
                {
                    "name": entry.get("name"),
                    "displayName": entry.get("displayName"),
                    "children": names,
                }
            )
        else:
            items.append({"name": entry.get("name")})
    if parts:
        parts[f"{BOOKMARKS_PREFIX}bookmarks.json"] = {"items": items}
    return parts


def legacy_parts(layout: Json) -> dict[str, object]:
    """Rewrite a decoded legacy layout as the PBIR parts `read_definition_parts` returns."""
    sections = [_obj(raw) for raw in _list(layout.get("sections"))]
    if not sections:
        message = "the legacy report layout has no pages"
        raise LayoutUnreadableError(message)
    if sum(len(_list(section.get("visualContainers"))) for section in sections) > _MAX_VISUALS:
        message = "the report layout has more parts than this service reads"
        raise LayoutTooLargeError(message)
    # Pages are shown in `ordinal` order; the first page often carries none.
    ordered = sorted(
        enumerate(sections),
        key=lambda item: (o if isinstance(o := item[1].get("ordinal"), int) else 0, item[0]),
    )
    parts: dict[str, object] = {}
    order: list[str] = []
    for index, section in ordered:
        name = section.get("name")
        page_id = name if isinstance(name, str) and name else f"page-{index}"
        order.append(page_id)
        parts[f"{_PAGES}/{page_id}/page.json"] = _page(section, page_id)
        for number, container in enumerate(_list(section.get("visualContainers"))):
            visual_id, raw = _visual(_obj(container), number)
            parts[f"{_PAGES}/{page_id}/visuals/{visual_id}/visual.json"] = raw
    parts[f"{_PAGES}/pages.json"] = {"pageOrder": order}
    parts[f"{DEFINITION_PREFIX}report.json"] = {
        "filterConfig": _filter_config(layout.get("filters")),
        "publicCustomVisuals": _list(layout.get("publicCustomVisuals")),
    }
    parts.update(_bookmarks(_obj(_decoded(layout.get("config")))))
    return parts


def read_legacy_parts(archive: zipfile.ZipFile) -> dict[str, object]:
    """Read `Report/Layout` and return it as PBIR parts; a damaged layout fails the read."""
    info = archive.getinfo(LEGACY_LAYOUT_PART)
    if info.file_size > _MAX_LAYOUT_BYTES:
        message = "the report layout is larger than this service reads"
        raise LayoutTooLargeError(message)
    layout = decode_json(archive.read(info))
    if not isinstance(layout, dict):
        message = "the legacy report layout is not a readable JSON object"
        raise LayoutUnreadableError(message)
    return legacy_parts(layout)
