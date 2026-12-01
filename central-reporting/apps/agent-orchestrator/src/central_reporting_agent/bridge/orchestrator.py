"""Ties together parsing, lineage tracing, HITL resolution, and ingestion for
one Source Bridge session. FastAPI route handlers in ``main.py`` stay thin
wrappers around the functions here, matching this workspace's convention of
keeping business logic in dedicated modules (``saved_dashboards.py``,
``dashboard_readiness.py``) rather than inline in route bodies.

The session's status is always derived from durable state after each step —
``mappings.unresolved_field_count()`` plus ``questions.open_question_count()``
decide awaiting_human vs resolved — never from trying to control how many
tool calls Claude makes inside one turn (a single ``client.query()`` call
already runs its own multi-tool-call agentic loop; see
claude_runtime/claude_provider.py).

Every table that survives the "is this even a real report table" filter goes
to the live Claude agent, whether or not its Power Query M source could be
statically classified as Postgres — the static classification is advisory
context in the prompt (a hint to verify, or a note that none exists), never a
gate that skips the agent. Giving up locally without the agent ever searching
the database is exactly the failure mode this is built to avoid.
"""

from __future__ import annotations

import asyncio
import os
import logging
import re
from typing import Any

from central_reporting_core.db import use_postgres_dialect

from central_reporting_agent import interaction_events
from central_reporting_agent.bridge import (
    chat_surface,
    column_confirmation,
    domain_packs,
    known_mappings,
    mappings,
    po_adherence_tools,
    questions,
    sessions,
)
from central_reporting_agent.bridge.activity import registry as activity_registry
from central_reporting_agent.bridge.canvas import adherence_packs
from central_reporting_agent.bridge.canvas.widget_mapper import build_dashboard_payload, build_visual_widgets
from central_reporting_agent.bridge.claude_runtime.provider import create_bridge_agent_provider
from central_reporting_agent.bridge.coverage import compute_coverage
from central_reporting_agent.bridge.ingest import create_dashboard
from central_reporting_agent.bridge.pbix.layout_parser import (
    VALUE_ROLES,
    LayoutParseError,
    ParsedLayout,
    parse_report_layout,
)
from central_reporting_agent.bridge.pbix.m_classifier import POSTGRES, classify_origin
from central_reporting_agent.bridge.pbix.parser import ParsedMeasure, ParsedReport, PbixParseError, parse_pbix

LOGGER = logging.getLogger(__name__)

