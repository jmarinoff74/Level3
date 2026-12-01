# QC Workspace capability showcase

QC Workspace is a separate application at `/qc`. MetriqHub, PO Adherence,
Leadership, Quality and their existing Spaces UI retain their behaviour.
The shell adds one app and assistant, `qc_showcase`; the demo uses the existing
authenticated domain-query, ChatKit and saved-canvas contracts.

## Walkthrough

1. Open `/qc`. The briefing shows two exceptions and one release-pack risk.
2. Explore the Rieti assay exception. The drilldown contains focused tabs for
   signals, source evidence, related findings and decision context. Select a
   source record to inspect its details in the decision-support rail.
3. Open Decision context. Select a decision question to inspect the rule,
   facts, uncertainty, impact or recommendation, alongside the available options.
   The dashboard and drilldowns contain no graphs; Open in Spaces opens the
   observations and specification-limit lines in a private canvas.
4. Use Ask AI on any evidence widget. The real chat agent queries the same
   `qc_showcase` provider. It creates a query-backed saved canvas and offers
   Open in Canvas in the chat panel. Ask AI attaches context and waits for the
   user's question; it does not send a preset prompt.
5. Open the result in `/qc/spaces?canvas=...`. Saved queries re-run on open and
   every 60 seconds. The private list is read from the existing saved-canvas
   API; starter explorations use that same path without a model call.
6. On the Spaces landing page, open a network exploration: QC performance,
   lab turnaround/backlog, environmental monitoring, CAPA, or instrument capacity.
   These provide heatmaps, grouped lines, stacked bars/columns and supporting tables.
   Visualizations open as independent cards. Supporting data has its own tab;
   longer interpretation is folded into Context & interpretation. Existing saved
   query definitions are retained. Earlier QC starters that requested all three
   observation measures are upgraded to draw the result and both limit lines.

The QC assistant starts collapsed when entering the application. Ask AI opens
the persistent chat; switching to another application restores its previous dock
configuration. Navigation within QC retains an open conversation.

All business records are invented and fixed as of 26 October 2026, 08:00 UTC.
This demonstrates product capabilities; it does not evaluate real lots, send
messages, approve dispositions or establish root causes. The new UI follows
the Figma exception/evidence hierarchy and TakOS's private Spaces navigation,
using this PoC's existing renderer and API contracts. Scoped QC tokens and Open
Sans follow the supplied Figma design; local Figma artwork and icons live under
`apps/frontend/public/qc`. Other applications retain their existing theme.

## Data and runtime

The separate provider lives alongside the GSQ Quality package and has its own
entry point, data and storage. It does not change that domain's datasets.
With `DEMO_DATA_STORAGE=sqlite`, API startup generates the ignored
`data/demo/qc_showcase-v2.sqlite3`. Memory mode also supports the same demo.
The seven case tables join by `Exception ID`: `exceptions`, `signals`,
`observations`, `evidence`, `decision_context`, `decision_options`, `history`.
Eight operational tables add lab tests, site/month and network/month summaries,
test turnaround, environmental readings, CAPA actions, instruments and monthly
instrument capacity. Six sites span November 2025 through October 2026; October
is partial. Optional exception links connect the original cases to lab, CAPA,
environmental and instrument records without implying every record is an exception.
The fixture has 12,833 records: 9,075 lab tests, 2,497 environmental readings,
180 CAPAs, 48 instruments, 948 monthly summary/capacity records and 85 case records.

Monthly test summaries derive from the raw tests. On-time and right-first-time
rates use completed tests as their denominator; network rates use summed counts,
not averages of site percentages. Turnaround excludes unfinished tests. Test
completion and lot disposition are separate: QC-001's assay is completed/OOS
while its lot remains on quality hold. Monthly status charts show the current
test status by sample month, not reconstructed historical month-end snapshots.
Environmental limits are illustrative fixture assumptions. Missing heatmap cells
remain missing rather than becoming zero. Raw query truncation is disclosed in
result metadata; aggregations run before the row limit.
Generated databases and local configuration must remain untracked.

The normal Entra session, model credentials and application-state database are
still required for authenticated AI chat and saved Spaces. Model failures are
shown in chat; there is no prerecorded reply substituted for an AI answer.

Disable this application with the existing domain flag/config mechanism for
`qc_showcase`. The standard routes and other applications are unaffected.

