# Metric Entity Lookup

This committed lookup is intentionally empty of environment-specific values.

At runtime, use `list_entities` to enumerate:

- metrics
- brands
- sites
- operating units
- categories
- entity types
- range codes
- periods

For deployment-specific aliases or naming rules, provide a local ignored RAG
document and rebuild the vector store.
