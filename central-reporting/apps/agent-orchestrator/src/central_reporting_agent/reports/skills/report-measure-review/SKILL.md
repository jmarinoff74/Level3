---
name: report-measure-review
description: Interpret Power BI measures using supplied DAX, model relationships and governed L3 query capabilities.
---

# Review a report measure

For every requested measure, complete these checks before returning its reading:

1. Follow the supplied DAX and called measures. Identify the aggregation, entity grain, date role and all report and measure filters.
2. Compare those requirements with the supplied L3 candidates, column mappings and active relationships. A similar field name alone does not prove equivalence.
3. Use only the operations and columns offered in the task's output schema. Preserve the aggregation and filters: a median is not an average, and a distinct count is not a row count. A row median is not automatically equivalent to an iterator over entities.
4. If the available query cannot express the calculation faithfully, return unsupported and state the missing capability. Do not discard a filter or invent a field to make the measure fit.

A join requires evidence for its keys and grain. Return only the requested structured result; do not claim a value has been checked against Power BI unless a comparison is supplied.