## My Reports and BYOP

`/qc/byop` follows the Figma BYOP flow and is chat only: drop a PBIX (with an
optional context note) in the composer, the page shows what was read as a
timeline, and the BYOP assistant asks one follow-up per Power BI table, field or
measure it could not map, with suggested answers. Reply with a chip, the list, by
typing a name, "leave it out", or "Leave the other N out". The follow-ups are
scripted from the mapping step, not an LLM. When nothing waits on the user the
ingested card offers Publish. `/qc/reports` lists what was published and opens
each report with its pages as tabs, slicers as filters and visuals on a 12-column
grid. Both read L3 only, through the Databricks MCP.

- Extraction is the reporting MCP's `parse_report` parser, ported in
  `central_reporting_agent.reports.pbir` with its unit tests
  (`apps/agent-orchestrator/tests/report_parser`): the PBIR layout or the legacy
  `Report/Layout` (pages, visuals, field roles and aggregations, renamed labels,
  report/page/visual filters, slicer picks, sort, Top N, bookmarks) and the data
  model (tables, columns with calculated columns' DAX, measures, relationships,
  hierarchies, roles) from the XPress9 `DataModel`, with each table's sources
  followed through the queries it is built from. Unlike `parse_report`, a file
  without a readable model (a thin report) keeps its layout.
- The Databricks MCP client (`central_reporting_core.lakebase_mcp`) connects the way the
  orchestrator's `lakebase` server does: a Databricks M2M token for the service
  principal in `LAKEBASE_SECRET_ID`, never the user's Entra token, one shared
  streamable-HTTP session, `X-Employee-Id` for audit. Settings are the
  `LAKEBASE_*` keys in `.env.example`; locally the secret is read with
  `LAKEBASE_AWS_PROFILE`. The `l3` domain (`domains/l3`) answers the report
  service's queries with `query_table` and is not shown to the chat agents.
- Mapping: at upload, `match_report_to_l3` picks each table's L3 table (the
  orchestrator's rule: score 0.5 with two matched columns, or 0.3 within the
  report the file name matched) and its matched columns. A date or other lookup
  table with no L3 table of its own is read through the fact table the model
  relates it to; Month, Quarter or Year group that fact's date column at the
  period. Measures are read from their DAX (simple aggregates, `DIVIDE` and `/`
  as a ratio, `CALCULATE` with simple filters, references to other measures);
  anything else (variables, iterators, text measures) goes to the model.
- Before the measures, the same background step resolves what the matcher left
  open (`reports.table_agent`): for each unmatched table, or matched table with
  unmapped columns, it sends the table's Power Query with the queries it starts
  from, the columns the visuals use (with the DAX of calculated ones) and L3
  candidates from the Databricks MCP's `discover` and the matcher (each
  described), and gets back the L3 table, the column pairs (by meaning, not only
  by name) and a row filter when L3 holds more rows (for example only genealogy
  rows with an Advate batch). When the model is not sure of a table, the data
  settles it instead of a question: if every used column maps and a
  `query_table` count with the filter finds rows, the table is used and the note
  says how many rows were found. Fields the PBIX itself shows L3 cannot give as
  they are (an Excel or SharePoint source, a DAX calculated table or column, a
  typed-in table, a Power BI calendar column, a Power Query computed column or
  join) are explained, not asked.
- The model step (`reports.measure_agent`) runs in the background after the
  upload returns: one call with those measures' DAX, the DAX of the measures
  they call, the L3 columns of the tables they are charted with and the Power BI
  to L3 column pairs. It answers per measure with one aggregate or ratio on one
  L3 table, "text" (labels, messages, tooltips) or "unsupported". Every reading is
  checked against L3 (table, columns, numeric aggregates, filter columns) and
  marked approximate with its explanation, shown on the visual's info icon. Text
  measures are left out. A measure that switches on a slicer reads the branch the
  report shows by default, and one showing time since a timestamp reads the
  timestamp. One no single L3 query computes is explained, not asked; a rejected
  reading stays a follow-up offering a count of rows or the sum or average of a
  column. L3 authoring uses Claude Agent SDK in Auto mode on Bedrock. Use a
  Claude Code CLI that supports Auto mode on the selected model. The SDK
  prefers the CLI on PATH. Set `BYOP_CLAUDE_CLI_PATH` to select another one.
  `BYOP_CLAUDE_MODEL` defaults to `us.anthropic.claude-sonnet-5-5`.
  The design pass invokes the PoC's `/design` skill and checks the widget spec
  with the adapted design verification skill. It loads the local Anthropic
  frontend-design plugin when installed or when `BYOP_DESIGN_PLUGIN_DIR`
  points to its plugin directory. `BYOP_MEASURE_AGENT=off` disables authoring.
  Other domains retain the existing `BYOP_MEASURE_MODEL` and
  `BYOP_MEASURE_REASONING_EFFORT` settings.
  A visual whose figure and axis live in two L3 tables cannot be drawn, since one
  `query_table` call reads one table; its reason names both.
