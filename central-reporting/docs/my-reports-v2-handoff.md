# My Reports V2 handoff

Captured 24 November 2026. This handoff covers the local authoring pilot, the QC proof of concept, and the work to bring the approach into the real takOS My Reports application. The Central Reporting workspace’s `docs/final/04-report-atd.md` remains the design source. This document records the current scope, evidence, and work left to do.

**Local-only pilot.** Run takOS and the report API on the developer machine. Save drafts and test publication against local storage only. Deploying the pilot, writing report or widget records to a deployed environment, and deployed ingestion of any size are outside this phase. Approved read-only access to existing governed data is in scope.

## Start here

Felix should be able to take a Power BI report or a working My Reports V1 report, use Claude to understand it, review the design, and save it through an API. One generic takOS viewer then opens the result by report ID and renders the tabs, charts, tables, filters, and actions from the saved definition. After that shared capability exists, a report composed of supported widgets and governed data queries can be added or revised without a frontend PR or a backend route for that particular report.

For a new agent, copy the [handoff prompt](my-reports-v2-new-agent-prompt.md). It starts from this repository’s `origin/main`, which carries the PoC code and skills.

The user wants two Claude Code skills. Both are checked in under `.claude/skills` and produce a shared draft format. **Use Claude Artifacts for design review.** The Codex ODBR prototype was a comparison experiment. The user chose Claude as the team's design surface and asked to review the skills before generating a new report Artifact.

The QC PoC can read published local reports, render pages, and dispatch interactions. It includes a ONE-shaped widget compatibility layer. The real takOS My Reports V2 viewer and the shared Dashboarding draft and publication API remain implementation work. A local published PoC version is evidence for the PoC only.

## Scope and requirements

### 1. Migrate a working V1 report

- Start with a report name, ID or route in takOS. Read its catalogue entry or manifest, routes, frontend components, data calls, tests, and any prior design evidence. Open the existing report when access permits.
- Inventory visible tabs, charts, tables, defaults, filter scope, measures, source data and drill rules. Capture what the user sees after loading, clicking, going Back, or opening a detail tab directly. Mark areas that could only be inferred from code.
- Translate that baseline into widgets and actions that the shared viewer supports. Compare the V1 and V2 versions using the same selections and source snapshot. Keep V1 available during the pilot. Switch the catalogue entry only after review.
- The meeting referred to 12 pinned V1 reports. Treat that as the planning baseline from that call and re-inventory before scheduling a migration. The 28-report commitment and dates discussed on the call are planning context, not a V2 delivery date. Let the pilot inform the estimate.

### 2. Bring in a new report from a Power BI URL

- Use the author’s approved Power BI access. Inspect all in-scope pages, hidden or drill-only pages needed by the user, visuals, slicers, filters, default state, and interactions. Record which behaviors and values were observed. Ask for an authorized PBIX or PBIR/model export when the hosted view cannot establish the measure, relationship, or action contract. For semantic work, read DAX, Power Query and the model relationships as available.
- Assume the required governed data products are already ingested. Verify the source and row grain, fields, measures, joins, filters, and access. Report a missing field, product, unsupported query, or unsupported widget with affected visuals and evidence. Flag the gap for its existing owner.
- The design can deconstruct a dense Power BI page into readable charts, tabs or detail views. ODBR is the example. Preserve the business question, metrics, expected charts and interactions. Document accepted redesigns and open gaps. The reviewed Claude design should match what the generic takOS viewer can reproduce.

### 3. Offer two review paths

| Path | Author experience | Required handoff |
| --- | --- | --- |
| Claude Artifact first | A local Claude session prepares a native interactive design for Felix. He tests filters and drills, gives feedback, and reviews revisions in Claude. | Record the approved Artifact and the reviewed design export or snapshot. Tie that revision to the draft definition sent through the local API. Preview the same revision in takOS. |
| Local takOS first | Claude starts or opens local takOS, saves a private draft through the API, and makes subsequent design edits through the same path. | Reopen the report by ID and check the current revision and data. The preview must point to the same backend and environment used for the draft. |

