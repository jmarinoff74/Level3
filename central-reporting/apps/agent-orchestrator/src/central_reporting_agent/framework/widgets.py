"""Widget-node and chart assembly — the part of Canvas that is the capability.

Turning rows and columns into the JSON the frontend renders is the same work
whatever the source, so it belongs to the framework rather than to any one
domain. A domain's section builder fetches its data and calls these; the
theme, the Highcharts boilerplate and the empty/error cards stay in one place.
"""

from __future__ import annotations

import math
from typing import Any

# Theme tokens baked in so the backend doesn't have to read CSS. Keep in
# sync with frontend/app/globals.css if you ever retheme.
COLOR_MINT = "#7af3d0"
COLOR_CORAL = "#ff8a7a"
COLOR_BONE = "#e9e6dd"
COLOR_BONE_SOFT = "#b4b1a8"
COLOR_MUTED = "#888888"
COLOR_LINE = "#2a2a2a"
COLOR_TEXT = COLOR_BONE
COLOR_TEXT_SOFT = COLOR_BONE_SOFT

# Highcharts boilerplate shared by every chart kind. The frontend's
# `GenericChart` just hands these options straight to HighchartsReact.
BASE_CHART_OPTIONS: dict[str, Any] = {
    "chart": {
        "backgroundColor": "transparent",
        "style": {"fontFamily": "Geist, ui-sans-serif, system-ui, sans-serif"},
        "height": 360,
        "spacing": [12, 8, 8, 8],
    },
    "title": {"text": None},
    "credits": {"enabled": False},
    "exporting": {"enabled": False},
    "accessibility": {"enabled": False},
    "legend": {
        "itemStyle": {"color": COLOR_TEXT_SOFT, "fontWeight": "normal"},
        "itemHoverStyle": {"color": COLOR_TEXT},
    },
    "tooltip": {
        "backgroundColor": "#111",
        "borderColor": COLOR_LINE,
        "style": {"color": COLOR_TEXT},
        "shared": True,
    },
}

AXIS_STYLE = {
    "gridLineColor": COLOR_LINE,
    "lineColor": COLOR_LINE,
    "tickColor": COLOR_LINE,
    "labels": {"style": {"color": COLOR_TEXT_SOFT}},
    "title": {"style": {"color": COLOR_TEXT_SOFT}},
}

SERIES_COLORS = [COLOR_MINT, COLOR_CORAL, "#9bb6ff", "#f0c267", "#c490ff", "#7fd8ff"]


def merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Shallow-deep merge: nested dicts merge one level deep, lists replace.

    Highcharts options are deeply nested but we only ever override one or
    two levels in practice (chart, xAxis, yAxis, legend, tooltip, …),
    which this handles cleanly.
    """
    out: dict[str, Any] = {}
    for k, v in base.items():
        out[k] = dict(v) if isinstance(v, dict) else v
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            merged = dict(out[k])
            merged.update(v)
            out[k] = merged
        else:
            out[k] = v
    return out


def title_for(spec: dict[str, Any], default: str | None = None) -> str | None:
    raw = spec.get("title")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return default


def round_value(v: Any, digits: int = 2) -> Any:
    """Round float-ish values for the wire; pass non-floats through."""
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    if math.isnan(f) or math.isinf(f):
        return None
    if digits <= 0:
        return int(round(f))
    return round(f, digits)


def indexed_values(values: list[float | int | None]) -> list[float | None]:
    base = next((float(v) for v in values if isinstance(v, (int, float)) and v != 0), None)
    if base is None:
        return [None for _ in values]
    out: list[float | None] = []
    for value in values:
        if not isinstance(value, (int, float)):
            out.append(None)
        else:
            out.append(round_value((float(value) / base) * 100))
    return out


def plural(count: int, singular: str) -> str:
    irregular = {
        "category": "categories",
        "entity": "entities",
        "OPU": "OPUs",
    }
    label = irregular.get(singular, singular + "s")
    return f"{count} {singular if count == 1 else label}"


def pie_chart_options(rows: list[dict[str, Any]], x_col: str, y_col: str) -> dict[str, Any]:
    totals: dict[str, float] = {}
    for row in rows:
        key = str(row.get(x_col))
        value = row.get(y_col)
        amount = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 1.0
        totals[key] = totals.get(key, 0.0) + amount
    data = [{"name": name, "y": round_value(total)} for name, total in totals.items()]
    return merge(
        BASE_CHART_OPTIONS,
        {
            "chart": {"type": "pie", "height": 360},
            "colors": SERIES_COLORS,
            "series": [{"type": "pie", "name": y_col, "data": data}],
        },
    )


def series_chart_options(
    rows: list[dict[str, Any]],
    chart_type: str,
    x_col: str,
    y_col: str,
    series_col: str | None,
) -> dict[str, Any]:
    if series_col:
        categories: list[str] = []
        by_series: dict[str, dict[str, Any]] = {}
        for row in rows:
            x_val = str(row.get(x_col))
            if x_val not in categories:
                categories.append(x_val)
            s_val = str(row.get(series_col))
            by_series.setdefault(s_val, {})[x_val] = round_value(row.get(y_col))
        series = [
            {
                "type": chart_type,
                "name": s_val,
                "data": [values.get(x) for x in categories],
                "color": SERIES_COLORS[idx % len(SERIES_COLORS)],
            }
            for idx, (s_val, values) in enumerate(by_series.items())
        ]
    else:
        categories = [str(row.get(x_col)) for row in rows]
        series = [
            {
                "type": chart_type,
                "name": y_col,
                "data": [round_value(row.get(y_col)) for row in rows],
                "color": COLOR_MINT,
            }
        ]

    return merge(
        BASE_CHART_OPTIONS,
        {
            "chart": {"type": chart_type, "height": 360},
            "xAxis": {**AXIS_STYLE, "categories": categories},
            "yAxis": {**AXIS_STYLE, "title": {"text": None}},
            "legend": {"enabled": bool(series_col), **BASE_CHART_OPTIONS["legend"]},
            "plotOptions": {"series": {"animation": False}},
            "series": series,
        },
    )


def no_data_card(spec: dict[str, Any], *, kind: str) -> dict[str, Any]:
    title = title_for(spec, default=spec.get("metricName") or spec.get("table") or kind.title())
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Text", "value": "No matching data in the configured warehouse for this slice.", "muted": True},
        ],
    }


def error_card(spec: dict[str, Any], *, kind: str, message: str) -> dict[str, Any]:
    """Unlike the no-data card, a rejected binding names WHY — an invalid
    expression silently rendered as 'no data' already masked two real bugs on
    the dashboard side; the canvas should never repeat that."""
    title = title_for(spec, default=spec.get("table") or kind)
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Text", "value": message, "muted": True},
        ],
    }
