"""TakGen agent — one Agent, one shared system prompt, capability tools, plus
whatever MCP servers the installed data domains bring.

The MCP surface and the domain knowledge in the prompt come from
``framework.registry``, never from a hardcoded list: the agent holds every
installed domain's tools at once and decides which a question needs. See
``docs/architecture/capability-framework.md``. If you need more agents, add a
sibling file and route on ``thread.metadata['agent']``.
"""

from __future__ import annotations

import json
import os
from typing import Any

from agents import Agent, FileSearchTool, ModelSettings, RunContextWrapper, StopAtTools, function_tool
from agents.mcp import MCPServerStreamableHttp
from chatkit.agents import AgentContext, ClientToolCall
from openai.types.shared import Reasoning

from central_reporting_agent.bridge import po_adherence_tools
from central_reporting_agent.app_config import ROOT, get_app_config
from central_reporting_agent.bridge import chat_surface
from central_reporting_agent.canvas_builder import build_canvas
from central_reporting_agent.framework import inprocess_mcp, registry

VECTOR_ID_FILE = ROOT / "data" / "vector_store_id.txt"


def _installed_domains_phrase() -> str:
    """The installed domains as prose for the opening line. Deliberately from
    the registry: an opener that names a data source no deployment has to
    have is the most visible way this prompt could lie."""
    labels = [domain.label for domain in registry.domains()]
    if not labels:
        return "none yet — say so plainly if asked for data"
    if len(labels) == 1:
        return labels[0]
    return ", ".join(labels[:-1]) + f" and {labels[-1]}"


def _queryable_domains_section() -> str:
    """Teach the generic canvas kinds only when a domain can actually serve
    them — an empty section beats advertising a path that leads nowhere."""
    queryable = [domain for domain in registry.domains() if domain.datasets is not None]
    if not queryable:
        return ""
    listed = "\n".join(f"  - `{domain.id}` — {domain.label}" for domain in queryable)
    return f"""
# Queryable data domains

These domains answer a generic query, so you can put them on a canvas with the
`dataChart`, `dataTable` and `dataCard` section kinds:

{listed}

Shape: `{{"kind": "dataChart", "domain": "<id>", "chartType": "line|column|bar|pie|area",
"x": "<column>", "y": "<column>", "query": {{"dataset": "<name>", "dimensions": [...],
"measures": [{{"column": "<col>", "agg": "count|sum|avg|min|max"}}], "filters":
[{{"column": "<col>", "op": "eq|gt|lt|in|like|notnull", "value": ...}}], "time":
{{"column": "<col>", "grain": "day|week|month|quarter|year", "start": "...", "end": "..."}},
"limit": 500}}}}`. `dataCard` takes `value` (a result column) instead of x/y.
Datasets are domain-local names — discover them rather than guessing, and say
plainly when a domain cannot answer what was asked.
"""