If the author hasn't chosen, ask once which review path they want. In both paths, the agent generates the widget payloads and the author approves the exact revision before any local publication test. An Artifact approval selects the design. Report publication is a separate authorized action. Use synthetic or approved data in review prototypes.

### 4. Keep the pilot local

Run one report at a time. Use the author’s approved access for source reads. Unattended Power BI access, the end-user BYOP experience inside ONE and data-product creation remain outside this pilot. The local Claude Code workflow does not require a hosted Claude Agent SDK or an orchestrator-driven chat. Earlier SDK experiments in this repository are evidence for different parts of authoring and may inform the skills.

## Felix’s current workflow and what to retain

Felix’s Central Reporting harness starts with intake and report access checks, extracts the PBIX/PBIR baseline, captures the live report and interaction behavior, builds a Claude Design canvas with the takOS design system and mock data, and checks coverage and design acceptance. The existing process then checks L3 and API gaps, builds a takOS report and its manifest, and carries the implementation through stacked frontend PRs. Data engineers handle data-product changes when required. Repo notes from prior review show that `feat/report-to-takos-one-skills` was merged into Felix’s `origin/main`, checked at `6877d5a`.

Keep the baseline extraction, live walkthroughs, reusable design components and house rules, design feedback, and L3 and behavior verification. Replace the report-specific Angular implementation, manifest, and frontend PR steps with a validated draft and a shared report API handoff. A truly new reusable widget, data capability, or shared viewer feature may still require a platform change. Measure time spent on intake, design iteration and API handoff before claiming a speedup.

The earlier Claude architecture reference uses a report service and a chat-driven BYOP flow. Its strongest reusable element is the call-by-call walkthrough. The current V2 design puts the local skills in charge of authoring and proposes Dashboarding Service as the owner of saved drafts, published versions, and runtime report reads. Central Reporting still owns PBIX intake when a file upload is needed.

## Skill entry points

Run from this repository in Claude Code. Both commands are discoverable in the slash menu.

| Command | Use |
| --- | --- |
| [`/migrate-my-reports-v2`](../.claude/skills/migrate-my-reports-v2/SKILL.md) | Migrate a report that already runs in takOS My Reports V1. Example argument `Overall Release Monitor`. |
| [`/bring-power-bi-to-my-reports-v2`](../.claude/skills/bring-power-bi-to-my-reports-v2/SKILL.md) | Start a new report from an authorized Power BI URL. Optionally pass an export and review preference. |
| [Shared workflow](../.claude/skills/my-reports-v2-workflow.md) | Review modes, source evidence, local report draft fields, validation, the private API boundary, and expected output. |
| [Draft validator](../.claude/skills/validate-my-reports-v2-draft.py) | Checks local structure, versioned widget references, stable keys and action targets. Use `python3 .claude/skills/validate-my-reports-v2-draft.py /path/to/report-draft.json`. |

The normalized local JSON is an authoring handoff, independent of the final wire schema. It carries the source and title, ordered pages, stable page and widget keys, filters, versioned widget definitions, layouts, bindings, actions and gaps. The validator checks local references. Renderer capability, entitlements, calculation correctness and response shape need their own checks against the actual services. Both skills were discovered in Claude Code and the validator accepted valid examples and rejected bad references and duplicates. A live invocation hit an expired Claude OAuth session. Native Claude Artifact creation, revision and export through these skills still need a signed-in proof. The scoped Overall Release Monitor rehearsal verified the code baseline and validated a local draft with its data binding gaps marked. It did not write to a report API.

## Report and widget model

