"use client";

/**
 * Tiny pub-sub for "external code wants to talk to the chat dock".
 *
 * ChatDock registers a handler on mount (using ChatKit's `sendUserMessage`
 * / `setComposerValue` returned by useChatKit). The Command Palette,
 * quick-action buttons, etc. call into here without needing to know
 * anything about the dock or ChatKit internals.
 */

import { createResponseTracker, waitForSettle } from "@/lib/live-voice";

type Handler = {
  send: (text: string) => void;
  prefill: (text: string) => void;
  focus: () => void;
  open: () => void;
  syncThread: (threadId: string | null) => Promise<void> | void;
  /** Sends a user message to the chat agent without opening the panel. */
  ask: (text: string) => Promise<void>;
  threadId: () => string | null;
};

let handler: Handler | null = null;

/** Open the dock without sending a message or replacing an unfinished draft. */
export function chatOpen(): boolean {
  if (!handler) return false;
  handler.open();
  handler.focus();
  return true;
}

export function registerChatBridge(h: Handler): () => void {
  handler = h;
  return () => {
    if (handler === h) handler = null;
  };
}

export function chatSend(text: string): boolean {
  if (!handler) return false;
  try {
    handler.open();
    handler.send(text);
    return true;
  } catch {
    return false;
  }
}

export function chatPrefill(text: string): boolean {
  if (!handler) return false;
  try {
    handler.open();
    handler.prefill(text);
    handler.focus();
    return true;
  } catch {
    return false;
  }
}

export function chatFocus(): void {
  handler?.focus();
}

export async function chatSyncThread(threadId: string | null): Promise<boolean> {
  if (!handler) return false;
  try {
    handler.open();
    await handler.syncThread(threadId);
    return true;
  } catch {
    return false;
  }
}

export function chatHasBridge(): boolean {
  return handler !== null;
}

// ChatKit response and client-tool lifecycle, so voice can wait for a whole agent turn.
const chatActivity = createResponseTracker();

export const chatWorkStarted = (): void => chatActivity.start();
export const chatWorkEnded = (): void => chatActivity.end();
export const chatWorkFailed = (error: unknown): void => chatActivity.fail(error);

/** Asks the chat agent in the open thread and resolves with that thread id once the turn has finished. */
export async function chatAsk(text: string): Promise<string | null> {
  if (!handler) throw new Error("the chat is not ready");
  const since = chatActivity.snapshot();
  await handler.ask(text);
  await waitForSettle(chatActivity, since);
  return handler.threadId();
}
