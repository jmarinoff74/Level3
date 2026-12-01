"""Optional matrix and grouped-series presentation over already queried rows.

No access or query logic lives here. Ambiguous duplicate cells are rejected;
callers must aggregate explicitly rather than silently losing records.
"""

from __future__ import annotations

import math
from html import escape
from typing import Any

from central_reporting_agent.framework import widgets


def validate_cells(rows: list[dict[str, Any]], x: str, group: str, value: str) -> None:
    seen = set()
    for row in rows:
        key = (str(row.get(x)), str(row.get(group)))
        if key in seen:
            raise ValueError("Duplicate chart cells. Group the query to one row per axis/series pair.")
        seen.add(key)
        number = row.get(value)
        if number is not None and (isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number)):
            raise ValueError("Chart values must be finite numbers or null.")


def heatmap_options(rows: list[dict[str, Any]], x: str, y: str, value: str, spec: dict[str, Any]) -> dict[str, Any]:
    validate_cells(rows, x, y, value)
    xs = list(dict.fromkeys(str(r.get(x)) for r in rows))
    ys = list(dict.fromkeys(str(r.get(y)) for r in rows))
    cells = {(str(r.get(x)), str(r.get(y))): r.get(value) for r in rows}
    scale = spec.get("colorScale")
    stops = [[0, "#f3f6fa"], [1, "#254f7c"]]
    if scale == "higherBetter":
        stops = [[0, "#bf3d50"], [0.9, "#f4d782"], [1, "#32917a"]]
    elif scale == "lowerBetter":
        stops = [[0, "#e1f1ec"], [0.5, "#f4d782"], [1, "#bf3d50"]]
    color_axis: dict[str, Any] = {"stops": stops}
    for source, target in (("colorMin", "min"), ("colorMax", "max")):
        number = spec.get(source)
        if number is not None:
            if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number):
                raise ValueError(f"{source} must be a finite number")
            color_axis[target] = number
    if color_axis.get("min", -math.inf) >= color_axis.get("max", math.inf):
        raise ValueError("colorMin must be less than colorMax")
    return widgets.merge(widgets.BASE_CHART_OPTIONS, {
        "chart": {"type": "heatmap", "height": max(320, len(ys) * 42 + 120)},
        "xAxis": {"categories": xs, "title": {"text": x}},
        "yAxis": {"categories": ys, "title": {"text": None}, "reversed": True},
        "colorAxis": color_axis,
        "legend": {"enabled": True},
        "tooltip": {"shared": False, "headerFormat": "", "pointFormat":
                    "{point.name}<br/>" + escape(value) + ": <b>{point.value:,.2f}</b>"},
        "series": [{"type": "heatmap", "name": value, "borderWidth": 1, "borderColor": "#ffffff",
                    "nullColor": "#e4e4e7", "dataLabels": {"enabled": len(xs) <= 14, "format": "{point.value:.1f}", "nullFormat": "—"},
                    "data": [{"x": i, "y": j, "value": cells.get((xv, yv)), "name": escape(f"{yv} · {xv}")}
                             for j, yv in enumerate(ys) for i, xv in enumerate(xs)]}],
    })
