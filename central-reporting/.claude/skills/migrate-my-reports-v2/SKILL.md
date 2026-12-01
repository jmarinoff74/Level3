---
name: migrate-my-reports-v2
description: Migrate an existing takOS My Reports V1 report into a local My Reports V2 draft. Use a report name, ID, or takOS route to find the V1 implementation and verify that its behavior carries over.
---

# Migrate My Reports to V2

Source report and optional review mode: $ARGUMENTS

Read [the shared My Reports V2 workflow](../my-reports-v2-workflow.md) for the review choice, local draft format, validation, and API handoff. Ask for the source report only if the argument and current context do not identify it.

1. Locate the report in the takOS `apps/web/one/my-reports` application. Read its catalogue entry or manifest, routes, components, data calls, and existing tests or Claude Design handoff. Open the working V1 report when accessible. Save a baseline covering each visible tab and widget, its calculation and data source, default filters, loading or empty states, and what happens on selection, drill-through, direct tab entry, and Back. Mark assumptions or inaccessible behavior in the baseline.
2. Map the baseline to registered widget definitions, approved datasets, and actions. Preserve the report's business behavior and note any proposed layout changes. For each difference, record the source evidence, whether it blocks the pilot, and what would close the gap. Maintain stable page and widget keys when revising the same draft.
3. Run the shared review and local API handoff. Compare V1 with the saved V2 revision using the same filters and source snapshot. Keep the V1 catalogue entry available during the pilot. Return the draft location, verified comparisons, and open gaps.

For Overall Release Monitor, use Finished Release as the source and Batch Details as the destination. Verify that the selected `batch` and optional `material` arrive, Back restores the source filters, and direct opening uses the destination defaults. Use this scenario as a drill-through check, not a template for unrelated reports.
