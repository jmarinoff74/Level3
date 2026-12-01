---
name: report-source-binding
description: Trace Power BI model tables and fields to existing governed L3 products using supplied lineage, schema and filter evidence.
---

# Bind a report source

For every requested Power BI table, complete these checks before returning its mapping:

1. Follow the supplied Power Query source chain, renames, calculated columns and row filters. Identify the data and row grain the visual needs.
2. Compare the supplied L3 candidates by meaning, column type, grain and filter context. Prefer a served product that covers the visual at the correct grain. A similar name alone is not proof.
3. Map only supplied fields to listed candidate columns. Keep unresolved columns null; keep a table unresolved if the evidence does not support it. A missing experimental catalog match does not prove the data is absent from L3.
4. Include only source filters supported by the requested output schema. Mark the mapping confident only when the supplied evidence supports the table and all row filters.

A join requires evidence of the relationship, key and grain. Do not invent joins or claim that a match was validated against data when no such result is supplied. Return only the requested structured result.
