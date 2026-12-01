"use client";

/**
 * Live activity store — subscribed by the AgentActivity panel.
 *
 * Reads server-sent events from /api/activity/stream (MCP tool calls,
 * vector-store searches, agent messages) and also accepts client-side
 * pushes from agent-tools.ts when the agent invokes a browser tool.
 *
 * Pure module-level state + listener set, same shape as dock-state.
 */

import { useEffect, useReducer } from "react";
import { authFetch } from "@/lib/auth";

export type ActivityKind =
  | "user_message"
  | "agent_message"
  | "agent_thinking"
  | "tool_call"
  | "tool_result"
  | "mcp_call"
  | "mcp_result"
  | "rag_query"
  | "rag_result"
  | "client_tool"
  | "info"
  | "byop_progress";

export type ActivityEvent = {
  id: string;
  kind: ActivityKind;
  ts: number;             // seconds since epoch (matches backend)
  name?: string;
  call_id?: string;
  arguments?: unknown;
  result?: unknown;
  text?: string;
  thread_id?: string | null;
  dashboard_id?: string | null;
  status?: string | null;
  duration_ms?: number;
};

const MAX = 80;

let events: ActivityEvent[] = [];
let listeners = new Set<() => void>();
let connected = false;
let abortController: AbortController | null = null;

function emit(): void {
  listeners.forEach((fn) => fn());
}

function push(ev: ActivityEvent): void {
  // De-dupe by id (SSE replays the backlog on reconnect).
  if (events.some((e) => e.id === ev.id)) return;
  events = [ev, ...events].slice(0, MAX);
  emit();
}

function connect(): void {
  if (connected || typeof window === "undefined") return;
  connected = true;
  abortController = new AbortController();
  void connectAuthenticatedStream(abortController.signal).catch((error: unknown) => {
    if (error instanceof DOMException && error.name === "AbortError") return;
    console.warn("[activity] failed to open authenticated stream", error);
    connected = false;
  });
}

/** EventSource cannot attach an Authorization header. Keep this SSE stream
 * behind the same MSAL bearer-token path as the rest of the browser API. */
async function connectAuthenticatedStream(signal: AbortSignal): Promise<void> {
  const response = await authFetch("/api/activity/stream", {
    headers: { Accept: "text/event-stream" },
    signal,
  });
  if (!response.ok || !response.body) throw new Error(`activity stream → ${response.status}`);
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
        const parsed = JSON.parse(data.slice(5).trim()) as ActivityEvent;
        if (parsed?.id) push(parsed);
      } catch {
        /* ignore malformed server event */
      }
    }
  }
}

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

export function pushClientActivity(ev: Omit<ActivityEvent, "id" | "ts" | "kind"> & {
  kind?: ActivityKind;
}): void {
  const event: ActivityEvent = {
    id: "c_" + Math.random().toString(36).slice(2, 12),
    ts: Date.now() / 1000,
    kind: ev.kind ?? "client_tool",
    ...ev,
  };
  push(event);
  // Mirror up to the backend so other tabs / observers see it too.
  void authFetch("/api/activity/push", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(event),
  }).catch(() => {
    /* fire-and-forget */
  });
}

export function clearActivity(): void {
  events = [];
  emit();
}

export function getActivity(): ActivityEvent[] {
  return events;
}

/** Ensure the backend activity SSE stream is connected without subscribing
 * to re-renders — for consumers that poll getActivity() on their own timer. */
export function ensureActivityStream(): void {
  connect();
}

export function useActivity(): ActivityEvent[] {
  const [, force] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    connect();
    listeners.add(force);
    force();
    return () => {
      listeners.delete(force);
    };
  }, []);
  return events;
}

// Convenience: a small derived stat for header badges.
export function useActivityStats() {
  const all = useActivity();
  const lastMin = Date.now() / 1000 - 60;
  const recent = all.filter((e) => e.ts > lastMin);
  return {
    total: all.length,
    recent: recent.length,
    mcpCalls: all.filter((e) => e.kind === "mcp_call" || e.kind === "mcp_result").length,
    ragQueries: all.filter((e) => e.kind === "rag_query" || e.kind === "rag_result").length,
    lastEvent: all[0],
  };
}