| Record or state | Responsibility |
| --- | --- |
| Report ID and catalogue entry | Stable link, title, audience and current published version. The catalogue lists summaries. |
| Draft and published versions | Ordered tabs, default page, page layouts and widget versions, interaction definitions and data bindings. A draft comes with a revision. A published version is immutable and pinned during a visit. |
| `ref_definition` | Versioned reusable widget type. The definition describes the renderer, source count and mapping expectations. A pie definition is shared by multiple placed widgets. |
| ONE `txn_widget` shape | One placed widget. Carries its instance ID, pinned widget type version, sources, mapping and layout. The report resolves logical widget/page keys to platform IDs for its version. |
| Viewer state | Active tab, temporary filters, selected marks and navigation history. A click can change what data is fetched without altering the saved draft or published version. |

Reuse ONE Dashboarding contracts and `txn_dashboard` and `txn_widget` shapes where they fit. Agree the physical report-to-page association and version model with the ONE owners before extending shared storage. Existing `drilldown_dashboard_id` is tied to Dashboarding’s exception and forecast roles. Generic report actions need their own contract for source event, destination, target widget keys and typed values. Avoid assuming the widget library's JSON can store a whole report or that upgrading a widget type mutates previously published reports.

## API boundaries

| API | Current status and use |
| --- | --- |
| `POST` and `PUT /api/v1/report-uploads` | Existing Central Reporting upload intake. Browser uploads file bytes directly to private S3 under signed URLs. Extractors consume verified upload and file IDs. This is separate from saving a report definition. |
| `one-dashboards`, `one-widget-definitions`, `one-widgets`, `one-widget-data` | Existing ONE Dashboarding family. Read definitions and placed widgets using the applicable ONE shape. The current widget-data request takes the widget ID, so report-specific filter context needs its own path. |
| `/api/reports` | Local PoC catalogue, read by ID with ETag, page data, filter options, and dispatch. |
| `/api/report-ingestions` | Local PoC multipart PBIX intake, review and mapping. Its publish call creates a local published version. It does not provide the proposed V2 private draft path. |
| `/api/v1/one-reports` | Proposed Dashboarding API for report create, private draft read and revisioned save, publish, paginated catalogue, header and active page configuration. The proposed page `query` receives pinned revision or version and transient selections or an action, then returns widget data, options, or a resolved destination. |

Publication should validate the whole draft, freeze the version and update the catalogue pointer atomically. Use an expected revision and idempotency on relevant writes. Failed validation leaves the previous published version accessible. Derive identity on the service side and verify both report access and data access. Opening a report ID grants no access by itself. Central Reporting’s configured MCP or service-level principal proves that its own query runs. It does not establish user-level access to the same rows.

### Interactions

- Slicer change sends the current selections and reloads the widgets bound to them. Clicking an ODBR pie slice supplies a category value. The action can cross-filter declared widget IDs, highlight an existing series, or navigate where a configured destination exists. The same pie renderer can support any of those advertised actions.
- A fixed button can navigate with no row value. A table or chart can pass declared values with a drill. One row can expose several actions, for example QA, QC and Deviations. Each destination maps the selected key to its own filter. Dashboarding validates the version, source widget, action, target and typed values.
- Back must restore the source page filters. Specify the lifetime of destination filters in the viewer session. Opening a detail tab directly must use its defaults when there is no drill context. The current PoC keeps per-page filter state during the session, so test fresh direct entry and direct-tab re-entry separately before declaring parity.
- Test JSON size, first usable render and cold and warm filter latency. Serve catalogue summaries with pagination, load only the active page, and refresh only affected widgets. Cache by version, widget, effective selections and appropriate access context. Measure fan-out before making commitments for thousands of reports. The small local demo gives no catalogue scale result.
- Ashish raised moving and resizing widgets and saving after drop. Sushant raised shared component compatibility and cache behavior. Decide whether a layout change belongs to the shared report draft or to the viewer's personal preferences. If implemented, capture the drop as a discrete save, rather than emitting writes during dragging.

## What is in the QC proof of concept

The code on this project’s newer BYOP slice is a Next.js QC Workspace proof of concept. The Angular application under `takOS/apps/web/one/my-reports` is separate. The latter still serves as the V1 reference and is where the real generic V2 route must eventually land.

