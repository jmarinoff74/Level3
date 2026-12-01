"""Power BI page pixels to the My Reports grid, keeping the report's arrangement.

Ported from the orchestrator's BYOP layout step (before it stopped at the L3
check). The grid has 12 equal columns; a row is a fixed fraction of a column so
a page keeps its proportions. Boxes are placed in reading order, row by row,
each to the right of the one before while the row has room, so none overlap.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

GRID_COLUMNS = 12
# A row is 0.4 of a column: a 1280 px page gives 42 px rows.
ROW_TO_COLUMN = 0.4
MIN_SIZE: dict[str, tuple[int, int]] = {
    "KPI_CARD": (2, 3),
    "TABLE": (4, 5),
    "LINE_CHART": (4, 5),
    "BAR_CHART": (4, 5),
    "STACKED_BAR_CHART": (4, 5),
    "PIE_CHART": (3, 5),
    "NAVIGATION_BUTTON": (2, 1),
}
_DEFAULT_MIN = (3, 4)


def to_grid(position: Mapping[str, int], page_width: float, kind: str | None) -> dict[str, int]:
    column = max(page_width, 1) / GRID_COLUMNS
    row = column * ROW_TO_COLUMN
    floor_w, floor_h = MIN_SIZE.get(kind or "", _DEFAULT_MIN)
    w = min(GRID_COLUMNS, max(floor_w, round(position["w"] / column)))
    x = min(max(0, round(position["x"] / column)), GRID_COLUMNS - w)
    return {"x": x, "y": max(0, round(position["y"] / row)), "w": w, "h": max(floor_h, round(position["h"] / row))}


def pack(boxes: Sequence[tuple[str, dict[str, int]]]) -> dict[str, dict[str, int]]:
    placed: dict[str, dict[str, int]] = {}
    row_y = row_h = cursor = source_bottom = 0
    for key, box in boxes:
        same_row = bool(placed) and box["y"] < source_bottom and cursor + box["w"] <= GRID_COLUMNS
        if not same_row:
            row_y, row_h, cursor = row_y + row_h, 0, 0
            source_bottom = box["y"] + box["h"]
        x = box["x"] if cursor <= box["x"] <= GRID_COLUMNS - box["w"] else cursor
        placed[key] = {"x": x, "y": row_y, "w": box["w"], "h": box["h"]}
        cursor = x + box["w"]
        row_h = max(row_h, box["h"])
        source_bottom = max(source_bottom, box["y"] + box["h"])
    return placed


def place(visuals: Sequence[Mapping[str, Any]], page_width: float) -> dict[str, dict[str, int]]:
    # Reading order comes from the page pixels: rounding to the grid ties boxes a few pixels apart.
    ordered = sorted(visuals, key=lambda v: (v["position"]["y"], v["position"]["x"]))
    return pack([(v["id"], to_grid(v["position"], page_width, v.get("kind"))) for v in ordered])
