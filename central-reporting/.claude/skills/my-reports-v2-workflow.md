# My Reports V2 local authoring

Use this workflow for a single report in a local Claude Code session. Read [the My Reports V2 handoff](../../docs/my-reports-v2-handoff.md) for the API boundary and pilot scenarios. If this checkout sits inside the Central Reporting workspace, consult the parent workspace's `docs/final/04-report-atd.md` for the proposed report API and `artifacts/byop-poc/notes.md` for source examples. The pilot assumes existing governed data products. Its review surfaces are Claude Design and local takOS.

## Choose the review path

If the user hasn't specified a mode, ask once whether to start with a **Claude Artifact** or **local takOS**. Use their selection after capturing the source evidence and preparing the first draft.

- **Artifact first.** Use Claude Code's `/design` when available to create an interactive native Claude Design Artifact using the takOS design system. Use synthetic or authorized review data. Exercise the flows from the source baseline and revise the Artifact with the author. Save the approved Artifact link plus a local export or recorded snapshot and tie it to the matching draft revision. If the session cannot create or retrieve the native Artifact, prepare the brief for Claude Design and resume from the user's export. Artifact approval is approval to use that design for the draft. Publication has its own approval step.
- **Local takOS first.** Find the local startup command in the checked-out takOS project and confirm which backend the viewer uses. Open or start that viewer and save a private draft through the verified local API. Review edits in the viewer and keep the preview URL tied to the draft revision. If the viewer or draft API is absent, deliver the validated draft on disk and report the missing capability.

## Prepare the report draft

Keep the source inventory, behavior checks and evidence with the working draft. Save the normalized authoring data as `report-draft.json` in the report's working directory. Use this local shape before translating it to the API contract:

- `title` and `source` are strings. Use a source URL, route or reference for `source`.
- `default_page_key` and `pages` describe the ordered tabs. Each page has a stable `key`, `title`, `filters`, `widgets`, and `actions`.
- Each `filter` has a `key` and any verified binding and defaults. Each `widget` has a `key`, `title`, versioned `widget_definition_id`, `layout` and, for a data widget, its approved `data_binding` and field mapping. Use the published definition for the chart, table, filter or control. Keep a new widget kind in `gaps` until there is a supported definition.
- Each action has `action_id`, `source_widget_key`, `event` and `effect`. `navigate` uses `destination_page_key` and optional `filter_bindings` with `source_field`, `destination_filter`, `type` and `required`. `cross_filter` and `highlight` use `target_widget_keys` for widgets on the source page. Fixed buttons can navigate without carrying a value. Use several actions for a row with several destinations.
- `gaps` records the affected page or widget, behavior, evidence and whether it blocks the pilot. Keep incomplete work private.

Run `python3 .claude/skills/validate-my-reports-v2-draft.py /path/to/report-draft.json` from the project root. The local validator checks the page and widget references. Verify widget definitions, data access and measure results separately against the actual library and governed source.

## Save and verify locally

1. Check the selected backend's documented routes or read-only schema before writing. The ATD's `/api/v1/one-reports` draft and publish routes are proposed. The current Central Reporting PoC exposes report reads and dispatch at `/api/reports` and PBIX review at `/api/report-ingestions`. Its ingestion publish route creates a published PoC report, so it is unsuitable as a private draft save. Keep the generated JSON and review evidence if no compatible draft route is available.
2. On a compatible local backend, create or update the private report draft through its API. Use the expected revision on updates. Read it back, confirm the report ID and revision, and open the same revision in local takOS. Use the report definition to drive the shared viewer. Leave any reusable renderer or query gap in the report's review evidence rather than create a report-specific frontend route.
3. Match the reviewed layout and validate source and destination filter values, direct tab entry, cross-filtered widget data and Back restoration when those behaviors are in scope. Report the exact evidence, open gaps and preview location. Publish only the verified revision explicitly approved for publication to the selected environment.