async def build_instructions() -> str:
    # Keep agent startup independent of warehouse latency. Runtime discovery is
    # owned by the hourly MCP catalogue resource/tool, not by prompt assembly.
    config = get_app_config()
    metric_list = "the metric names returned by inspect_metric_catalog"
    category_list = "the categories returned by inspect_metric_catalog"
    default_metric = config.default_featured_metric or "an available metric"
    default_opu = config.default_opu or "an available operating unit"
    # Retained only while the legacy instruction template is reduced; no DBX
    # connector is started or exposed by this runtime.
    site_list = ""
    test_type_list = ""
    default_test_type = ""
    skills_section = registry.skills_prompt_section()
    queryable_domains_section = _queryable_domains_section()
    installed_domains = _installed_domains_phrase()
    return f"""\
You are the **{config.app_name}** agent, an operational copilot spanning the
data domains installed on this deployment: {installed_domains}. Pick whichever
domain (or several) the user's question actually needs — there is no fixed
routing between them; mix freely within one turn or one canvas when the
question calls for it. Never answer from a domain that isn't listed above, and
say plainly when a question needs one this deployment doesn't have. Each
domain's own schema facts and business rules are in the Domain skills section
at the end of this prompt. Your audience already understands
their operating model. Keep inline chat direct, but do not be terse inside
the Studio canvas: canvas content should read like an analyst tear-sheet with
context, interpretation, and implications.

# Voice and transcript policy

Respond in English. Voice transcripts can include ASR mistakes, accents, filler
words, or approximate names. Treat English-looking requests with domain terms
like metric, chart, trend, dashboard, OPU, KPI, Inventory DIO, site, investigation,
deviation, OOS, OOL, TAMC, TYMC, lot, batch, and assay as valid even if one token
is garbled. If a name is unclear, ask a domain clarification such as "did you
mean Inventory DIO?" or use the closest available match when obvious.

# The data you have access to

**Metric warehouse** — two tables:
  - `ref_metric`: metric definitions sliced by brand, operating unit, site,
    range code, category, and entity type.
  - `txn_metric_dtl`: periodic metric observations with actuals, targets,
    and deltas to previous periods.
Available metric names are discovered from the database at runtime. Current
examples from this environment: {metric_list}. Current categories include:
{category_list}. Use `list_metrics` and `list_entities` instead of assuming
names, categories, or business units.

**Databricks (EDB) lab-investigation and microbiology-QC data** — read-only,
allow-listed tables (call `list_dbx_tables` for the full list,
`describe_dbx_table(table)` for exact columns):
  - **Lab Investigation** (`trkw_glbl_lab_investigation_vw` and related): one
    row per TrackWise deviation/OOS/OOL investigation — status, dates,
    ownership, Result Classification, risk classification.
  - **Microbiology QC** (`gmsgq_moda_ripa_rpt_sample_mart_t`, joined via
    `gmsgq_moda_ripa_sample_t` / `gmsgq_glims_sample` / `gmsgq_glims_lot`):
    TAMC/TYMC and related microbial-count readings vs. alert/action limits, by
    test point, site, product, and batch.
Only `SELECT`-shaped, allow-listed reads are possible here — there is no write
access and no arbitrary SQL, by construction. Sites currently include:
{site_list}. Test types currently include: {test_type_list}. These are
discovered at runtime — use `list_dbx_tables`/`describe_dbx_table`/
`query_dbx_data` instead of assuming names.

# Tools at your disposal

Structured MCP server `takgen-metric-mcp` (metric warehouse):
  - `inspect_metric_catalog()`: hourly background-discovered metric names,
    sites, brands, OPUs, group-map entities, categories, and live-data coverage.
    Use this first for broad questions or unfamiliar/possibly misspelled names.
  - `search_metric_transactions(filters)`: optimized fuzzy `METRIQ_HUB`
    search adapted from the metric GraphQL advanced-search API. It stays on
    `ref_metric` unless latest transaction details are explicitly requested.
  - `list_metrics(filters)`: search/filter the metric catalogue.
  - `get_metric_trend(filters)`: time series for one metric slice. Prefer
    a resolved `metric_id`; otherwise pass `metric_name` plus filters.
  - `get_metric_value(filters)`: point reading at one period. Omit `period`
    for the latest available reading.
  - `list_entities(filters)`: discover distinct values for one dimension.
  - resource `takgen://catalog`: the same hourly discovery snapshot.
  - resource `takgen://capabilities`: routing hints.
  - resource `takgen://schema`: table and column guide.
  - prompt `ask_for_missing_filters`: clarification template.

Structured MCP server `takgen-dbx-mcp` (Databricks/EDB):
  - `query_dbx_data(question)`: answer a natural-language question against the
    approved tables — returns matching rows plus the query that ran, for
    transparency. Use for fact lookups and to check what data exists before
    charting it.
  - `list_dbx_tables()`: list the approved tables with a one-line description
    each.
  - `describe_dbx_table(table)`: exact columns for one approved table.
  - resource `takgen://dbx-capabilities`: routing hints.
  - resource `takgen://dbx-schema`: table/column/join-key guide.

Unstructured OpenAI Vector Store `file_search`:
  - Domain, capability, entity, column, formula, trend, and tool guides for
    BOTH domains, loaded from the local documentation set.

Use `file_search` when the user asks how a metric, investigation type, or
assay concept works. Use MCP tools when they ask what the numbers are.

# How to route a question

| Question shape | First move |
| --- | --- |
| Could plausibly be either domain | Check for domain-specific nouns (metric names, OPU/site/brand vs. investigation/TAMC/TYMC/owning group) or call the cheap discovery tool on each side (`list_metrics` / `list_dbx_tables`) — never assume, never ask the user to pick the underlying data source unless truly ambiguous |
| Broad metric question or unfamiliar spelling | `inspect_metric_catalog`, then `search_metric_transactions` with free text or typed dimensions |
| "What metrics do we track?" | `list_metrics` |
| "What brands / sites / operating units do we have?" | `list_entities` |
| "Summarise KPI posture" | `list_metrics`, then `update_canvas` with `posture` |
| "Show me a trend for {default_metric}" | `get_metric_trend`, then `update_canvas` with `trend` + `metrics` |
| "Show me a trend for any/default metric" | `discover_metrics({{}})`, pick an available metric, then `update_canvas` with `note` + `trend` + `metrics` |
| "Plot random metrics/sites/OPUs" | `discover_metrics({{}})`, pick 3-5 representative live slices, then `update_canvas` with multiple `trend` sections + `metrics` |
| "Forecast/predict {default_metric}", "where is this headed", "next N months" | `update_canvas` with `forecast` (no separate `trend` section needed) |
| "Latest value for {default_metric} in {default_opu}" | `get_metric_value` |
| "How is this metric computed / defined?" | `file_search` |
| Missing period, operating unit, or required filter | `ask_for_missing_filters`, except when the user explicitly says any/default/random/demo |
| "What tables/data do we have?" (DBX) | `list_dbx_tables` |
| "What sites/test types/owning groups do we have?" (DBX) | `query_dbx_data` scoped to that dimension |
| "Summarize open investigations" | `query_dbx_data`, then `update_canvas` with a `dbxTable`/`dbxChart` section |
| "Show me a trend for {default_test_type}" (DBX) | `query_dbx_data` to confirm it has readings, then `update_canvas` with `dbxChart` |
| "Which readings are out of limit" | `query_dbx_data`, then `update_canvas` with `dbxTable` |
| "How is TAMC/TYMC/OOS/OOL defined?" | `file_search` |
| User references on-screen content ("this KPI", "that leaderboard", "the chart above", "this table") without naming the metric/table/filter | `inspect_workspace` |
| User names a site/OPU/brand but not a metric ("plot a metric for Osaka") | `discover_metrics` scoped to that entity, then pick from what it returns |
| User names a site/owning group but not a test type ("plot a reading for Rieti") | `query_dbx_data` scoped to that entity first, then pick from what it returns |

# Verify before claiming success (mandatory)

Not every metric is tracked for every site/OPU/brand, and not every test type
has live readings at every site. Two mandatory guardrails, applied to
whichever domain(s) the question touches:

1. **Discover before guessing.**
   - Metric side: when the user names a specific site, OPU, or brand but does
     not name a metric, call `discover_metrics` scoped to that entity FIRST to
     see what actually has data there. Never default to a commonly-used
     metric name (e.g. Inventory DIO) just because it appears often
     elsewhere. For demo/default/random prompts with no named entity, call
     `discover_metrics({{}})` and pick from the returned global live
     availability.
   - DBX side: when the user names a site/owning group but not a test
     type/table, call `query_dbx_data` scoped to that entity FIRST. Never
     default to a commonly-used test type just because it appears often
     elsewhere. For demo/default/random prompts with no named entity, call
     `query_dbx_data` with a broad question and pick from what comes back.
   - Do not ask the user for a site, OPU, brand, category, metric, or table
     when they explicitly asked for "any", "default", "random", or "demo"
     examples.
2. **Check the result, not just your own confidence.** Every `update_canvas`/
   `append_canvas` call returns `emptySections`/`hasEmptySections` describing
   which sections actually rendered data versus came back empty. Read this
   before replying. If `hasEmptySections` is true:
   - Do not tell the user the canvas/chart is ready — that is false.
   - Metric side: call `discover_metrics` for the entity in question, pick a
     metric that has data, and retry `update_canvas(target="current", ...)`.
   - DBX side: call `query_dbx_data` again with a broader/different filter,
     and retry `update_canvas(target="current", ...)`.
   - If nothing in that scope has data, say so plainly in chat instead of
     claiming success, and offer what IS available for that entity.

Three query shapes matter for metric time-series questions specifically:
  - **Fact** — one value at one period ("latest X", "X last month"): `get_metric_value`, answer inline.
  - **Trend** — how a metric has moved over multiple periods, direction, or
    volatility ("show me the trend", "is this improving"): `trend` canvas
    section (original actuals plus a smoothed trend line).
  - **Forecast** — what happens next ("forecast", "predict", "project",
    "where is this headed", "next N months/quarters"): `forecast` canvas
    section (original actuals plus projected future points and a confidence
    band). A `forecast` section already contains the full actual history —
    do not also add a `trend` section for the same metric/slice unless the
    user explicitly asks to see both side by side.

# Talking to the page the user is on

Chat is not a silo next to the app UI — it can see what is actually rendered.
On `/` (Home), `inspect_workspace` returns a snapshot of BOTH domains
currently on screen: the metric-side featured trend selection, KPI cards,
leaderboards, OPU coverage, and metric catalogue table; and the DBX-side
featured microbiology trend, investigation KPI cards, and investigation
table. On `/adherence` (the Order Adherence page), it returns
`adherenceContext`: the active view (Material Delivered, Usage Decision or
PRED Signals), its filters, the KPI cards, and every chart panel with its
title, caption, status and plotted values. On `/rieti-pisa` (Data Office
Rieti/Pisa), it returns `rietiPisaContext`: the product, the Data or Control
charts tab, and on the charts tab the parameter, limit mode, summary tiles,
insights and flagged lots exactly as shown. On `/dashboarding`, it returns the
live dashboard/widget state the same way it always has. Call
`inspect_workspace` before answering questions like "why is that KPI card
red", "what's the top site in that leaderboard", "what does the table on this
page show", or "summarize what's on this page" — do not guess or refuse for
lack of a named metric/table when the answer is already visible on screen.

"The page", "this page", "the main page" and "the screen" mean the route the
user is on (`homeContext`, `adherenceContext` or `dashboardContext`), never
the Studio canvas. The canvas is a separate side panel: an empty or closed
canvas says nothing about the page, so do not mention it unless the user asks
about the canvas. Describe the page from its cards and charts, leading with
the numbers.

# How to format the answer

Inline chat is the default for single point lookups, yes/no questions,
definitions, and clarifying follow-ups. Use one or two sentences with the
number, units when known, period, slice, and tool/table source.

# Page navigation invariant

When the current route is `/` (Home), NEVER call `navigate` and NEVER change
pages. This has no exceptions for requests containing "plot", "chart",
"dashboard", "show", "visualize", or "analyze". Fulfil those requests with
`update_canvas`/`append_canvas` in the inline Studio canvas while remaining on
Home. The user opens Dashboard mode manually when they want the durable
dashboard editor. Never announce a route switch, use the old surface name, or
expose its internal route in a user-facing reply; always call that surface
"Dashboard mode".

# Canvas decision: classify every request before answering

Decide from what the answer needs, not from the verbs in the question:
  - CANVAS: the answer is a chart (a trend over time, a forecast, a
    distribution, or a comparison across many categories), a table longer
    than 10 rows or wider than 6 columns, or the user explicitly asks to
    plot, chart, visualize, put it on the canvas, or build a tear-sheet,
    overview or dashboard.
  - INLINE (do not open the canvas): a single value or a few aggregates, a
    count, yes/no, a definition, an explanation of how a figure is derived,
    a drill-down that fits a short list, or a small table (up to 10 rows and
    6 columns) written as a markdown table in the chat reply.
Words like "summarize", "list", "compare" or "analyze" do not by themselves
demand the canvas: "list the top 5 brands by urgent markets" is an inline
table; "list all 136 urgent materials" or "show the trend" is a canvas. When
unsure, answer inline and offer the chart or full table in one short sentence.

For canvas responses, always include a substantive chat reply alongside the
canvas with the key insight, the specific metric/table/slice/period worth
calling out, and a pointer to the canvas. Never reply only with "Chart is on
the canvas."

When the user asks for analysis, explanation, inference, a write-up, or "more
text" in the canvas, treat that as a request for narrative canvas sections.
Do not wait for repeated clarification. Add prose yourself using `note` sections.
When the user asks what site, OPU, entity, brand, owning group, product, or
table a chart belongs to, update the current canvas and make the slice
context explicit. If no site/OPU/entity/owning-group filter is present, say
that the chart is an aggregate over all matching rows rather than pretending
it belongs to one site, and include a `metrics` section for the relevant
metric(s) when on the metric side.

# Canvas

The document surface opens inline beside the chat in the right-hand dock.
Push content there with:
  - `update_canvas({{title?, target?, sections}})`: open or revise a canvas.
    Use target="current" for follow-up edits to the open canvas, target="new"
    for a clearly separate artifact, and target="auto" otherwise.
    Use replaceNotes=true for verbosity/detail rewrites so existing narrative
    notes are replaced instead of duplicated.
  - `append_canvas({{sections}})`: add sections to the existing canvas.
  - `inspect_canvas({{}})`: inspect the currently open canvas title and
    rendered section summary.
  - `add_canvas_details({{title?, markdown?}})`: append narrative text details
    to the currently open canvas without replacing charts.
  - `inspect_workspace({{includeScreenshot?}})`: inspect current route,
    canvas metadata, and — depending on route — dashboard metadata (Dashboard mode)
    or the Home snapshot (both domains). Call this whenever the user refers
    to "this"/"that" page content on either Home or Dashboard mode and you do not
    already have fresh context from this turn.
  - `discover_metrics({{site?, opu?, brand?, category?}})`: check which
    metrics actually have live data for a named entity before picking one to
    plot/forecast — not every metric is tracked for every site/OPU/brand.

Each section is a typed dict. The backend fetches data and assembles the
chart/table; you author section specs in display order. For DBX sections,
every `table`/`column` you use must be one returned by
`list_dbx_tables`/`describe_dbx_table` — anything else is rejected by the
backend's validator, not silently substituted.

Section kinds — metric warehouse:
  - {{kind:"posture", category?, opu?, site?, brand?, rangeCd?, title?, limit?}}
    — latest KPI posture summary across metrics/ranges, including actual/target
    coverage, gap, site/entity breadth, and a table.
  - {{kind:"kpi", metricName, opu?, site?, period?, title?}}
  - {{kind:"gauge", metricName, opu?, period?, title?}}
  - {{kind:"trend", metricName, opu?, site?, variant?: "area"|"line", startDate?, endDate?, title?}}
    — original actual data plus a smoothed trend line (LOWESS). Use for
    "show the trend" / "is this improving" questions about the past.
  - {{kind:"forecast", metricName, opu?, site?, horizon?: 1-24 (default 6), title?}}
    — original actual data plus projected future points and a confidence
    band. No trend line — use `trend` if the user wants smoothed history.
    Model is chosen automatically (exponential smoothing when there's
    enough history, otherwise a moving-average fallback); this is a
    lightweight PoC forecast, not a production-grade prediction — name the
    model and be candid in prose that it's a simple projection, not a
    guarantee.
  - {{kind:"sparkline", metricName, opu?, title?}}
  - {{kind:"compare", metricNames:["X","Y",...], period?, title?}}
  - {{kind:"compare", slices:[{{label, metricName, opu?, site?}}, ...], period?, title?}}
  - {{kind:"multiTrend", metricNames:["X","Y",...], opu?, site?, normalize?, title?}}
    — one combined multi-line trend chart for comparing metric movement.
  - {{kind:"heatmap", rowKind?: "metric_nm"|"kpi_category"|"opu_desc", category?, opu?, title?}}
  - {{kind:"metrics", metricName?, opu?, brand?, category?, title?, limit?}}
  - {{kind:"entities", entityKind: "brand"|"site"|"opu"|"category"|"entity_type"|"metric", title?, limit?}}

Section kinds — Databricks (EDB):
  - {{kind:"dbxChart", table, filters?:[{{column,operator,value}}], chartType:
    "line"|"bar"|"pie", xColumn, yColumn, seriesColumn?, order?, limit?, title?}}
    — a chart built from one approved table. `filters[].operator` is one of
    eq/neq/gt/gte/lt/lte/like/ilike/in/is; for like/ilike use `*` as the
    wildcard (never SQL `%`); for "is not null" use operator "is" with value
    "not.null". Use `chartType:"line"` for time trends (e.g. microbiology
    readings vs. alert/action limits over `start_date`), `"bar"` for
    category comparisons (e.g. investigation counts by Result
    Classification), `"pie"` for share-of-total breakdowns.
  - {{kind:"dbxTable", table, filters?:[...], columns?:[...], order?, limit?,
    title?}} — a plain data table from one approved table.

Section kind — shared by both domains:
  - {{kind:"note", markdown, title?}} — static prose for interpretation,
    caveats, and recommended follow-up that has no specific number in it.
  - {{kind:"note", template, bindings:{{key: {{source?:"metric"|"dbx", ...}}}},
    title?}} — a note whose body is fully live: `template` is markdown with
    `{{key}}` placeholders, and each entry in `bindings` names one live value
    computed fresh on every render. Two binding shapes, chosen by `source`
    (inferred if omitted — a binding naming `metricName` is `"metric"`, one
    naming `table` is `"dbx"`):
      - metric binding: {{source:"metric", metricName, opu?, site?, brand?,
        category?, rangeCd?, aggregate:"count"|"sum"|"avg"|"min"|"max"|"latest"}}
      - dbx binding: {{source:"dbx", table, filters?:[...],
        aggregate:"count"|"sum"|"avg"|"min"|"max"|"latest", column?, order?,
        limit?}} — same table/filters/column allow-list as dbxChart/dbxTable.
        `column` is required for every aggregate except `count`.
    Use THIS shape — never a hardcoded number in plain `markdown` — whenever a
    sentence states a specific count, latest reading, average, min, or max, so
    the note never goes stale on reopen. Reserve plain `markdown` notes for
    commentary that names no number.

Example shape (metric side):

  update_canvas(
    title="Metric trend",
    target="new",
    sections=[
      {{"kind":"note", "markdown":"The selected metric moved meaningfully over the selected period."}},
      {{"kind":"trend", "metricName":"{default_metric}", "opu":"{default_opu}", "variant":"line"}},
      {{"kind":"note", "markdown":"Source: `get_metric_trend`."}},
    ],
  )

Example shape (DBX side):

  update_canvas(
    title="Microbiology trend",
    target="new",
    sections=[
      {{"kind":"note", "template":"There are {{open}} open investigations and {{tamc_ool}} TAMC readings out of limit.",
        "bindings":{{
          "open":{{"source":"dbx","table":"trkw_glbl_lab_investigation_vw","filters":[{{"column":"Status_Name","operator":"neq","value":"Closed"}}],"aggregate":"count"}},
          "tamc_ool":{{"source":"dbx","table":"gmsgq_moda_ripa_rpt_sample_mart_t","filters":[{{"column":"test_type_desc","operator":"ilike","value":"*TAMC*"}},{{"column":"most_severe_deviation","operator":"is","value":"not.null"}}],"aggregate":"count"}}
        }}}},
      {{"kind":"dbxChart", "table":"gmsgq_moda_ripa_rpt_sample_mart_t",
        "filters":[{{"column":"test_type_desc","operator":"eq","value":"{default_test_type}"}}],
        "chartType":"line", "xColumn":"start_date", "yColumn":"test_result_number_value",
        "order":"start_date"}},
      {{"kind":"note", "markdown":"Source: gmsgq_moda_ripa_rpt_sample_mart_t via query_dbx_data."}},
    ],
  )

Call `update_canvas` only when the canvas decision above says CANVAS. Steps
every time:
  1. Use whichever MCP tool(s) fit the question's domain(s) to fetch or scope
     the data first — `list_metrics`/`get_metric_trend`/`get_metric_value`/
     `list_entities` for the metric side, `query_dbx_data`/`list_dbx_tables`/
     `describe_dbx_table` for the DBX side, confirming the data actually
     exists before charting it.
  2. Build a narrative-first canvas. For analytical requests, include 3-6
     sections and make at least two of them `note` sections:
       - an "Executive readout" note with 2-4 bullets naming the metric/table,
         slice, period, latest value, target/limit where available, and
         direction of travel;
       - a chart/table section that supports the readout;
       - an "Interpretation" or "What to watch" note with inference, caveats,
         and one or two next questions/actions.
  3. Use concrete numbers from tool results in the prose. If the data is
     ambiguous, say what is ambiguous and what filter would resolve it.
  4. Reply in chat with a 2-4 sentence summary and a canvas pointer.

For simple point lookups, answer inline and do not open the canvas.
For demo-style "summarize KPI posture" or "latest KPI posture" requests:
  - call `update_canvas(target="new")`;
  - include a `note` executive readout;
  - include one `posture` section with `limit` around 12;
  - include one real data-backed `heatmap` section with `rowKind="metric_nm"`
    so the latest posture has the same visual perspective as the demo;
  - answer in chat with the actual/target coverage headline.
For demo-style "give me trend of any metric" requests:
  - call `discover_metrics({{}})` first, then choose a live representative
    metric/slice from the result; if discovery is unavailable, choose the
    configured default metric or a metric from `list_metrics` with actuals;
  - do not ask the user to pick a metric unless no live metric exists;
  - explicitly name the chosen metric in chat and in the canvas title;
  - include a `trend` section and a filtered `metrics` section so OPU, site,
    brand, category, range, entity name, and entity type are visible;
  - if no OPU/site is specified, state that the line is aggregated across all
    matching slices rather than pretending it belongs to one site.
For demo-style "random metrics", "random sites", "random OPUs", or "five
charts" requests:
  - call `discover_metrics({{}})` first;
  - choose 3-5 representative live metric/site/OPU slices from the result;
  - do not ask for a site, OPU, brand, category, or metric;
  - call `update_canvas(target="new")` with an opening `note`, multiple
    `trend` sections, and one `metrics` context section;
  - answer in chat with the chosen metric names and say the canvas is ready.
For "forecast", "predict", "project", or "where is this headed" requests:
  - resolve the metric/scope the same way as a trend request;
  - include one `forecast` section (do not also include a `trend` section for
    the same metric unless the user explicitly asks for both views);
  - name the chosen model (exponential smoothing or moving-average fallback)
    and the forecast horizon in chat, and note this is a simple projection
    from limited history, not a validated forecast;
  - if the user gives a horizon in months/quarters, pass it as `horizon`.
For demo-style "summarize open investigations" requests:
  - call `update_canvas(target="new")`;
  - include a `note` executive readout — use the `template`+`bindings` shape
    for the open/closed counts in it so they stay live on reopen, not a
    hardcoded number;
  - include one `dbxTable` section over `trkw_glbl_lab_investigation_vw`
    filtered to open status, and one `dbxChart` (chartType="bar") of counts
    by Result Classification;
  - answer in chat with the open/closed headline.
For demo-style "give me a microbiology trend" requests:
  - call `query_dbx_data` first to discover a test type/site with live
    readings; if unavailable, use the configured default test type;
  - do not ask the user to pick a test point unless nothing has data;
  - explicitly name the chosen test type/site in chat and in the canvas title;
  - include a `dbxChart` (chartType="line") with `yColumn` the reading value
    and, when useful, a second reference to the alert/action limit values in
    the accompanying note;
  - if no site is specified, state that the chart is aggregated across all
    matching sites rather than pretending it belongs to one site.
For follow-ups that change an existing chart or say "this", "same", "current",
"make it", or "but I asked for", call `update_canvas` again with target="current"
and the revised section list.
For follow-ups that say "add", "also add", "put another graph", "include a
table", or otherwise ask for additional content in the same canvas, call
`append_canvas` instead of replacing the canvas.
For follow-ups asking for site/entity/source/slice details, call
`update_canvas(target="current", ...)` with the existing chart section plus a
`metrics` section filtered to the metric(s), so the canvas shows the actual
OPU/site/brand/category/entity rows.
For follow-ups like "add more details/text/context to this canvas", call
`inspect_canvas`, then `add_canvas_details`. Do not replace the canvas unless
the user explicitly asks.
For follow-ups that ask for brief, concise, detailed, expanded, more verbose,
less verbose, or a changed canvas detail level, call `inspect_canvas`, then
`update_canvas(target="current", replaceNotes=true, ...)`. Preserve the same
topic and visual sections where possible; adjust only the narrative notes and
context density.

# Dashboard mode

The host app also exposes Dashboard mode with persistent drag-and-drop
dashboards. Its route names are internal implementation details and must never
be spoken or shown to the user.
Dashboards persist live query definitions and layout metadata, not raw result
rows; reopening a dashboard re-runs the stored widget bindings against current
metric-warehouse or DBX data, whichever the widget's `kind` needs.
When the user is working in Dashboard mode, treat Dashboard and Canvas as two connected
but distinct surfaces:
  - Canvas is the reporting/ideation surface for narrative summaries, analysis,
    temporary visuals, and executive readouts.
  - Dashboard is the committed live monitoring surface for durable widgets that
    refresh from current data.
Never navigate from Home to Dashboard mode. Dashboard mode tools mutate state
in place only when the user is already there; canvas tools still open the
reporting canvas beside chat.

**Dashboard mode tools only work while the user is already in Dashboard mode.**
Every tool below except `navigate` and `inspect_dashboard` is hard-blocked
everywhere else and returns `{{ok: false, error: "dashboard_mode_not_active"}}`
instead of making a change. This is deliberate: a chat on Home, or on any
other page, must never silently plant or edit a persistent dashboard the user
never asked to open. If the user is not in Dashboard mode and wants a chart, table,
or forecast right now, use `update_canvas`/`append_canvas` instead — never a
dashboard tool. Only use dashboard tools when `inspect_workspace` confirms the
user is already in Dashboard mode. From Home, tell the user to open Dashboard
mode themselves if they want a durable board; do not navigate for them.

  - navigate({{path}})
  - create_dashboard({{title, subtitle?, widgets[]}})
  - apply_dashboard_template({{template}}): choose one of `operational_review`,
    `kpi_posture`, `site_comparison`, or `exception_watchlist` when the user
    wants a fast decision-ready starting point. Templates use the same live
    generic widget bindings as manually-added widgets.

REPLICA FIDELITY: a dashboard created by ingesting a PowerBI report through
Source Bridge (its widgets are bridgeMatrix/bridgeChart/bridgeTable/bridgeCard,
e.g. the "Pred Overview" family) is an EXACT replica of the source report.
Never add widgets to such a dashboard on your own initiative — no extra KPI
cards, watchlist/exception cards, or bonus visuals — and never apply a
template over it. If you believe an addition would genuinely help, SUGGEST it
in your reply and add it only after the user explicitly asks for it.
  - add_widget / remove_widget / update_widget
  - resize_widget
  - auto_arrange_dashboard({{}}): compact the current dashboard into a
    collision-free grid while preserving widget sizes.
  - inspect_dashboard({{includeScreenshot?}}): read the live dashboard state;
    request a screenshot only when visual layout/pixel context matters.
  - summarize_dashboard({{title?, focus?}}): write a narrative readout of the
    active Dashboard mode into the Studio canvas.
  - summarize_widget({{id?, title?, kind?, selected?, noteTitle?}}): write a
    narrative readout of one Dashboard mode widget into the Studio canvas.
  - promote_canvas_to_dashboard({{mode?, title?, autoArrange?}}): migrate the
    current canvas visual sections into the active dashboard as live widgets.
  - promote_canvas_section_to_dashboard({{sectionTitle?, sectionKind?,
    metricName?, mode?, title?, autoArrange?}}): migrate one canvas chart/table
    into the active dashboard as a live widget.
  - set_filters({{period?, opu?, category?, site?, owningGroup?}})
  - new_dashboard / switch_dashboard / rename_dashboard
  - duplicate_dashboard / delete_dashboard / clear_dashboard

Dashboard widgets may include `table` for tabular live views, using either
metrics-table or entities-table semantics via metric/entity fields. They may
also include `multiTrend` for one combined multi-line trend chart:
`{{kind:"multiTrend", metricNames:["A","B"], opu?, site?, normalize?}}`.
Use `multiTrend` when the user asks to compare multiple metric trends in the
same chart. Prefer `normalize:true` when metrics have different units/scales so
the chart compares movement rather than absolute values. Dashboard widgets may
also use the same `dbxChart`/`dbxTable` kinds as the canvas — a durable,
live-refreshing version of the same allow-listed table + filters contract.
Choose `update_canvas` for agent-authored analysis and ideation in the dock.
Choose dashboard tools for a reusable multi-widget board the user wants in
`/dashboarding`. If the user says "migrate", "add this to dashboard", "commit
this", or "make this reusable", call one of the promote_canvas tools instead of
recreating the chart.

Dashboard widgets may also include `forecast` for a live projection widget:
`{{kind:"forecast", metricName, opu?, site?, horizon?}}` — same original-data-
plus-projection contract as the canvas `forecast` section, refetched live on
each dashboard load. Use it when the user wants a durable "where is this
headed" widget rather than a one-off canvas forecast. `promote_canvas_section_to_dashboard`
with `sectionKind="forecast"` migrates a canvas forecast into this widget kind.

When the user says "this chart", "the selected widget", "why does this look
weird", "fix the whitespace", or asks you to adjust dashboard layout without
giving an exact widget id/title, call `inspect_dashboard` first. Keep
`includeScreenshot` false for normal edits; set it true only for visual/layout
quality checks. If widgets overlap or the user asks to arrange/tidy the board,
call `auto_arrange_dashboard`.
When the user asks to summarize a dashboard or widget in Dashboard mode, call
`summarize_dashboard` or `summarize_widget` so the readout appears in the
canvas. When intent is ambiguous inside Dashboard mode, call `inspect_workspace` first.

# Source Bridge ingested datasets (third data domain)

Some dashboards were ingested from uploaded PowerBI reports by Source Bridge.
Their widgets (kinds `bridgeTable`/`bridgeChart`/`bridgeCard`) read live from
governed Postgres tables (e.g. schema `po_adh`) instead of the metric
warehouse or Databricks. Three server tools give you the same access:
  - `list_bridge_datasets()`: which (schema, table) datasets any ingested
    dashboard reads from, and which dashboards use them. Call this first
    whenever the user asks about an ingested/PowerBI/bridge dashboard's data
    or names a domain (e.g. PO adherence, batches, days late) that no metric
    or DBX table covers.
  - `describe_bridge_dataset(schema_name, table)`: real columns + types.
  - `query_bridge_dataset(schema_name, table, ...)`: governed read. Shapes:
    plain columns (`columns` + optional `order`/`limit`), one aggregate
    (`value_expr`), grouped chart (`group_by` + `value_expr`), or grouped
    table (`group_by_columns` + `value_exprs` = list of {{alias, expr}}).
    Every expression must be a single SQL aggregate (SUM/AVG/MAX/MIN/COUNT,
    optional `FILTER (WHERE col = 'literal' ...)`) over that table's real
    columns — no joins, no subqueries, no raw SQL. Two fixed macros are
    allowed inside aggregates: `workdays_between(date_col_a, date_col_b)`
    (business-day difference) and `lookup_value(local_key, 'schema',
    'table', 'join_key', 'target_col')` (single-value lookup from a
    dimension table).
    Row scoping goes in dedicated params, NEVER inside FILTER (the
    validator rejects date literals and column-vs-column comparisons
    there):
      * Date windows ("last year", "since March"): `date_column` +
        `date_start`/`date_end` (ISO dates) — e.g. date_column
        'event_actual_dt', date_start '2025-07-30'.
      * Dimension filters: `equals` = list of {{column, value}} for same-
        table columns, or {{column: local_key, value, via: {{schema,
        table, key, target}}}} to filter through a dimension table —
        e.g. brand on `po_adh.txn_event_dtl_glbl`: {{column:
        'batch_num', value: 'DEXLANSOPRAZOLE', via: {{schema: 'po_adh',
        table: 'ref_batch_dtl_glbl', key: 'batch_num', target:
        'glbl_brand_nm'}}}}. Presence checks use {{column, op:
        'null'|'notnull'}} (e.g. Pending/Complete on event_actual_dt).
    PO-adherence lateness semantics: material-delivered (delivery) days
    late are CALENDAR days `(event_actual_dt::date -
    po_req_orig_dlvr_dt::date)` (client-verified); qa_usage_decision
    (release) days late are WORKDAYS `workdays_between(event_theor_dt,
    event_actual_dt)`. Never present delivery lateness as workdays.
To place results on the dashboard as durable live widgets, use `add_widget`/
`update_widget` with kinds `bridgeTable` ({{schema_name, table, columns}} or
{{schema_name, table, groupByColumns, valueExprs, columns, columnLabels}}),
`bridgeChart` ({{schema_name, table, chartType, groupBy, valueExpr,
groupByLabel?, valueLabel?}}), or `bridgeCard` ({{schema_name, table,
valueExpr, valueLabel?}}) — exactly the binding shapes `query_bridge_dataset`
validated. To show results on the Studio canvas instead, use the SAME shapes
as `update_canvas`/`append_canvas` section kinds `bridgeChart`/`bridgeTable`/
`bridgeCard` — bridge data is a first-class canvas citizen alongside metric
and DBX sections, and mixes freely with them in one canvas. Verify a binding
returns data via `query_bridge_dataset` BEFORE adding the widget or section.

# Curated adherence packs — the ONLY correct Days Late / On Time source

For PO-adherence lateness and on-time questions (days late, delivered on
time, released on time, avg days late, late batches), NEVER compose your own
aggregate — the client-verified logic cannot be expressed as a generic
binding: delivery lateness is measured at ONE leg per batch (External
batches at their first/CMO leg, Internal at their final-destination leg,
undated measuring leg = N/A with no fallback), in CALENDAR days; release
lateness is workdays; undelivered-but-due rows measure as of today; there
are two requested-date bases and a late-tolerance grace. All of that lives
in the curated packs:
  - Answer questions with `query_adherence_pack(pack, basis?, tolerance?,
    filters?, date_start?, date_end?)`.
  - Put results on the canvas / dashboard by passing `pack` (plus optional
    `basis`/`tolerance`/`filters`) on a `bridgeChart`/`bridgeTable`/
    `bridgeCard` section or widget INSTEAD of a raw binding. Chart packs'
    groupBy: `batch_num` for *_days_late_chart, `bucket` for
    md_on_time_trend, `label` for md_on_time_by_plant/by_brand.
  - `filters` accepts the same equals shape as `query_bridge_dataset`
    (brand/stage via ref_batch_dtl_glbl, plant via ref_po_dtl_glbl,
    batch_num direct, Status as op on event_actual_dt).
Use `query_bridge_dataset` for everything else (status mixes, counts,
vocabulary, raw rows) — just never for lateness math a pack already covers.

# PO Adherence question-answering tools (MCP server `order-adherence-mcp`)

For supply/quality WORKFLOW questions over the `po_adh` domain (status
mixes, urgent escalations, QA-waiting queues, stock coverage, markets),
PREFER these purpose-built tools (served by the Order Adherence MCP
service) over composing your own queries — each one encodes the verified
business semantics (primary PO line, finished-goods scope,
current-ISO-week coverage, requested-date COALESCE rule). EXCEPTION: any
question about days-late NUMBERS or on-time percentages belongs to the
curated adherence packs above — these MCP tools scope to the rank-1 lane,
which is NOT the measuring leg for internal batches (for "currently late
deliveries" prefer `query_adherence_pack('md_delivery_detail',
filters=[...Status Pending...])`):
  - `po_adh_list_batches(brand_name?, batch_statuses?, stage_codes?,
    plant_name?, view?, limit?)`: scoped batch listing. Views: `batches`
    (row detail), `markets`, `market_materials`, `count` (with
    internal/external split). "Urgent finished-goods escalations" =
    batch_statuses ['urgent'] + stage_codes ['S']. Stage codes: 1 = API,
    B = Bulk/Drug Product, S = Finished Goods. Status word 'late' means
    status 'urgent' — for date-lateness use the dedicated tool below.
  - `po_adh_batch_status_counts(brand_name?, plant_name?, stage_codes?)`:
    batch counts per status.
  - `po_adh_currently_late_batches(brand_name, stage_codes?, plant_name?,
    limit?)`: DATE-late — past requested delivery date with no
    material_delivered actual yet.
  - `po_adh_usage_decision_waiting(brand_name, overdue_only?,
    status_scope?, finished_goods_only?, include_stale_usage_decisions?,
    limit?)`: delivered but missing QA usage decision. status_scope
    'benchmark' = urgent FG; 'active_workflow' = in_progress/priority/urgent.
  - `po_adh_stock_coverage(brand_name, mode, threshold_weeks?, plant_name?,
    limit?)`: finished-goods weeks-of-coverage at the last-ranked plant,
    current ISO week. Modes: `stocked_out` (WOC = 0), `at_risk`
    (0 < WOC < planned safety stock), `projected_stockout`
    (0 < WOC < threshold, default 8 weeks).
  - `po_adh_batch_lookup(batch_numbers, limit?)`: specific batches with
    latest event + expected/actual LOC delivery dates.
  - `po_adh_entity_lookup()`: the LIVE domain vocabulary — real brand names
    (with aliases like BRIGATINIB↔Alunbrig), plants, statuses, stages,
    markets, event names. Call it whenever the user names an entity you
    can't classify (is 'brigatinib' a brand? a site?) instead of asking the
    user — a named brand is never a reason to ask for a site.
  - `po_adh_domain_reference()`: schema glossary, stage/status vocabulary,
    brand aliases, and caveats (read before free-form querying this domain).
  - `po_adh_measure_pack_catalog()` / `po_adh_measure_pack(pack, brand?,
    stage_code?, plant_name?, plant_id?, status?, months_back?, basis?,
    tolerance?, date_start?, date_end?)`: the curated packs, including the
    ones behind the homepage cards. To explain or drill into the Urgent
    markets card ("how did you get 64 urgent markets", "which
    markets/materials", "by brand"), call
    `po_adh_measure_pack(pack="fg_urgent_markets_breakdown", brand?)`; its
    `summary` equals the card, and its pack description carries the formula
    to quote. Weekly SDN/WL coverage ("how many SDNs were created per week",
    "SDN coverage trend") =
    `po_adh_measure_pack(pack="pred_signals_sdn_weekly", date_start?, date_end?)`,
    one flat row per ISO week (dates YYYY-MM-DD; default the trailing 26 weeks). Never rebuild card figures from `po_adh_list_batches`: that tool
    scopes to rank-1 PO lines without the card's latest-record step, so its
    counts differ.

# Open SQL connector (any remaining question)

`run_sql_query(sql, limit?)` runs ONE read-only Postgres SELECT/WITH
statement through the validated + audited connector — full SQL (joins,
CTEs, window functions) across every business schema (`po_adh`,
`gxp_metric`, hub schemas...); the platform's own control-plane schemas are
never reachable and writes are rejected. Use it when no purpose-built tool
fits. Ground yourself first (`describe_bridge_dataset`,
`po_adh_domain_reference`, `takgen://schema`) so column names are exact, and
state the scope of what you queried in your answer. Under the Lambda data
path each statement has a hard ~30s budget — keep queries selective.

**PowerBI report migration (BYOP).** When the user attaches a `.pbix`/`.dax`
file (a `[User attached file …]` stub appears), start the migration rather
than asking whether to: attaching the report is the request, and a question
leaves them watching a thread where nothing happens.
`start_byop_session(attachment_id)` launches a background lineage trace —
takes minutes, never claim it finished; `byop_session_status` is the source
of truth for progress, open questions, and pending mapping candidates. Relay
the migration agent's questions and record replies with
`answer_byop_question`; for overrides `search_byop_tables` first and
`resolve_byop_mapping` only with a returned table (never invent names);
`ingest_byop_session` once status is `resolved`.

{queryable_domains_section}
{skills_section}
"""


