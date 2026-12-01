"""Versioned renderer contracts stored with a published PoC report."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

_TEMPLATES = {
    "BAR_CHART": ("Bar chart", "chart", ("category", "series", "value")),
    "STACKED_BAR_CHART": ("Stacked bar chart", "chart", ("category", "series", "value")),
    "LINE_CHART": ("Line chart", "chart", ("category", "series", "value")),
    "COMBO_CHART": ("Column and line chart", "chart", ("category", "series", "value")),
    "PIE_CHART": ("Pie chart", "chart", ("category", "value")),
    "KPI_CARD": ("KPI card", "card", ("value",)),
    "TABLE": ("Table", "table", ("columns",)),
    "NOTE": ("Note", "text", ()),
    "SLICER": ("Slicer", "control", ("column",)),
    "NAVIGATION_BUTTON": ("Navigation button", "control", ()),
}


def pin(kind: str | None) -> str | None:
    return f"{kind}@1" if kind in _TEMPLATES else None


def definitions(pages: list[dict[str, Any]]) -> dict[str, Any]:
    """Snapshot only the definitions this report pins, in the ONE template shape."""
    used = {
        widget.get("widget_kind")
        for page in pages
        for widget in (*page["visuals"], *page["filters"], *page["notes"])
    }
    return {
        f"{kind}@1": {
            "kind": "WIDGET",
            "definition_key": kind,
            "version": 1,
            "name": name,
            "template_config": {
                "category": category,
                "renderer": kind,
                "data": {"minSources": int(bool(fields)), "maxSources": int(bool(fields)), "mappingFields": list(fields)},
            },
        }
        for kind, (name, category, fields) in _TEMPLATES.items()
        if pin(kind) in used
    }


def _bookmark_filters(
    bookmark: Mapping[str, Any], page_id: str, slicers: Sequence[Mapping[str, Any]]
) -> dict[str, list[Any]]:
    if (
        not bookmark.get("captures_data") or bookmark.get("captures_display")
        or (bookmark.get("captures_page") and bookmark.get("page_id") != page_id)
    ):
        return {}
    ready = {slicer["id"]: slicer["field"] for slicer in slicers if slicer["status"] == "READY"}
    state: dict[str, list[Any]] = {}
    for entry in bookmark.get("filters") or []:
        slicer_id = f"{page_id}.{entry.get('visual_id')}"
        condition = entry.get("condition") or {}
        fields = condition.get("fields") or []
        values = condition.get("values") or []
        if (
            entry.get("scope") != "SLICER" or condition.get("op") != "IN"
            or slicer_id not in ready or slicer_id in state or len(fields) != 1
            or any(len(row) != 1 for row in values)
        ):
            return {}
        field = fields[0]
        if f"{field.get('table')}.{field.get('name')}" != ready[slicer_id]:
            return {}
        state[slicer_id] = [row[0] for row in values]
    return state


def button(
    visual: Mapping[str, Any],
    pages: Mapping[str, str],
    page_id: str,
    slicers: Sequence[Mapping[str, Any]],
    bookmarks: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    action = visual["action"]
    label = action.get("label")
    target = action.get("page_id")
    if action["type"] == "navigate" and target not in pages:
        action = {"type": "unsupported", "reason": "The button target is not a fixed page in this report."}
    if action["type"] == "bookmark":
        bookmark = bookmarks.get(action.get("bookmark_id"), {})
        label = label or bookmark.get("name")
        selections = _bookmark_filters(bookmark, page_id, slicers)
        action = {"type": "apply_filters", "filter_state": selections} if selections else {
            "type": "unsupported", "reason": "The bookmark does not contain supported selections for this page.",
        }
    supported = action["type"] in ("navigate", "back", "apply_filters")
    return {
        "id": visual["id"],
        "title": visual.get("title") or label or pages.get(target) or (
            "Back" if action["type"] == "back" else "Report action"
        ),
        "kind": "NAVIGATION_BUTTON",
        "widget_kind": pin("NAVIGATION_BUTTON"),
        "config": {"action": action} if supported else {},
        "source_type": visual["type"],
        "fit": "EXACT" if supported else "NONE",
        "position": visual["position"],
        "fields": [],
        "dataset": None,
        "status": "READY" if supported else "UNSUPPORTED",
        "reason": action.get("reason"),
    }
