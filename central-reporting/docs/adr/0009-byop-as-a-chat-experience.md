# ADR-0009: BYOP as a chat experience (shared session seam + thread mirror)

- Status: Accepted (2026-08-01)
- Builds on: ADR-0004 (governed read-only connector), ADR-0005 (bridge routes
  on the shared app), ADR-0007 (context documents), ADR-0008 (gxp_gen_ai)

## Context

The `/bridge` page wraps what is fundamentally a dialogue — upload → background
lineage trace → agent questions → human confirmations → ingest — in a bespoke
UI. The platform vision ("reporting becomes a conversation, not a screen")
called for the same flow inside the ChatKit chat: attach a `.pbix` in the
composer, watch trace progress as in-thread widgets, answer questions as chat
turns, one-click confirm mappings, and get the live dashboard link — while the
`/bridge` page keeps working as a fallback.

## Decision

1. **One write-capable seam, two UIs.** `bridge/chat_session_surface.py` holds
   the single implementation of the session lifecycle (start from bytes,
   snapshot, answer, search, resolve mapping/measure, note, ingest, retry).
   The REST routes are thin delegators; the chat tools and widget actions call
   the same functions. `chat_surface.py` stays the read-only post-ingest
   gateway; `pg_bridge_connector` isolation is unchanged.
2. **Chat attachments via ChatKit's `direct` strategy.** One authed multipart
   endpoint (`POST /chatkit/attachments`) stores bytes under runtime storage
   and the `Attachment` record in `gxp_gen_ai.txn_chat_attachment`. Models
   never see bytes — both providers render a text stub per attachment that
   points `.pbix` files at `start_byop_session`.
3. **The trace stays a background task; a thread mirror narrates it.** Chat
   turns are bounded (75s) — the trace can't run inside one. A per-session
   `byop_thread_mirror` task subscribes to the bridge activity hub, rebuilds
   the durable `session_snapshot` on state-changing events (events are
   triggers, widgets always render from durable rows — the same design as the
   /bridge page), and writes/replaces `WidgetItem`s in `DbChatStore`
   out-of-turn. Each write publishes `byop_progress` on the global activity
   hub; ChatDock calls ChatKit's `fetchUpdates()` when an event targets the
   on-screen thread. Mirrors are in-process; the thread linkage is persisted
   in session state (`chat_thread_id`) and mirrors re-attach at startup.
   Multi-replica production would need an ownership story — the same one all
   bridge orchestration already needs.
4. **Conversational acts are agent tools; one-click confirms are widget
   actions.** Free-text answers, fuzzy search, overrides go through
   `byop_*` tools (the model routes them). Candidate picks, measure
   approve/reject, ingest, retry are `TakGenServer.action()` handlers —
   deterministic state transitions with no LLM hop, replacing the card in
   place and yielding a one-line message.
5. **Widgets are hand-built `DynamicWidgetRoot` dicts** (Card/Row/Col/Badge/
   Button vocabulary): the named widget classes are deprecated upstream, and
   `.widget` templates would add a second source language for no gain.

## Consequences

- `/bridge` and chat cannot drift: both run `chat_session_surface`.
- Questions are free-text chat replies routed by the agent
  (`answer_byop_question`) rather than ChatKit `StructuredInputItem` — the
  structured item's auto-`respond(thread, None)` adds an LLM hop for a
  deterministic write and the Claude provider wouldn't see it. Revisit once
  the Claude path handles structured input.
- Widget emission is provider-neutral (the mirror writes to the store), but
  in-turn widget streaming from tools would currently only work on the
  OpenAI path (`stream_agent_response` drains the AgentContext queue; the
  Claude provider doesn't).
- The chat attachment upload endpoint assumes ChatKit's web component sends
  the direct upload through the configured `api.fetch` (authFetch) — verified
  as part of the live rollout checklist.