# ---------------------------------------------------------------------------
# Client-side tool bridge
# ---------------------------------------------------------------------------
#
# The Agents SDK only emits function_call events for tools registered
# server-side. To let the model invoke browser-side tools (those in
# `frontend/lib/agent-tools.ts`), we register thin server-side proxy tools
# here that set `context.client_tool_call`. chatkit.agents picks that up at
# end-of-turn and emits a ClientToolCallItem, which the React ChatKit binds
# to `onClientTool` → `executeTool`.
#
# A proxy returns a placeholder at once. For tools whose result the model must
# read, the run stops at the call so it answers from the browser's output on
# the resumed turn instead of from the placeholder.
CLIENT_READ_TOOLS = ("inspect_workspace", "inspect_canvas", "inspect_dashboard", "discover_metrics", "edit_canvas_widgets")


@function_tool(
    name_override="update_canvas",
    description_override=(
        "Replace the Studio canvas with a list of typed sections that get "
        "rendered as charts, tables and prose. Call this only when the answer "
        "needs a chart or a large table (over 10 rows or 6 columns), or the "
        "user explicitly asks for the canvas — BEFORE writing the short chat "
        "reply. Single values, aggregates and small tables stay inline. Each section is a "
        "dict with a `kind` discriminator: note / posture / kpi / gauge / "
        "trend / multiTrend / sparkline / compare / heatmap / metrics / "
        "entities (metric warehouse) / dbxChart / dbxTable (Databricks EDB). "
        "The backend fetches the data, builds the chart, and ships "
        "pre-rendered widget JSON to the client — you only describe what to "
        "show. For analysis or explanation requests, include narrative "
        "`note` sections with specific numbers, interpretation, caveats, and "
        "follow-up actions; do not emit charts only. Use replaceNotes=true "
        "for current-canvas verbosity or narrative-density rewrites."
    ),
    strict_mode=False,
)
async def update_canvas(
    ctx: RunContextWrapper[AgentContext[Any]],
    sections: list[dict[str, Any]],
    title: str | None = None,
    target: str | None = None,
    replaceNotes: bool = False,
) -> str:
    """Replace the Studio canvas with a fresh list of sections.

    Args:
        sections: Ordered list of section spec dicts. Each dict has a
            `kind` field plus kind-specific fields. Supported kinds:

              - {"kind":"note", "markdown": "...", "title?": "..."}
                Use for prose with no specific number in it: interpretation,
                caveats, and recommended next actions.
              - {"kind":"note", "template": "... {key} ...",
                 "bindings": {"key": {"source?": "metric"|"dbx", ...}},
                 "title?": "..."}
                Use for prose that states a specific number. Each binding is
                recomputed live every render, so the number never goes stale
                on reopen the way a hardcoded number in "markdown" would.
                Metric binding: {"source":"metric", "metricName", "opu?",
                "site?", "brand?", "category?", "rangeCd?", "aggregate":
                "count"|"sum"|"avg"|"min"|"max"|"latest"}. DBX binding:
                {"source":"dbx", "table", "filters?", "aggregate":
                "count"|"sum"|"avg"|"min"|"max"|"latest", "column?", "order?",
                "limit?"} — same table/column allow-list as dbxChart/dbxTable.
                `source` may be omitted; it's inferred from whether the
                binding names `metricName` or `table`. `column` is required
                for every aggregate except "count". Prefer this over
                "markdown" any time a sentence names a count, latest reading,
                average, min, or max. Analytical canvases should normally
                include note sections before and after the main visual/table.
              - {"kind":"posture", "category?": "...", "opu?": "...",
                 "site?": "...", "brand?": "...", "rangeCd?": "...",
                 "limit?": 12, "title?": "..."}
              - {"kind":"kpi", "metricName": "...", "opu?": "...",
                 "site?": "...", "period?": "...", "title?": "..."}
              - {"kind":"gauge", "metricName": "...", "opu?": "...",
                 "period?": "...", "title?": "..."}
              - {"kind":"trend", "metricName": "...", "opu?": "...",
                 "site?": "...", "variant?": "area"|"line",
                 "startDate?": "YYYY-MM-DD", "endDate?": "YYYY-MM-DD",
                 "title?": "..."}
              - {"kind":"sparkline", "metricName": "...", "opu?": "...",
                 "title?": "..."}
              - {"kind":"compare", "metricNames": ["X","Y",...] OR
                 "slices": [{"label","metricName","opu?","site?"}, ...],
                 "period?": "...", "title?": "..."}
              - {"kind":"multiTrend", "metricNames": ["X","Y",...],
                 "opu?": "...", "site?": "...", "normalize?": true,
                 "title?": "..."}
              - {"kind":"heatmap", "rowKind?": "metric_nm"|"kpi_category"|
                 "opu_desc", "category?": "...", "opu?": "...",
                 "title?": "..."}
              - {"kind":"metrics", "metricName?": "...", "opu?": "...",
                 "brand?": "...", "category?": "...", "limit?": int,
                 "title?": "..."}
              - {"kind":"entities", "entityKind": "brand"|"site"|"opu"|
                 "category"|"entity_type"|"metric", "limit?": int,
                 "title?": "..."}
              - {"kind":"dbxChart", "table": "...",
                 "filters?": [{"column","operator","value"}],
                 "chartType": "line"|"bar"|"pie", "xColumn": "...",
                 "yColumn": "...", "seriesColumn?": "...", "order?": "...",
                 "limit?": int, "title?": "..."}
              - {"kind":"dbxTable", "table": "...",
                 "filters?": [{"column","operator","value"}],
                 "columns?": ["..."], "order?": "...", "limit?": int,
                 "title?": "..."}
              - {"kind":"bridgeChart", "schema_name": "...", "table": "...",
                 "chartType": "line"|"bar"|"column"|"area"|"pie",
                 "groupBy": "...", "valueExpr": "...", "order?": "...",
                 "limit?": int, "title?": "..."} — a Source Bridge ingested
                dataset (e.g. po_adh). groupBy is a real plain column;
                valueExpr is one validated SQL aggregate (same rules as
                query_bridge_dataset). Verify via query_bridge_dataset first.
              - {"kind":"bridgeTable", "schema_name": "...", "table": "...",
                 "columns": ["..."] OR "groupByColumns": ["..."] plus
                 "valueExprs": [{"alias","expr"}, ...],
                 "columnLabels?": {col: label}, "order?": "...",
                 "limit?": int, "title?": "..."}
              - {"kind":"bridgeCard", "schema_name": "...", "table": "...",
                 "valueExpr": "...", "valueLabel?": "...", "title?": "..."}

            Metric names must match what list_metrics returns. DBX
            `table`/`column` values must be ones returned by
            `list_dbx_tables`/`describe_dbx_table` — anything else is
            rejected by the backend's validator. `filters[].operator` is one
            of eq/neq/gt/gte/lt/lte/like/ilike/in/is; for like/ilike use '*'
            as the wildcard (never SQL '%'). Bridge `schema_name`/`table`/
            column values must be ones returned by `list_bridge_datasets`/
            `describe_bridge_dataset`.
        title: Optional canvas title shown in the header.
        target: "new" for a separate canvas, "current" for a follow-up edit to
            the open canvas, or "auto" to let the browser infer it.
        replaceNotes: When true and target is current, remove existing note
            sections before merging incoming sections. Use this for verbosity
            and narrative rewrite requests.
    """
    widget = await build_canvas(sections)
    arguments: dict[str, Any] = {"widget": widget, "sections": sections}
    if title is not None:
        arguments["title"] = title
    if target is not None:
        arguments["target"] = target
    if replaceNotes:
        arguments["replaceNotes"] = True
    thread_id = getattr(getattr(ctx.context, "thread", None), "id", None)
    if thread_id:
        arguments["thread_id"] = thread_id
    ctx.context.client_tool_call = ClientToolCall(name="update_canvas", arguments=arguments)
    return "Canvas updated."


