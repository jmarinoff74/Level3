"""Which measures/columns on a just-resolved table still need column-level
confirmation, and what to tell the agent about them" — shared by both places
a table gets resolved:

- ``orchestrator.resume_after_resolution`` — a HUMAN resolves a table via the
  ``mappings/{field}/resolve`` route, which starts a brand new turn.
- ``claude_runtime.tools.record_confident_mapping`` — the AGENT resolves a
  table itself, mid-turn, with no human involved at all.

Split out of ``orchestrator.py`` (where this used to live only for the human
path) specifically so ``claude_runtime/tools.py`` can reuse the exact same
logic without a circular import: ``orchestrator`` imports
``claude_runtime.provider`` imports ``claude_runtime.claude_provider``
imports ``claude_runtime.tools`` — so ``tools.py`` cannot import
``orchestrator`` back. This module imports neither, so both sides can import
*it*.

This split closes a real gap: before it existed, only the human-driven path
ever told the agent "now go confirm each individual column/measure on this
table" — ``record_confident_mapping`` just recorded the table mapping and
returned, with nothing telling the agent to continue into column-level
confirmation. A real ingested session (traced entirely via
``record_confident_mapping``, "no human review needed") ended up with the
table itself resolved but *zero* confirmed columns/measures at all — every
non-empty widget on ingest fell back to a "still waiting on a confirmed
mapping" placeholder, because ``widget_mapper.py`` reads confirmed column
bindings, never the table-level mapping alone.
"""

from __future__ import annotations

from typing import Any

from central_reporting_agent.bridge import mappings
from central_reporting_agent.bridge.pbix.parser import ParsedMeasure


async def pending_charted_measures(*, session: dict[str, Any], field_id: str) -> list[ParsedMeasure]:
    """Charted measures on ``field_id`` that don't have any lineage-candidate
    row yet (proposed, confirmed, or rejected) — reads the
    ``charted_measures`` map computed once in ``start_session`` and persisted
    to ``state_json``, rather than re-running ``parse_pbix``/
    ``parse_report_layout`` (a multi-second pbixray unpack) on every single
    field resolution turn. Returns ``[]`` if the session predates this state
    key or has no layout — this must never block a table's already-
    successful resolution."""
    charted_raw = (session.get("state") or {}).get("charted_measures") or {}
    charted = [
        ParsedMeasure(table=field_id, name=m["name"], expression=m["expression"], display_folder=None)
        for m in charted_raw.get(field_id, [])
    ]
    if not charted:
        return []

    already_seen = {c["measure_name"] for c in await mappings.list_candidates(session["id"]) if c["measure_name"]}
    return [measure for measure in charted if measure.name not in already_seen]


