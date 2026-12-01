"""Build a backend-driven canvas widget tree.

The agent describes the canvas as an ordered list of *section specs* — each a
small dict like ``{"kind": "trend", "metricName": ...}`` or ``{"kind":
"dataChart", "domain": ..., "query": {...}}``. This module turns that list
into the JSON widget tree the frontend renders: it owns layout, report
parameters, the read-through cache and the note section, and dispatches every
data-backed kind to whoever registered it (``framework.sections``).

The frontend renderer is intentionally dumb: it knows a handful of generic
node types (Card, Markdown, Title, Text, Chart, Table, Badge, …) and renders
them directly. ``Chart`` nodes carry a full Highcharts ``options`` object
pre-assembled by ``framework.widgets``; ``Table`` nodes carry plain row/column
dicts. New chart kinds are backend-only work.

Which section kinds exist depends on the installed data domains — see
``docs/architecture/capability-framework.md``. The capability itself owns only
``note`` (static markdown, or a live template+bindings note resolved by the
domain that claims each binding's source) and the generic dataset-backed kinds
in ``canvas_datasets``.
"""

from __future__ import annotations

from typing import Any

from central_reporting_agent.framework import bindings as framework_bindings
from central_reporting_agent.framework import sections
from central_reporting_agent.framework.widgets import round_value as _round, title_for as _title_for
from central_reporting_core.query_cache import query_cache

CANVAS_CACHE_VERSION = 3


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


# Report-generator parameters (a from/till date range plus the same
# enterprise dimensions _resolve_slice_filters already understands) applied
# across a whole canvas/dashboard at render time — see _apply_report_params.
REPORT_PARAM_KEYS = ("fromDate", "tillDate", "brand", "opu", "site", "category")
_REPORT_PARAM_TO_SPEC_KEY = {"fromDate": "startDate", "tillDate": "endDate"}
_REPORT_PARAM_DIMENSION_KEYS = ("brand", "opu", "site", "category")


def _apply_report_params(spec: dict[str, Any], report_params: dict[str, Any] | None) -> dict[str, Any]:
    """Merge report-generator parameters into one section spec before it's
    built — the parameterized replacement for the old auto_update on/off
    toggle: instead of storing a whole rendered widget tree, only these few
    small values are persisted, and the widget tree is rebuilt live from them
    every time (see saved_canvases.py's module docstring).

    The date range always overrides whatever the section spec itself set —
    "state as of this date" is a whole-report concept, not a per-widget one.
    Dimensional filters (brand/opu/site/category) only fill in when the
    section doesn't already scope that dimension itself, so a widget
    deliberately authored for one brand/site isn't silently reassigned to
    another — the same "widget's own value wins, report params fill the
    gaps" precedent already used by the Sandbox dashboard's global filters
    (see apps/frontend/components/WidgetRenderer.tsx).
    """
    if not report_params:
        return spec
    merged = dict(spec)
    for param_key, spec_key in _REPORT_PARAM_TO_SPEC_KEY.items():
        if report_params.get(param_key):
            merged[spec_key] = report_params[param_key]
    for key in _REPORT_PARAM_DIMENSION_KEYS:
        if report_params.get(key) and not merged.get(key):
            merged[key] = report_params[key]
    return merged