- [Catalogue UI](../apps/frontend/components/qc/QcReports.tsx) uses a takOS-inspired My Reports layout with card and table views, title/owner search, site and function filters, and a shared Open-by-ID link. It replaces the earlier report cards that exposed PBIX filenames and long page inventories. The local SQLite store supports superseding catalogue entries without removing older report versions or breaking direct links.
- [Viewer](../apps/frontend/components/qc/QcReportViewer.tsx) uses horizontally scrollable report tabs, compact slicers, shared actions and per-widget error handling. It batches page data through report dispatch, tracks the current version and page selections, and supports linked charts, saved buttons and row drill-through. Unsupported or approximate content remains visible for review. When live data is unavailable, the saved pages can still be browsed and the viewer offers a retry.
- [Chart options](../apps/frontend/components/qc/qc-report-charts.ts) keep Highcharts in the browser. The viewer draws pie and doughnut charts, bars, lines, combination charts, KPI cards and tables where the binding is supported. Newer chart changes include readable UTC timestamps, month/year labels, and fewer labels on crowded pies. Grouped dates keep their underlying selection values.
- [Dashboard and Spaces bridge](../apps/frontend/components/qc/OneDashboardView.tsx) exposes a local `?source=one` read path through [ONE API forwarding](../apps/agent-orchestrator/src/central_reporting_agent/reports/one_routes.py). For real Dashboard and Space reads it forwards the caller's authorization to the configured Dashboarding Service. Native widget writes are forwarded by the compatibility routes. Published local report projections are read through the PoC where present.
- [Widget projection](../apps/agent-orchestrator/src/central_reporting_agent/reports/one_widgets.py) reads an operator-supplied published ONE library export through `BYOP_ONE_LIBRARY_SNAPSHOT`. It projects the compatible single-query pie and table subset to version-specific ONE-shaped page and instance IDs. The [local store](../apps/agent-orchestrator/src/central_reporting_agent/reports/store.py) persists the projections with a local report version. Local report dispatch handles the richer report interaction context. Neither shared `txn_widget` publication nor full catalogue migration is demonstrated.
- [PoC routing](../apps/agent-orchestrator/src/central_reporting_agent/reports/routes.py) and the [report service](../apps/agent-orchestrator/src/central_reporting_agent/reports/service.py) keep source binding, action resolution and widget query errors on the backend. The old PBIX authoring path in the PoC uses Claude Agent SDK and Databricks MCP. The new two Claude Code skills are project tools and have their own review workflow.

### Local ODBR state

The latest inspected local SQLite store had one current ODBR catalogue entry, **ODBR: One Day Batch Release**, report `rpt_11140b2f5347`, version 5. It had 25 saved tabs. Eighteen pages contained compatible ONE projections, comprising one `PIE_CHART@3` and nineteen `TABLE@3` instances. KPI View carries the notes, freshness card, recommit reasons pie, two bars and a combination chart in the saved definition. The older ODBR (L3) entry was marked superseded in the local store. These records, the ONE library export and credentials belong to the local environment and aren't part of the repository handoff.

The saved tabs cover KPI, calendar, DP, DS, approved batch overview, deviations/QC/admin/genealogy/details, recommit and lead time/reference dates, and secondary work areas. The catalogue or viewer should read the saved labels and order from the definition. A stale short-form listing or older v2 screenshot is secondary evidence. Saved visuals and chart labels in v5 do not establish current data availability or value parity.

## Validation and first pilots

