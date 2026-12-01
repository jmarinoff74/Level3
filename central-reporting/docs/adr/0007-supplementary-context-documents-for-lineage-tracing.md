# ADR-0007: Supplementary context documents for lineage tracing

- Status: Accepted
- Date: 2026-07-20

## Context

A PBIX's DAX measures and Power Query M-code only describe what Power BI
itself computes. Investigating a real uploaded report ("Pred Overview.pbix")
turned up a case that's structurally common, not a one-off: a chart's value
column (`On Time[Days Late Power BI]`) is loaded via
`Excel.Workbook(File.Contents(...))` from a human-maintained OneDrive
spreadsheet — the column is a **raw value already pre-computed in that
Excel file**, not a DAX calculation, not a Power Query transform. There is no
artifact anywhere inside the PBIX that can ever explain how it was computed.

Hand-tracing this one report's specific tables/columns (as happened while
diagnosing it) is not a scalable fix — the same shape (Postgres →
manually-curated Excel extract → PowerBI) recurs across reports in this
workspace, and hard-coding knowledge about one report's schema does nothing
for the next upload.

## Decision

Let the human attach whatever documentation already exists for a report at
upload time — the source Excel extract, a data dictionary, a README — and
give the agent a tool to consult it, rather than asking it to guess.

- `POST /api/bridge/uploads` accepts an optional `context_files` field
  (`.xlsx`/`.xls`/`.docx`/`.md`/`.txt`/`.pdf`) alongside the required
  `.pbix`/`.dax`. Stored the same way as the main upload
  (`uploads.save_context_doc`), under a separate allow-list — never parsed
  as a report.
- `bridge/context_docs.py` extracts best-effort, bounded text per format:
  Excel sheets (headers + a few sample rows + cell **formulas**, not just
  last-computed values — the single most useful signal when a column has
  one), Word paragraphs/tables, PDF page text, Markdown/plain text read
  directly. Capped at `MAX_EXTRACTED_CHARS` — enough for the agent to
  explain a business rule in its own words, not a full data dump.
- New agent tools `list_context_docs`/`read_context_doc`, following the same
  "consult, don't guess" pattern as `describe_table`/`search_schema` — the
  agent decides when to read one, nothing is force-fed into every prompt.
- `orchestrator.py` mentions attached documents (by filename) in both the
  initial trace prompt and the measure-column resolution prompt
  (`_measure_column_prompt_section`), explicitly before the model would
  otherwise conclude a measure's logic is "too complex to translate."

## Consequences

- Purely additive: a session with zero attached documents behaves exactly as
  before (the prompt sections are omitted, not empty-but-present).
- Extraction failures (corrupt/password-protected files) are stored as an
  `extraction_error` string, not raised — the human still attached something
  real even if it couldn't be read; the agent sees the failure and moves on
  rather than the whole upload failing.
- No column-level fidelity guarantee: reading a spreadsheet's formula or a
  README's prose is still the agent's own interpretation, subject to the
  same human-approval gate (`propose_measure_sql` → `resolve_measure`) as
  every other agent-proposed SQL translation in Source Bridge.