# PowerBI's own auto-generated calendar/date-hierarchy tables — an internal
# modeling artifact, never a real report table with an external source to
# trace. Matched by PowerBI's own naming convention (a GUID suffix), not
# excluded via the same fuzzy/backup-test heuristic used for real tables.
_POWERBI_INTERNAL_TABLE_RE = re.compile(
    r"^(LocalDateTable|DateTableTemplate)_[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class OrchestratorError(Exception):
    pass


def _is_powerbi_internal_table(table_name: str) -> bool:
    return bool(_POWERBI_INTERNAL_TABLE_RE.match(table_name))


def _measures_by_table(report: ParsedReport) -> dict[str, list[Any]]:
    by_table: dict[str, list[Any]] = {}
    for measure in report.measures:
        by_table.setdefault(measure.table, []).append(measure)
    return by_table


def _charted_measures(report: ParsedReport, layout: ParsedLayout | None) -> dict[str, list[ParsedMeasure]]:
    """Which DAX measures actually need column-level lineage — only those
    bound to a chart/card/pivot visual's *value* role somewhere in the parsed
    layout. Most measures in a real report are formatting helpers (conditional
    colors, drill-through targets) that never appear as a plotted value and
    don't need a human to confirm anything about them.

    Keyed by the table (``field_id``) the measure is defined on, since that's
    the scope a human confirms it within (see ``mappings.resolve_measure`` —
    a measure's column must live in its own already-confirmed table)."""
    if layout is None:
        return {}
    measures_by_key = {(measure.table, measure.name): measure for measure in report.measures}
    charted: dict[str, list[ParsedMeasure]] = {}
    seen: set[tuple[str, str]] = set()
    for page in layout.pages:
        for visual in page.visuals:
            for binding in visual.bindings:
                if not binding.is_measure or binding.role not in VALUE_ROLES:
                    continue
                key = (binding.table, binding.column)
                if key in seen:
                    continue
                measure = measures_by_key.get(key)
                if measure is None:
                    continue
                seen.add(key)
                charted.setdefault(binding.table, []).append(measure)
    return charted


def _charted_measures_to_state(charted: dict[str, list[ParsedMeasure]]) -> dict[str, list[dict[str, str]]]:
    """Reduce ``_charted_measures``'s output to JSON-safe dicts for
    ``state_json`` — computed once at parse time (``start_session``) and read
    back by ``_pending_charted_measures`` on every resume, rather than
    re-running ``parse_pbix`` (a multi-second pbixray unpack) on every single
    field confirmation. Small: only measures actually bound to a chart/card
    value role survive ``_charted_measures``'s filter."""
    return {
        field_id: [{"name": m.name, "expression": m.expression} for m in measures]
        for field_id, measures in charted.items()
    }


def _visual_field_ids(layout: ParsedLayout | None) -> set[str]:
    """Every table (``field_id``) actually referenced by at least one visual
    anywhere in the parsed report — the report's real "what's actually
    shown" surface, as opposed to every table sitting in the semantic model.
    Many real reports carry tables imported for an earlier iteration, a
    staging step, or a calculation no longer displayed anywhere (verified
    against a real uploaded report: 15 of 17 semantic-model tables were
    never bound to a single visual on any page — 3 of those weren't even
    PowerBI's own internal date tables) — those have nothing for the report
    to show, so tracing them back to a source table wastes the agent's
    (and the human's) attention on something ``widget_mapper.py`` could
    never build a widget from anyway, since every widget there is built
    from a visual's own confirmed bindings, never from a resolved table in
    isolation."""
    if layout is None:
        return set()
    field_ids: set[str] = set()
    for page in layout.pages:
        for visual in page.visuals:
            field_ids.update(visual.field_ids)
    return field_ids


def _report_context_by_table(layout: ParsedLayout | None, *, max_visuals_per_table: int = 3) -> dict[str, list[str]]:
    """Real report-page context for each table, keyed by ``field_id`` (table
    name) — the actual visual titles and human-facing column labels this
    table's data is rendered as in the report, straight from ``Report/Layout``
    (see ``layout_parser.py``), not the semantic model's internal names.

    This is the report-first signal the tracing prompt is built around: a
    business user recognizes a chart titled "Days Late Per Batch (Workdays)"
    with a "Days Late" column, not a table named ``txn_metric_dtl`` or a DAX
    measure called ``[Days Late Power BI]``. Feeding that real vocabulary into
    the trace prompt — ahead of the semantic model's own names — is what lets
    the agent search/reason about a table the way a human reading the report
    would, instead of starting from PowerBI's internal naming. Returns ``{}``
    when layout parsing failed or found nothing — callers must treat this as
    optional enrichment, never a requirement (see ``start_session``)."""
    if layout is None:
        return {}
    context: dict[str, list[str]] = {}
    for page in layout.pages:
        for visual in page.visuals:
            labels_by_table: dict[str, list[str]] = {}
            for binding in visual.bindings:
                labels_by_table.setdefault(binding.table, []).append(binding.display_name)
            if not labels_by_table:
                # No resolved per-role bindings (e.g. a slicer, or a visual
                # type this parser doesn't decode roles for) — still
                # attribute the visual to its table(s) via field_ids alone,
                # just without column labels.
                for table in visual.field_ids:
                    labels_by_table.setdefault(table, [])
            title = visual.title or f"an untitled {visual.category} visual"
            for table, labels in labels_by_table.items():
                distinct_labels = list(dict.fromkeys(labels))
                label_text = f" — columns shown: {', '.join(distinct_labels)}" if distinct_labels else ""
                entry = f"page {page.display_name!r}, visual {title!r} ({visual.category}){label_text}"
                context.setdefault(table, []).append(entry)
    return {table: entries[:max_visuals_per_table] for table, entries in context.items()}


def _layout_to_state(layout: ParsedLayout) -> dict[str, Any]:
    """Reduce dataclasses to plain JSON-safe dicts/lists for ``state_json``.

    Includes per-role ``bindings`` (not just ``field_ids``) — the
    layout-preview UI only ever needed table membership for its mapped-status
    coloring, but ``widget_mapper.py`` (ingest time) and the column-binding
    confirmation prompt below (trace time) both need to know exactly which
    column each visual's role bound to, and whether it was a raw ``Column``
    or a DAX ``Measure`` — the detail ``field_ids`` alone throws away."""
    return {
        "pages": [
            {
                "name": page.name,
                "display_name": page.display_name,
                "width": page.width,
                "height": page.height,
                "visuals": [
                    {
                        "id": visual.id,
                        "visual_type": visual.visual_type,
                        "category": visual.category,
                        "x": visual.x,
                        "y": visual.y,
                        "width": visual.width,
                        "height": visual.height,
                        "title": visual.title,
                        "field_ids": list(visual.field_ids),
                        "bindings": [
                            {
                                "role": b.role,
                                "table": b.table,
                                "column": b.column,
                                "display_name": b.display_name,
                                "is_measure": b.is_measure,
                                "agg_hint": b.agg_hint,
                            }
                            for b in visual.bindings
                        ],
                    }
                    for visual in page.visuals
                ],
            }
            for page in layout.pages
        ]
    }


def _report_visible_sample_rows(sample_rows: list[dict[str, Any]], visible_columns: set[str]) -> list[dict[str, Any]]:
    """Restrict a table's cached sample rows to only the columns the report
    actually displays on some visual, before that data ever reaches the
    tracing prompt or gets persisted for later column-confirmation turns.

    A real uploaded report's "On Time"/"UD" tables carried 26/23 semantic-model
    columns each, but only 14/15 of those appear on any visual — the rest
    (``Quantity Requested``, ``Quantity Delivered``, ``Supply Model Category
    Code``, ...) are model-only fields the report never shows. Feeding their
    real values to the agent as "evidence" let it match/rank a candidate
    destination table by columns nobody asked to trace at all — confirmed
    against the real file: a wrong-table candidate scored competitively
    specifically because its columns matched those never-shown fields.
    ``visible_columns`` empty means the layout had no non-measure bindings
    for this table at all (never happens for an already report-usage-filtered
    traceable table, but mirrors this module's other "empty means: don't
    filter" fallback for safety) — falls back to every column rather than
    silently emptying every sample row.
    """
    if not visible_columns:
        return sample_rows
    filtered = [{k: v for k, v in row.items() if k in visible_columns} for row in sample_rows]
    return [row for row in filtered if row]


def _non_measure_bindings_by_table(layout: ParsedLayout | None) -> dict[str, list[dict[str, Any]]]:
    """Every plain (non-DAX) column binding across all visuals, deduped by
    (table, column) — mirrors ``_charted_measures``'s shape/dedup logic, but
    for the raw columns a report displays as-is rather than the DAX measures
    it plots. These need the same "verify against real data, backtrack a
    transformation if values don't match" treatment as a chart measure does —
    a report column is not automatically a safe 1:1 passthrough just because
    it isn't DAX-sourced."""
    if layout is None:
        return {}
    by_table: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, str]] = set()
    for page in layout.pages:
        for visual in page.visuals:
            for binding in visual.bindings:
                if binding.is_measure:
                    continue
                key = (binding.table, binding.column)
                if key in seen:
                    continue
                seen.add(key)
                by_table.setdefault(binding.table, []).append(
                    {"column": binding.column, "display_name": binding.display_name, "agg_hint": binding.agg_hint}
                )
    return by_table