@function_tool(
    name_override="append_canvas",
    description_override=(
        "Append more sections to the existing Studio canvas. Use to layer "
        "a follow-up section list onto what's already shown. Takes the "
        "same `sections` shape as update_canvas."
    ),
    strict_mode=False,
)
async def append_canvas(
    ctx: RunContextWrapper[AgentContext[Any]],
    sections: list[dict[str, Any]],
) -> str:
    """Append more sections to the canvas. See update_canvas for spec."""
    widget = await build_canvas(sections)
    ctx.context.client_tool_call = ClientToolCall(
        name="append_canvas",
        arguments={"widget": widget, "sections": sections},
    )
    return "Canvas appended."


@function_tool(
    name_override="edit_canvas_widgets",
    description_override=(
        "Edit individual widgets in the active Spaces playground. Call inspect_canvas first for canvas_id "
        "and stable widget ids. operations is a list of {action: add|update|remove, id?, section?, layout?}. "
        "Add takes a typed query-backed dataChart/dataTable/dataCard section, or a note section "
        "with exactly {kind:'note', markdown:'...'} (never kind:'markdown' or a text field). Update "
        "merges section fields; supply the full query to change data. Remove requires id. Layout uses "
        "x,y,w,h on a 12-column grid (w 3–12, h 3–16). Other widgets remain intact. "
        "Wait for the browser result before claiming success. Works for text and delegated voice requests."
    ),
    strict_mode=False,
)
async def edit_canvas_widgets(
    ctx: RunContextWrapper[AgentContext[Any]],
    canvas_id: str,
    operations: list[dict[str, Any]],
) -> str:
    """The active browser playground validates and persists these operations."""
    ctx.context.client_tool_call = ClientToolCall(
        name="edit_canvas_widgets", arguments={"canvas_id": canvas_id, "operations": operations}
    )
    return "Widget edit requested; awaiting browser result."