- Remembered answers: every answer is stored as the user's PREFERENCE in a
  SQLite copy of the core MCP's `txn_user_memory` (same columns, append-only
  revisions, `memory-N` etags; `reports.memory`). The next upload applies them
  before asking, and the thread notes how many were reused.
- Visual types follow the reporting MCP playbook's chart table (table, card,
  bar, stacked bar, line, pie; combo charts as the nearest bar). Others, such as
  a gauge, are published as not supported.
- Published report versions contain the widget definitions used in that
  version. Dispatch resolves fixed page links, Back, and simple saved slicer
  bookmarks from the stored widget config. Actions that require Power BI
  display state stay visible as unsupported.
- The browser gets the definition from `GET /api/reports/{id}` (ETag, 304 on
  reopen) with no queries in it, and asks
  `POST /api/reports/{id}/pages/{page}/data` with its filter state and any chart
  selection. Each visual comes back with its own status and the filters it
  applied or skipped, with the reason. Filter values come from
  `POST /api/reports/{id}/filters/{filter}/options`, narrowed by the other
  filters. Results are cached for ten minutes per version, visual and filters.
- Report versions, uploads and remembered answers live in the ignored
  `data/demo/reports-poc-v1.sqlite3` (`DEMO_DATA_STORAGE=sqlite`) or in memory,
  never in Postgres. A Power BI URL is not accepted: reading a report from the
  service needs the Fabric API and workspace access this PoC does not have.

Checked against DEV with a real ODBR export: 25 pages and 100 data visuals read,
29 of 30 tables matched to `l3_qc_odbr_*` tables, 171 of 225 fields and measures
mapped, about 60 visuals live and no follow-up questions; the other fields are
explained (Excel and SharePoint sources, DAX calculated tables and columns, Power
Query joins, text measures). Model answers vary a little between uploads. The
first upload after a restart waits for the Secrets Manager read and token
(about a minute on an expired SSO session); later uploads take about 2 seconds.

To start again, stop the API and move `data/demo/reports-poc-v1.sqlite3` aside.

## Checks

### Spaces playground

The private-history sidebar has a panel collapse/expand control with a saved
browser preference. Each entry's actions menu offers Rename and Delete. Rename
updates the title without replacing queries or layout. Delete requires a dialog
confirmation; deleting the open canvas returns to Spaces and clears its active
canvas/chat reference. These actions use the existing owner-scoped canvas APIs.

QC Spaces is an editable widget canvas. New canvas saves an empty private canvas;
Add widget inserts a live query-backed chart or a text note. Each widget has a
stable identity, a drag handle, resize corner, properties, duplicate and delete
controls. The whole widget header can be dragged, with edge scrolling and a
preview of the saved grid placement. Drag distance includes page and canvas
scrolling. The dropped widget keeps its slot; intersecting widgets move downward
while other widgets stay anchored. Arrow keys on the drag handle move widgets; properties offer keyboard
width/height controls. Source queries and layout metadata persist through the
existing authenticated saved-canvas API. Chart/table failures stay local to the
affected widget.

New widgets without an explicit position fill the first available grid slot;
charts can start side by side. Saved manual positions remain unchanged on open.
**Auto-arrange** beside Add widget compacts the whole canvas in visual reading
order, closing horizontal and vertical gaps while keeping widget sizes, IDs,
queries and note content. It uses the same serialized writer and persists the
complete arrangement in one save, so refreshing retains the compact layout.

