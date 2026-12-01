# ADR-0006: Best-effort original-report wireframe from Report/Layout

- Status: Accepted
- Date: 2026-07-19

## Context

Once a session reaches `resolved`, a user has no way to see how much of the
original PowerBI report's *structure* actually survived ingestion — only a
flat list of confirmed table→schema/table/column mappings. Two related gaps
this addresses:

1. There was no visibility into fields the agent never reached at all. A
   Claude turn hitting `max_turns` mid-investigation can leave some
   traceable tables with *no* candidate, question, or mapping row —
   invisible to `mappings.unresolved_field_count()`/
   `questions.open_question_count()` (both only count fields that already
   have some row), so `_settle_status_after_turn` can mark a session
   `resolved` — ready to ingest — while silently dropping tables the agent
   never looked at.
2. There was no way to see the original report's shape (pages, visual
   positions/types) next to the ingested "structural mirror" dashboard, to
   judge how much 1:1 congruency was actually kept.

`pbix/parser.py` (pbixray) only exposes the data model — tables, columns,
measures, Power Query M source — never the report's visual layout, per its
own docstring and `docs/onboarding/source-bridge.md`'s prior "known v1 scope
limit." Achieving a visual preview therefore requires reading PowerBI's own
`Report/Layout` zip entry directly: a reverse-engineered, officially
undocumented format (the shape open-source tools like pbi-tools rely on),
confirmed here by direct inspection of four real uploaded `.pbix` files
rather than assumed from documentation — UTF-16LE-encoded JSON, pages
(`sections[]`) with real visual positions/sizes, and each visual's own
`config` as a second, nested JSON-encoded string naming its `visualType` and
field bindings.

## Decision

Add `bridge/pbix/layout_parser.py`, a wholly separate, best-effort parser
(no `pbixray` involvement) that reads `Report/Layout` and returns pages of
positioned, categorized (`chart`/`table`/`card`/`filter`/`other`) visuals,
each with its bound field IDs. Field IDs are resolved via the query's own
`From[].Entity` alias table — **not** by string-splitting a visual's
display-facing `Select[].Name`, since that prefix can diverge from the real
table name (verified against a real report: `Name == "OTIF.Brand"` bound to
`Entity == "On Time"`). This is the same `field_id` convention
`orchestrator.py` already uses (`field_id = ParsedTable.name`), so a parsed
visual's fields cross-join directly against `mappings.list_mappings` with no
new ID scheme.

`orchestrator.start_session` calls this alongside `parse_pbix`, in its own
try/except — a `LayoutParseError` here must never fail the session the way a
`PbixParseError` from the load-bearing `parse_pbix` call does; it only means
no wireframe preview is available for that report. The reduced layout (not
the raw ~150KB blob) is persisted into session `state`, alongside a new
`traceable_field_ids` list — the latter is what makes bucket (1) above
detectable: `bridge/coverage.py`'s `compute_coverage()` diffs this list
against confirmed mappings/candidates/open questions to produce a
`not_reached` bucket that didn't exist before. `GET .../coverage` and
`GET .../layout` are new read-only endpoints; the frontend's "Coverage &
preview" tab (`CoverageSummary`, `OriginalReportPreview`, `PreviewComparison`)
renders a congruency percentage and the wireframe side-by-side with the
actual ingested `WidgetRenderer` output once a `dashboard_id` exists.

This is explicitly a **wireframe**, not a pixel-accurate render: real
position/size/visual-type/bound-fields, no real chart/table data, no
theming. Deliberately scoped this way — matching `widget_mapper.py`'s
existing "structural mirror" philosophy for the ingested side.

## Consequences

- A new, small, independent failure surface (`LayoutParseError`) that must
  stay isolated from the trace/ingest pipeline's reliability — enforced by
  keeping it in its own try/except in `start_session`, never merged into the
  `except PbixParseError` handler.
- Undocumented-format risk: PowerBI Desktop could change `Report/Layout`'s
  shape in the future. Expected failure mode is graceful degradation (no
  preview for that report), not a crash — if this format drifts significantly,
  `layout_parser.py` may need a version-detection branch, not a rewrite of
  the rest of Source Bridge.
- `docs/onboarding/source-bridge.md`'s "known v1 scope limits" section is
  updated to describe this as a best-effort wireframe rather than "not
  implemented."
- Session `state` now carries two new keys (`traceable_field_ids`, `layout`)
  written once at `start_session` time — both additive; older sessions
  started before this change simply have `coverage`/`layout` degrade
  gracefully (`compute_coverage` falls back to deriving field IDs from
  whatever candidates/mappings/questions exist; `get_layout` returns
  `{"available": false}`).
