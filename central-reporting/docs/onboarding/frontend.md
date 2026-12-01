# Frontend onboarding

## Ownership

`apps/frontend` is a Next.js 15 application. It owns browser-visible behavior:
login/home/sandbox routes, chat dock, voice UX, Studio canvas rendering,
browser-local sandbox state, themes, and API clients.

## Technology stack

| Technology | Role in the frontend |
| --- | --- |
| Next.js 15 App Router | Routes, layouts, client/server boundaries, development server, and production build |
| React 19 and TypeScript | Component model, browser state, hooks, and typed API/widget contracts |
| Tailwind CSS 4, PostCSS, and Lucide React | Responsive styling, design tokens, and icons |
| Microsoft MSAL Browser | Entra login and silent `access_as_user` token acquisition |
| Custom chat client (`lib/chat-session.ts`, `components/chat/`) | Persistent chat dock speaking the ChatKit wire protocol to `/chatkit` over `authFetch`: streamed answers, tool steps, widgets, history, uploads and client-tool handling. No OpenAI web component or domain key. |
| OpenAI Realtime WebRTC | Low-latency voice with interruption, mute/end, and data-channel tools |
| SWR | Reporting API cache, deduplication, polling, and request/error state |
| Highcharts and Recharts | Canvas/dashboard charts, trends, heatmaps, gauges, and KPI visualization |
| React Markdown and remark-gfm | Safe rendering of grounded assistant responses |
| html2canvas and jsPDF | Browser-side dashboard capture and PDF export |

Exact versions are declared in `apps/frontend/package.json`; do not duplicate
frontend runtime dependencies in the workspace root.

## Data flow

- Keep browser calls relative (`/api/*`, `/chatkit`); `next.config.mjs` proxies them to FastAPI.
- Use the existing `lib/api.ts` and `lib/use-takgen.ts` contracts rather than duplicating fetch logic.
- Treat Studio canvas state as server-persisted source definitions and Sandbox state as browser-local until intentionally saved through its existing flow.
- Do not expose credentials, service URLs, secrets, or raw data access in the browser.

## Commands

```bash
pnpm nx run frontend:serve
pnpm nx run frontend:lint
pnpm nx run frontend:typecheck
pnpm nx run frontend:build
pnpm nx run frontend:test
```

Verify a frontend/API change through `http://localhost:3000` and the relevant
proxied endpoint. Read [`../architecture/contract-map.md`](../architecture/contract-map.md)
before changing an API client or route contract.

## Dashboard editor

Persona onboarding is temporarily disabled in the UI. Overview pages do not
show the interview nudge or personalized suggestions, and MetriqHub's featured
metric uses the app-config default rather than a saved persona watchlist.
The chat start screen has no **Get Started** and uses only the selected assistant's configured
starter prompts. Order Adherence likewise keeps only its own configured prompts.
The UI no longer fetches persona data for these surfaces. Existing personas,
conversation history, and backend persona APIs are retained; no migration or
deletion is needed to re-enable onboarding later.

The landing-page navigation label is **Overview** in every app (MetriqHub,
Order Adherence, GSQ Leadership, and GSQ Quality). Each link keeps its app-specific
destination; MetriqHub's command-palette entry uses the same label.

The root entry URL (including deployed `/pic-central-reporting/index.html`)
opens the browser's remembered application's overview. It waits for that
selection before mounting MetriqHub charts, so an Order Adherence header cannot
appear above warehouse cards. Explicit app routes override the remembered
selection; shared Spaces routes preserve it. Entry redirects retain query
parameters and fragments.

After loading saved dashboards, the editor selects one belonging to the active
app. If none exists, it creates an editable, app-scoped **Untitled dashboard**.
The **New dashboard** button remains available in View and Edit modes, including
when the dashboard sidebar is collapsed or hidden on smaller screens.

Order Adherence's filter bar uses dependent dropdowns: each Brand, Stage,
Plant Name, Plant ID, or Status option list applies every other active slicer
(including the exact Batch number), excluding its own selection. Options use
the active report page's delivery/usage-decision rules and requested-date basis.
Explicit start/end dates apply to both curated widgets and their options.
The Order Adherence Overview opens at **12M** for its date-windowed queries,
filter candidates, and labels. Users can still select 3M, 6M, 18M, or 24M.