Fresh QC spaces start as New exploration and adopt their first titled chart or
table's name in the same widget save. Custom and starter titles are preserved.
The pencil beside the heading opens Rename Space with Save name, Cancel and
Escape support. It uses the same title-only update as the history menu, checks
pending widget writes, and refreshes the heading, library and attached context.

Ask AI and Voice mode share the same chat-agent path. The agent inspects the
active playground, then calls `edit_canvas_widgets` with an explicit canvas id
and add/update/remove operations. The browser validates the active route, canvas,
domain and widget identities and serializes edits with manual changes. Changes
refresh immediately; other widgets remain intact. The microphone starts only
from the user's Voice mode button. Leaving the playground unregisters its editing
capability. Existing MetriqHub/PO Spaces keep their existing behavior.

QC widget edits canonicalize the agent's `kind: markdown`/`text` note alias to
`kind: note`/`markdown` before atomic batch validation. This prevents a prose note
from rejecting otherwise valid plots. Invalid note content, cross-domain queries
and rendered snapshots still reject the whole batch before any save. The tool
description spells out the canonical note shape for future model calls.

Voice uses a React external-store subscription with stable notification batches
and skips unchanged state patches. QC Spaces and the chat dock subscribe only
to session status; microphone animation remains in the voice controls and overlay
instead of redrawing every chart on each audio frame. The voice-store regression
tests cover re-subscription during notification, idle/muted no-op updates and
preservation of transcripts and the active chat thread.

Each send includes the currently registered canvas identity alongside any attached
case reference. Canvas inspection is a read; the agent must still perform the
requested edit. If navigation changes the canvas between inspection and editing,
the write is rejected with `canvas_changed` and neither canvas is modified.
Chat offers **Open in Canvas** for the original target, including older failed
edits recovered from thread history. The user can open that canvas and retry;
the button navigates without sending a message. Canvases opened manually from
Spaces also get this link without requiring chat-thread provenance. Every
candidate is fetched through the owner-scoped API and checked as a QC canvas
before a link appears.

Ask AI on a card, drilldown section or canvas widget attaches its reference to
the chat composer without sending a question or creating a canvas. A removable
context chip identifies the case/widget. The user's own next question and later
follow-ups carry that reference in ChatKit's existing `quoted_text` field; their
message text remains unchanged. Voice delegation uses the same send path. New
chat or leaving QC clears the reference, and other assistants do not receive it.
Analysis answers do not create Spaces widgets unless the user requests a visual.

For a demo: open a QC starter, say “add an environmental excursion heatmap,”
“make that chart full width,” then “delete that widget.” Inspect the canvas after
each action and reload to confirm persistence. Real spoken validation requires
a signed-in browser, model access and microphone permission.

```bash
uv run --all-packages pytest domains/gsq-quality/tests/test_qc_showcase.py
pnpm --dir apps/frontend test
pnpm exec nx run-many --targets=lint,typecheck,build,test
```

Fixture tests check both storage modes, case/evidence links, supply arithmetic,
the completeness calculation, exact case scoping, independently reconciled monthly
counts/rates, instrument capacity identities and query-backed chart rendering.

### QC model, chart colors and timings

The OpenAI provider uses `gpt-5.6-terra` with `low` reasoning for QC,
matching the main chat default. It was the fastest model to pass both
rendering and data checks in the local eight-model QC benchmark.
`QC_OPENAI_MODEL` and `QC_OPENAI_REASONING_EFFORT` optionally override these
defaults at startup. Other assistants keep their existing global model settings.
This is a per-request agent copy; it does not mutate the shared agent.

QC Activity shows complete turn, server request, model, server/browser tool,
canvas read/save and widget-fetch durations. Server requests include time to the
first event and first assistant text when present. A complete turn includes
browser-tool resumptions; model timings include provider network time and token
generation. These intervals overlap and must not be summed. Widget fetch timing
ends when data arrives; it does not measure browser paint. Backend logs emit
`chat_timing` JSON with run/turn IDs, model, reasoning effort, durations and token
counts. Telemetry never records prompts, SQL arguments or tool results.

Query-backed charts accept validated hex `color`, `colors`, or named
`seriesColors` overrides on the saved section. Explicit overrides survive QC
light/dark presentation; theme defaults apply only to unstyled series. Heatmaps
use their separate `colorScale`/minimum/maximum settings.