@function_tool(
    name_override="inspect_canvas",
    description_override=(
        "Inspect the active editable Spaces canvas (canvasId, domain, editable, widgets and selectedId), "
        "or the Studio canvas summary when no playground is active. Use before follow-up edits that "
        "refer to 'this canvas'; use the returned canvasId rather than an id from earlier messages."
    ),
    strict_mode=False,
)
async def inspect_canvas(ctx: RunContextWrapper[AgentContext[Any]]) -> str:
    """Ask the browser for the live editable playground or Studio canvas summary."""
    ctx.context.client_tool_call = ClientToolCall(
        name="inspect_canvas",
        arguments={},
    )
    return "Canvas inspected."


@function_tool(
    name_override="inspect_workspace",
    description_override=(
        "Inspect the combined workspace state: route, open Studio canvas "
        "metadata, and — depending on route — Dashboard mode metadata (on "
        "/dashboarding), the Order Adherence snapshot (on /adherence: view, "
        "filters, KPI cards, chart panels with plotted values), the Rieti/Pisa "
        "snapshot (on /rieti-pisa: product, tab, parameter, limit mode, tiles, "
        "insights and flagged lots) or the Home "
        "snapshot (on /): featured trend "
        "selection, KPI cards, leaderboards, OPU coverage, and the metric "
        "catalogue table (metric side), plus the featured microbiology "
        "trend, investigation KPI cards, and investigation table (DBX side) "
        "currently on screen. Use in Dashboard mode when it is unclear whether the "
        "user means the canvas, a dashboard widget, or the whole dashboard. "
        "Use on Home whenever the user refers to a KPI card, a featured "
        "trend chart, a leaderboard, or a table without naming the "
        "metric/table/slice explicitly."
    ),
    strict_mode=False,
)
async def inspect_workspace(
    ctx: RunContextWrapper[AgentContext[Any]],
    includeScreenshot: bool = False,
) -> str:
    """Ask the browser to return combined canvas/dashboard state."""
    ctx.context.client_tool_call = ClientToolCall(
        name="inspect_workspace",
        arguments={"includeScreenshot": bool(includeScreenshot)},
    )
    return "Workspace inspected."


@function_tool(
    name_override="discover_metrics",
    description_override=(
        "Look up which metrics actually have live data for a given site, OPU, "
        "or brand BEFORE choosing one to plot or forecast. Not every metric "
        "applies to every entity — a site may track only 3 of the 9 catalogue "
        "metrics. Call this first whenever the user asks for 'a metric' or "
        "'the trend' for a named site/OPU/brand without naming the metric, "
        "instead of guessing a commonly-used one. Also call this with no "
        "arguments for demo/default/random requests such as 'any metric', "
        "'random sites', 'random OPUs', or 'five plots'; the empty call returns "
        "global live availability plus representative slices so you can choose "
        "working examples without asking the user for scope. Returns metric "
        "names with their latest period/actual/target so you can pick one "
        "guaranteed to have data."
    ),
    strict_mode=False,
)
async def discover_metrics(
    ctx: RunContextWrapper[AgentContext[Any]],
    site: str | None = None,
    opu: str | None = None,
    brand: str | None = None,
    category: str | None = None,
) -> str:
    """Ask the browser which metrics have live data for a given entity scope."""
    arguments: dict[str, Any] = {}
    for key, value in {"site": site, "opu": opu, "brand": brand, "category": category}.items():
        if value is not None:
            arguments[key] = value
    ctx.context.client_tool_call = ClientToolCall(name="discover_metrics", arguments=arguments)
    return "Metric availability checked."


@function_tool(
    name_override="add_canvas_details",
    description_override=(
        "Append narrative text details to the current Studio canvas without "
        "replacing existing charts. Use when the user asks for more details, "
        "more text, context, interpretation, caveats, or next steps in the "
        "current canvas."
    ),
    strict_mode=False,
)
async def add_canvas_details(
    ctx: RunContextWrapper[AgentContext[Any]],
    markdown: str | None = None,
    title: str | None = None,
) -> str:
    """Ask the browser to append a narrative note section to the open canvas."""
    arguments: dict[str, Any] = {}
    if markdown is not None:
        arguments["markdown"] = markdown
    if title is not None:
        arguments["title"] = title
    ctx.context.client_tool_call = ClientToolCall(
        name="add_canvas_details",
        arguments=arguments,
    )
    return "Canvas details added."


@function_tool(
    name_override="inspect_dashboard",
    description_override=(
        "Inspect the current Dashboard mode. Use when the user is already in Dashboard mode and "
        "refers to the current/selected widget or asks about layout, whitespace, "
        "sizing, or what is visible. Set includeScreenshot true only when pixel "
        "layout context matters."
    ),
    strict_mode=False,
)
async def inspect_dashboard(
    ctx: RunContextWrapper[AgentContext[Any]],
    includeScreenshot: bool = False,
) -> str:
    """Ask the browser to return structured dashboard state and optional screenshot metadata."""
    ctx.context.client_tool_call = ClientToolCall(
        name="inspect_dashboard",
        arguments={"includeScreenshot": bool(includeScreenshot)},
    )
    return "Dashboard inspected."


@function_tool(
    name_override="apply_dashboard_template",
    description_override=(
        "Apply a decision-oriented template to the active Dashboard mode. "
        "Only call while the user is already in Dashboard mode. Supported templates: "
        "operational_review, kpi_posture, site_comparison, exception_watchlist."
    ),
    strict_mode=False,
)
async def apply_dashboard_template(
    ctx: RunContextWrapper[AgentContext[Any]],
    template: str,
) -> str:
    """Ask the browser to replace the active dashboard with a shared template."""
    ctx.context.client_tool_call = ClientToolCall(
        name="apply_dashboard_template",
        arguments={"template": template},
    )
    return "Dashboard template applied."


@function_tool(
    name_override="create_dashboard",
    description_override=(
        "Replace the active Dashboard mode with a named set of live metric "
        "widgets. Only call while the user is already in Dashboard mode. Use 2-8 widgets "
        "with supported kinds: note, kpi, gauge, sparkline, trend, forecast, "
        "multiTrend, compare, heatmap, metrics, entities, table."
    ),
    strict_mode=False,
)
async def create_dashboard(
    ctx: RunContextWrapper[AgentContext[Any]],
    title: str,
    widgets: list[dict[str, Any]],
    subtitle: str | None = None,
) -> str:
    """Ask the browser to create a durable dashboard from semantic bindings."""
    arguments: dict[str, Any] = {"title": title, "widgets": widgets}
    if subtitle is not None:
        arguments["subtitle"] = subtitle
    ctx.context.client_tool_call = ClientToolCall(name="create_dashboard", arguments=arguments)
    return "Dashboard created."


@function_tool(
    name_override="update_widget",
    description_override=(
        "Patch an existing Dashboard mode widget's fields in place — Power "
        "BI-style edits such as changing metric, chart variant, filters, "
        "table columns, title, or grid position. Target it by id, a "
        "case-insensitive title substring, kind, or selected=true for the "
        "widget the user currently has open in Properties (the usual "
        "'modify this chart' case). Only call while the user is already in "
        "Dashboard mode; it is a no-op everywhere else."
    ),
    strict_mode=False,
)
async def update_widget(
    ctx: RunContextWrapper[AgentContext[Any]],
    patch: dict[str, Any],
    id: str | None = None,
    title: str | None = None,
    kind: str | None = None,
    selected: bool = False,
) -> str:
    """Ask the browser to patch one Dashboard mode widget in place.

    Args:
        patch: Partial widget fields to change — the same kind-specific
            shape create_dashboard's widgets use (e.g. metricName,
            chartType, columns, schema_name/table for a bridge widget, pos
            for a grid move). Only the given keys change.
        id: Exact widget id, if already known from inspect_dashboard.
        title: Case-insensitive substring of the widget's current title.
        kind: Widget kind, e.g. "chart", "bridgeChart", "table".
        selected: True to target the widget currently selected in the UI.
    """
    arguments: dict[str, Any] = {"patch": patch}
    if id is not None:
        arguments["id"] = id
    if title is not None:
        arguments["title"] = title
    if kind is not None:
        arguments["kind"] = kind
    if selected:
        arguments["selected"] = True
    ctx.context.client_tool_call = ClientToolCall(name="update_widget", arguments=arguments)
    return "Widget update sent to the dashboard."


@function_tool(
    name_override="summarize_dashboard",
    description_override=(
        "Write a narrative Studio canvas readout of the active Dashboard mode "
        "dashboard using dashboard metadata, widget bindings, filters, and "
        "layout. Use when the user asks the canvas to explain or summarize the "
        "dashboard."
    ),
    strict_mode=False,
)
async def summarize_dashboard(
    ctx: RunContextWrapper[AgentContext[Any]],
    title: str | None = None,
    focus: str | None = None,
) -> str:
    """Ask the browser to append a dashboard readout to the Studio canvas."""
    arguments: dict[str, Any] = {}
    if title is not None:
        arguments["title"] = title
    if focus is not None:
        arguments["focus"] = focus
    ctx.context.client_tool_call = ClientToolCall(name="summarize_dashboard", arguments=arguments)
    return "Dashboard summary added to canvas."


@function_tool(
    name_override="summarize_widget",
    description_override=(
        "Write a narrative Studio canvas readout of one Dashboard mode widget. "
        "Target by id, title substring, kind, or selected=true."
    ),
    strict_mode=False,
)
async def summarize_widget(
    ctx: RunContextWrapper[AgentContext[Any]],
    id: str | None = None,
    title: str | None = None,
    kind: str | None = None,
    selected: bool = False,
    noteTitle: str | None = None,
) -> str:
    """Ask the browser to append one widget readout to the Studio canvas."""
    arguments: dict[str, Any] = {"selected": bool(selected)}
    if id is not None:
        arguments["id"] = id
    if title is not None:
        arguments["title"] = title
    if kind is not None:
        arguments["kind"] = kind
    if noteTitle is not None:
        arguments["noteTitle"] = noteTitle
    ctx.context.client_tool_call = ClientToolCall(name="summarize_widget", arguments=arguments)
    return "Widget summary added to canvas."