async def build_canvas(
    sections: list[dict[str, Any]] | None,
    report_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Turn a list of section specs into a widget tree.

    The result is always a ``Card`` root whose ``children`` are the
    rendered sections in order. Sections that fail to build are
    skipped — never raised — so a single bad spec doesn't blank the
    whole canvas. ``report_params``, when given, applies a from/till date
    range and enterprise filters across every section (see
    ``_apply_report_params``) — this always re-queries live; nothing here
    is ever baked into a stored snapshot.
    """
    children: list[dict[str, Any]] = []
    for spec in sections or []:
        if not isinstance(spec, dict):
            continue
        try:
            node = await _build_section(_apply_report_params(spec, report_params))
        except Exception:
            continue
        if node is None:
            continue
        # A section can return multiple nodes (e.g. a chart wrapped with
        # a Title + caption). Allow flat lists.
        if isinstance(node, list):
            children.extend(n for n in node if n)
        else:
            children.append(node)
    return {"type": "Card", "children": children}


async def preflight_canvas_sections(sections: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Check whether each live section can currently render.

    This deliberately uses the same builders as ``build_canvas`` rather than
    maintaining a second set of data queries for the scheduler.  A ``None``
    node means the binding has no usable data; an exception means its binding
    or source failed.  The public canvas renderer still keeps its resilient
    behaviour of skipping an individual bad section.
    """
    results: list[dict[str, Any]] = []
    for index, spec in enumerate(sections or []):
        if not isinstance(spec, dict):
            results.append({"index": index, "kind": "unknown", "status": "invalid"})
            continue
        kind = str(spec.get("kind") or "unknown")
        try:
            node = await _build_section(spec)
        except Exception as error:
            results.append(
                {
                    "index": index,
                    "kind": kind,
                    "status": "error",
                    "detail": _safe_preflight_error(error),
                }
            )
            continue
        results.append(
            {
                "index": index,
                "kind": kind,
                "status": "ready" if node is not None else "no_data",
            }
        )
    return results


def _safe_preflight_error(error: Exception) -> str:
    """Keep scheduler audit rows useful without persisting connection detail."""
    return " ".join(str(error).split())[:240] or type(error).__name__


# ---------------------------------------------------------------------------
# Section dispatch
# ---------------------------------------------------------------------------


async def _build_section(spec: dict[str, Any]) -> dict[str, Any] | list[dict[str, Any]] | None:
    """Render one data-backed section from the shared read-through cache."""
    tables = _section_cache_tables(spec)
    if not tables:
        return await _build_section_uncached(spec)
    return await query_cache.get_or_set(
        "canvas:section",
        {"version": CANVAS_CACHE_VERSION, "spec": spec},
        lambda: _build_section_uncached(spec),
        tables=tables,
    )


def _section_cache_tables(spec: dict[str, Any]) -> tuple[str, ...]:
    """Every table a section's query reads, asked of whoever owns the kind."""
    section_kind = sections.get(spec.get("kind"))
    if section_kind is None or section_kind.cache_tables is None:
        return ()
    return section_kind.cache_tables(spec)


async def _build_section_uncached(spec: dict[str, Any]) -> dict[str, Any] | list[dict[str, Any]] | None:
    section_kind = sections.get(spec.get("kind"))
    if section_kind is None:
        return None
    return await section_kind.build(spec)


# ---------------------------------------------------------------------------
# Shared: note (static markdown, or live template+bindings from either domain)
# ---------------------------------------------------------------------------


async def _build_note(spec: dict[str, Any]) -> dict[str, Any] | None:
    """Build a note section.

    Two shapes:
      - {"markdown": "..."} — static prose, rendered as-is.
      - {"template": "... {key} ...", "bindings": {key: {source?:
         "metric"|"dbx", ...}}} — the body is computed fresh on every render
        by resolving each binding against live metric-warehouse or DBX data
        (depending on `source`, inferred from binding shape when omitted) and
        substituting it into the template, so a note that states a number
        never goes stale the way a static markdown note would.
    """
    md = spec.get("markdown")
    template = spec.get("template")
    bindings = spec.get("bindings")

    if isinstance(template, str) and template.strip() and isinstance(bindings, dict):
        values: dict[str, str] = {}
        for key, raw_binding in bindings.items():
            result = await _resolve_note_binding(raw_binding)
            values[key] = _format_binding_value(result.value) if result.ok else "—"
        try:
            md = template.format(**values)
        except (KeyError, ValueError, IndexError):
            # Leave the template's own text in place rather than blank the
            # section — a placeholder left un-substituted is more useful to
            # the user than losing the note entirely.
            md = template

    if not isinstance(md, str) or not md.strip():
        return None
    title = _title_for(spec)
    if not title:
        return {"type": "Markdown", "value": md}
    return {
        "type": "Card",
        "children": [
            {"type": "Title", "value": title},
            {"type": "Markdown", "value": md},
        ],
    }


async def _resolve_note_binding(raw: dict[str, Any]) -> Any:
    """Hand one binding to the domain that claims its source."""
    return await framework_bindings.resolve(raw)


def _format_binding_value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return f"{_round(value)}"
    return str(value)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Section-kind registration
# ---------------------------------------------------------------------------


def _note_cache_tables(spec: dict[str, Any]) -> tuple[str, ...]:
    bindings = spec.get("bindings")
    if not isinstance(bindings, dict):
        return ()
    tables: set[str] = set()
    for binding in bindings.values():
        tables.update(framework_bindings.cache_tables(binding))
    return tuple(sorted(tables))


def _register_section_kinds() -> None:
    """The kinds Canvas owns itself. Everything data-backed comes from the
    installed domains; ``note`` is the one section with no source of its own."""
    sections.register_core("note", _build_note, cache_tables=_note_cache_tables)

    from central_reporting_agent import canvas_datasets

    canvas_datasets.register()


_register_section_kinds()
