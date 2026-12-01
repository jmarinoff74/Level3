"use client";

/**
 * Studio canvas state — backend-driven widget tree.
 *
 * The agent ships a JSON widget tree (`{type: "Card", children: [...]}`)
 * that the WidgetRenderer walks. The frontend doesn't know what
 * "trend" or "heatmap" mean — that vocabulary lives entirely on the
 * backend. See `chat_backend/canvas_builder.py` for the wire contract.
 *
 * Durable saved canvases persist source sections plus a small
 * `reportParams` dict (from/till date + enterprise filters) — the widget
 * tree itself is always rebuilt live from current data; reopening a canvas
 * just re-applies the same report params rather than reopening a frozen
 * snapshot (there is no snapshot).
 */

import { useEffect, useReducer } from "react";

import type { ReportParams } from "@/lib/api";
import type { WidgetNode } from "@/components/WidgetRenderer";

export type CanvasVerbosity = "brief" | "standard" | "detailed";

export type StudioState = {
  open: boolean;
  title: string | null;
  canvasId: string | null;
  reportParams: ReportParams;
  verbosity: CanvasVerbosity;
  /** Widget tree (typically a Card with children). null when empty. */
  widget: WidgetNode | null;
  /** Increments on every backend update so the renderer remounts. */
  rev: number;
};

const VERBOSITY_KEY = "takgen-canvas-verbosity";

function readVerbosity(): CanvasVerbosity {
  if (typeof window === "undefined") return "standard";
  try {
    const value = window.localStorage.getItem(VERBOSITY_KEY);
    return value === "brief" || value === "detailed" || value === "standard"
      ? value
      : "standard";
  } catch {
    return "standard";
  }
}

let state: StudioState = {
  open: false,
  title: null,
  canvasId: null,
  reportParams: {},
  verbosity: "standard",
  widget: null,
  rev: 0,
};
const listeners = new Set<() => void>();

function notify(): void { listeners.forEach((fn) => fn()); }

export function getStudio(): StudioState { return state; }

/** Replace the canvas widget tree wholesale and open the pane. Called by
 *  the client-side handler for the `update_canvas` agent tool. */
export function updateCanvas(opts: {
  title?: string | null;
  widget: WidgetNode;
  canvasId?: string | null;
  reportParams?: ReportParams;
}): void {
  state = {
    open: true,
    title: opts.title ?? null,
    canvasId: opts.canvasId ?? null,
    reportParams: opts.reportParams ?? state.reportParams,
    verbosity: state.verbosity,
    widget: opts.widget ?? null,
    rev: state.rev + 1,
  };
  notify();
}

/** Append children from another root onto the existing canvas. Both the
 *  current root and the incoming root are expected to be Cards (the
 *  backend's `build_canvas` always returns one); we just concatenate
 *  their `children`. */
export function appendCanvas(widget: WidgetNode, canvasId?: string | null): void {
  const incomingChildren =
    widget && widget.type === "Card" ? widget.children ?? [] : [widget];
  let nextWidget: WidgetNode;
  if (state.widget && state.widget.type === "Card") {
    nextWidget = {
      type: "Card",
      children: [...(state.widget.children ?? []), ...incomingChildren],
    };
  } else if (state.widget) {
    nextWidget = { type: "Card", children: [state.widget, ...incomingChildren] };
  } else {
    nextWidget = { type: "Card", children: incomingChildren };
  }
  state = { ...state, open: true, canvasId: canvasId ?? state.canvasId, widget: nextWidget, rev: state.rev + 1 };
  notify();
}

export function setCanvasId(canvasId: string | null): void {
  state = { ...state, canvasId };
  notify();
}

export function closeCanvas(): void {
  state = { ...state, open: false };
  notify();
}

export function toggleCanvas(): void {
  if (!state.widget) return;
  state = { ...state, open: !state.open };
  notify();
}

export function setCanvasVerbosity(verbosity: CanvasVerbosity): void {
  state = { ...state, verbosity };
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(VERBOSITY_KEY, verbosity);
    } catch {
      // Ignore storage errors; the visible state still updates for this session.
    }
  }
  notify();
}

export function clearCanvas(): void {
  state = {
    open: false,
    title: null,
    canvasId: null,
    reportParams: {},
    verbosity: state.verbosity,
    widget: null,
    rev: state.rev + 1,
  };
  notify();
}

export function useStudio(): StudioState {
  const [, force] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    listeners.add(force);
    const stored = readVerbosity();
    if (stored !== state.verbosity) {
      state = { ...state, verbosity: stored };
      notify();
    }
    return () => { listeners.delete(force); };
  }, []);
  return state;
}
