# Source Bridge onboarding

`central_reporting_agent.bridge` is a subpackage of `apps/agent-orchestrator`
(mounted onto the same FastAPI app via an `APIRouter`) that lets a team
upload a PowerBI report (`.pbix`/`.dax`) and get it ingested as a live
dashboard, with an agent tracing each table back to a real Postgres source
and pausing to ask a human whenever it can't be sure. It originally shipped
as its own standalone Nx app; see
[`../architecture/technical-design.md`](../architecture/technical-design.md#source-bridge-powerbi-ingestion),
the superseded [ADR-0004](../adr/0004-governed-arbitrary-sql-postgres-connector-for-bridge-lineage.md),
and [ADR-0005](../adr/0005-fold-source-bridge-into-agent-orchestrator.md) for
why it was folded in. Its own agent-provider seam
(`BridgeAgentProvider`/`ClaudeSDKBridgeProvider`) stays fully separate from
the main chat agent's `AgentProvider`/`OpenAIAgentProvider` — don't conflate
the two just because they now share a process.

## Technology stack

| Technology | Role |
| --- | --- |
| Python 3.12, FastAPI, Uvicorn | Async REST + SSE routes, sharing agent-orchestrator's lifecycle hooks |
| Claude Agent SDK (`claude-agent-sdk`), Bedrock-authenticated | The lineage-tracing agent — requires the Node-based Claude Code CLI on PATH (`npm install -g @anthropic-ai/claude-code`) |
| pbixray | Static `.pbix` extraction — tables, columns, measures, Power Query M source |
| sqlglot | Statement-shape validation for `pg_bridge_connector` (single SELECT/WITH only) |
| openpyxl, python-docx, pypdf | Text extraction for supplementary context documents (Excel/Word/PDF, see `context_docs.py`) |
| `packages/python/platform-core` | Shared Entra auth, app-state DB primitives, and the Source-Bridge-only governed connector |

## Module map

All paths are under `apps/agent-orchestrator/src/central_reporting_agent/bridge/`.

| Module | Owns |
| --- | --- |
| `routes.py` | FastAPI `APIRouter`: upload (optionally with supplementary context documents), session status, SSE stream, candidates, questions, mapping resolve, ingest — mounted onto the shared app in `main.py` |
| `orchestrator.py` | Ties parsing → tracing → HITL → ingestion together; session status is always derived from durable DB state (`mappings.unresolved_field_count()` + `questions.open_question_count()`), never from controlling Claude's tool-call count. Every real table (whether or not its Power Query source could be classified as Postgres) goes to the Claude turn — static classification is prompt context, never a gate that skips the agent |
| `sessions.py`, `mappings.py`, `questions.py`, `uploads.py` | Persistence (`bridge_upload`, `bridge_session`, `bridge_lineage_candidate`, `bridge_mapping`, `bridge_question`) and file storage |
| `fuzzy_search.py` | Typo-tolerant client-side table/column search (stdlib `difflib`) backing the conversational manual-override flow in the UI — distinct from `search_schema`, which is the agent's own SQL-backed search tool |
| `claude_runtime/` | `BridgeAgentProvider` seam (structurally separate from `central_reporting_agent.provider`, not a shared interface), the Claude Agent SDK implementation, and the in-process SDK tools the agent can call: `list_schemas`, `list_tables` (backup/test tables hidden by default), `search_schema` (parameterized `ILIKE` across table+column names), `describe_table`, `sample_rows`, `run_readonly_sql`, `ask_user_question` (pauses for a free-text answer — e.g. "which schema?"), `record_confident_mapping`, `propose_mapping_candidates`, `propose_measure_sql` (DAX-measure column + SQL aggregate translation, see ADR-0006's follow-up), `list_context_docs`/`read_context_doc` (see ADR-0007) |
| `pbix/` | pbixray extraction (`parser.py`) and Power Query M source classification (`m_classifier.py`) — only the Postgres branch is fully handled in v1 |
| `context_docs.py` | Best-effort text extraction (Excel/Word/Markdown/PDF/text) for supplementary documents attached alongside a `.pbix` upload — see [ADR-0007](../adr/0007-supplementary-context-documents-for-lineage-tracing.md) |
| `canvas/widget_mapper.py` | Compiles confirmed mappings into a static `WidgetNode` tree — one titled table preview per field, not pixel-accurate visual reproduction (see its module docstring for why) |
| `ingest.py` | Calls `saved_dashboards.create_dashboard(...)` directly, in-process, to finalize — post-merge there's no cross-app boundary here anymore, so no HTTP hop and no bearer-token forwarding |

## Running it locally

No separate serve target — Source Bridge's routes come up with
`agent-orchestrator:serve` like everything else:

```bash
pnpm nx run agent-orchestrator:serve   # port 8000, includes /api/bridge/*
```

Requires (see `.env.example`):

- `BRIDGE_PG_ALLOWED_SCHEMAS` — optional; defaults to `gxp_metric,po_adh`. Set
  it to widen or narrow the allow-list, or to `*` for dev-mode wildcard access.
- `CLAUDE_CODE_USE_BEDROCK=1` plus standard AWS credentials, and the `claude`
  CLI on PATH.

## Guardrails to preserve

- Never import `central_reporting_core.pg_bridge_connector` from anywhere
  outside `central_reporting_agent.bridge` — enforced by
  `tools/python/check_pg_bridge_isolation.py`, wired into the
  `agent-orchestrator:lint` Nx target. Never register its tools as an MCP
  server or a chat-agent tool. This is the isolation ADR-0004/0005 relies on —
  now a directory-level boundary instead of an app-level one, and actually
  enforced rather than a docs-only claim.
- Every arbitrary-SQL execution must go through `execute_agent_sql()` (never
  call `connection.run_validated_query()` directly) — it is the one place
  that validates, executes, and audits atomically.
- `bridge_lineage_candidate`/`bridge_mapping`/`bridge_question` are the source
  of truth for session status. Don't add a second way to decide "is this
  session waiting on a human" — always derive it from
  `mappings.unresolved_field_count()` + `questions.open_question_count()`.
- `ClaudeAgentOptions.tools` must stay `[]` in `claude_provider.py`. This is a
  *separate* gate from `allowed_tools` — `allowed_tools` only pre-approves
  calls, it does not restrict what's callable. Leaving `tools` unset defaults
  to Claude Code's full built-in toolset (Bash, Read, Write, Edit, Glob, Grep,
  WebFetch, WebSearch, Task, ...) being available, which combined with
  `permission_mode="bypassPermissions"` would let the agent run shell
  commands or edit files on the host with no approval gate at all. `tools=[]`
  is what actually confines it to the 9 MCP lineage tools — don't remove it
  to "unlock more capability"; the agent's capability is meant to come from
  the governed tools, not from Claude Code's general-purpose toolset.
- Never skip the agent turn because static M-source classification looked
  non-Postgres. That was a real bug fixed in this codebase once already (see
  git history around this file) — every table must reach
  `claude_runtime.claude_provider.run_turn()`, with classification passed in
  as prompt context, not used as a local early-exit.
- Keep `BridgeAgentProvider`/`ClaudeSDKBridgeProvider` and the main chat
  agent's `AgentProvider`/`OpenAIAgentProvider` separate and distinctly
  named — they run different SDKs and interaction shapes (one-shot ChatKit
  turn vs. long-lived pausable multi-turn session). Do not unify them under
  one shared interface just because they now live in the same process.

## Known v1 scope limits

- Table-level lineage resolution is the load-bearing path (a table's
  confirmed mapping applies to every visual bound to it) and never gates
  session status. Column-level lineage for charted DAX measures
  (`propose_measure_sql`/`mappings.resolve_measure`) is a separate, additive,
  optional confirmation layered on top — see ADR-0006's follow-up.
- Supplementary context documents (Excel/Word/Markdown/PDF/text, attached
  optionally alongside the `.pbix`) let the agent consult documentation for a
  calculated column with no DAX/M-code equivalent — see
  [ADR-0007](../adr/0007-supplementary-context-documents-for-lineage-tracing.md).
  Extraction is shallow (headers, sample rows, formulas where present), never
  a full data dump, and never a substitute for human confirmation.
- The Coverage & preview tab's original-report wireframe
  (`bridge/pbix/layout_parser.py`) is a **best-effort structural render, not
  pixel-accurate** — real position/size/visual-type/bound-fields from the
  report's own `Report/Layout` zip entry, but no real chart/table data or
  formatting. This entry is a reverse-engineered, officially undocumented
  PowerBI Desktop format (confirmed by direct inspection of real uploaded
  `.pbix` files, not from documentation) that has drifted across Desktop
  versions before; if it drifts again, expect the preview to degrade to "no
  layout preview available" for that report (`layout_parser.LayoutParseError`,
  caught in `orchestrator.start_session` and never allowed to fail the
  session), not a crash. `pbixray` (used by `pbix/parser.py` for the
  load-bearing tables/measures/M-source extraction) still doesn't expose this
  — the two parsers are unrelated, separately-maintained code paths.
- The Postgres Power Query M classification regex has only been verified
  against synthetic text (Power Query's documented `PostgreSQL.Database`
  shape) — there's no real Postgres-sourced `.pbix` sample in this workspace
  to verify against; the Databricks-sourced samples in
  `takgen/powerbi_data/*.pbix` are what `test_pbix_parser.py` actually
  exercises.
- The Claude Agent SDK tool-call flow has been verified for construction
  (`ClaudeAgentOptions`, `create_sdk_mcp_server`, message types) but not for a
  live, credentialed end-to-end trace — validate with a real run before
  depending on it.