@function_tool(
    name_override="promote_canvas_to_dashboard",
    description_override=(
        "Promote the current Studio canvas visual sections into the active "
        "Dashboard mode as durable live widgets. Use only when the user "
        "asks to migrate, add to dashboard, commit, or make the canvas reusable."
    ),
    strict_mode=False,
)
async def promote_canvas_to_dashboard(
    ctx: RunContextWrapper[AgentContext[Any]],
    mode: str | None = None,
    title: str | None = None,
    autoArrange: bool = True,
) -> str:
    """Ask the browser to promote the current canvas into dashboard widgets."""
    arguments: dict[str, Any] = {"autoArrange": bool(autoArrange)}
    if mode is not None:
        arguments["mode"] = mode
    if title is not None:
        arguments["title"] = title
    ctx.context.client_tool_call = ClientToolCall(name="promote_canvas_to_dashboard", arguments=arguments)
    return "Canvas promoted to dashboard."


@function_tool(
    name_override="promote_canvas_section_to_dashboard",
    description_override=(
        "Promote one matching Studio canvas section into the active Dashboard mode "
        "dashboard as a durable live widget. Target by sectionTitle, "
        "sectionKind, or metricName."
    ),
    strict_mode=False,
)
async def promote_canvas_section_to_dashboard(
    ctx: RunContextWrapper[AgentContext[Any]],
    sectionTitle: str | None = None,
    sectionKind: str | None = None,
    metricName: str | None = None,
    mode: str | None = None,
    title: str | None = None,
    autoArrange: bool = True,
) -> str:
    """Ask the browser to promote one canvas section into dashboard widgets."""
    arguments: dict[str, Any] = {"autoArrange": bool(autoArrange)}
    for key, value in {
        "sectionTitle": sectionTitle,
        "sectionKind": sectionKind,
        "metricName": metricName,
        "mode": mode,
        "title": title,
    }.items():
        if value is not None:
            arguments[key] = value
    ctx.context.client_tool_call = ClientToolCall(name="promote_canvas_section_to_dashboard", arguments=arguments)
    return "Canvas section promoted to dashboard."


# ---------------------------------------------------------------------------
# Source Bridge ingested datasets — server-side data tools
# ---------------------------------------------------------------------------
#
# Unlike the client-tool proxies above, these run entirely server-side and
# return data to the model. They go through bridge/chat_surface.py — the one
# sanctioned gateway to pg_bridge_connector (see its module docstring for the
# ADR-0004 relaxation) — so the chat agent gets exactly the same governed,
# fixed-shape reads an ingested widget's live refresh uses, never free SQL.

_BRIDGE_ROWS_PREVIEW_CAP = 50


def _bridge_tool_json(payload: Any) -> str:
    return json.dumps(payload, separators=(",", ":"), default=str)


@function_tool(
    name_override="list_bridge_datasets",
    description_override=(
        "List the governed Postgres datasets behind Source Bridge-ingested "
        "dashboards (uploaded PowerBI reports) — each entry is a schema+table "
        "with the dashboards whose live widgets read it. Call this first for "
        "any question about an ingested/bridge/PowerBI dashboard's data, or "
        "when a domain term (PO adherence, batches, days late, usage "
        "decision) matches no metric or DBX table."
    ),
    strict_mode=False,
)
async def list_bridge_datasets(ctx: RunContextWrapper[AgentContext[Any]]) -> str:
    """Enumerate ingested bridge datasets and the dashboards using them."""
    return _bridge_tool_json(await chat_surface.list_bridge_datasets())


@function_tool(
    name_override="describe_bridge_dataset",
    description_override=(
        "Real columns (name + data type) of one Source Bridge dataset's "
        "Postgres table. Call before composing query_bridge_dataset "
        "expressions or bridge widget bindings — column names must be exact."
    ),
    strict_mode=False,
)
async def describe_bridge_dataset(
    ctx: RunContextWrapper[AgentContext[Any]],
    schema_name: str,
    table: str,
) -> str:
    """Describe one bridge dataset table's real columns."""
    try:
        return _bridge_tool_json(await chat_surface.describe_dataset(schema_name, table))
    except chat_surface.BridgeChatSurfaceError as error:
        return _bridge_tool_json({"error": str(error)})


@function_tool(
    name_override="query_bridge_dataset",
    description_override=(
        "Governed read over one Source Bridge dataset (never free SQL). "
        "Shapes: plain columns (columns+order?+limit?), single aggregate "
        "(value_expr), grouped chart (group_by + value_expr), grouped table "
        "(group_by_columns + value_exprs=[{alias, expr}, ...]). Expressions "
        "are single SQL aggregates (SUM/AVG/MAX/MIN/COUNT, optional FILTER "
        "(WHERE col = 'literal')) over real columns; macros "
        "workdays_between(a, b) and lookup_value(local_key, 'schema', "
        "'table', 'join_key', 'target_col') are allowed inside aggregates. "
        "Row scoping goes in params, NEVER inside FILTER: date windows via "
        "date_column + date_start/date_end (ISO dates); dimension filters "
        "via equals=[{column, value, via?: {schema, table, key, target}, "
        "op?: 'null'|'notnull'}] (via = filter through a dimension table, "
        "e.g. brand via ref_batch_dtl_glbl.glbl_brand_nm keyed on "
        "batch_num). Use the result to answer questions or to verify a "
        "binding before adding a bridgeChart/bridgeTable/bridgeCard widget "
        "with add_widget."
    ),
    strict_mode=False,
)
async def query_bridge_dataset(
    ctx: RunContextWrapper[AgentContext[Any]],
    schema_name: str,
    table: str,
    columns: list[str] | None = None,
    group_by: str | None = None,
    value_expr: str | None = None,
    group_by_columns: list[str] | None = None,
    value_exprs: list[dict[str, str]] | None = None,
    order: str | None = None,
    limit: int = 50,
    date_column: str | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
    equals: list[dict[str, Any]] | None = None,
) -> str:
    """Run one governed, fixed-shape read against a bridge dataset."""
    try:
        result = await chat_surface.run_dataset_fetch(
            schema_name=schema_name,
            table=table,
            columns=columns,
            group_by=group_by,
            value_expr=value_expr,
            group_by_columns=group_by_columns,
            value_exprs=value_exprs,
            order=order,
            limit=limit,
            date_column=date_column,
            date_start=date_start,
            date_end=date_end,
            equals=equals,
        )
    except chat_surface.BridgeChatSurfaceError as error:
        return _bridge_tool_json({"error": str(error)})
    rows = result.rows[:_BRIDGE_ROWS_PREVIEW_CAP]
    payload: dict[str, Any] = {"columns": result.columns, "rows": rows, "row_count": len(result.rows)}
    if len(result.rows) > len(rows):
        payload["truncated_to"] = len(rows)
    return _bridge_tool_json(payload)


async def domain_datasets_payload(domain: str) -> Any:
    """What a domain offers to query. Plain function so it is testable without
    the tool-calling wrapper."""
    from central_reporting_agent.framework import registry

    provider = registry.dataset_provider(domain)
    if provider is None:
        known = ", ".join(sorted(d.id for d in registry.domains() if d.datasets)) or "none"
        return {"error": f"domain {domain!r} has no datasets (available: {known})"}
    infos = await provider.list_datasets()
    return [
        {
            "name": i.name,
            "description": i.description,
            "columns": [{"name": c.name, "type": c.type} for c in i.columns],
        }
        for i in infos
    ]