New dashboards and older dashboards without a date choice default to **12M**
(current calendar month plus eleven prior months, through today). Saved date
ranges are preserved; explicitly clearing the range stays cleared after reload.
Missing selected values remain visible as unavailable; they are never silently
cleared on an empty or failed response. While new options load, dropdowns are
disabled; an error offers Retry and preserves selections.

`POST /api/bridge/dashboards/filter-options` accepts only the fixed `po_adh`
dimensions. Responses are cached server-side for six hours per authenticated
owner, filter combination, report family, date basis, date range and calendar
day. Redis is shared when configured, with bounded in-memory fallback and
coalescing of identical concurrent requests. Source-table invalidation can
expire entries earlier. After expiry the next request rebuilds the response;
this is a read-through TTL, not a scheduled six-hour database job. Failures are
not cached. The browser refreshes options on selection changes and every six
hours while open. Other API/chart cache lifetimes are unchanged.

Bridge dashboard reads have a 40-second browser deadline (including token
acquisition and JSON decoding) and a 35-second API query deadline. Failed reads
offer Retry rather than automatically starting a retry storm. Same-filter
refreshes retain already-loaded charts with a refreshing/error notice; switching
filters does not show the previous filter's data as if it matched. Focus changes
do not refetch Bridge widgets. PO-only dashboards skip unused Metric Warehouse
dimension lookups. These deadlines do not apply to uploads or lineage streams.

## Order Adherence reporting

Both Overview lateness cards offer alphabetically sorted **Brand, Site, Stage**
facets. Each facet applies the other selections, not its own selection. Complete
grouped results drive the weighted averages and option lists; they are not
derived from the chart's 200-row sample. The date control supports 24 calendar
months including the current month (23 previous months plus this month).

The Delivery average card always uses completed delivery records whose source
`plant_rnk = 1`, before aggregation, whether or not a Brand is selected.
The QA Release card also uses rank-1 records. The UI describes this scope as
**manufacturing and packaging sites**. This is a source rank, not a ranking by
lateness. Delivery captions identify original/updated requested dates (updated
falls back to original when absent); QA captions identify the expected QA date.
The home Dashboard excludes LOC and RDC sites even when ranked 1, using trimmed,
case-insensitive source plant-name prefixes (the PO table has no site-type field).
Rank-1 CMOs are included, per the corrected stakeholder requirement.
This exclusion applies to averages, on-time measures, per-batch charts, hover
metadata, and dependent options, before aggregation or top-200 selection.

The **Delivery on time** section has its own dependent **Brand, Site, Stage**
filters, shared by the on-time matrix, monthly trend, by-plant and by-brand
charts. Options reuse the complete delivery breakdown (no extra facet request);
the API applies selections before computing counts. All use rank-1 records
through dedicated `md_primary_on_time_*` packs. A bounded joint
Brand/Site/Stage/month/lateness aggregate is cached per date window and basis;
filter changes derive all four views from those same counts without a fresh SQL
scan. Batch-specific queries retain the narrower SQL path. Oversized aggregates
fail explicitly rather than returning truncated counts. Empty charts show a
spinner during loading, an inline retry on failure, and an empty-result message
only after a successful query with no matching data.
The shared Overview fill has a 120-second ceiling independent of the shorter
HTTP deadline. The pack hook retries HTTP 504 twice, allowing a completed cold
fill to be collected without launching duplicate SQL. Other cache fills retain
their configured default deadline; authentication/validation failures are not
automatically retried.
Existing saved PBIX/Spaces packs retain their external-first/internal-last rule.
Plant/brand bars appear above the full-width trend; the redundant on-time KPI
card and its request have been removed. Both percentage axes are
fixed to 0–100; negative days-late values mean early, not negative percentages.

Both per-batch lateness charts offer dependent **Brand, Site, Stage** filters.
On the Overview, both charts restrict their source events to **plant rank 1**
before aggregation and top-200 selection; Delivery facets use the same primary
leg scope. Dedicated `md_primary_days_late_chart` and
`ud_primary_days_late_chart` packs keep the Dashboard/PBIX pack behavior unchanged.
The API applies them before selecting the 200 greatest-lateness batches; options
come from the full report scope, not the plotted sample, with the existing
six-hour filter cache. Hover shows batch, lateness, brand, plant, stage and
completion status. Where a batch spans multiple applicable plants, the tooltip
lists them; the chart still shows one maximum-lateness value per batch.

