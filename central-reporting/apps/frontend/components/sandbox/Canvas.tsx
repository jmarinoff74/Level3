"use client";

/**
 * Free-form grid canvas — Power BI-style.
 *
 * Widgets live at absolute positions defined by `pos: { x, y, w, h }` in
 * grid cells. Pointer-down on the widget body drags it; pointer-down on
 * a corner handle resizes it. Everything snaps to the grid.
 *
 * The canvas height auto-grows to fit the lowest widget.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  COLS,
  GAP_PX,
  MIN_H,
  MIN_W,
  ROW_PX,
  moveWidgetTo,
  nearestOpenSlot,
  resizeWidget,
  type GlobalFilters,
  type Widget,
} from "@/lib/sandbox-store";
import { selectWidget, useSelected } from "@/lib/selection-state";
import { WidgetRenderer } from "./WidgetRenderer";

type Props = Readonly<{
  widgets: Widget[];
  filters: GlobalFilters;
  editable?: boolean;
  /** Grid rows the caller already subtracted from every widget's ``pos.y`` so a
   * report page starts at the top. Added back before any write, so stored
   * positions stay in the dashboard's own coordinates. */
  yOffset?: number;
}>;

export function Canvas({ widgets, filters, editable = true, yOffset = 0 }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const dragRef = useRef<DragSession | null>(null);
  const [cellW, setCellW] = useState(80);
  const [dragView, setDragView] = useState<DragView | null>(null);
  const [mounted, setMounted] = useState(false);
  const selected = useSelected();
  const widgetsRef = useRef(widgets);

  useEffect(() => { setMounted(true); }, []);

  useEffect(() => {
    widgetsRef.current = widgets;
  }, [widgets]);

  useEffect(() => {
    if (!ref.current) return;
    const measure = () => {
      const w = (ref.current?.clientWidth ?? 0);
      const avail = w - GAP_PX * (COLS + 1);
      setCellW(Math.max(40, Math.floor(avail / COLS)));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const onMove = (e: PointerEvent) => {
      const session = dragRef.current;
      if (!session || !editable) return;
      e.preventDefault();
      const preferred = nextDragPos(session, e.clientX, e.clientY, cellW);
      const next = session.mode === "move"
        ? nearestOpenSlot(
            widgetsRef.current.filter((widget) => widget.id !== session.id),
            preferred,
          )
        : preferred;
      const nextSession = { ...session, current: next };
      dragRef.current = nextSession;
      if (session.mode === "move") {
        applyMovePreview(nextSession, cellW);
      } else {
        setDragView(toDragView(nextSession));
      }
    };
    const onUp = () => {
      const session = dragRef.current;
      if (session) {
        const finalPos = session.current ?? session.original;
        const storedPos = { ...finalPos, y: finalPos.y + yOffset };
        if (session.mode === "move") {
          applyMoveFinal(session, cellW);
          moveWidgetTo(session.id, storedPos);
          resetMovePreview(session);
        } else {
          resizeWidget(session.id, storedPos);
        }
      }
      dragRef.current = null;
      setDragView(null);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
  }, [cellW, editable, yOffset]);

  const onWidgetDown = useCallback(
    (e: React.PointerEvent, w: Widget, mode: DragMode) => {
      if (!editable || e.button !== 0) return;
      const target = e.target as HTMLElement;
      if (target.closest("button, input, select, textarea, [data-no-drag]")) return;
      if (mode === "move" && target.closest("[data-resize-handle]")) return;
      e.preventDefault();
      e.currentTarget.setPointerCapture?.(e.pointerId);
      selectWidget(w.id);
      const session = {
        id: w.id,
        mode,
        startX: e.clientX,
        startY: e.clientY,
        original: { ...w.pos },
        current: { ...w.pos },
        element: mode === "move" ? (e.currentTarget as HTMLDivElement) : undefined,
      };
      dragRef.current = session;
      if (mode === "move") prepareMovePreview(session);
      setDragView(toDragView(session));
    },
    [editable],
  );

  const totalRows = Math.max(
    8,
    ...widgets.map((w) => {
      const active = dragView?.id === w.id ? (dragView.current ?? dragView.original) : w.pos;
      return active.y + active.h;
    }),
  );
  const canvasHeight = totalRows * ROW_PX + (totalRows + 1) * GAP_PX;

  return (
    <div
      ref={ref}
      data-dashboard-canvas
      onClick={(e) => {
        if (editable && e.target === e.currentTarget) selectWidget(null);
      }}
      className="relative w-full overflow-hidden"
      style={{
        height: canvasHeight,
        backgroundImage: `
          linear-gradient(to right, rgba(245,240,232,0.04) 1px, transparent 1px),
          linear-gradient(to bottom, rgba(245,240,232,0.04) 1px, transparent 1px)
        `,
        backgroundSize: `${cellW + GAP_PX}px ${ROW_PX + GAP_PX}px`,
        backgroundPosition: `${GAP_PX / 2}px ${GAP_PX / 2}px`,
        borderRadius: "var(--r-lg)",
        border: "1px solid var(--line)",
      }}
    >
      {widgets.map((w) => {
        const displayPos = dragView?.id === w.id ? (dragView.current ?? dragView.original) : w.pos;
        const left = displayPos.x * (cellW + GAP_PX) + GAP_PX;
        const top  = displayPos.y * (ROW_PX + GAP_PX) + GAP_PX;
        const width  = displayPos.w * cellW + (displayPos.w - 1) * GAP_PX;
        const height = displayPos.h * ROW_PX + (displayPos.h - 1) * GAP_PX;
        const isSelected = selected === w.id;
        const isDragging = dragView?.id === w.id;
        return (
          <div
            key={w.id}
            data-dashboard-widget-id={w.id}
            onPointerDownCapture={(e) => onWidgetDown(e, w, "move")}
            className="absolute"
            style={{
              left, top, width, height,
              transition: (!mounted || isDragging) ? "none" : "left 200ms cubic-bezier(.16,1,.3,1), top 200ms cubic-bezier(.16,1,.3,1), width 200ms ease, height 200ms ease",
              cursor: editable ? (dragView?.id === w.id && dragView.mode === "move" ? "grabbing" : "grab") : "default",
              outline: isSelected ? "2px solid var(--mint)" : undefined,
              outlineOffset: isSelected ? "1px" : undefined,
              borderRadius: "var(--r-lg)",
              zIndex: isDragging ? 90 : isSelected ? 80 : 1,
            }}
          >
            <div className="h-full w-full overflow-hidden rounded-[var(--r-lg)]">
              <WidgetRenderer widget={w} filters={filters} editable={editable} />
            </div>
            {editable && <ResizeHandle edge="e"  onPointerDown={(e) => onWidgetDown(e, w, "resize-e")}  visible={isSelected || isDragging} />}
            {editable && <ResizeHandle edge="s"  onPointerDown={(e) => onWidgetDown(e, w, "resize-s")}  visible={isSelected || isDragging} />}
            {editable && <ResizeHandle edge="se" onPointerDown={(e) => onWidgetDown(e, w, "resize-se")} visible={isSelected || isDragging} />}
          </div>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------

type DragMode = "move" | "resize-e" | "resize-s" | "resize-se";
type DragSession = {
  id: string;
  mode: DragMode;
  startX: number;
  startY: number;
  original: { x: number; y: number; w: number; h: number };
  current?: { x: number; y: number; w: number; h: number };
  element?: HTMLDivElement;
};
type DragView = Omit<DragSession, "element">;

function toDragView({ element: _element, ...session }: DragSession): DragView {
  return session;
}

function nextDragPos(session: DragSession, clientX: number, clientY: number, cellW: number) {
  const dxCells = pxToCells(clientX - session.startX, cellW);
  const dyCells = pxToRows(clientY - session.startY);
  const next = { ...session.original };
  if (session.mode === "move") {
    next.x = session.original.x + dxCells;
    next.y = session.original.y + dyCells;
  } else if (session.mode === "resize-se") {
    next.w = session.original.w + dxCells;
    next.h = session.original.h + dyCells;
  } else if (session.mode === "resize-e") {
    next.w = session.original.w + dxCells;
  } else if (session.mode === "resize-s") {
    next.h = session.original.h + dyCells;
  }
  next.x = clamp(next.x, 0, COLS - 1);
  next.y = Math.max(0, next.y);
  next.w = clamp(next.w, MIN_W, COLS);
  next.h = Math.max(MIN_H, next.h);
  if (next.x + next.w > COLS) next.x = COLS - next.w;
  return next;
}

function pxToCells(px: number, cellW: number): number { return Math.round(px / (cellW + GAP_PX)); }
function pxToRows(px: number): number { return Math.round(px / (ROW_PX + GAP_PX)); }
function clamp(n: number, lo: number, hi: number): number { return Math.max(lo, Math.min(hi, n)); }

function prepareMovePreview(session: DragSession): void {
  if (!session.element) return;
  session.element.style.willChange = "transform";
  session.element.style.transition = "none";
}

function applyMovePreview(session: DragSession, cellW: number): void {
  if (!session.element) return;
  const current = session.current ?? session.original;
  const dx = (current.x - session.original.x) * (cellW + GAP_PX);
  const dy = (current.y - session.original.y) * (ROW_PX + GAP_PX);
  session.element.style.transform = `translate3d(${dx}px, ${dy}px, 0)`;
}

function applyMoveFinal(session: DragSession, cellW: number): void {
  if (!session.element) return;
  const current = session.current ?? session.original;
  const left = current.x * (cellW + GAP_PX) + GAP_PX;
  const top = current.y * (ROW_PX + GAP_PX) + GAP_PX;
  session.element.style.left = `${left}px`;
  session.element.style.top = `${top}px`;
}

function resetMovePreview(session: DragSession): void {
  if (!session.element) return;
  session.element.style.transform = "";
  session.element.style.willChange = "";
}

function ResizeHandle({
  edge, onPointerDown, visible,
}: Readonly<{
  edge: "e" | "s" | "se";
  onPointerDown: (e: React.PointerEvent) => void;
  visible: boolean;
}>) {
  const opacity = visible ? 1 : 0;
  const common: React.CSSProperties = {
    position: "absolute", zIndex: 6, opacity, transition: "opacity 120ms ease",
  };
  let style: React.CSSProperties;
  if (edge === "se") {
    style = { ...common, right: -4, bottom: -4, width: 12, height: 12, cursor: "nwse-resize",
              background: "var(--mint)", borderRadius: 4, boxShadow: "0 0 0 1px var(--ink-soft)" };
  } else if (edge === "e") {
    style = { ...common, right: -3, top: 12, bottom: 12, width: 6, cursor: "ew-resize",
              background: "linear-gradient(to right, transparent, rgba(122,243,208,0.55))", borderRadius: 3 };
  } else {
    style = { ...common, left: 12, right: 12, bottom: -3, height: 6, cursor: "ns-resize",
              background: "linear-gradient(to bottom, transparent, rgba(122,243,208,0.55))", borderRadius: 3 };
  }
  return <div data-resize-handle onPointerDown={onPointerDown} style={style} aria-label={`Resize ${edge}`} />;
}