async def start_session(*, owner_id: str, session_id: str) -> None:
    """Extract the uploaded PBIX and hand every real table to the Claude
    session for one trace turn — the agent decides per table whether to
    verify a Power Query hint, search the schema, ask which schema to check,
    or record/propose a mapping. Runs as a background task — the caller gets
    the session id back immediately from the upload endpoint and follows
    progress over SSE.
    """
    session = await sessions.get_session(owner_id, session_id)
    if session is None:
        return
    try:
        await sessions.update_session(owner_id=owner_id, session_id=session_id, status="extracting")
        await activity_registry.publish(session_id, "extracting")

        upload = await sessions.get_upload(owner_id, session["upload_id"])
        if upload is None:
            raise OrchestratorError("the upload for this session no longer exists")

        report = await asyncio.to_thread(parse_pbix, upload["storage_path"])
        measures_by_table = _measures_by_table(report)

        layout: ParsedLayout | None = None
        try:
            layout = await asyncio.to_thread(parse_report_layout, upload["storage_path"])
        except LayoutParseError:
            # Best-effort visual wireframe — this reads an undocumented,
            # reverse-engineered PowerBI format (see layout_parser.py's
            # module docstring), so a failure here must never fail the
            # session the way a real parse_pbix failure does; the trace
            # prompt just falls back to semantic-model-only context below,
            # and the preview UI has nothing to show.
            LOGGER.warning("Source Bridge session %s: could not parse Report/Layout", session_id)
        report_context_by_table = _report_context_by_table(layout)

        # A table is the unit that actually needs tracing back to a source
        # table — many real reports (e.g. one of this workspace's own sample
        # files) define zero named DAX measures at all, relying on implicit
        # per-visual aggregations instead, so resolving per-measure would
        # miss most of the report.
        internal_count = 0
        unused_in_report_count = 0
        visual_field_ids = _visual_field_ids(layout)
        column_bindings_state = _non_measure_bindings_by_table(layout)
        visible_columns_by_table = {
            table_name: {b["column"] for b in bindings} for table_name, bindings in column_bindings_state.items()
        }
        traceable_tables = []
        for table in report.tables:
            if not table.columns:
                continue
            if _is_powerbi_internal_table(table.name):
                internal_count += 1
                continue
            # Only filter by report usage when the layout actually told us
            # what's used — an empty set here means layout parsing failed or
            # found no visuals at all, not "this report uses nothing", so
            # every remaining table stays traceable as a safe fallback (same
            # "best-effort, never block" rule the layout parse itself follows).
            if visual_field_ids and table.name not in visual_field_ids:
                unused_in_report_count += 1
                continue
            traceable_tables.append(table)

        summary_parts = [f"I parsed {upload['original_filename']}: {len(report.tables)} table(s)"]
        if report.measures:
            summary_parts.append(f"and {len(report.measures)} measure(s)")
        summary = " ".join(summary_parts) + "."
        if internal_count:
            summary += f" {internal_count} are PowerBI's own auto-generated date tables — nothing to trace there."
        if unused_in_report_count:
            summary += (
                f" {unused_in_report_count} exist in the model but aren't used in any report visual — "
                "skipping those too."
            )
        summary += f" I'll investigate the remaining {len(traceable_tables)} against the database myself."
        await activity_registry.publish(session_id, "info", message=summary)

        prompt_lines = [
            f"Report file: {upload['original_filename']}",
            "",
            "Tables to resolve — for each, follow this priority order:",
            "1. REAL DATA FIRST: if sample rows are shown below, they are actual cached values from this "
            "report (a real PO number, batch number, brand string, etc.) — use them to VERIFY any candidate "
            "table before trusting it: once search_schema/list_tables gives you a plausible table, run "
            "run_readonly_sql (or sample_rows) checking whether it actually contains a row matching one of "
            "these real values (e.g. WHERE po_num = '<the real PO number>'). A candidate confirmed against "
            "real values is far more reliable than one that merely looks right by table/column name — "
            "reject a candidate that doesn't contain the values and keep searching rather than reporting it "
            "as a low-confidence guess.",
            "2. REPORT CONTEXT SECOND: where shown below, 'Appears in the report as' lists this table's real "
            "page/visual titles and the human-facing column labels the report actually displays (from the "
            "report's own Report/Layout, not the semantic model) — this is the vocabulary a business user "
            "recognizes (e.g. a 'Days Late Per Batch' chart's 'Days Late' column) and a strong signal for "
            "search_schema terms and for disambiguating between similarly-named candidate tables.",
            "3. SEMANTIC MODEL AS LAST-RESORT FALLBACK: only when the above leave genuine ambiguity, fall "
            "back to the Power Query M-source hint and the model's own raw column/measure names below.",
            "Don't skip straight to asking or giving up either way. A name-based candidate's similarity "
            "score (however you'd score it) is only a hypothesis to go test, never a verdict by itself — "
            "before calling propose_mapping_candidates for a field that has real sample values available, "
            "you must have actually queried your top 1-2 name-based hypotheses for a real matching row. If "
            "one matches, call record_confident_mapping right away even if the initial name match felt "
            "weak or partial; don't ask a human just because the name similarity alone felt uncertain.",
        ]
        for table in traceable_tables:
            field_id = table.name
            origin = classify_origin(table.m_expression)
            if origin.origin == POSTGRES and origin.schema_hint:
                hint = f"Power Query hints at schema={origin.schema_hint!r}, table={origin.table_hint!r} — verify this."
            elif origin.origin == POSTGRES:
                hint = "Power Query source looks Postgres-shaped but named no specific schema/table — search for it."
            else:
                hint = (
                    f"Power Query source doesn't look like Postgres (looks like {origin.connector_hint or 'something else'}) "
                    "— it may still be mirrored into Postgres under a different name; search before assuming it isn't."
                )
            measure_context = ""
            if field_id in measures_by_table:
                names = ", ".join(m.name for m in measures_by_table[field_id])
                measure_context = f" Measures defined on this table: {names}."

            visible_columns = visible_columns_by_table.get(field_id, set())
            visible_sample_rows = _report_visible_sample_rows(table.sample_rows, visible_columns)
            entry = [f"- {field_id} ({len(visible_columns) or len(table.columns)} columns shown in the report"]
            if visible_columns and len(visible_columns) != len(table.columns):
                entry.append(f", out of {len(table.columns)} in the underlying model")
            entry.append(").")
            if visible_sample_rows:
                entry.append(
                    " Real sample row(s) from this table's actual data — restricted to the columns the "
                    "report actually displays, since a column the report never shows is not real evidence "
                    "for what this table needs to resolve to:"
                )
                for row in visible_sample_rows:
                    entry.append("\n    " + ", ".join(f"{k}={v!r}" for k, v in row.items()))
            else:
                entry.append(" (no real sample data available on this table.)")

            report_context_lines = report_context_by_table.get(field_id, [])
            if report_context_lines:
                entry.append("\n  Appears in the report as:")
                for line in report_context_lines:
                    entry.append(f"\n    - {line}")

            entry.append(f"\n  Fallback context (only if the above leaves ambiguity): {hint}{measure_context}")
            prompt_lines.append("".join(entry))

        injected_packs = await domain_packs.inject_matching_packs(
            owner_id=owner_id, session_id=session_id, report=report, layout=layout
        )
        if injected_packs:
            await activity_registry.publish(
                session_id,
                "info",
                message=(
                    f"Recognized this report as matching {len(injected_packs)} known domain pattern(s) "
                    f"({', '.join(injected_packs)}) — auto-attaching prior domain notes so I don't have to "
                    "rediscover them from scratch."
                ),
            )

        context_docs_list = await sessions.list_context_docs(session_id)
        if context_docs_list:
            names = ", ".join(d["original_filename"] for d in context_docs_list)
            prompt_lines.append(
                f"\nThe human also attached {len(context_docs_list)} supporting document(s): {names}. "
                "These often explain a calculated column or business rule that has no DAX/M-code equivalent "
                "(e.g. a value pre-computed upstream in a spreadsheet). Call read_context_doc when a "
                "table/column/measure's meaning or a proposed source table is unclear — never guess at a "
                "business rule you could instead read."
            )

        # The report owner's own declared data-source map (from their
        # onboarding interview) — leads for the trace, never conclusions,
        # same hint-to-verify tone as everything else in this prompt.
        try:
            from central_reporting_agent import persona as persona_module

            persona_row = await persona_module.get_persona(owner_id)
        except Exception:  # noqa: BLE001 — personalization must never break a trace
            persona_row = None
        declared_sources = (((persona_row or {}).get("summary") or {}).get("declared") or {}).get("data_sources")
        if isinstance(declared_sources, list):
            source_lines = [
                f"- {src.get('name')} ({src.get('system')}): {src.get('tables_hint') or 'no table hint'}"
                for src in declared_sources[:8]
                if isinstance(src, dict) and src.get("name")
            ]
            if source_lines:
                prompt_lines.append(
                    "\nThe report owner's declared data-source map, from their onboarding "
                    "interview — treat these as leads for where this report's tables may "
                    "live, to verify with real queries, never as conclusions:\n" + "\n".join(source_lines)
                )

        layout_state = _layout_to_state(layout) if layout is not None else None
        charted_measures_state = _charted_measures_to_state(_charted_measures(report, layout))
        # Persisted here (not just used transiently in this turn's prompt,
        # unlike before) so resume_after_resolution can still compare a
        # resolved table's real values against the report's own cached
        # sample rows on a LATER turn, without re-running parse_pbix. Filtered
        # to report-visible columns for the same reason the prompt above is —
        # a later confirm_column_binding/propose_measure_sql turn should
        # compare against the same report-real evidence, not the full model.
        table_sample_rows_state = {
            table.name: _report_visible_sample_rows(table.sample_rows, visible_columns_by_table.get(table.name, set()))
            for table in traceable_tables
            if table.sample_rows
        }

        # Merge over a FRESH read, never replace: chat-initiated sessions
        # store their thread linkage (chat_thread_id etc.) in state between
        # session creation and this first big write.
        fresh = await sessions.get_session(owner_id, session_id)
        await sessions.update_session(
            owner_id=owner_id,
            session_id=session_id,
            status="tracing",
            state={
                **((fresh or {}).get("state") or {}),
                "parsed_tables": len(report.tables),
                "parsed_measures": len(report.measures),
                "report_title": upload["original_filename"],
                "traceable_field_ids": [t.name for t in traceable_tables],
                "layout": layout_state,
                "charted_measures": charted_measures_state,
                "column_bindings": column_bindings_state,
                "table_sample_rows": table_sample_rows_state,
            },
        )
        await activity_registry.publish(session_id, "tracing")

        if not traceable_tables:
            await _settle_status_after_turn(owner_id=owner_id, session_id=session_id)
            return

        # Deterministic fast path for a recognized report family: pre-seed
        # every table + measure mapping the verified crosswalk covers, and
        # skip the (minutes-long) agent trace entirely when that covers all
        # traceable tables. Anything not covered falls through to the normal
        # agent turn with the pre-seeded mappings already in place.
        if "po_adherence" in domain_packs.matching_pack_ids(report, layout):
            labels_by_table: dict[str, set[str]] = {t.name: set() for t in traceable_tables}
            if layout is not None:
                for page in layout.pages:
                    for visual in page.visuals:
                        for binding in visual.bindings:
                            if binding.table in labels_by_table and binding.display_name:
                                labels_by_table[binding.table].add(binding.display_name)
            for measure in report.measures:
                if measure.table in labels_by_table:
                    labels_by_table[measure.table].add(measure.name)
            try:
                seeded = await known_mappings.preseed_verified_mappings(
                    session_id=session_id,
                    labels_by_table=labels_by_table,
                )
            except Exception as error:  # noqa: BLE001 — fast path is an optimization; fall back to the agent trace
                LOGGER.warning(
                    "crosswalk pre-seed failed for %s; falling back to the agent trace: %s", session_id, error
                )
                seeded = {"tables": 0, "measures": 0}
            if seeded["tables"]:
                await activity_registry.publish(
                    session_id,
                    "info",
                    message=(
                        f"Pre-seeded {seeded['tables']} table mapping(s) and {seeded['measures']} "
                        "measure translation(s) from the verified PO-adherence crosswalk."
                    ),
                )
                mapped_fields = {m["field_id"] for m in await mappings.list_mappings(session_id)}
                if all(t.name in mapped_fields for t in traceable_tables):
                    await activity_registry.publish(
                        session_id,
                        "info",
                        message="Every traceable table is covered by the verified crosswalk — skipping the agent trace.",
                    )
                    # Resolve DIRECTLY — not via _settle_status_after_turn,
                    # whose column-confirmation retry would launch an agent
                    # turn over the already-seeded bindings. A live run showed
                    # that turn re-confirming (upserting OVER) two crosswalk
                    # measures with wrong translations; the crosswalk IS the
                    # verified surface for this family, so nothing is pending.
                    await sessions.update_session(owner_id=owner_id, session_id=session_id, status="resolved")
                    await activity_registry.publish(
                        session_id,
                        "resolved",
                        message="Every field has a confirmed mapping (verified crosswalk fast path).",
                    )
                    return

        await _run_turn_and_settle(
            owner_id=owner_id,
            session_id=session_id,
            prompt="\n".join(prompt_lines),
            resume_session_id=None,
        )
    except PbixParseError as error:
        await sessions.update_session(owner_id=owner_id, session_id=session_id, status="failed", error_text=str(error))
        await activity_registry.publish(session_id, "failed", error=str(error))
    except Exception as error:  # noqa: BLE001 - a background task; failures must land in session state, not vanish
        LOGGER.exception("Source Bridge session %s failed during start", session_id)
        await sessions.update_session(owner_id=owner_id, session_id=session_id, status="failed", error_text=str(error))
        await activity_registry.publish(session_id, "failed", error=str(error))


