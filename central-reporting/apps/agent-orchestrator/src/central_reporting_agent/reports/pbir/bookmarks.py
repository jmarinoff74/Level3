"""Read the PBIR report's bookmarks: the page, visuals and filters each one brings back."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from central_reporting_agent.reports.pbir.fields import as_list, as_object
from central_reporting_agent.reports.pbir.filters import (
    FilterScope,
    Json,
    read_filter_config,
    read_slicer_selection,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

BOOKMARKS_PREFIX: Final[str] = "Report/definition/bookmarks/"
# The bookmark order and groups, as the Bookmarks pane shows them.
_BOOKMARKS_META: Final[str] = f"{BOOKMARKS_PREFIX}bookmarks.json"
_BOOKMARK_RE: Final = re.compile(r"^Report/definition/bookmarks/([^/]+)\.bookmark\.json$")


@dataclass(frozen=True)
class Bookmark:
    """One bookmark and the state it restores when a reader picks it."""

    bookmark_id: str
    name: str
    group: str | None
    page_id: str | None
    # None when the bookmark applies to every visual on its page.
    target_visuals: tuple[str, ...] | None
    hidden_visuals: tuple[str, ...]
    filters: tuple[Json, ...]
    # Which parts of the state the bookmark restores: filters, visibility, the page.
    captures_data: bool
    captures_display: bool
    captures_page: bool


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _filters(raw: object, scope: FilterScope) -> tuple[Json, ...]:
    """Read a bookmark's captured filters, listed by expression or keyed by name."""
    container = as_object(raw)
    by_name = container.get("byName")
    entries = [
        *as_list(container.get("byExpr")),
        *(by_name.values() if isinstance(by_name, dict) else as_list(by_name)),
    ]
    return read_filter_config({"filters": entries}, scope=scope)


def _is_hidden(container: Json) -> bool:
    display = as_object(as_object(container.get("singleVisual")).get("display"))
    return display.get("mode") == "hidden" or (as_object(container.get("singleVisualGroup")).get("isHidden") is True)


def _visual_filters(visual_id: str, container: Json) -> list[Json]:
    single = as_object(container.get("singleVisual"))
    # A slicer's picks sit where a visual part keeps them, under the bookmark's `merge`.
    merged = as_object(as_object(single.get("objects")).get("merge"))
    picked = read_slicer_selection({"objects": merged})
    own = _filters(container.get("filters"), FilterScope.VISUAL)
    return [{**entry, "visual_id": visual_id} for entry in (*own, *picked)]


def _bookmark(name: str, raw: Json, group: str | None) -> Bookmark:
    state = as_object(raw.get("explorationState"))
    options = as_object(raw.get("options"))
    targets = (
        tuple(t for t in as_list(options.get("targetVisualNames")) if isinstance(t, str))
        if options.get("applyOnlyToTargetVisuals") is True
        else None
    )
    captures_data = options.get("suppressData") is not True
    captures_display = options.get("suppressDisplay") is not True
    filters: list[Json] = [*_filters(state.get("filters"), FilterScope.REPORT)]
    hidden: dict[str, None] = {}
    for section in as_object(state.get("sections")).values():
        page_state = as_object(section)
        filters.extend(_filters(page_state.get("filters"), FilterScope.PAGE))
        for visual_id, raw_container in as_object(page_state.get("visualContainers")).items():
            if targets is not None and visual_id not in targets:
                continue
            container = as_object(raw_container)
            if _is_hidden(container):
                hidden[visual_id] = None
            filters.extend(_visual_filters(visual_id, container))
    return Bookmark(
        bookmark_id=name,
        name=_text(raw.get("displayName")) or name,
        group=group,
        page_id=_text(state.get("activeSection")),
        target_visuals=targets,
        # What the bookmark does not restore it leaves as the reader had it.
        hidden_visuals=tuple(hidden) if captures_display else (),
        filters=tuple(filters) if captures_data else (),
        captures_data=captures_data,
        captures_display=captures_display,
        captures_page=options.get("suppressActiveSection") is not True,
    )


def parse_bookmarks(parts: Mapping[str, object]) -> list[Bookmark]:
    """Return the report's bookmarks in the Bookmarks pane's order, each with its group."""
    raws: dict[str, Json] = {}
    for path, payload in parts.items():
        if match := _BOOKMARK_RE.match(path):
            raw = as_object(payload)
            raws[_text(raw.get("name")) or match.group(1)] = raw
    order: list[str] = []
    groups: dict[str, str] = {}
    for item in as_list(as_object(parts.get(_BOOKMARKS_META)).get("items")):
        entry = as_object(item)
        children = [child for child in as_list(entry.get("children")) if isinstance(child, str)]
        label = _text(entry.get("displayName")) or _text(entry.get("name")) or ""
        for child in children:
            groups[child] = label
        order.extend(children or [_text(entry.get("name")) or ""])
    listed = [name for name in dict.fromkeys(order) if name in raws]
    ordered = listed + sorted(name for name in raws if name not in listed)
    return [_bookmark(name, raws[name], groups.get(name)) for name in ordered]