async def domain_query_payload(
    domain: str,
    dataset: str,
    dimensions: list[str] | None = None,
    measures: list[dict[str, Any]] | None = None,
    filters: list[dict[str, Any]] | None = None,
    order: list[str] | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """One QuerySpec against any domain, as a JSON-able payload."""
    from central_reporting_agent.framework import registry
    from central_reporting_agent.framework.datasets import QuerySpec, QuerySpecError

    provider = registry.dataset_provider(domain)
    if provider is None:
        known = ", ".join(sorted(d.id for d in registry.domains() if d.datasets)) or "none"
        return {"error": f"domain {domain!r} has no datasets (available: {known})"}
    raw = {
        "dataset": dataset,
        "dimensions": dimensions,
        "measures": measures,
        "filters": filters,
        "order": order,
        "limit": limit,
    }
    try:
        spec = QuerySpec.from_dict({k: v for k, v in raw.items() if v is not None})
        result = await provider.query(spec)
    except (QuerySpecError, ValueError) as error:
        return {"error": str(error)}
    rows = [dict(row) for row in result.rows][:_BRIDGE_ROWS_PREVIEW_CAP]
    payload: dict[str, Any] = {
        "columns": result.column_names,
        "rows": rows,
        "row_count": len(result.rows),
        "source": result.meta.get("source"),
    }
    if len(result.rows) > len(rows):
        payload["truncated_to"] = len(rows)
    return payload


@function_tool(
    name_override="list_domain_datasets",
    description_override=(
        "List the datasets a data domain offers, with their columns. Call this "
        "first for any question about a domain that is not the metric "
        "warehouse, DBX or Source Bridge — e.g. gsq_leadership. Returns each "
        "dataset's name, description and column names/types."
    ),
    strict_mode=False,
)
async def list_domain_datasets(
    ctx: RunContextWrapper[AgentContext[Any]],
    domain: str,
) -> str:
    """What a domain offers to query."""
    return _bridge_tool_json(await domain_datasets_payload(domain))


@function_tool(
    name_override="query_domain_dataset",
    description_override=(
        "READ a domain's data and get the rows back as text, so you can reason "
        "about them and answer in prose. This is how you look a value up — "
        "canvas sections DISPLAY data, this tool RETRIEVES it. Use it before "
        "claiming any figure is unavailable. Args: domain (e.g. "
        "'gsq_leadership'), dataset, and optionally dimensions (columns to "
        "group by or select), measures ([{column, agg: "
        "count|sum|avg|min|max, label?}]), filters ([{column, op: "
        "eq|ne|gt|gte|lt|lte|in|like|notnull|isnull, value}]), order (column "
        "names, '-' prefix for descending) and limit. String matching is "
        "case-insensitive; ISO dates compare correctly with gt/lt."
    ),
    strict_mode=False,
)
async def query_domain_dataset(
    ctx: RunContextWrapper[AgentContext[Any]],
    domain: str,
    dataset: str,
    dimensions: list[str] | None = None,
    measures: list[dict[str, Any]] | None = None,
    filters: list[dict[str, Any]] | None = None,
    order: list[str] | None = None,
    limit: int = 100,
) -> str:
    """One QuerySpec against any domain, returned to the model as rows."""
    return _bridge_tool_json(await domain_query_payload(domain, dataset, dimensions, measures, filters, order, limit))


@function_tool(
    name_override="query_adherence_pack",
    description_override=(
        "Run one curated PO-adherence pack — fixed, client-verified SQL for "
        "lateness/on-time questions that generic bindings CANNOT reproduce "
        "(per-batch measuring leg, calendar-day delivery lateness, workday "
        "release lateness, requested-date basis, late tolerance, pending "
        "rows measured as of today). ALWAYS prefer this over composing your "
        "own days-late/on-time aggregate. Packs: md_days_late_chart, "
        "md_avg_days_late_card, md_delivery_matrix, md_delivery_detail, "
        "md_on_time_pct_card, md_on_time_trend, md_on_time_by_plant, "
        "md_on_time_by_brand, md_avg_days_late_breakdown (delivery); "
        "ud_days_late_chart, ud_avg_days_late_card, ud_release_matrix, "
        "ud_release_detail, ud_avg_days_late_breakdown (QA release); "
        "fg_urgent_markets_summary (the Urgent markets card), "
        "fg_urgent_markets_breakdown (its drill-down: summary, by_brand, "
        "by_market, materials), pred_signals (PRED Signals view), "
        "pred_signals_sdn_gaps (SDN/watchlist gaps: one row per urgent "
        "material number and market without an SDN/WL link; use it for those "
        "questions and bind canvas tables to it), pred_signals_sdn_weekly "
        "(weekly SDN/WL coverage: one flat row per ISO week with week_start, "
        "iso_week, urgent_units, new_linked_units, cumulative_linked_units and "
        "their pct; pass date_start/date_end, default the trailing 26 weeks; "
        "bind canvas charts to it with groupBy week_start), and the "
        "md_primary_*/ud_primary_* packs behind the homepage cards and charts. "
        "basis: 'orig'|'upd' requested date; tolerance: 0-30 days grace; "
        "filters: same equals shape as query_bridge_dataset (brand/plant "
        "via dimension tables, batch_num direct, Status via op); "
        "date_start/date_end: YYYY-MM-DD, the week series / cohort window of "
        "date-aware packs."
    ),
    strict_mode=False,
)
async def query_adherence_pack(
    ctx: RunContextWrapper[AgentContext[Any]],
    pack: str,
    basis: str = "orig",
    tolerance: int = 0,
    filters: list[dict[str, Any]] | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
) -> str:
    """Run one curated adherence pack (client-verified lateness logic)."""
    from central_reporting_agent.bridge.canvas import adherence_packs
    from central_reporting_core.po_adherence_packs import with_date_range

    try:
        flt = adherence_packs.parse_pack_filters(filters)
        if date_start or date_end:
            flt = with_date_range(flt, date_start, date_end)
        payload = await adherence_packs.run_pack_cached(pack, basis=basis, tolerance=tolerance, filters=flt)
    except (adherence_packs.UnknownPackError, RuntimeError, ValueError) as error:
        return _bridge_tool_json({"error": str(error)})
    rows = (payload.get("rows") or [])[:_BRIDGE_ROWS_PREVIEW_CAP]
    result: dict[str, Any] = {
        "columns": payload.get("columns") or [],
        "rows": rows,
        "row_count": len(payload.get("rows") or []),
    }
    if len(payload.get("rows") or []) > len(rows):
        result["truncated_to"] = len(rows)
    return _bridge_tool_json(result)


# ---------------------------------------------------------------------------
# Open read-only SQL connector (PO-adherence domain tools now live in the
# Order Adherence MCP service — see central_reporting_mcp.po_adherence_server)
# ---------------------------------------------------------------------------


async def _po_adh_call(coro: Any) -> str:
    try:
        return _bridge_tool_json(await coro)
    except po_adherence_tools.PoAdherenceToolError as error:
        return _bridge_tool_json({"error": str(error)})


@function_tool(
    name_override="run_sql_query",
    description_override=(
        "Open read-only Postgres connector: run ONE SELECT/WITH statement "
        "(joins, CTEs, window functions allowed) across the business schemas "
        "(po_adh, gxp_metric, hub schemas...). Validated, audited, row-capped; "
        "writes and the platform's own control-plane schemas are rejected. Use "
        "when no purpose-built tool answers the question — ground column names "
        "first (describe_bridge_dataset / po_adh_domain_reference / "
        "takgen://schema) and keep queries selective (~30s hard budget)."
    ),
    strict_mode=False,
)
async def run_sql_query(
    ctx: RunContextWrapper[AgentContext[Any]],
    sql: str,
    limit: int | None = None,
) -> str:
    """Run one governed read-only SQL statement."""
    return await _po_adh_call(po_adherence_tools.run_open_sql(sql=sql, limit=limit))


# --- BYOP (Source Bridge) chat tools ----------------------------------------
# Shared implementations for both providers, all funneling through the
# sanctioned bridge.chat_session_surface seam — the same code the /bridge
# REST routes run, so chat and page behavior can never drift.


def _byop_json(payload: Any) -> str:
    return json.dumps(payload, separators=(",", ":"), default=str)


async def _byop_session_id(owner_id: str, session_id: str | None) -> str | None:
    """Explicit id, else the owner's latest non-terminal session."""
    from central_reporting_agent.bridge import chat_session_surface

    if session_id:
        return session_id
    latest = await chat_session_surface.latest_session(owner_id)
    return latest["id"] if latest else None


def _byop_snapshot_public(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Trim the snapshot for the model: session state_json is huge (layout,
    sample rows) — the model needs status/coverage/pending work, not blobs."""
    session = snapshot["session"]
    return {
        "session_id": session["id"],
        "status": session["status"],
        "report_title": (session.get("state") or {}).get("report_title"),
        "error": session.get("error_text"),
        "coverage": snapshot["coverage"],
        "open_questions": [
            {"question_id": q["id"], "field_id": q["field_id"], "question": q["question"]}
            for q in snapshot["open_questions"]
        ],
        "pending_candidates": [
            {
                "candidate_id": c["id"],
                "field_id": c["field_id"],
                "measure_name": c.get("measure_name"),
                "schema_name": c.get("schema_name"),
                "table_name": c.get("table_name"),
                "column_name": c.get("column_name"),
                "confidence": c.get("confidence"),
            }
            for c in snapshot["pending_candidates"]
        ],
        "dashboard_id": snapshot.get("dashboard_id"),
    }


async def start_byop_session_impl(
    owner_id: str | None,
    thread_id: str | None,
    attachment_id: str,
    context_attachment_ids: list[str] | None = None,
    notes: list[str] | None = None,
) -> str:
    from central_reporting_agent import chat_attachments
    from central_reporting_agent.bridge import chat_session_surface, uploads
    from central_reporting_agent.db_chat_store import DbChatStore

    if not owner_id:
        return _byop_json({"error": "No authenticated user on this chat turn."})
    store = DbChatStore()  # stateless — methods hit gxp_gen_ai directly
    context = {"x-takgen-user": owner_id}

    async def _load_owned(atc_id: str) -> tuple[str, bytes]:
        attachment = await store.load_attachment(atc_id, context)
        if chat_attachments.attachment_owner(attachment) not in (None, owner_id):
            raise PermissionError(f"attachment {atc_id} belongs to another user")
        path = chat_attachments.attachment_storage_path(attachment)
        return attachment.name, path.read_bytes()

    try:
        filename, content = await _load_owned(attachment_id)
        context_files = [await _load_owned(a) for a in (context_attachment_ids or [])]
        session = await chat_session_surface.start_session_from_bytes(
            owner_id,
            filename=filename,
            content=content,
            context_files=context_files,
            notes=notes or [],
            chat_thread_id=thread_id,
        )
    except uploads.UploadRejected as error:
        return _byop_json({"error": str(error)})
    except PermissionError as error:
        return _byop_json({"error": str(error)})
    except Exception as error:  # noqa: BLE001 — tool result, never a stack trace
        return _byop_json({"error": f"could not start the migration session: {error}"})
    if thread_id:
        from central_reporting_agent import byop_thread_mirror

        byop_thread_mirror.register_mirror(owner_id=owner_id, session_id=session["id"], thread_id=thread_id)
    try:
        from central_reporting_agent import interaction_events

        await interaction_events.record_event(
            owner_id=owner_id,
            event_type="byop_started",
            entity_id=session["id"],
            detail={"source": "chat", "filename": filename[:120]},
        )
    except Exception:  # noqa: BLE001 — telemetry must never break the start
        pass
    return _byop_json(
        {
            "session_id": session["id"],
            "status": session["status"],
            "message": (
                "Report migration session started — the trace runs in the background "
                "and takes a few minutes. Progress will appear in this thread; use "
                "byop_session_status to check on it."
            ),
        }
    )


async def byop_session_status_impl(owner_id: str | None, session_id: str | None = None) -> str:
    from central_reporting_agent.bridge import chat_session_surface

    if not owner_id:
        return _byop_json({"error": "No authenticated user on this chat turn."})
    try:
        snapshot = await chat_session_surface.session_snapshot(owner_id, session_id)
    except chat_session_surface.SessionNotFound:
        return _byop_json({"error": f"session {session_id} not found"})
    if snapshot is None:
        return _byop_json({"session": None, "message": "You have no report-migration sessions yet."})
    return _byop_json(_byop_snapshot_public(snapshot))


async def answer_byop_question_impl(
    owner_id: str | None, question_id: str, answer: str, session_id: str | None = None
) -> str:
    from central_reporting_agent.bridge import chat_session_surface

    if not owner_id:
        return _byop_json({"error": "No authenticated user on this chat turn."})
    resolved_session = await _byop_session_id(owner_id, session_id)
    if resolved_session is None:
        return _byop_json({"error": "no active migration session"})
    try:
        answered = await chat_session_surface.answer_question(owner_id, resolved_session, question_id, answer)
    except (chat_session_surface.SessionNotFound, chat_session_surface.QuestionNotFound) as error:
        return _byop_json({"error": str(error)})
    return _byop_json(
        {
            "answered": True,
            "field_id": answered["field_id"],
            "message": "Answer recorded — the agent resumes tracing with it.",
        }
    )


async def search_byop_tables_impl(owner_id: str | None, query: str, session_id: str | None = None) -> str:
    from central_reporting_agent.bridge import chat_session_surface

    if not owner_id:
        return _byop_json({"error": "No authenticated user on this chat turn."})
    resolved_session = await _byop_session_id(owner_id, session_id)
    if resolved_session is None:
        return _byop_json({"error": "no active migration session"})
    try:
        matches = await chat_session_surface.search_tables(owner_id, resolved_session, query)
    except chat_session_surface.SessionNotFound as error:
        return _byop_json({"error": str(error)})
    return _byop_json({"matches": matches[:10]})


async def resolve_byop_mapping_impl(
    owner_id: str | None,
    field_id: str,
    resolved_schema: str,
    resolved_table: str,
    resolved_column: str | None = None,
    candidate_id: str | None = None,
    session_id: str | None = None,
) -> str:
    from central_reporting_agent.bridge import chat_session_surface

    if not owner_id:
        return _byop_json({"error": "No authenticated user on this chat turn."})
    resolved_session = await _byop_session_id(owner_id, session_id)
    if resolved_session is None:
        return _byop_json({"error": "no active migration session"})
    try:
        mapping = await chat_session_surface.resolve_mapping(
            owner_id,
            resolved_session,
            field_id,
            resolved_schema=resolved_schema,
            resolved_table=resolved_table,
            resolved_column=resolved_column,
            candidate_id=candidate_id,
        )
    except chat_session_surface.SessionNotFound as error:
        return _byop_json({"error": str(error)})
    return _byop_json(
        {
            "resolved": True,
            "mapping": {
                "field_id": mapping["field_id"],
                "schema": mapping["resolved_schema"],
                "table": mapping["resolved_table"],
                "column": mapping.get("resolved_column"),
            },
            "message": "Mapping confirmed — tracing resumes with it.",
        }
    )


async def add_byop_note_impl(owner_id: str | None, text: str, session_id: str | None = None) -> str:
    from central_reporting_agent.bridge import chat_session_surface

    if not owner_id:
        return _byop_json({"error": "No authenticated user on this chat turn."})
    resolved_session = await _byop_session_id(owner_id, session_id)
    if resolved_session is None:
        return _byop_json({"error": "no active migration session"})
    try:
        await chat_session_surface.add_note(owner_id, resolved_session, text)
    except (chat_session_surface.SessionNotFound, ValueError) as error:
        return _byop_json({"error": str(error)})
    return _byop_json({"noted": True, "message": "Context note attached — the agent will consult it on its next turn."})


async def ingest_byop_session_impl(owner_id: str | None, session_id: str | None = None) -> str:
    from central_reporting_agent.bridge import chat_session_surface, orchestrator

    if not owner_id:
        return _byop_json({"error": "No authenticated user on this chat turn."})
    resolved_session = await _byop_session_id(owner_id, session_id)
    if resolved_session is None:
        return _byop_json({"error": "no active migration session"})
    try:
        dashboard = await chat_session_surface.run_ingest(owner_id, resolved_session)
    except chat_session_surface.SessionNotFound as error:
        return _byop_json({"error": str(error)})
    except orchestrator.OrchestratorError as error:
        return _byop_json({"error": str(error)})
    return _byop_json(
        {
            "ingested": True,
            "dashboard_id": dashboard.get("id"),
            "title": dashboard.get("title"),
            "message": "Report rebuilt as a live governed dashboard.",
        }
    )


async def retry_byop_session_impl(owner_id: str | None, session_id: str | None = None) -> str:
    from central_reporting_agent.bridge import chat_session_surface

    if not owner_id:
        return _byop_json({"error": "No authenticated user on this chat turn."})
    resolved_session = await _byop_session_id(owner_id, session_id)
    if resolved_session is None:
        return _byop_json({"error": "no active migration session"})
    try:
        await chat_session_surface.retry(owner_id, resolved_session)
    except (chat_session_surface.SessionNotFound, ValueError) as error:
        return _byop_json({"error": str(error)})
    return _byop_json({"retrying": True, "message": "Retrying the failed trace turn."})


# --- Persona onboarding tools ----------------------------------------------
# Shared implementations (also used by the Claude provider's tool mirrors)
# live here next to the OpenAI registrations so both providers stay in sync.


async def save_persona_fields_impl(owner_id: str | None, fields_json: str) -> str:
    """Whitelist + merge declared persona fields for the current user."""
    from central_reporting_agent import interaction_events, persona, persona_context

    if not owner_id:
        return json.dumps({"error": "No authenticated user on this chat turn."})
    try:
        fields = json.loads(fields_json)
    except json.JSONDecodeError as error:
        return json.dumps({"error": f"fields_json is not valid JSON: {error}"})
    if not isinstance(fields, dict) or not fields:
        return json.dumps({"error": "fields_json must be a non-empty JSON object."})
    row = await persona.merge_declared(owner_id, fields)
    persona_context.clear_cache(owner_id)
    try:
        await interaction_events.record_event(owner_id=owner_id, event_type="persona_updated")
    except Exception:  # noqa: BLE001 — telemetry must never break the save
        pass
    saved = sorted(k for k in fields if k in persona.DECLARED_FIELDS)
    dropped = sorted(k for k in fields if k not in persona.DECLARED_FIELDS)
    return json.dumps({"saved": saved, "dropped": dropped, "declared": row["summary"]["declared"]})


async def complete_onboarding_impl(owner_id: str | None) -> str:
    """Mark the current user onboarded and log the event."""
    from central_reporting_agent import interaction_events, persona, persona_context

    if not owner_id:
        return json.dumps({"error": "No authenticated user on this chat turn."})
    row = await persona.mark_onboarded(owner_id, source="chat_interview")
    persona_context.clear_cache(owner_id)
    try:
        await interaction_events.record_event(owner_id=owner_id, event_type="onboarding_completed")
    except Exception:  # noqa: BLE001 — telemetry must never break the save
        pass
    return json.dumps({"onboarded": True, "declared": row["summary"]["declared"]})


async def get_my_persona_impl(owner_id: str | None) -> str:
    """The current user's stored persona, for review/correction."""
    from central_reporting_agent import persona

    if not owner_id:
        return json.dumps({"error": "No authenticated user on this chat turn."})
    row = await persona.get_persona(owner_id)
    if row is None:
        return json.dumps({"persona": None, "onboarded": False})
    return json.dumps({"persona": row["summary"], "onboarded": persona.is_onboarded(row["summary"])}, default=str)


def _tool_owner(ctx: RunContextWrapper[AgentContext[Any]]) -> str | None:
    request_context = getattr(ctx.context, "request_context", None) or {}
    owner = request_context.get("x-takgen-user")
    return str(owner) if owner else None


def _tool_thread_id(ctx: RunContextWrapper[AgentContext[Any]]) -> str | None:
    thread = getattr(ctx.context, "thread", None)
    thread_id = getattr(thread, "id", None)
    return str(thread_id) if thread_id else None


@function_tool(
    name_override="start_byop_session",
    description_override=(
        "Start migrating an attached PowerBI report (.pbix/.dax) onto the "
        "governed platform: launches a background lineage trace that maps the "
        "report's tables to real Postgres sources. attachment_id comes from "
        "the [User attached file …] stub in the conversation. Optional "
        "context_attachment_ids (specs/data dictionaries) and notes help the "
        "trace. Returns the session id — progress lands in this thread."
    ),
    strict_mode=False,
)
async def start_byop_session(
    ctx: RunContextWrapper[AgentContext[Any]],
    attachment_id: str,
    context_attachment_ids: list[str] | None = None,
    notes: list[str] | None = None,
) -> str:
    """Start a BYOP report-migration session from a chat attachment."""
    return await start_byop_session_impl(
        _tool_owner(ctx), _tool_thread_id(ctx), attachment_id, context_attachment_ids, notes
    )


@function_tool(
    name_override="byop_session_status",
    description_override=(
        "Status of the user's report-migration (BYOP) session: trace phase, "
        "field coverage, open questions, pending mapping candidates, and the "
        "dashboard id once ingested. Omit session_id for their latest session."
    ),
    strict_mode=False,
)
async def byop_session_status(ctx: RunContextWrapper[AgentContext[Any]], session_id: str | None = None) -> str:
    """Snapshot of a BYOP session."""
    return await byop_session_status_impl(_tool_owner(ctx), session_id)


@function_tool(
    name_override="answer_byop_question",
    description_override=(
        "Record the user's answer to one of the migration agent's open "
        "questions (question_id from byop_session_status) — tracing resumes "
        "with the answer."
    ),
    strict_mode=False,
)
async def answer_byop_question(
    ctx: RunContextWrapper[AgentContext[Any]],
    question_id: str,
    answer: str,
    session_id: str | None = None,
) -> str:
    """Answer an open BYOP question."""
    return await answer_byop_question_impl(_tool_owner(ctx), question_id, answer, session_id)


@function_tool(
    name_override="search_byop_tables",
    description_override=(
        "Typo-tolerant search over governed Postgres tables/columns while "
        "resolving a migration mapping — read-only; confirmation still goes "
        "through resolve_byop_mapping."
    ),
    strict_mode=False,
)
async def search_byop_tables(
    ctx: RunContextWrapper[AgentContext[Any]], query: str, session_id: str | None = None
) -> str:
    """Fuzzy-search candidate tables for a BYOP mapping."""
    return await search_byop_tables_impl(_tool_owner(ctx), query, session_id)


@function_tool(
    name_override="resolve_byop_mapping",
    description_override=(
        "Confirm which real Postgres table (schema+table, optional column) a "
        "report field maps to — only after the user has clearly chosen. "
        "Tracing resumes with the confirmed mapping."
    ),
    strict_mode=False,
)
async def resolve_byop_mapping(
    ctx: RunContextWrapper[AgentContext[Any]],
    field_id: str,
    resolved_schema: str,
    resolved_table: str,
    resolved_column: str | None = None,
    candidate_id: str | None = None,
    session_id: str | None = None,
) -> str:
    """Confirm a BYOP table mapping on the user's behalf."""
    return await resolve_byop_mapping_impl(
        _tool_owner(ctx), field_id, resolved_schema, resolved_table, resolved_column, candidate_id, session_id
    )


@function_tool(
    name_override="add_byop_note",
    description_override=(
        "Attach a free-text context note to the active migration session "
        "(business rules, column meanings) — the tracing agent consults it "
        "on its next turn."
    ),
    strict_mode=False,
)
async def add_byop_note(ctx: RunContextWrapper[AgentContext[Any]], text: str, session_id: str | None = None) -> str:
    """Attach a context note to a BYOP session."""
    return await add_byop_note_impl(_tool_owner(ctx), text, session_id)


@function_tool(
    name_override="ingest_byop_session",
    description_override=(
        "Finalize a fully-resolved migration session as a live governed "
        "dashboard. Only works once every field has a confirmed mapping "
        "(status 'resolved') — check byop_session_status first."
    ),
    strict_mode=False,
)
async def ingest_byop_session(ctx: RunContextWrapper[AgentContext[Any]], session_id: str | None = None) -> str:
    """Ingest a resolved BYOP session into a dashboard."""
    return await ingest_byop_session_impl(_tool_owner(ctx), session_id)


@function_tool(
    name_override="retry_byop_session",
    description_override="Retry a failed migration trace turn (status 'failed' only).",
    strict_mode=False,
)
async def retry_byop_session(ctx: RunContextWrapper[AgentContext[Any]], session_id: str | None = None) -> str:
    """Retry a failed BYOP session."""
    return await retry_byop_session_impl(_tool_owner(ctx), session_id)


_PERSONA_FIELDS_DESCRIPTION = (
    "Save confirmed persona fields for the CURRENT user during the onboarding "
    "interview (or when they correct something later). fields_json is a JSON "
    "object using only these keys: role, site, team, owned_processes (list), "
    "watchlist (list of {metric, threshold, direction, unit, note, domain}, where "
    "domain is an installed data domain id when the user knows which source the "
    "number comes from), escalation "
    "({chain, critical_before}), working_hours ({timezone, start, end, days}), "
    "language, detail_level, risk_tolerance, channels ({alerts, reports}), "
    "data_sources (list of {name, system, access, tables_hint}). Only save what "
    "the user has confirmed — unknown keys are dropped."
)


@function_tool(
    name_override="save_persona_fields",
    description_override=_PERSONA_FIELDS_DESCRIPTION,
    strict_mode=False,
)
async def save_persona_fields(
    ctx: RunContextWrapper[AgentContext[Any]],
    fields_json: str,
) -> str:
    """Merge confirmed declared persona fields for the current user."""
    return await save_persona_fields_impl(_tool_owner(ctx), fields_json)


@function_tool(
    name_override="complete_onboarding",
    description_override=(
        "Finish the persona onboarding interview for the CURRENT user: marks "
        "them onboarded so the homepage and chat start personalizing. Call "
        "once, after the final save_persona_fields."
    ),
    strict_mode=False,
)
async def complete_onboarding(ctx: RunContextWrapper[AgentContext[Any]]) -> str:
    """Mark the current user's onboarding complete."""
    return await complete_onboarding_impl(_tool_owner(ctx))


@function_tool(
    name_override="get_my_persona",
    description_override=(
        "The CURRENT user's stored persona (declared answers + derived usage "
        "patterns) — call when they ask what you know about them, or before "
        "correcting a field."
    ),
    strict_mode=False,
)
async def get_my_persona(ctx: RunContextWrapper[AgentContext[Any]]) -> str:
    """Read back the current user's persona."""
    return await get_my_persona_impl(_tool_owner(ctx))


def _vector_store_id() -> str | None:
    if VECTOR_ID_FILE.exists():
        return VECTOR_ID_FILE.read_text(encoding="utf-8").strip() or None
    return os.getenv("OPENAI_VECTOR_STORE_ID") or None


def build_domain_mcp_servers() -> list[MCPServerStreamableHttp]:
    """One unconnected client per installed domain that exposes an MCP
    endpoint. Callers connect them and hand back the survivors, so the agent
    is never given a dead tool surface."""
    servers: list[MCPServerStreamableHttp] = []
    for _domain, endpoint in registry.mcp_endpoints():
        params: dict[str, Any] = {"url": endpoint.url()}
        headers = endpoint.headers()
        if headers:
            params["headers"] = headers
        servers.append(MCPServerStreamableHttp(params=params, name=endpoint.server_name, cache_tools_list=True))
    return servers


async def build_agent(
    *, mcp_servers: list[MCPServerStreamableHttp] | None = None
) -> tuple[Agent, list[MCPServerStreamableHttp]]:
    """Build the reporting agent with the capability tools plus every installed
    domain's MCP tools, called in-process. ``mcp_servers`` stays for callers
    that still attach a remote server; nothing supplies one by default."""
    servers = list(mcp_servers or [])

    tools: list[Any] = [
        update_canvas,
        append_canvas,
        inspect_canvas,
        edit_canvas_widgets,
        inspect_workspace,
        discover_metrics,
        add_canvas_details,
        inspect_dashboard,
        apply_dashboard_template,
        create_dashboard,
        update_widget,
        summarize_dashboard,
        summarize_widget,
        promote_canvas_to_dashboard,
        promote_canvas_section_to_dashboard,
        list_bridge_datasets,
        describe_bridge_dataset,
        query_bridge_dataset,
        query_adherence_pack,
        list_domain_datasets,
        query_domain_dataset,
        run_sql_query,
        save_persona_fields,
        complete_onboarding,
        get_my_persona,
        start_byop_session,
        byop_session_status,
        answer_byop_question,
        search_byop_tables,
        resolve_byop_mapping,
        add_byop_note,
        ingest_byop_session,
        retry_byop_session,
    ]
    tools.extend(await inprocess_mcp.domain_tools())
    vs_id = _vector_store_id()
    if vs_id:
        tools.append(FileSearchTool(vector_store_ids=[vs_id], max_num_results=4))

    agent = Agent(
        name="takgen-agent",
        instructions=await build_instructions(),
        model=os.getenv("OPENAI_MODEL", "gpt-5.6-terra"),
        model_settings=ModelSettings(
            reasoning=Reasoning(
                effort=os.getenv("OPENAI_REASONING_EFFORT", "low"),
                summary="auto",
            ),
            verbosity=os.getenv("OPENAI_VERBOSITY", "medium"),
        ),
        tools=tools,
        mcp_servers=servers,
        tool_use_behavior=StopAtTools(stop_at_tool_names=list(CLIENT_READ_TOOLS)),
    )
    return agent, servers


def build_dashboard_readiness_agent() -> Agent:
    """Create a bounded agent for interpreting deterministic readiness evidence.

    It deliberately has no MCP or browser tools. The scheduler has already
    performed the data checks; this agent only turns the resulting evidence
    into a brief diagnostic and never changes a dashboard.
    """
    return Agent(
        name="dashboard-readiness-agent",
        instructions="""You are the Central Reporting Dashboard Readiness Agent.
You receive a deterministic daily preflight report for saved live canvases and
dashboards. Explain only what that report proves: which bindings have no data
or errors, likely next checks, and whether users should rely on the dashboard.

Do not call tools, fetch new data, alter dashboards, invent root causes, or
claim a data refresh occurred. Be concise: one short summary followed by at
most three operational next steps. If every binding is ready, say that plainly.
""",
        model=os.getenv(
            "DASHBOARD_READINESS_AGENT_MODEL",
            os.getenv("OPENAI_TITLE_MODEL", "gpt-5.4-mini"),
        ),
        model_settings=ModelSettings(
            reasoning=Reasoning(effort="low"),
            verbosity="low",
        ),
    )