def measure_column_prompt_section(
    field_id: str, mapping: dict[str, Any], measures: list[ParsedMeasure], *, has_context_docs: bool
) -> str:
    lines = [
        f"\n\nAdditionally, {field_id!r} is used to compute the following DAX measures, each plotted as a "
        f"chart or KPI value in the original report — the table itself now resolves to "
        f"{mapping['resolved_schema']}.{mapping['resolved_table']}. For EACH measure below, do exactly one "
        "of three things — never leave one silently untouched, but also never force a weak answer just to "
        "have submitted something: (1) if it reduces to a SIMPLE aggregate (bare SUM/AVG/MAX/MIN/COUNT, "
        "optionally COUNT DISTINCT, optionally with one FILTER (WHERE ...) using simple equality/IN "
        "conditions, optionally ANDed — including the workdays_between/lookup_value macros where they fit) "
        "AND you've compared the actual resulting value against real report data and confirmed it matches — "
        "call confirm_measure_sql, no human review needed; if you're confident about the SQL logic but "
        "HAVEN'T checked a real value, call propose_measure_sql for human review instead; (2) if the logic "
        "is genuinely too complex (VAR chains beyond simple aliasing, SWITCH, nested CALCULATE, cross-table "
        "filters, time intelligence, or a ratio/composition of other unresolved measures) — call "
        "decline_measure with a short reason; this is a normal, good, expected outcome, not a failure, and "
        "needs no human review at all; (3) only if a human could plausibly supply a simplifying business "
        "rule you genuinely can't infer yourself, ask ONE consolidated question covering every measure "
        "blocked by that same root cause — never one question per measure. CRITICAL: whatever FILTER you "
        "use must be a general category condition (an event type, a status) that holds for every row — "
        "never the specific batch/PO/entity you happened to verify the value against; that identifier must "
        "never appear in the FILTER you submit. Also check whether a SIBLING table on this same report "
        "already had an analogous measure confirmed (e.g. another table's own 'Days Late' resolved to "
        "workdays_between(...) FILTER'd by a different event type) — the same pattern, just a different "
        "event/status value, often applies here too; don't decline a measure as too complex without first "
        "checking whether a near-identical one elsewhere already worked.",
    ]
    if has_context_docs:
        lines.append(
            "\nSome of these measures may reference a value that was pre-computed upstream (e.g. in an "
            "attached Excel extract) with no formula recoverable from this DAX at all — call read_context_doc "
            "before deciding a measure is too complex; the attached document may explain the exact rule."
        )
    for measure in measures:
        lines.append(f"\n- {measure.name}:\n{measure.expression}")
    return "\n".join(lines)


async def pending_column_bindings(*, session: dict[str, Any], field_id: str) -> list[dict[str, Any]]:
    """Plain (non-DAX) column bindings on ``field_id`` that don't have any
    lineage-candidate row yet — mirrors ``pending_charted_measures``'s
    read-persisted-state-don't-reparse shape, for the column-level "does this
    need a transformation" check instead of the DAX measure check."""
    bindings = (session.get("state") or {}).get("column_bindings") or {}
    pending = bindings.get(field_id, [])
    if not pending:
        return []
    already_seen = {c["measure_name"] for c in await mappings.list_candidates(session["id"]) if c["measure_name"]}
    return [b for b in pending if b["column"] not in already_seen]


def column_binding_prompt_section(
    field_id: str, mapping: dict[str, Any], bindings: list[dict[str, Any]], sample_rows: list[dict[str, str]]
) -> str:
    lines = [
        f"\n\nAdditionally, the original report displays these plain (non-DAX) columns from {field_id!r} — "
        f"the table itself now resolves to {mapping['resolved_schema']}.{mapping['resolved_table']}. A report "
        "column is NOT automatically a safe 1:1 passthrough just because it isn't DAX-sourced — the report "
        "may show a value that was already transformed upstream (e.g. concatenated, recoded, or computed) "
        "before it ever reached this table's model. For EACH column below: call describe_table on the "
        "confirmed table, then compare real values — use sample_rows/run_readonly_sql on the confirmed table "
        "and check whether the values line up with this table's own real cached sample data shown here (if "
        "any), or on a DIFFERENT table reachable by a join (same idea as lookup_value). If a real column "
        "matches 1:1 with no transformation needed, call confirm_column_binding (or confirm_lookup_binding "
        "for a verified join). If the values don't line up and a derived value is needed instead (e.g. this "
        "table has multiple rows per entity and the real value needs a FILTER to pick the right one) but "
        "you've verified the actual resulting value against real report data, call confirm_measure_sql — "
        "still no human review needed. Only fall back to propose_measure_sql (human review) when you're "
        "confident about the SQL logic but haven't actually checked a real value against it. If it's "
        "genuinely a derived/concatenated/recoded value you can't express as a simple aggregate at all (a "
        "composite key, a formatted date label, free-text notes, etc.) — call decline_measure with a short "
        "reason; that's a normal, expected outcome, not a failure. Don't guess a column name; verify it "
        "exists. CRITICAL: any FILTER you use must be a general category condition, never the specific "
        "batch/PO/entity identifier you happened to verify the value against — that identifier belongs only "
        "in your notes, never in the FILTER itself.",
    ]
    if sample_rows:
        lines.append("\nReal sample row(s) from this table's actual report data, for comparison:")
        for row in sample_rows:
            lines.append("\n    " + ", ".join(f"{k}={v!r}" for k, v in row.items()))
    for binding in bindings:
        agg_hint = binding.get("agg_hint")
        hint_text = (
            f" — the report itself aggregates this with {agg_hint!r}, so this almost certainly needs "
            "confirm_measure_sql (if you verify the real value) or propose_measure_sql (a real aggregate "
            "expression) — not confirm_column_binding"
            if agg_hint
            else ""
        )
        # Lead with the RAW column name — the exact string confirm_column_binding's
        # binding_key/confirm_measure_sql's measure_name must be called with — and
        # only mention display_name as a parenthetical aside. A real session
        # confirmed a measure under its user-facing display_name instead (e.g.
        # "Days Late" instead of the report's actual column "Days Late Power
        # BI"), silently breaking widget_mapper's lookup (keyed on the raw
        # column, never the display name) despite the mapping showing as
        # "confirmed" — reproduced on more than one fresh trace, not a fluke.
        # Putting display_name first (the previous phrasing) reads as "the
        # name of this thing" and invites exactly that mix-up.
        lines.append(
            f"\n- source column {binding['column']!r} (displayed to users as {binding['display_name']!r}){hint_text}"
        )
    return "\n".join(lines)