async def resume_after_resolution(*, owner_id: str, session_id: str, field_id: str) -> None:
    """Feed a just-resolved field back to the (possibly still-open) Claude
    session as the next turn, then re-settle status from DB state."""
    session = await sessions.get_session(owner_id, session_id)
    if session is None:
        return
    mapping = next((m for m in await mappings.list_mappings(session_id) if m["field_id"] == field_id), None)
    prompt = (
        f"The human resolved {field_id} to "
        f"{mapping['resolved_schema']}.{mapping['resolved_table']}"
        f"{'.' + mapping['resolved_column'] if mapping and mapping.get('resolved_column') else ''}. "
        "Continue tracing any remaining unresolved fields, if any."
        if mapping
        else f"The human resolved {field_id}. Continue tracing any remaining unresolved fields, if any."
    )
    if mapping:
        has_context_docs = bool(await sessions.list_context_docs(session_id))
        prompt += await column_confirmation.pending_confirmation_prompt(
            session=session, field_id=field_id, mapping=mapping, has_context_docs=has_context_docs
        )
    await _run_turn_and_settle(
        owner_id=owner_id,
        session_id=session_id,
        prompt=prompt,
        resume_session_id=session.get("claude_session_id"),
    )


async def resume_after_answer(*, owner_id: str, session_id: str, question_id: str) -> None:
    """Feed the human's free-text answer to an open question back to Claude
    as the next turn — this is not a mapping resolution (there's no concrete
    schema/table yet), just information the agent uses to keep investigating
    the same field (e.g. now searching within the schema it was told)."""
    session = await sessions.get_session(owner_id, session_id)
    if session is None:
        return
    question = await questions.get(session_id, question_id)
    if question is None or question["status"] != "answered":
        return
    prompt = (
        f"Regarding {question['field_id']}: you asked {question['question']!r} — "
        f"the human answered: {question['answer']!r}. Use this to continue investigating that field "
        "(e.g. search_schema within the schema they named, then describe_table/sample_rows on what you "
        "find), then propose or record a mapping, or ask a follow-up if you're still unsure. Also "
        "continue tracing any other remaining unresolved fields."
    )
    await _run_turn_and_settle(
        owner_id=owner_id,
        session_id=session_id,
        prompt=prompt,
        resume_session_id=session.get("claude_session_id"),
    )