| Report | What has been observed | What the receiving agent should prove |
| --- | --- | --- |
| Overall Release Monitor | V1 declares seven page routes. The Finished Release view enables an **Open batch details** button after the viewer selects a row. Its route carries `batch`, optional `material`, and the source tab. A local two-page rehearsal draft passed reference validation, with data binding and live V2 behavior left open. | Run the migration skill, retain V1, preview a private revision of the same route in local takOS, and compare rows and semantics. Verify selected batch, Back, direct entry defaults and reopening by report ID. |
| ODBR | Local renderer and report dispatch covered the recommit pie and linked charts. A Power BI and local comparison agreed on the first three sampled monthly success rates. Reason-series, grain and remaining values were unresolved. Older full PBIX runs hit publish `409` for remaining binding or business-logic gaps. The standalone Codex UI comparison used sample data. | Start from the authorized Power BI URL. Confirm reason semantics by step, capture the month-to-batch behavior and whether selections recalculate or highlight each chart. Align source refresh and filters before comparing values. Review native Claude design and compare its approved revision with the local takOS draft. |
| LTFF | A scoped local Flight Status row-to-QA drill carried the lot. The source Power BI Arrivals menu exposed QA, QC, Deviations and All Details among its destinations. QA reached by drill showed the selected lot. Direct QA showed multiple lots. | Test multiple configured row actions through the same viewer, field mappings for each destination, direct entry and Back. Verify full report parity separately. |

The existing PoC report and ODBR release regression suites passed 37 targeted tests. The full uncached Nx lint, typecheck, build, and test matrix passed across nine projects. Dated evidence from earlier local sessions includes browser runs for ODBR cross-filtering and scoped LTFF drill-through. Repeat any live data or browser check that the next change depends on. A full native Claude Artifact-to-takOS run and any production deployment remain unverified.

## Local run and troubleshooting

Read the [QC showcase runbook](runbooks/qc-showcase.md) and [local stack runbook](runbooks/local-stack.md) before starting services. For the PoC browser, use one frontend origin, `http://localhost:3000`. The QC routes are `/qc/`, `/qc/spaces/`, `/qc/reports/`, `/qc/reports/view/?id=<report-id>`, and the older `/qc/byop/` demo. The FastAPI service on port `8000` is a backend dependency. The separate takOS My Reports microfrontend declares a port in its own project configuration. A previous browser-generated preview port is not the canonical PoC frontend.

The screenshots showed dashboard query and canvas HTTP 500 errors, plus live report data unavailable. Diagnose those independently from saved layout and renderer changes. Inspect the backend logs, endpoint response, active proxy, and AWS or Entra/MCP identity before changing UI behavior. Credentials were successfully refreshed earlier in the work but were not proven current by those screenshots. During the later skill rehearsal, the local services were not listening and the test CLI credential failed. Use the approved environment and helper rather than copying credentials or changing access. Inspect the local SQLite read-only when checking which versions were previously saved.

## Resume in this order

1. Review this repository’s `AGENTS.md` and the parent Central Reporting design notes. Review the two skills and check that the intended Claude session can open and export a native design with its own credentials. Keep execution local and wait for author approval before publishing a design or report.
2. Agree the Dashboarding draft/version storage and filtered query contract with its owners. Confirm the viewer ownership and API boundary with takOS frontend. Keep existing ONE dashboard and Space calls compatible.
3. Deliver the smallest actual V2 path for Overall Release Monitor. Save an authorized private draft locally, reopen it by ID, change it through the API, and compare V1 behavior. Test publication only against local storage and only with an approved revision. Verify an invalid revision cannot replace a published one.
4. Run the new-report skill from the ODBR URL, then LTFF multiple drill targets. Measure time to review and save, data fidelity, payload size, query fan-out and filter latency. Build out the V1 catalogue migration only after the first slice and measurement.

## Where to find the original evidence

- The parent Central Reporting workspace has `docs/final/04-report-atd.md`, `docs/final/07-api-and-data-conventions.md`, and `artifacts/byop-poc/notes.md`, `teams-findings.md`, `handoff.md`, and `odbr-source-trace.md`.
- The source meeting transcript, Felix workflow transcript, L3 mapping workbook and supporting report exports were supplied privately in the original chat or workspace. Use the existing access or request the relevant files if working in a standalone checkout. Pin which report version and source snapshot were used for comparisons.
- The private Codex Page titled **BYOP and My Reports V2** has the earlier call-by-call walkthrough. The private **ODBR design preview** shows a sample-data Codex comparison only. The Claude architecture reference is historical context, and the current pilot scope in this handoff supersedes its earlier deployment workflow for this task.