**View data table** opens a fixed-height table panel with vertical/horizontal
scrolling and a persistent **Back to chart** button. The table is keyboard
focusable. Chart theming preserves tooltip callbacks, including batch metadata.

The **Status mix** defaults to FG and has a Stage filter. All stages group by
brand (`glbl_brand_nm`). FG counts distinct `mat_id` per brand/status, titled
**Materials by brand and status**; BDP and API retain distinct `batch_num`,
titled **Batches by brand and status**. A material can appear in multiple
statuses; this is not a mutually exclusive material-level risk assignment.
Red identifies urgent/late, yellow priority/due-soon, green in-progress,
using the PBIX report's readable fill palette rather than count intensity.
All returned brands are displayed, with horizontal scrolling and room
for each category instead of a top-12 cut. The grouped request is bounded at
2,000 rows end-to-end; a limit-reached notice warns if more groups may exist.
FG (`S`) shows Urgent, Priority, In progress; BDP (`B`) and API (`1`) show Late,
Due in 30, Due in 60, In progress. In DEV source values, `urgent` means Late for
BDP/API and `due_30_days`/`due_60_days` supply the due buckets. These are label
mappings, not new date-derived classifications. All stages restores the full
status mix. Incomplete batches remain excluded.

On the Dashboard's PRED Signals view, the status mix uses every current batch
record, the same population as the Urgent markets card, so its urgent row totals
the card's urgent FG materials figure. Only the monthly cohort chart keeps the
fixed batch-creation start of **1 January 2025** (`batch_crt_dt >= '2025-01-01'`).
Neither follows the delivery/QA date-window control; the captions state this.

The urgent-markets card counts distinct **Finished Goods** markets only
(`batch_stg_cd = 'S'`, urgent batch status), labelled **Markets at Risk of
Stockout Before LOC Delivery**. API and BDP are excluded. Its dedicated
`fg_urgent_markets_summary` pack preserves older all-stage pack consumers.
The card also shows distinct urgent FG materials, from the same current-record
source as PRED Signals. This is a batch-status snapshot, not a new date-derived
stockout calculation.

### Dashboard and Spaces labels and report visuals

Navigation follows the sibling `../docs/final/00-overview-and-user-journey.md`:
the home page is **Dashboard**, and the saved report editor is **Spaces**.
The saved report editor uses `/spaces/`. The legacy `/dashboard/` page redirects
there in the browser, preserving query parameters (including `?open=<id>`) and
fragments; this works with static export and Next's deployment base path.
Existing `/adherence`, `/sandbox`, API routes and saved IDs remain unchanged.
Both Material Delivered and Usage Decision now include the source report's
plant/month matrix and batch-detail table. These reuse the existing renderers,
scroll containers and conditional formatting, but fetch dedicated
`md_primary_delivery_{matrix,detail}` / `ud_primary_release_{matrix,detail}`
packs for the home site's rank-1, no-LOC/RDC population. They load near the
viewport to avoid competing with the initial KPI requests. Delivery's matrix
shares the on-time filters; its detail table shares the lateness filters.
Both QA visuals share the QA lateness filters. All honor the page date window.
The matrix retains report percentage thresholds: >=90% green, >=10% yellow,
otherwise red. It shows the top eight sites by completed volume; detail is
bounded to the 200 greatest-lateness rows, as disclosed in their captions.
Its source follows the backend's configured environment; no PRD fallback exists
in this view. Batches marked `incomplete` (case/whitespace insensitive) are
excluded before report aggregation, ranking and pagination. Missing status alone
does not mean incomplete.

Lateness bar charts select up to 200 batches with the greatest lateness, then
display that selection in natural batch-number order. They are not all batches
or the highest batch identifiers. Each bar gets horizontal space, with scrolling,
vertical zoom and full-screen controls. The axis fits actual extrema with small
padding; outliers are not clipped. Technical `Bridge` prefixes are hidden from
widget labels without changing stored widget kinds or report bindings.

In Edit mode, toggle **Chart tools** to expand or minimize the chart catalogue.
It starts collapsed unless the user previously expanded it. The browser remembers
this preference across dashboards, apps, and reloads; widgets and filters are
unchanged. Auto-arrange and clear-page actions stay outside the collapsed panel.