_CONTEXT_RESUMABLE_STATUSES = frozenset({"tracing", "awaiting_human", "resolved", "failed"})


async def resume_after_note(*, owner_id: str, session_id: str, note_text: str) -> None:
    """A free-text note the human typed directly (not tied to a specific
    question or field) — persisted via ``sessions.create_context_note`` by
    the caller before this runs. Feeds it back as the next Claude turn so the
    agent can act on it immediately (e.g. re-attempt a field it was stuck on)
    rather than only discovering it next time some other event triggers a
    resume. A no-op turn-wise once a session is terminal (``ingested``/
    ``cancelled``) — the note is still stored, just nothing more will change."""
    session = await sessions.get_session(owner_id, session_id)
    if session is None or session["status"] not in _CONTEXT_RESUMABLE_STATUSES:
        return
    prompt = (
        f"The human added a note: {note_text!r}. This may explain a column/measure's business rule, "
        "resolve something you were unsure about, or clarify an ambiguous mapping. Call read_context_doc "
        "if you need the exact text again, then continue tracing any remaining unresolved fields."
    )
    await _run_turn_and_settle(
        owner_id=owner_id,
        session_id=session_id,
        prompt=prompt,
        resume_session_id=session.get("claude_session_id"),
    )


async def resume_after_context_doc(*, owner_id: str, session_id: str, filename: str) -> None:
    """A supplementary document (Excel/Word/PDF/Markdown/text) attached at any
    point in an active session, not just at upload time — persisted via
    ``sessions.create_context_doc`` by the caller before this runs. Same
    rationale as ``resume_after_note``, just for a file instead of typed
    text: feeds it back as the next Claude turn immediately, rather than only
    discovering it next time some other event triggers a resume."""
    session = await sessions.get_session(owner_id, session_id)
    if session is None or session["status"] not in _CONTEXT_RESUMABLE_STATUSES:
        return
    prompt = (
        f"The human attached a new supplementary document: {filename!r}. Call read_context_doc with this "
        "filename to see its extracted text/formulas — it may explain a column/measure's business rule, "
        "resolve something you were unsure about, or clarify an ambiguous mapping — then continue tracing "
        "any remaining unresolved fields."
    )
    await _run_turn_and_settle(
        owner_id=owner_id,
        session_id=session_id,
        prompt=prompt,
        resume_session_id=session.get("claude_session_id"),
    )


async def retry_after_failure(*, owner_id: str, session_id: str) -> None:
    """Resume a failed session for another turn with no new human input —
    covers the case where a turn errored (typically hitting max_turns mid-
    investigation) before proposing or asking anything for the fields it
    hadn't gotten to yet, so there is no mapping card or question for the
    human to act on that would otherwise trigger a resume."""
    session = await sessions.get_session(owner_id, session_id)
    if session is None or session["status"] != "failed":
        return
    await sessions.update_session(owner_id=owner_id, session_id=session_id, status="tracing")
    await activity_registry.publish(session_id, "tracing")
    prompt = (
        "Your previous turn on this session ended in an error before finishing. Continue tracing any "
        "remaining unresolved fields from where you left off."
    )
    await _run_turn_and_settle(
        owner_id=owner_id,
        session_id=session_id,
        prompt=prompt,
        resume_session_id=session.get("claude_session_id"),
    )


