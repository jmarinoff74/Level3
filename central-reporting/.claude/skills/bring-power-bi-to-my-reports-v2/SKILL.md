---
name: bring-power-bi-to-my-reports-v2
description: Bring a new Power BI report into a local takOS My Reports V2 draft from a Power BI URL. Inspect the source, verify existing data bindings, and review a native Claude Artifact or iterate in local takOS.
---

# Bring Power BI to My Reports V2

Power BI URL and optional review mode or export: $ARGUMENTS

Read [the shared My Reports V2 workflow](../my-reports-v2-workflow.md) for the review choice, local draft format, validation, and API handoff. Use the supplied URL and the author's existing Power BI access.

1. Capture the report's pages, visuals, slicers, default filters, drill menus and destinations. Include representative observations with explicit filter values. Reuse Felix's Power BI baseline extraction and live capture guidance from the project when available. If the browser view cannot verify a calculation or interaction, use an authorized PBIX or PBIR export with its model metadata where available. Mark gaps rather than infer measure semantics from labels or screenshots.
2. Map each in-scope visual and interaction to the shared viewer. Verify the approved data product and fields, calculation, row grain, joins and filter semantics. Record any missing dataset, field, calculation or reusable widget with the affected visuals and a concrete expected contract. A dense visual can become several widgets or tabs after review if its behavior is accounted for. Keep unresolved required bindings or behavior in the review.
3. Run the shared review and local API handoff. Compare the approved design with the local takOS revision using the same filter and drill scenarios. Return the source inventory, coverage and gaps, draft location, and the preview link if one was verified.

For ODBR, verify the source of recommit reasons by step and the monthly lead-time chart's batch drill. Distinguish cross-filtering from highlighting the original series. For LTFF, capture the destinations available from a lot row and compare QA reached from a selected lot with QA opened directly.
