"use client";

/**
 * The composer's selected assistant, shared across surfaces. ChatKit owns
 * the picker UI (composer.models) inside ChatDock; the realtime VOICE
 * session is a separate connection that also needs to know which assistant
 * persona the user chose — this tiny module is the bridge between them, so
 * voice inherits the selection and re-steers live when it changes.
 */

import { useSyncExternalStore } from "react";

let selectedAssistantId: string | null = null;
const listeners = new Set<() => void>();

export function setSelectedAssistantId(id: string | null): void {
  if (id === selectedAssistantId) return;
  selectedAssistantId = id;
  listeners.forEach((fn) => fn());
}

export function getSelectedAssistantId(): string | null {
  return selectedAssistantId;
}

export function useSelectedAssistantId(): string | null {
  return useSyncExternalStore(
    (callback) => {
      listeners.add(callback);
      return () => listeners.delete(callback);
    },
    () => selectedAssistantId,
    () => null,
  );
}
