"""Best-effort structural extraction of a ``.pbix`` report's page/visual
layout — a "wireframe", not a pixel-accurate render.

Unlike ``pbix/parser.py`` (pbixray's data-model surfaces only: tables,
columns, measures), this reads the report's own ``Report/Layout`` zip entry
directly — a reverse-engineered, officially undocumented PowerBI Desktop
format (the same shape open-source tools like pbi-tools rely on), confirmed
here by direct inspection of four real uploaded ``.pbix`` files rather than
assumed from documentation:

- ``Report/Layout`` is UTF-16LE-encoded JSON — a legacy-format quirk that
  persists even for reports authored with the newer git-friendly PBIR project
  format, since compiling to ``.pbix`` still produces this single blob.
- Each page (``sections[]``) has ``displayName``, a page canvas size
  (``width``/``height``, typically 1280x720), and ``visualContainers[]``.
- Each visual container's own ``config`` is a *second*, nested JSON-encoded
  string (not a dict) holding ``singleVisual.visualType``,
  ``singleVisual.prototypeQuery`` (``From`` maps a short alias to the real
  table/``Entity``; ``Select`` maps each bound field to that alias), and
  optionally a ``vcObjects.title`` override.

Field IDs are resolved via
``Select[].{Column,Measure}.Expression.SourceRef.Source -> From[].Entity`` —
NOT by string-splitting ``Select[].Name`` on ``.``, since that display-facing
name's prefix can diverge from the real ``Entity`` (verified against a real
report: ``Select[].Name == "OTIF.Brand"`` bound to ``Entity == "On Time"``).
This ``Entity`` is exactly the same ``field_id`` convention
``orchestrator.py`` already uses (``field_id = ParsedTable.name``), so a
parsed visual's ``field_ids`` cross-join directly against
``mappings.list_mappings`` with no new id scheme needed.

A visual type this module doesn't recognize still renders, just bucketed
into the ``"other"`` category rather than raising — the goal is a best-effort
wireframe, never a reason to block the trace/ingest pipeline this hangs off
of (callers should treat any exception here as "no layout preview available",
never as a session-failing error — see ``orchestrator.start_session``).

CAVEAT: this format is undocumented and has drifted across PowerBI Desktop
versions in the past; if it drifts again, expect ``LayoutParseError`` or a
page with zero visuals, not a crash.
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

VisualCategory = Literal["chart", "table", "card", "filter", "other"]

_LAYOUT_ENTRY = "Report/Layout"

_CATEGORY_BY_VISUAL_TYPE: dict[str, VisualCategory] = {
    "barChart": "chart",
    "columnChart": "chart",
    "clusteredBarChart": "chart",
    "clusteredColumnChart": "chart",
    "stackedBarChart": "chart",
    "stackedColumnChart": "chart",
    "hundredPercentStackedBarChart": "chart",
    "hundredPercentStackedColumnChart": "chart",
    "lineChart": "chart",
    "areaChart": "chart",
    "stackedAreaChart": "chart",
    "lineStackedColumnComboChart": "chart",
    "lineClusteredColumnComboChart": "chart",
    "pieChart": "chart",
    "donutChart": "chart",
    "treemap": "chart",
    "scatterChart": "chart",
    "waterfallChart": "chart",
    "funnel": "chart",
    "gauge": "chart",
    "ribbonChart": "chart",
    "histogram": "chart",
    "map": "chart",
    "filledMap": "chart",
    "shapeMap": "chart",
    "azureMap": "chart",
    "decompositionTreeVisual": "chart",
    "keyDriversVisual": "chart",
    "tableEx": "table",
    "table": "table",
    "pivotTable": "table",
    "matrix": "table",
    "card": "card",
    "cardVisual": "card",
    "multiRowCard": "card",
    "kpi": "card",
    "slicer": "filter",
    "advancedSlicerVisual": "filter",
    "actionButton": "other",
    "textbox": "other",
    "image": "other",
    "basicShape": "other",
    "shape": "other",
}


# Projection roles, shared by orchestrator.py (which measures/columns need
# column-level confirmation) and widget_mapper.py (how to slot a confirmed
# binding into a chart's axes at ingest time). Verified against this
# workspace's own real sample reports — see docs/adr/0006-...md's follow-up.
VALUE_ROLES = frozenset({"Y", "Y2", "Values", "Data"})
CATEGORY_ROLES = frozenset({"Category"})
SERIES_ROLES = frozenset({"Series"})


def _categorize(visual_type: str | None) -> VisualCategory:
    if not visual_type:
        return "other"
    known = _CATEGORY_BY_VISUAL_TYPE.get(visual_type)
    if known is not None:
        return known
    lowered = visual_type.lower()
    if "chart" in lowered or "map" in lowered or "gauge" in lowered or "funnel" in lowered:
        return "chart"
    if "table" in lowered or "matrix" in lowered:
        return "table"
    if "card" in lowered or "kpi" in lowered:
        return "card"
    if "slicer" in lowered:
        return "filter"
    return "other"


@dataclass(frozen=True)
class VisualFieldBinding:
    """One role's binding within a visual — e.g. the "Y" role of a bar chart
    bound to a specific column or DAX measure. This is the detail
    ``field_ids`` (below) intentionally throws away for the wireframe
    preview, but that ``chart_builder``/``_charted_measures`` need: knowing
    *which* column a visual's value axis uses, and whether it's a raw
    ``Column`` (real data, safe to aggregate) or a ``Measure`` (a DAX
    calculation that must be separately confirmed — see
    ``docs/adr/0006-...md``'s follow-up and ``orchestrator._charted_measures``).

    A THIRD shape exists beyond a plain ``Column`` or a named ``Measure``:
    PowerBI lets a visual apply an aggregation function directly to a raw
    column with no named DAX measure behind it at all (drag a numeric column
    onto a chart's Value well — PowerBI auto-wraps it, e.g.
    ``CountNonNull(UD.Days Late Power BI)``). Verified against a real
    uploaded report: a production chart's own Y-axis value used exactly this
    shape and was being silently dropped entirely (neither ``Column`` nor
    ``Measure`` nor ``HierarchyLevel`` matched, so the binding never made it
    into the tuple below at all). ``agg_hint`` carries the PowerBI-side
    aggregation function name for this case (``None`` for a plain column or
    a genuine named measure) — surfaced in the tracing prompt so the agent
    knows this column needs a real aggregate expression, not just a 1:1
    passthrough check."""

    role: str
    table: str
    column: str
    display_name: str
    is_measure: bool
    agg_hint: str | None = None


@dataclass(frozen=True)
class ParsedVisual:
    id: str
    visual_type: str
    category: VisualCategory
    x: float
    y: float
    width: float
    height: float
    title: str | None
    field_ids: tuple[str, ...]
    bindings: tuple[VisualFieldBinding, ...]


@dataclass(frozen=True)
class ParsedPage:
    name: str
    display_name: str
    width: float
    height: float
    visuals: tuple[ParsedVisual, ...]


@dataclass(frozen=True)
class ParsedLayout:
    pages: tuple[ParsedPage, ...]


class LayoutParseError(Exception):
    pass


def parse_report_layout(path: str | Path) -> ParsedLayout:
    """Blocking (zip + json). Run via ``asyncio.to_thread``, like ``parse_pbix``.

    Best-effort: unlike ``parse_pbix`` (load-bearing for lineage tracing —
    a failure there fails the whole session), a failure here should only
    mean "no layout preview available", never fail the session itself.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            raw = archive.read(_LAYOUT_ENTRY)
    except (KeyError, zipfile.BadZipFile, OSError) as error:
        raise LayoutParseError(f"could not read {_LAYOUT_ENTRY!r} from {path!r}: {error}") from error

    try:
        data = json.loads(raw.decode("utf-16-le"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LayoutParseError(f"could not decode {_LAYOUT_ENTRY!r} as UTF-16LE JSON: {error}") from error

    if not isinstance(data, dict):
        raise LayoutParseError(f"{_LAYOUT_ENTRY!r} did not contain a JSON object")

    pages = tuple(_parse_section(section) for section in data.get("sections") or [])
    return ParsedLayout(pages=pages)


def _parse_section(section: dict[str, Any]) -> ParsedPage:
    visuals = tuple(
        visual
        for visual in (_parse_visual_container(vc) for vc in section.get("visualContainers") or [])
        if visual is not None
    )
    return ParsedPage(
        name=str(section.get("name") or ""),
        display_name=str(section.get("displayName") or section.get("name") or "Untitled page"),
        width=float(section.get("width") or 1280),
        height=float(section.get("height") or 720),
        visuals=visuals,
    )


def _parse_visual_container(vc: dict[str, Any]) -> ParsedVisual | None:
    try:
        config = json.loads(vc.get("config") or "{}")
    except json.JSONDecodeError:
        return None
    single_visual = config.get("singleVisual")
    if not isinstance(single_visual, dict):
        # Visual groups, textboxes without a singleVisual, and other
        # non-data containers — out of scope for a v1 field-lineage wireframe.
        return None

    visual_type = str(single_visual.get("visualType") or "")
    prototype_query = single_visual.get("prototypeQuery") or {}
    field_ids = _resolve_field_ids(prototype_query)
    bindings = _resolve_bindings(single_visual, prototype_query)
    title = _extract_title(config) or _fallback_title(single_visual)

    return ParsedVisual(
        id=str(config.get("name") or ""),
        visual_type=visual_type,
        category=_categorize(visual_type),
        x=float(vc.get("x") or 0),
        y=float(vc.get("y") or 0),
        width=float(vc.get("width") or 0),
        height=float(vc.get("height") or 0),
        title=title,
        field_ids=field_ids,
        bindings=bindings,
    )


def _resolve_field_ids(prototype_query: dict[str, Any]) -> tuple[str, ...]:
    """Map each bound field back to its real source table (``Entity``) via
    the query's own alias table (``From``) — not by parsing ``Select[].Name``,
    whose display-facing prefix can diverge from the real table name (verified
    against a real report: ``Name == "OTIF.Brand"`` bound to
    ``Entity == "On Time"``, the same ``field_id`` this app already traces)."""
    entity_by_alias = {
        source["Name"]: source["Entity"]
        for source in prototype_query.get("From") or []
        if "Name" in source and "Entity" in source
    }
    field_ids: list[str] = []
    for select in prototype_query.get("Select") or []:
        ref = select.get("Column") or select.get("Measure") or select.get("HierarchyLevel")
        if not isinstance(ref, dict):
            continue
        alias = ref.get("Expression", {}).get("SourceRef", {}).get("Source")
        entity = entity_by_alias.get(alias)
        if entity and entity not in field_ids:
            field_ids.append(entity)
    return tuple(field_ids)


def _aggregation_function_hint(select_name: str | None) -> str | None:
    """PowerBI's own auto-generated ``Select[].Name`` embeds the aggregation
    function the visual applies on-the-fly to a raw column with no named DAX
    measure behind it at all — e.g. ``"CountNonNull(UD.Days Late Power BI)"``
    -> ``"CountNonNull"``. Not a numeric ``Aggregation.Function`` enum
    decode (unnecessary — the readable name is already sitting right there)."""
    if not select_name:
        return None
    match = re.match(r"^([A-Za-z]+)\(", select_name)
    return match.group(1) if match else None


def _resolve_bindings(single_visual: dict[str, Any], prototype_query: dict[str, Any]) -> tuple[VisualFieldBinding, ...]:
    """Per-role field bindings (which column/measure sits on, e.g., a chart's
    "Y" axis vs. its "Category" axis) — unlike ``_resolve_field_ids`` (which
    only needs "which tables does this visual touch" for the wireframe's
    mapped-status coloring), this preserves the role and the raw-Column-vs-
    DAX-Measure distinction, since only a raw Column's value can be safely
    charted without further confirmation (see ``VisualFieldBinding``).

    A ``Select`` entry can ALSO carry an ``Aggregation`` wrapper instead of a
    bare ``Column``/``Measure``/``HierarchyLevel`` (PowerBI auto-aggregating
    a raw column dragged onto a chart's Value well, with no named DAX
    measure at all) — verified against a real uploaded report where this
    was silently dropping an actual chart's Y-axis value entirely, since
    none of the three original keys matched. Unwrapped here via
    ``Aggregation.Expression``, one level deeper than the plain case."""
    entity_by_alias = {
        source["Name"]: source["Entity"]
        for source in prototype_query.get("From") or []
        if "Name" in source and "Entity" in source
    }
    select_by_name = {select["Name"]: select for select in prototype_query.get("Select") or [] if select.get("Name")}

    bindings: list[VisualFieldBinding] = []
    for role, entries in (single_visual.get("projections") or {}).items():
        for entry in entries or []:
            query_ref = entry.get("queryRef")
            select = select_by_name.get(query_ref)
            if not select:
                continue
            is_measure = "Measure" in select
            agg_hint: str | None = None
            ref = select.get("Column") or select.get("Measure") or select.get("HierarchyLevel")
            if ref is None and isinstance(select.get("Aggregation"), dict):
                agg_expression = select["Aggregation"].get("Expression") or {}
                ref = agg_expression.get("Column") or agg_expression.get("Measure")
                if isinstance(ref, dict):
                    is_measure = "Measure" in agg_expression
                    agg_hint = _aggregation_function_hint(select.get("Name"))
            if not isinstance(ref, dict):
                continue
            alias = ref.get("Expression", {}).get("SourceRef", {}).get("Source")
            table = entity_by_alias.get(alias)
            column = ref.get("Property")
            if not table or not column:
                continue
            display_name = select.get("NativeReferenceName") or column
            bindings.append(
                VisualFieldBinding(
                    role=str(role),
                    table=table,
                    column=str(column),
                    display_name=str(display_name),
                    is_measure=is_measure,
                    agg_hint=agg_hint,
                )
            )
    return tuple(bindings)


def _extract_title(config: dict[str, Any]) -> str | None:
    title_objects = (config.get("vcObjects") or {}).get("title")
    if not title_objects:
        return None
    for obj in title_objects:
        literal = (obj.get("properties") or {}).get("text", {}).get("expr", {}).get("Literal", {}).get("Value")
        if literal:
            return _strip_dax_literal_quotes(str(literal))
    return None


def _strip_dax_literal_quotes(value: str) -> str:
    # DAX literal string values are wrapped in single quotes, e.g. "'My Title'".
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1]
    return value


def _fallback_title(single_visual: dict[str, Any]) -> str | None:
    """No custom title override — every visual observed in this workspace's
    real sample reports lacks one — so fall back to the primary projection's
    human-facing field name."""
    projections = single_visual.get("projections") or {}
    for role in ("Y", "Values", "Data", "Category"):
        entries = projections.get(role)
        if entries:
            query_ref = entries[0].get("queryRef")
            if query_ref:
                return _native_reference_name(single_visual, query_ref) or query_ref
    return None


def _native_reference_name(single_visual: dict[str, Any], query_ref: str) -> str | None:
    for select in (single_visual.get("prototypeQuery") or {}).get("Select") or []:
        if select.get("Name") == query_ref:
            name = select.get("NativeReferenceName")
            return str(name) if name else None
    return None