async def pending_confirmation_prompt(
    *, session: dict[str, Any], field_id: str, mapping: dict[str, Any], has_context_docs: bool
) -> str:
    """The combined "here's what you still need to confirm for this table's
    individual columns/measures" text — appended to whichever prompt or tool
    result immediately follows a table's resolution, regardless of whether a
    human resolved it (a new turn) or the agent resolved it itself
    (mid-turn, via ``record_confident_mapping``). Empty string if nothing on
    this table needs column-level confirmation at all."""
    prompt = ""
    pending_measures = await pending_charted_measures(session=session, field_id=field_id)
    if pending_measures:
        prompt += measure_column_prompt_section(field_id, mapping, pending_measures, has_context_docs=has_context_docs)

    pending_bindings = await pending_column_bindings(session=session, field_id=field_id)
    if pending_bindings:
        sample_rows = ((session.get("state") or {}).get("table_sample_rows") or {}).get(field_id, [])
        prompt += column_binding_prompt_section(field_id, mapping, pending_bindings, sample_rows)
    return prompt


async def pending_prompt_for_all_resolved_tables(
    *, session: dict[str, Any], table_mappings: list[dict[str, Any]], has_context_docs: bool
) -> str:
    """The same "here's what's still unconfirmed" sweep as
    ``pending_confirmation_prompt``, but across EVERY already-resolved table
    in the session at once — a last-resort continuation check used right
    before a session would otherwise settle to "resolved".

    Closes a real gap the single-table version leaves open: that prompt is
    only ever appended once, right when a table is first resolved (either as
    a human-resolve route's new turn, or inline in
    ``record_confident_mapping``'s own tool result). Nothing then guarantees
    the SAME turn's agentic loop works through the *entire* pending list
    before it decides to stop — a real ingested session confirmed only the
    handful of bindings feeding its report's charts (each driven by its own
    ``propose_measure_sql`` call in that turn) and never even attempted the
    rest of that same table's plain pivot-table columns (no candidate row at
    all, not proposed-then-rejected) — those columns were simply never
    revisited once the turn that resolved the table ended. Calling this once
    more, across every resolved table, before finalizing the status is what
    catches that abandoned tail instead of silently shipping placeholders
    for it."""
    prompt = ""
    for mapping in table_mappings:
        prompt += await pending_confirmation_prompt(
            session=session, field_id=mapping["field_id"], mapping=mapping, has_context_docs=has_context_docs
        )
    return prompt
