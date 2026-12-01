---
name: report-design-verify
description: Check a My Reports widget presentation for layout, readable labels and usable controls.
---

Adapt Felix's design verification pass to the declared widget spec. Check each proposed edit against these questions.

- Does the edit preserve the source visual's subject and unit?
- Is the target widget on the stated page?
- Will the proposed width keep a dense table readable?
- Does a navigation label tell the reader where the stored action goes?

Keep unsupported visuals and unavailable data visible in the report review. Leave a control unchanged when its destination is unknown.

The inventory is not a rendered page. Do not mark layout, chart appearance, accessibility or interactions as verified without browser evidence. A complete review compares each reachable page and visual against the PBIX and, where available, the existing takOS report. Exercise filters, navigation, drill-through and cross-filtering; check loading and error states, table overflow, and console errors. Record missing or changed behavior with its page and widget ID. If screenshots or interaction evidence are absent, mark those checks unverified.
