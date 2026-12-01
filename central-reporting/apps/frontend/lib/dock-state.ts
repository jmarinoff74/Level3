"use client";

/**
 * Shared store for the chat dock.
 *
 * The dock can be docked side-rail, floating, or fullscreen. In side mode
 * the page reserves horizontal space so the dashboard doesn't sit behind
 * the dock. When the agent opens a canvas (via update_canvas), the dock
 * widens *leftward* with chat kept as the persistent right rail and the
 * canvas/reporting pane added to its left.
 */

import { useEffect, useReducer } from "react";

export type DockMode = "side" | "floating" | "fullscreen";
export type DockState = {
  mode: DockMode;
  /** Whether the dock container is available to render chat and/or a canvas. */
  open: boolean;
  /** Hide chat while leaving an open Studio canvas visible. */
  chatCollapsed: boolean;
  /** Chat column width in px (side + split layouts). */
  width: number;
  /** Canvas pane width in px when the canvas is visible alongside chat. */
  canvasWidth: number;
};

const KEY = "takgen-dock-v4";
const LEGACY_KEY = "takgen-dock-v3";
const DEFAULT_WIDTH = 420;
const DEFAULT_CANVAS_WIDTH = 720;
export const MIN_WIDTH = 360;
export const MAX_WIDTH = 760;
export const CANVAS_MIN_WIDTH = 460;
export const CANVAS_MAX_WIDTH = 1100;

let state: DockState = {
  mode: "side",
  open: true,
  chatCollapsed: false,
  width: DEFAULT_WIDTH,
  canvasWidth: DEFAULT_CANVAS_WIDTH,
};
const listeners = new Set<() => void>();
let initialized = false;

function clamp(n: number, lo: number, hi: number, fallback: number): number {
  if (Number.isNaN(n)) return fallback;
  return Math.max(lo, Math.min(hi, Math.round(n)));
}

function init(): void {
  if (initialized || typeof window === "undefined") return;
  initialized = true;
  try {
    const raw =
      window.localStorage.getItem(KEY) ?? window.localStorage.getItem(LEGACY_KEY);
    if (raw) {
      const p = JSON.parse(raw) as Partial<DockState>;
      state = {
        mode: p.mode === "floating" || p.mode === "fullscreen" ? p.mode : "side",
        open: p.open !== false,
        chatCollapsed: p.chatCollapsed === true,
        width: clamp(typeof p.width === "number" ? p.width : DEFAULT_WIDTH, MIN_WIDTH, MAX_WIDTH, DEFAULT_WIDTH),
        canvasWidth: clamp(
          typeof p.canvasWidth === "number" ? p.canvasWidth : DEFAULT_CANVAS_WIDTH,
          CANVAS_MIN_WIDTH,
          CANVAS_MAX_WIDTH,
          DEFAULT_CANVAS_WIDTH,
        ),
      };
    }
  } catch {
    /* ignore */
  }
}

export function getDockState(): DockState {
  return state;
}

export function setDockState(patch: Partial<DockState>): void {
  state = {
    ...state,
    ...patch,
    width: patch.width !== undefined ? clamp(patch.width, MIN_WIDTH, MAX_WIDTH, state.width) : state.width,
    canvasWidth:
      patch.canvasWidth !== undefined
        ? clamp(patch.canvasWidth, CANVAS_MIN_WIDTH, CANVAS_MAX_WIDTH, state.canvasWidth)
        : state.canvasWidth,
  };
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(KEY, JSON.stringify(state));
    } catch {
      /* ignore */
    }
  }
  listeners.forEach((fn) => fn());
}

export function useDockState(): readonly [DockState, (patch: Partial<DockState>) => void] {
  const [, force] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    init();
    listeners.add(force);
    force();
    return () => {
      listeners.delete(force);
    };
  }, []);
  return [state, setDockState] as const;
}

/** True when the chat column occupies horizontal space. */
export function dockReservesSpace(s: DockState): boolean {
  return s.mode === "side" && s.open && !s.chatCollapsed;
}

/** Total horizontal space the dock currently reserves on the right side of
 *  the viewport (visible chat + optional canvas). Returns 0 in floating/fullscreen
 *  or when the dock is closed. */
export function dockReservedWidth(s: DockState, canvasVisible: boolean): number {
  if (s.mode !== "side" || !s.open) return 0;
  return (s.chatCollapsed ? 0 : s.width) + (canvasVisible ? s.canvasWidth : 0);
}