async def _run_turn_and_settle(
    *,
    owner_id: str,
    session_id: str,
    prompt: str,
    resume_session_id: str | None,
) -> None:
    try:
        provider = create_bridge_agent_provider()
        result = await provider.run_turn(session_id=session_id, prompt=prompt, resume_session_id=resume_session_id)
        if result.narration:
            await activity_registry.publish(session_id, "info", message=result.narration)
        # Persist the Claude session id whenever we have one, even if this
        # turn errored — otherwise a resume after a failed turn (hitting
        # max_turns mid-investigation is the common case) loses the SDK-side
        # conversation and forces the agent to re-investigate from scratch,
        # burning through turns again and making the same failure more likely.
        if result.claude_session_id:
            await sessions.update_session(
                owner_id=owner_id,
                session_id=session_id,
                claude_session_id=result.claude_session_id,
            )
        if result.error:
            await sessions.update_session(
                owner_id=owner_id, session_id=session_id, status="failed", error_text=result.error
            )
            await activity_registry.publish(session_id, "failed", error=result.error)
            return
        await _settle_status_after_turn(owner_id=owner_id, session_id=session_id)
    except Exception as error:  # noqa: BLE001 - background task; failures must land in session state
        LOGGER.exception("Source Bridge session %s failed during a Claude turn", session_id)
        await sessions.update_session(owner_id=owner_id, session_id=session_id, status="failed", error_text=str(error))
        await activity_registry.publish(session_id, "failed", error=str(error))


#  A session whose tables are all mapped can still have plain column/measure
# bindings on those tables that were never even attempted (see
# ``column_confirmation.pending_prompt_for_all_resolved_tables``'s docstring
# for the real session that surfaced this: a report's chart-bound columns
# got confirmed, its pivot table's remaining columns never did). Bounded
# retry, not unbounded — this nudges the agent to finish an abandoned list,
# it doesn't loop forever chasing a table the agent has already decided (via
# an open question, or by simply not calling anything) it can't resolve
# further.
_MAX_COLUMN_CONFIRMATION_RETRIES = 2


async def _settle_status_after_turn(*, owner_id: str, session_id: str) -> None:
    unresolved = await mappings.unresolved_field_count(session_id)
    open_questions = await questions.open_question_count(session_id)
    if unresolved > 0 or open_questions > 0:
        await sessions.update_session(owner_id=owner_id, session_id=session_id, status="awaiting_human")
        await activity_registry.publish(
            session_id,
            "awaiting_human",
            unresolved=unresolved,
            open_questions=open_questions,
        )
        return

    session = await sessions.get_session(owner_id, session_id)
    if session is not None:
        retries = int((session.get("state") or {}).get("column_confirmation_retries") or 0)
        if retries < _MAX_COLUMN_CONFIRMATION_RETRIES:
            continuation_prompt = await column_confirmation.pending_prompt_for_all_resolved_tables(
                session=session,
                table_mappings=await mappings.list_mappings(session_id),
                has_context_docs=bool(await sessions.list_context_docs(session_id)),
            )
            if continuation_prompt:
                await sessions.update_session(
                    owner_id=owner_id,
                    session_id=session_id,
                    state={**(session.get("state") or {}), "column_confirmation_retries": retries + 1},
                )
                await activity_registry.publish(
                    session_id,
                    "info",
                    message="Confirming remaining columns/measures before wrapping up...",
                )
                await _run_turn_and_settle(
                    owner_id=owner_id,
                    session_id=session_id,
                    prompt=(
                        "Every report table now resolves to a source table, but some individual "
                        "columns/measures on them were never even ATTEMPTED — no confirmation, no proposal, "
                        "no decline, nothing recorded at all. Go through EVERY item below and make a real "
                        "decision for each one: confirm it yourself (confirm_column_binding, "
                        "confirm_lookup_binding for a joined value, or confirm_measure_sql for a "
                        "filtered/aggregated value) whenever you've verified the real value against real "
                        "report data — prefer this over propose_measure_sql whenever you've actually checked "
                        "a value, not just that the logic looks right. Use propose_measure_sql (human review) "
                        "only when you're confident about the SQL logic but haven't verified an actual value, "
                        "or decline_measure if the logic is genuinely too complex — decline_measure is a "
                        "completely normal, good outcome here, NOT something to avoid. Do not fabricate a "
                        "weak SQL guess and do not open a question just to have submitted something. Only ask "
                        "a question when a human could plausibly supply a business rule you genuinely can't "
                        "infer — and if several items share the same root cause, ask ONE consolidated "
                        "question for all of them, never one each." + continuation_prompt
                    ),
                    resume_session_id=session.get("claude_session_id"),
                )
                return

    await sessions.update_session(owner_id=owner_id, session_id=session_id, status="resolved")
    await activity_registry.publish(session_id, "resolved", message="Every field has a confirmed mapping.")


