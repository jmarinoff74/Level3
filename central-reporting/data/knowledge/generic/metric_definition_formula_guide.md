# Metric Definition and Formula Guide

## Metric Fields
- `metric_actl_num`: observed actual value for a metric and period.
- `metric_tgt_value`: target value aligned to the same metric and period.
- `diff_metric_actl_to_prev`: difference between current actual and prior-period actual.

## Comparison Formula
- Actual vs Target gap: `metric_actl_num - metric_tgt_value`.
- Actual vs Previous change: `diff_metric_actl_to_prev`.

## Interpretation Notes
- Positive or negative direction depends on metric intent; validate business context before judging good/bad movement.
- If target is absent, show `"null"` and avoid forced gap interpretation.
