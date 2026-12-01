"use client";

/**
 * Active Source Bridge session store — module-level state + listener set,
 * same shape as lib/activity-store.ts and lib/dock-state.ts.
 *
 * Streams /api/bridge/sessions/{id}/stream (SSE) the same way activity-store
 * streams /api/activity/stream: authFetch() + a manually-parsed
 * ReadableStream, since native EventSource can't carry an Authorization
 * header. Status-changing events trigger a re-fetch of the session +
 * candidate list so the UI always reflects durable backend state rather
 * than trying to reconstruct it purely from the event stream.
 */

import { useEffect, useReducer } from "react";
import { authFetch } from "@/lib/auth";
import {
  type BridgeCandidate,
  type BridgeQuestion,
  type BridgeSession,
  getSession,
  listCandidates,
  listQuestions,
} from "@/lib/bridge-api";

export type BridgeStreamEvent = {
  id: string;
  kind: string;
  ts: number;
  [key: string]: unknown;
};

type State = {
  activeSessionId: string | null;
  session: BridgeSession | null;
  candidates: BridgeCandidate[];
  questions: BridgeQuestion[];
  events: BridgeStreamEvent[];
  connectionError: string | null;
};

const MAX_EVENTS = 200;
const REFRESH_ON_KINDS = new Set([
  "extracting",
  "tracing",
  "mapping_proposed",
  "mapping_resolved",
  "measure_sql_proposed",
  "measure_sql_resolved",
  "note_added",
  "context_doc_added",
  "question_asked",
  "question_answered",
  "awaiting_human",
  "resolved",
  "ingesting",
  "ingested",
  "failed",
]);

let state: State = {
  activeSessionId: null,
  session: null,
  candidates: [],
  questions: [],
  events: [],
  connectionError: null,
};
const listeners = new Set<() => void>();
let abortController: AbortController | null = null;

function emit(): void {
  listeners.forEach((fn) => fn());
}

function patch(next: Partial<State>): void {
  state = { ...state, ...next };
  emit();
}

async function refresh(sessionId: string): Promise<void> {
  try {
    const [session, candidates, questions] = await Promise.all([
      getSession(sessionId),
      listCandidates(sessionId),
      listQuestions(sessionId),
    ]);
    if (state.activeSessionId !== sessionId) return; // the user switched sessions mid-flight
    patch({ session, candidates, questions });
  } catch (error) {
    if (state.activeSessionId !== sessionId) return;
    patch({ connectionError: error instanceof Error ? error.message : String(error) });
  }
}

async function connectStream(sessionId: string, signal: AbortSignal): Promise<void> {
  const response = await authFetch(`/api/bridge/sessions/${encodeURIComponent(sessionId)}/stream`, {
    headers: { Accept: "text/event-stream" },
    signal,
  });
  if (!response.ok || !response.body) throw new Error(`bridge session stream → ${response.status}`);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (!signal.aborted) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() ?? "";
    for (const chunk of chunks) {
      const data = chunk.split("\n").find((line) => line.startsWith("data:"));
      if (!data) continue;
      try {
        const parsed = JSON.parse(data.slice(5).trim()) as BridgeStreamEvent;
        if (!parsed?.id || state.activeSessionId !== sessionId) continue;
        if (state.events.some((e) => e.id === parsed.id)) continue;
        patch({ events: [parsed, ...state.events].slice(0, MAX_EVENTS) });
        if (REFRESH_ON_KINDS.has(parsed.kind)) void refresh(sessionId);
      } catch {
        /* ignore malformed server event */
      }
    }
  }
}

/** Reconnect + refresh loop around one SSE subscription. A clean stream
 * close is NOT terminal — the Next dev proxy severs proxied SSE connections
 * on every recompile, and a killed/restarted backend does the same — so a
 * closed stream must reconnect and immediately re-fetch durable state to
 * pick up whatever events were missed while disconnected. (Confirmed live:
 * a trace resolved server-side at 22:08 while the UI sat frozen on
 * "TRACING…" for 10+ minutes because the one-shot stream had closed
 * silently minutes earlier.) */
async function streamLoop(sessionId: string, signal: AbortSignal): Promise<void> {
  let attempt = 0;
  while (!signal.aborted && state.activeSessionId === sessionId) {
    try {
      await connectStream(sessionId, signal);
      attempt = 0; // clean close — recompile/restart, not a failure
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      attempt += 1;
      console.warn("[bridge] session stream dropped", error);
      if (state.activeSessionId === sessionId) {
        patch({ connectionError: error instanceof Error ? error.message : String(error) });
      }
    }
    if (signal.aborted || state.activeSessionId !== sessionId) return;
    await new Promise((resolve) => setTimeout(resolve, Math.min(15_000, 1_000 * 2 ** attempt)));
    if (signal.aborted || state.activeSessionId !== sessionId) return;
    patch({ connectionError: null });
    void refresh(sessionId); // catch up on anything missed while disconnected
  }
}

/** Safety-net poll: even with reconnect handling, the status shown must
 * never depend solely on the event stream — durable backend state wins. */
const POLL_INTERVAL_MS = 10_000;
let pollTimer: ReturnType<typeof setInterval> | null = null;

export function setActiveSession(sessionId: string | null): void {
  abortController?.abort();
  abortController = null;
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  state = {
    activeSessionId: sessionId,
    session: null,
    candidates: [],
    questions: [],
    events: [],
    connectionError: null,
  };
  emit();
  if (!sessionId) return;

  void refresh(sessionId);
  abortController = new AbortController();
  void streamLoop(sessionId, abortController.signal);
  pollTimer = setInterval(() => {
    if (state.activeSessionId === sessionId) void refresh(sessionId);
  }, POLL_INTERVAL_MS);
}

export function refreshActiveSession(): void {
  if (state.activeSessionId) void refresh(state.activeSessionId);
}

export function useBridgeSession(): State {
  const [, force] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    listeners.add(force);
    return () => {
      listeners.delete(force);
    };
  }, []);
  return state;
}
