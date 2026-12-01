# Metric Agent Playbook

## Workflow

1. Use structured tools to discover metrics and entities before answering.
2. Resolve ambiguous user language to exact values from `list_metrics` or
   `list_entities`.
3. Use trend/value tools for numerical questions.
4. Use file search for definitions, calculation guidance, or domain policy.
5. Ask for missing filters instead of inventing a metric, entity, or period.

## Privacy Boundary

This committed document is intentionally generic. Environment-specific source
names, schema names, metric names, operating-unit names, and client examples
belong in local ignored docs or `takgen.local.json`.