async def ingest_session(*, owner_id: str, session_id: str) -> dict[str, Any]:
    session = await sessions.get_session(owner_id, session_id)
    if session is None:
        raise OrchestratorError("session not found")
    if session["status"] != "resolved":
        raise OrchestratorError(f"session must be 'resolved' before ingesting (currently {session['status']!r})")

    all_mappings = await mappings.list_mappings(session_id)
    if not all_mappings:
        raise OrchestratorError("no confirmed mappings to ingest")

    await sessions.update_session(owner_id=owner_id, session_id=session_id, status="ingesting")
    await activity_registry.publish(session_id, "ingesting")

    try:
        measure_mappings = await mappings.list_measure_mappings(session_id)
        report_title = str(session.get("state", {}).get("report_title") or "Ingested PowerBI report")
        # A recognized PO-adherence report family gets its curated replica
        # widget set (matrix + KPI card + chart + conditional-formatted
        # detail grid per page — visuals the generic per-binding mapper
        # can't express); anything else keeps the generic path.
        curated_widgets = adherence_packs.curated_pred_overview_widgets(
            layout_state=session.get("state", {}).get("layout"),
            table_mappings=all_mappings,
        )
        widgets = curated_widgets or build_visual_widgets(
            layout_state=session.get("state", {}).get("layout"),
            table_mappings=all_mappings,
            measure_mappings=measure_mappings,
        )
        # A recognized PO-adherence dashboard ships with its own dynamic
        # filter chips (Brand/Plant/Status), options straight from the live
        # entity vocabulary — "whichever params this dashboard's data uses"
        # instead of the warehouse dims that mean nothing to it.
        # Seed the controls immediately; the visible page fetches its actual
        # dependent options. Ingest must not wait on a vocabulary DB scan.
        custom_filters = await po_adherence_filter_candidates({}) if curated_widgets else None
        dashboard_payload = build_dashboard_payload(
            report_title=report_title,
            widgets=widgets,
            custom_filters=custom_filters,
        )
        created = await create_dashboard(owner_id=owner_id, title=report_title, dashboard=dashboard_payload)
    except Exception as error:
        await sessions.update_session(owner_id=owner_id, session_id=session_id, status="failed", error_text=str(error))
        await activity_registry.publish(session_id, "failed", error=str(error))
        raise OrchestratorError(str(error)) from error

    await sessions.update_session(
        owner_id=owner_id,
        session_id=session_id,
        status="ingested",
        state={**session.get("state", {}), "dashboard_id": created.get("id")},
    )
    await activity_registry.publish(session_id, "ingested", dashboard_id=created.get("id"))
    await _record_ingest_event(
        owner_id=owner_id, session_id=session_id, dashboard_id=created.get("id"), mappings=all_mappings
    )
    # Optional prewarming is off by default: hidden report pages must not
    # compete with the visible dashboard for source connections. Only opt-in
    # PostgreSQL runs can warm; SQLite has no bridge connector to warm.
    if use_postgres_dialect() and os.getenv("ADHERENCE_PACK_WARM_ENABLED", "false").lower() in {"true", "1", "yes"}:
        task = asyncio.create_task(
            _prewarm_ingested_widgets(widgets),
            name=f"prewarm-{session_id}",
        )
        _PREWARM_TASKS.add(task)
        task.add_done_callback(_PREWARM_TASKS.discard)
    return created


async def _record_ingest_event(
    *,
    owner_id: str,
    session_id: str,
    dashboard_id: str | None,
    mappings: list[dict[str, Any]],
) -> None:
    """Best-effort persona signal: which source schema this BYOP report's
    confirmed mappings actually resolved to — never raises, since logging
    this must never break a successful ingest."""
    try:
        schema_touched = next((str(m.get("resolved_schema")) for m in mappings if m.get("resolved_schema")), None)
        await interaction_events.record_event(
            owner_id=owner_id,
            event_type="byop_ingested",
            entity_id=dashboard_id or session_id,
            schema_touched=schema_touched,
        )
    except Exception:  # noqa: BLE001 — telemetry must never break an ingest
        pass


async def po_adherence_filter_candidates(
    options_by_id: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]] | None:
    """Brand/Plant/Status filter chips for a curated PO-adherence dashboard,
    options from the live entity vocabulary. All three filter through a
    semi-join on batch_num (the one key every widget's events table carries).
    Best-effort: an unreachable vocabulary just means no chips, never a
    failed ingest.

    Called twice: once at ingest (seed the saved dashboard's chips) and on
    every GET /api/bridge/dashboards/filter-candidates poll — that second
    caller is how a dashboard's filter row mirrors PowerBI slicers, staying
    in step with the data (options only for values that exist) and with the
    widget set (chips appear/refresh as widgets are added) without a
    re-ingest. Every chip carries ``seeded: true`` so the frontend sync only
    ever manages ITS chips, never ones a human or the chat agent configured."""
    try:
        catalog = await po_adherence_tools.entity_lookup() if options_by_id is None else {}
    except Exception:  # noqa: BLE001 — chips are an enhancement, not a dependency
        LOGGER.warning("entity lookup unavailable during ingest; skipping custom filter seeding", exc_info=True)
        return None

    def options(section: str, cap: int = 40) -> list[str]:
        entries = catalog.get(section)
        if not isinstance(entries, list):
            return []
        return [str(e.get("value")) for e in entries if e.get("value")][:cap]

    def attributes(section: str, cap: int = 40) -> list[str]:
        entries = catalog.get(section)
        if not isinstance(entries, list):
            return []
        seen: list[str] = []
        for e in entries:
            value = str(e.get("attribute") or "").strip()
            if value and value not in seen:
                seen.append(value)
        return seen[:cap]

    brands, plants = options("brands"), options("plants")
    stages, plant_ids = options("stages"), attributes("plants")
    if options_by_id is not None:
        brands = options_by_id.get("cf_brand", [])
        stages = options_by_id.get("cf_stage", [])
        plants = options_by_id.get("cf_plant", [])
        plant_ids = options_by_id.get("cf_plant_id", [])
    if options_by_id is None and not brands and not plants:
        return None
    # Mirrors the source report's own slicer row (Brand · Stage · Plant Name ·
    # Plant ID · Batch number · Date Range · Status): every dimension that maps
    # to a real warehouse column becomes a chip. The report's "Status" is the
    # detail grids' own Pending/Complete — DERIVED from event_actual_dt
    # presence (delivered / usage decision made), so its chip carries a
    # `presence` value→operator map instead of dropdown-equality options; the
    # date range is the dashboard's own date control. The workflow statuses
    # (urgent/priority/…) on batch_stat_desc are deliberately NOT a chip —
    # the client confirmed they are not what the report's Status means.
    chips: list[dict[str, Any]] = []
    if brands or options_by_id is not None:
        chips.append(
            {
                "id": "cf_brand",
                "label": "Brand",
                "column": "batch_num",
                "via": {
                    "schema": "po_adh",
                    "table": "ref_batch_dtl_glbl",
                    "key": "batch_num",
                    "target": "glbl_brand_nm",
                },
                "options": brands,
            }
        )
    if stages or options_by_id is not None:
        chips.append(
            {
                "id": "cf_stage",
                "label": "Stage",
                "column": "batch_num",
                "via": {
                    "schema": "po_adh",
                    "table": "ref_batch_dtl_glbl",
                    "key": "batch_num",
                    "target": "batch_stg_cd",
                },
                "options": stages,
            }
        )
    if plants or options_by_id is not None:
        chips.append(
            {
                "id": "cf_plant",
                "label": "Plant name",
                "column": "batch_num",
                "via": {"schema": "po_adh", "table": "ref_po_dtl_glbl", "key": "batch_num", "target": "plant_nm"},
                "options": plants,
            }
        )
    if plant_ids or options_by_id is not None:
        chips.append(
            {
                "id": "cf_plant_id",
                "label": "Plant ID",
                "column": "batch_num",
                "via": {"schema": "po_adh", "table": "ref_po_dtl_glbl", "key": "batch_num", "target": "plant_id"},
                "options": plant_ids,
            }
        )
    chips.append(
        {
            # Free-text — a batch-number dropdown with tens of thousands of
            # options helps nobody; the source report's slicer is searchable too.
            "id": "cf_batch",
            "label": "Batch number",
            "column": "batch_num",
            "options": [],
            "freeText": True,
        }
    )
    chips.append(
        {
            # Per-row Pending/Complete, exactly like the source report's Status
            # column: Complete = the row's event (delivery / usage decision)
            # carries an actual date. `presence` maps each option to a NULL-ness
            # operator on event_actual_dt instead of an equality match.
            "id": "cf_status",
            "label": "Status",
            "column": "event_actual_dt",
            "options": options_by_id.get("cf_status", []) if options_by_id is not None else ["Pending", "Complete"],
            "presence": {"Pending": "null", "Complete": "notnull"},
        }
    )
    return [{**chip, "seeded": True} for chip in chips]


