"use client";

import { useEffect, useRef, useState, type PointerEvent } from "react";
import useSWR from "swr";
import { Copy, GripVertical, LayoutGrid, Maximize2, Plus, Settings2, Sparkles, Trash2 } from "lucide-react";
import { WidgetRenderer, type WidgetNode } from "@/components/WidgetRenderer";
import { renderCanvasSection, type ReportParams } from "@/lib/api";
import { CANVAS_ROW, placeCanvasWidget, type CanvasWidget, type WidgetEdit, type WidgetLayout } from "@/lib/canvas-workspace";
import { chatOpen } from "@/lib/chat-bridge";
import { setChatContext } from "@/lib/chat-context";
import { useTheme } from "@/lib/theme-state";
import { QC_DOMAIN, qcCanvasPresentation } from "./qc-model";
import { QC_EXPLORATIONS } from "./qc-explorations";
import { timedQcRequest } from "./qc-timings";
import styles from "./QcWorkspace.module.css";

type Point = { clientX: number; clientY: number };
type Gesture = { id: string; mode: "move" | "resize"; left: number; top: number; gridLeft: number; gridTop: number; cell: number; point: Point; initial: WidgetLayout };
export function QcCanvas({ canvasId, widgets, reportParams, selectedId, onSelect, onEdit, saving, saveFailed }: Readonly<{
  canvasId: string;
  widgets: CanvasWidget[]; reportParams: ReportParams; selectedId: string | null;
  onSelect: (id: string | null) => void; onEdit: (edits: WidgetEdit[]) => void; saving: boolean; saveFailed: boolean;
}>) {
  const grid = useRef<HTMLDivElement>(null);
  const gesture = useRef<Gesture | null>(null);
  const frame = useRef<number | null>(null);
  const [preview, setPreview] = useState<{ id: string; pos: WidgetLayout } | null>(null);
  const [adding, setAdding] = useState(false);
  const [properties, setProperties] = useState(false);
  const selected = widgets.find(w => w.workspace.id === selectedId);
  const position = (event: Point) => {
    const g = gesture.current;
    if (!g) return null;
    const rect = grid.current?.getBoundingClientRect();
    const dx = Math.round((event.clientX - g.left - ((rect?.left ?? g.gridLeft) - g.gridLeft)) / g.cell);
    const dy = Math.round((event.clientY - g.top - ((rect?.top ?? g.gridTop) - g.gridTop)) / (CANVAS_ROW + 12));
    return g.mode === "move" ? { ...g.initial, x: Math.max(0, Math.min(12 - g.initial.w, g.initial.x + dx)), y: Math.max(0, g.initial.y + dy) }
      : { ...g.initial, w: Math.max(3, Math.min(12 - g.initial.x, g.initial.w + dx)), h: Math.max(3, Math.min(16, g.initial.h + dy)) };
  };
  const stopFrame = () => { if (frame.current !== null) cancelAnimationFrame(frame.current); frame.current = null; };
  useEffect(() => () => { if (frame.current !== null) cancelAnimationFrame(frame.current); }, []);
  useEffect(() => { if (!saving && !gesture.current) setPreview(null); }, [saving, widgets]);
  const start = (event: PointerEvent<HTMLElement>, widget: CanvasWidget, mode: Gesture["mode"]) => {
    if (saving || event.button !== 0 || !grid.current) return;
    event.preventDefault(); onSelect(widget.workspace.id);
    event.currentTarget.setPointerCapture(event.pointerId);
    const rect = grid.current.getBoundingClientRect();
    gesture.current = { id: widget.workspace.id, mode, left: event.clientX, top: event.clientY, gridLeft: rect.left, gridTop: rect.top,
      cell: (grid.current.clientWidth + 12) / 12, point: { clientX: event.clientX, clientY: event.clientY }, initial: widget.workspace };
    // Keep tracking when the pointer is held near an edge, even without a new move event.
    if (typeof window !== "undefined") {
      stopFrame();
      const tick = () => {
        const g = gesture.current;
        if (!g || !grid.current) return;
        const edge = (value: number, low: number, high: number) => value < low + 56 ? -Math.min(18, (low + 56 - value) / 3)
          : value > high - 56 ? Math.min(18, (value - high + 56) / 3) : 0;
        window.scrollBy(0, edge(g.point.clientY, 0, window.innerHeight));
        const scroller = grid.current.parentElement;
        if (scroller) {
          const bounds = scroller.getBoundingClientRect();
          scroller.scrollBy(edge(g.point.clientX, Math.max(0, bounds.left), Math.min(window.innerWidth, bounds.right)), 0);
        }
        const pos = position(g.point);
        if (pos) setPreview({ id: g.id, pos });
        frame.current = requestAnimationFrame(tick);
      };
      frame.current = requestAnimationFrame(tick);
    }
  };
  const move = (event: PointerEvent<HTMLElement>) => {
    if (gesture.current) gesture.current.point = { clientX: event.clientX, clientY: event.clientY };
    const pos = position(event); if (pos && gesture.current) setPreview({ id: gesture.current.id, pos });
  };
  const finish = (event: PointerEvent<HTMLElement>) => {
    const g = gesture.current, pos = position(event);
    gesture.current = null; stopFrame();
    if (g && pos && ["x", "y", "w", "h"].some(k => pos[k as keyof WidgetLayout] !== g.initial[k as keyof WidgetLayout])) {
      setPreview({ id: g.id, pos });
      onEdit([{ action: "update", id: g.id, layout: pos }]);
    } else setPreview(null);
  };
  const cancel = () => { gesture.current = null; stopFrame(); setPreview(null); };
  const visibleWidgets = preview ? placeCanvasWidget(widgets, preview.id, preview.pos) : widgets;
  return <>
    <div className={styles.playgroundTools}>
      <div className={styles.cardActions}><button className={`${styles.button} ${styles.primary}`} onClick={() => setAdding(!adding)} disabled={saving}><Plus size={16} />Add widget</button><button className={styles.button} disabled={saving || !widgets.length} title="Close gaps while keeping widget sizes and data" onClick={() => onEdit([{ action: "arrange" }])}><LayoutGrid size={16} />Auto-arrange</button><span className={styles.hint}>{widgets.length} widgets · Drag to arrange · Resize from the corner</span></div>
      <span role="status" className={styles.hint}>{saving ? "Saving changes…" : saveFailed ? "Last change wasn’t saved" : "All changes saved"}</span>
    </div>
    {adding && <section className={styles.widgetPicker} aria-label="Add a widget"><h2>Start with a visualization</h2><p>Or ask AI for any chart from the QC datasets.</p><div className={styles.cardActions}>{QC_EXPLORATIONS.map(e => <button className={styles.button} key={e.id} onClick={() => { onEdit([{ action: "add", section: e.sections.find(s => s.kind === "dataChart") }]); setAdding(false); }}>{e.title}</button>)}<button className={styles.button} onClick={() => { onEdit([{ action: "add", section: { kind: "note", title: "Note", markdown: "Add your investigation context here." }, layout: { w: 6, h: 3 } }]); setAdding(false); }}>Text note</button></div></section>}
    {selected && properties && <section className={styles.widgetProperties} aria-label="Widget properties" key={selectedId}>
      <label>Title<input aria-label="Widget title" defaultValue={String(selected.title ?? "")} onBlur={e => { if (e.target.value !== selected.title) onEdit([{ action: "update", id: selectedId!, section: { title: e.target.value } }]); }} /></label>
      {selected.kind === "dataChart" && selected.chartType !== "heatmap" && <label>Chart<select aria-label="Chart type" value={String(selected.chartType ?? "line")} onChange={e => onEdit([{ action: "update", id: selectedId!, section: { chartType: e.target.value } }])}>{["line", "column", "bar", "area"].map(type => <option key={type}>{type}</option>)}</select></label>}
      <label>Width<select aria-label="Widget width" value={selected.workspace.w} onChange={e => onEdit([{ action: "update", id: selectedId!, layout: { w: Number(e.target.value), x: Math.min(selected.workspace.x, 12 - Number(e.target.value)) } }])}>{[3, 4, 6, 8, 9, 12].map(w => <option value={w} key={w}>{w} / 12</option>)}</select></label>
      <label>Height<select aria-label="Widget height" value={selected.workspace.h} onChange={e => onEdit([{ action: "update", id: selectedId!, layout: { h: Number(e.target.value) } }])}>{Array.from({ length: 14 }, (_, i) => i + 3).map(h => <option key={h}>{h}</option>)}</select></label>
      {selected.kind === "note" && <label className={styles.noteEditor}>Text<textarea aria-label="Note text" defaultValue={String(selected.markdown ?? "")} onBlur={e => { if (e.target.value !== selected.markdown) onEdit([{ action: "update", id: selectedId!, section: { markdown: e.target.value } }]); }} /></label>}
    </section>}
    {!widgets.length && <div className={styles.playgroundEmpty}><Plus size={28} /><h2>Your canvas, your questions</h2><p>Add a widget, ask AI, or start voice mode. Each chart can be moved, resized and edited independently.</p></div>}
    <div className={styles.playgroundScroll}><div ref={grid} className={styles.playgroundGrid} style={preview ? { minHeight: Math.max(...widgets.map(w => w.workspace.y + w.workspace.h), 0) * (CANVAS_ROW + 12) - 12 } : undefined}>
      {visibleWidgets.map(widget => {
        const id = widget.workspace.id, pos = widget.workspace;
        const title = String(widget.title || (widget.kind === "note" ? "Note" : "Untitled widget"));
        return <section key={id} aria-label={title} data-selected={selectedId === id} className={styles.playgroundWidget} style={{ gridColumn: `${pos.x + 1} / span ${pos.w}`, gridRow: `${pos.y + 1} / span ${pos.h}`, zIndex: preview?.id === id ? 2 : undefined }} onClick={() => onSelect(id)}>
          <header className={styles.dragHeader} onPointerDown={e => { if (!(e.target as HTMLElement).closest("button")) start(e, widget, "move"); }} onPointerMove={move} onPointerUp={finish} onPointerCancel={cancel}>
            <button className={styles.dragWidget} aria-label={`Move ${title}`} title="Drag the header to move. Arrow keys also move the widget." onPointerDown={e => start(e, widget, "move")} onKeyDown={e => {
            if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
            e.preventDefault(); onEdit([{ action: "update", id, layout: { x: Math.max(0, Math.min(12 - pos.w, pos.x + (e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0))), y: Math.max(0, pos.y + (e.key === "ArrowUp" ? -1 : e.key === "ArrowDown" ? 1 : 0)) } }]);
          }}><GripVertical size={16} /></button><strong>{title}</strong><div className={styles.widgetActions}>
            <button aria-label={`Ask AI about ${title}`} title="Ask AI" onClick={() => { onSelect(id); setChatContext({ id, domain: QC_DOMAIN, title, subtitle: "Spaces widget", source: { domain: QC_DOMAIN, canvasId, widgetId: id, section: widget, reportParams } }); chatOpen(); }}><Sparkles size={15} /></button>
            <button aria-label={`Edit ${title}`} title="Widget properties" onClick={() => { onSelect(id); setProperties(selectedId !== id || !properties); }}><Settings2 size={15} /></button>
            <button aria-label={`Duplicate ${title}`} title="Duplicate widget" disabled={saving} onClick={() => onEdit([{ action: "add", section: { ...widget, title: `${title} copy` }, layout: { w: pos.w, h: pos.h } }])}><Copy size={15} /></button>
            <button aria-label={`Delete ${title}`} title="Delete widget" disabled={saving} onClick={() => onEdit([{ action: "remove", id }])}><Trash2 size={15} /></button>
          </div></header>
          <div className={styles.widgetViewport}><LiveWidget canvasId={canvasId} widget={widget} reportParams={reportParams} /></div>
          <button className={styles.resizeWidget} aria-label={`Resize ${title}`} title="Drag to resize; use Widget properties for keyboard resizing" onClick={() => { onSelect(id); setProperties(true); }} onPointerDown={e => start(e, widget, "resize")} onPointerMove={move} onPointerUp={finish} onPointerCancel={cancel}><Maximize2 size={13} /></button>
        </section>;
      })}
    </div></div>
  </>;
}

function LiveWidget({ canvasId, widget, reportParams }: Readonly<{ canvasId: string; widget: CanvasWidget; reportParams: ReportParams }>) {
  const [theme] = useTheme();
  const { workspace: _layout, ...section } = widget;
  const { data, error, isLoading, mutate } = useSWR(["qc-widget", JSON.stringify(section), JSON.stringify(reportParams)],
    () => timedQcRequest("widget_fetch", canvasId, () => renderCanvasSection(section, reportParams), widget.workspace.id), { refreshInterval: 60_000 });
  if (isLoading) return <p role="status" className={styles.hint}>Loading widget…</p>;
  if (error) return <div role="alert"><p>This widget could not load: {String(error)}</p><button className={styles.button} onClick={() => void mutate()}>Retry widget</button></div>;
  if (!data) return null;
  const node = qcCanvasPresentation(data.widgetTree as WidgetNode, theme);
  const content = node.type === "Card" ? { ...node, children: node.children?.filter(n => n.type !== "Title") } : node;
  return <WidgetRenderer node={content} />;
}
