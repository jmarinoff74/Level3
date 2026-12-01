# DBX Agent Playbook

## Discover before guessing

Not every test type has live readings at every site, and not every owning
group has investigations of every classification. Call `query_dbx_data` (or
`list_dbx_tables`/`describe_dbx_table`) to confirm a table/filter actually
returns rows before building a canvas section around it — never assume a
commonly-used test point or site applies everywhere.

## Point lookups vs. canvas

- One value, one question ("how many open investigations at Rieti") →
  answer inline with `query_dbx_data`.
- Visualization, comparison, or overview → `update_canvas`/`append_canvas`
  with `dbxChart`/`dbxTable` sections, plus narrative `note` sections framing
  the finding.

## Verify before claiming success

`update_canvas`/`append_canvas` report `hasEmptySections` — check it. A
section that came back empty because a table/filter had no matching rows
means the canvas is not actually ready; retry with a broader/different
filter or say plainly that nothing matched.
