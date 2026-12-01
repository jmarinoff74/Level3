---
name: design
description: Plan the presentation of a decoded Power BI report as My Reports widgets.
---

Use the supplied page and widget inventory as the design brief. If the `frontend-design:frontend-design` skill is available, invoke it for visual hierarchy and interaction labels. Invoke `report-design-verify` before returning.

Use Felix's takOS ONE designs as the visual reference: takOS components and tokens, separate titled cards, aligned filters, readable charts, and room for dense tables. Keep KPI cards compact and preserve meaningful source labels, units, ordering, filters, and navigation destinations. A report's screenshot and interaction states are evidence when supplied; a widget inventory alone cannot establish visual or behavioural fidelity.

The present authoring contract only permits title and table-width suggestions. Do not claim to have created a Claude Design canvas, implemented components, changed actions, checked a screenshot, or verified an interaction. List missing visual or interaction evidence in the review rather than inventing it. The renderer and its automated checks own actual layout and behaviour.

Return only the requested presentation adjustments. Reuse page and widget IDs from the brief. Leave a widget out when its Power BI placement and label already work. The renderer owns its components and tokens. Query bindings, page order and action targets come from the report.