_PREWARM_TASKS: set[asyncio.Task[None]] = set()


async def _prewarm_ingested_widgets(widgets: list[dict[str, Any]]) -> None:
    """Sequentially warm each widget's fetch cache (sequential on purpose —
    the Lambda bridge has limited concurrency and the user's own page load
    will be competing for it). Every failure is skipped: prewarming is an
    optimization, never allowed to affect ingest correctness."""
    for widget in widgets:
        try:
            async with asyncio.timeout(35):
                await _prewarm_one_widget(widget)
        except Exception:  # noqa: BLE001 — best-effort warm, see docstring
            LOGGER.debug("prewarm skipped for widget %r", widget.get("title"), exc_info=True)
            continue


async def _prewarm_one_widget(widget: dict[str, Any]) -> None:
    pack = widget.get("pack")
    if pack:
        await adherence_packs.run_pack_cached(str(pack))
        return
    kind = widget.get("kind")
    if kind == "bridgeChart" and widget.get("valueExpr"):
        await chat_surface.run_dataset_fetch_cached(
            schema_name=widget["schema_name"],
            table=widget["table"],
            group_by=widget.get("groupBy"),
            value_expr=widget["valueExpr"],
            value_alias="value",
            order=widget.get("order") or None,
            limit=widget.get("limit") or 200,
        )
    elif kind == "bridgeCard" and widget.get("valueExpr"):
        await chat_surface.run_dataset_fetch_cached(
            schema_name=widget["schema_name"],
            table=widget["table"],
            value_expr=widget["valueExpr"],
        )
    elif kind == "bridgeTable" and widget.get("columns"):
        await chat_surface.run_dataset_fetch_cached(
            schema_name=widget["schema_name"],
            table=widget["table"],
            columns=widget.get("columns"),
            group_by_columns=widget.get("groupByColumns"),
            value_exprs=widget.get("valueExprs"),
            order=widget.get("order") or None,
            limit=widget.get("limit") or 100,
        )


async def get_coverage(*, owner_id: str, session_id: str) -> dict[str, Any]:
    """How much of the parsed report got confirmed vs. still needs input vs.
    was never reached by a trace turn at all — see ``coverage.py`` for why
    that last bucket matters and isn't visible anywhere else today."""
    session = await sessions.get_session(owner_id, session_id)
    if session is None:
        raise OrchestratorError("session not found")

    traceable_field_ids = list(session.get("state", {}).get("traceable_field_ids") or [])
    confirmed_mappings = await mappings.list_mappings(session_id)
    candidates = await mappings.list_candidates(session_id)
    open_questions = await questions.list_questions(session_id, status="open")
    return compute_coverage(
        traceable_field_ids=traceable_field_ids,
        confirmed_mappings=confirmed_mappings,
        candidates=candidates,
        open_question_field_ids=[q["field_id"] for q in open_questions],
    )


def _worst_visual_status(field_statuses: list[str]) -> str:
    """ "Worst wins": a visual bound to several fields is only as covered as
    its least-covered field — a table combining a confirmed field with one
    the agent never reached should read as not_reached, not as partially ok."""
    if not field_statuses:
        return "no_fields"
    if "not_reached" in field_statuses:
        return "not_reached"
    if "needs_input" in field_statuses:
        return "needs_input"
    return "confirmed"


async def get_layout(*, owner_id: str, session_id: str) -> dict[str, Any]:
    """The parsed report wireframe (pages/visuals/positions), each visual
    annotated with a live mapped-status derived from the same coverage data
    ``get_coverage`` returns — computed once and shared so the two responses
    can't disagree."""
    session = await sessions.get_session(owner_id, session_id)
    if session is None:
        raise OrchestratorError("session not found")

    layout = session.get("state", {}).get("layout")
    if not layout:
        return {"available": False, "pages": []}

    coverage = await get_coverage(owner_id=owner_id, session_id=session_id)
    status_by_field = {f["field_id"]: f["status"] for f in coverage["fields"]}

    pages = []
    for page in layout.get("pages", []):
        visuals = []
        for visual in page.get("visuals", []):
            field_ids = visual.get("field_ids") or []
            field_statuses = [status_by_field.get(field_id, "not_reached") for field_id in field_ids]
            visuals.append({**visual, "status": _worst_visual_status(field_statuses)})
        pages.append({**page, "visuals": visuals})
    return {"available": True, "pages": pages}
