"use client";

import { useSyncExternalStore } from "react";
import { getCanvasWorkspace } from "./canvas-workspace";
import { appRoute } from "./route-path";

/** A visible reference attached to the user's next question, never a sent prompt. */
export type ChatContext = {
  id: string; domain: string; title: string; subtitle: string;
  source: Record<string, unknown>; data?: Record<string, unknown>;
};
let context: ChatContext | null = null;
const listeners = new Set<() => void>();
export const getChatContext = () => context;
export function setChatContext(value: ChatContext | null): void {
  context = value;
  listeners.forEach(listener => listener());
}
export function quotedChatContext(model?: string | null): string | null {
  const reference = context?.domain === model ? context : null;
  const active = typeof window === "undefined" ? null : getCanvasWorkspace(appRoute(window.location.pathname));
  const workspace = active && active.domain === model ? active : null;
  const inspected = workspace?.inspect();
  const canvas = workspace ? { canvasId: workspace.canvasId, domain: workspace.domain,
    title: inspected?.title, selectedId: inspected?.selectedId } : null;
  if (!reference && !canvas) return null;
  return [reference ? `${reference.title} · ${reference.subtitle}\nSelected reference context:\n${JSON.stringify({ source: reference.source, data: reference.data })}` : null,
    canvas ? `Current editable canvas (live browser state; inspect again before editing):\n${JSON.stringify(canvas)}` : null,
  ].filter(Boolean).join("\n\n");
}
export function useChatContext(): ChatContext | null {
  return useSyncExternalStore(listener => { listeners.add(listener); return () => listeners.delete(listener); }, getChatContext, () => null);
}
