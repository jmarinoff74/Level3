"use client";

/**
 * Shared voice-session store. Subscribed by VoiceButton (in the header)
 * and VoiceOverlay (the Siri-style fullscreen modal). Module-level state
 * + listener set, same pattern as dock-state / sandbox-store.
 *
 * State machine (rough):
 *   idle ─start()─► connecting ─session.started─► listening
 *   listening ─input transcript─► user-speaking ─delegation─► thinking
 *   thinking ─output transcript─► responding ─quiet─► listening
 */

import { useSyncExternalStore } from "react";

export type VoiceStatus =
  | "idle"
  | "connecting"
  | "listening"
  | "user-speaking"
  | "thinking"
  | "responding";

export type VoiceTurn = {
  id: string;
  startedAt: number;
  user: string;
  assistant: string;
};

export type VoiceState = {
  status: VoiceStatus;
  level: number;             // mic RMS, 0..1
  muted: boolean;            // whether the local mic track is disabled
  userPartial: string;       // user's currently-being-spoken question
  assistantPartial: string;  // agent's currently-being-spoken reply
  turns: VoiceTurn[];        // all completed turns this session
  threadId: string | null;   // active ChatKit thread (so we can sync)
  error: string | null;
};

const INITIAL: VoiceState = {
  status: "idle",
  level: 0,
  muted: false,
  userPartial: "",
  assistantPartial: "",
  turns: [],
  threadId: null,
  error: null,
};

let state: VoiceState = { ...INITIAL };
const listeners = new Set<() => void>();

// A render may unsubscribe/re-subscribe. A live Set iteration would also visit
// those newly added listeners and can turn a single mic update into a loop.
function emit() { [...listeners].forEach((fn) => fn()); }
function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function getVoiceState(): VoiceState { return state; }

export function setVoiceState(patch: Partial<VoiceState>): void {
  if (!(Object.keys(patch) as (keyof VoiceState)[]).some(key => !Object.is(state[key], patch[key]))) return;
  state = { ...state, ...patch };
  emit();
}

export function resetVoice(): void {
  setVoiceState({ ...INITIAL, threadId: state.threadId });
}

export function setThreadId(id: string | null): void {
  setVoiceState({ threadId: id });
}

// ---------------------------------------------------------------------------
// Transcript stream helpers
// ---------------------------------------------------------------------------

export function appendUserPartial(t: string, replace = false): void {
  setVoiceState({
    status: "user-speaking",
    userPartial: replace ? t : state.userPartial + t,
  });
}

export function appendAssistantPartial(delta: string): void {
  setVoiceState({
    status: "responding",
    assistantPartial: state.assistantPartial + delta,
  });
}

export function finalizeTurn(): VoiceTurn | null {
  const userText = state.userPartial.trim();
  const assistantText = state.assistantPartial.trim();
  if (!userText && !assistantText) return null;
  const turn: VoiceTurn = {
    id: "vt_" + Math.random().toString(36).slice(2, 10),
    startedAt: Date.now(),
    user: userText,
    assistant: assistantText,
  };
  setVoiceState({
    status: "listening",
    userPartial: "",
    assistantPartial: "",
    turns: [...state.turns, turn],
  });
  return turn;
}

// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Bridge — the VoiceButton owns the WebRTC peer connection; the VoiceOverlay
// wants to "End" it without unmounting the button. The button registers
// its stop callback here on mount.
// ---------------------------------------------------------------------------

let startHandler: (() => void) | null = null;
let stopHandler: (() => void) | null = null;
let muteHandler: ((muted: boolean) => void) | null = null;

export function registerVoiceStart(fn: () => void): () => void {
  startHandler = fn;
  return () => { if (startHandler === fn) startHandler = null; };
}

export function registerVoiceStop(fn: () => void): () => void {
  stopHandler = fn;
  return () => { if (stopHandler === fn) stopHandler = null; };
}

export function registerVoiceMute(fn: (muted: boolean) => void): () => void {
  muteHandler = fn;
  return () => { if (muteHandler === fn) muteHandler = null; };
}

export function startVoice(): void {
  startHandler?.();
}

export function stopVoice(): void {
  if (stopHandler) stopHandler();
  else resetVoice();
}

export function setVoiceMuted(muted: boolean): void {
  if (muteHandler) muteHandler(muted);
  else setVoiceState({ muted, level: muted ? 0 : state.level });
}

export function toggleVoiceMute(): void {
  setVoiceMuted(!state.muted);
}

export function useVoiceState(): VoiceState {
  return useSyncExternalStore(subscribe, getVoiceState, () => INITIAL);
}

const getVoiceStatus = () => state.status;
/** Pages and chat controls need session transitions, not every mic animation frame. */
export function useVoiceStatus(): VoiceStatus {
  return useSyncExternalStore(subscribe, getVoiceStatus, () => INITIAL.status);
}
