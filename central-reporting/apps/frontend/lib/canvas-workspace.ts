/** Editable query-backed canvas capability. Registered only by an active playground. */
import type { CanvasSection, SavedCanvasDetail } from "./api";

export type WidgetLayout = { x: number; y: number; w: number; h: number };
export type CanvasWidget = CanvasSection & { workspace: WidgetLayout & { id: string } };
export type WidgetEdit = { action: "add" | "update" | "remove" | "arrange"; id?: string; section?: CanvasSection; layout?: Partial<WidgetLayout> };
export const CANVAS_COLUMNS = 12;
export const CANVAS_ROW = 64;

function layout(value: Partial<WidgetLayout> = {}): WidgetLayout {
  const integer = (v: unknown, fallback: number, min: number, max: number) => typeof v === "number" && Number.isFinite(v) ? Math.min(max, Math.max(min, Math.round(v))) : fallback;
  const w = integer(value.w, 6, 3, 12);
  return { w, h: integer(value.h, 6, 3, 16), x: integer(value.x, 0, 0, 12 - w), y: integer(value.y, 0, 0, 500) };
}
const overlap = (a: WidgetLayout, b: WidgetLayout) => a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
function freeSlot(wanted: WidgetLayout, others: CanvasWidget[]): WidgetLayout {
  const next = { ...wanted };
  while (others.some(w => overlap(next, w.workspace))) next.y++;
  return next;
}

const hasPosition = (value: Partial<WidgetLayout>) => [value.x, value.y].some(v => typeof v === "number" && Number.isFinite(v));
function firstSlot(size: WidgetLayout, others: CanvasWidget[]): WidgetLayout {
  // A free rectangle starts at the top or immediately below another widget.
  const rows = [...new Set([0, ...others.map(w => w.workspace.y + w.workspace.h)])].sort((a, b) => a - b);
  for (const y of rows) for (let x = 0; x <= CANVAS_COLUMNS - size.w; x++) {
    const pos = { ...size, x, y };
    if (!others.some(w => overlap(pos, w.workspace))) return pos;
  }
  return { ...size, x: 0, y: Math.max(0, ...others.map(w => w.workspace.y + w.workspace.h)) };
}

/** Compact visual order without changing sizes, identities or query definitions. */
export function arrangeCanvasWidgets(widgets: CanvasWidget[]): CanvasWidget[] {
  const placed: CanvasWidget[] = [];
  const positions = new Map<string, CanvasWidget>();
  for (const widget of [...widgets].sort((a, b) => a.workspace.y - b.workspace.y || a.workspace.x - b.workspace.x)) {
    const next = { ...widget, workspace: { ...firstSlot(widget.workspace, placed), id: widget.workspace.id } };
    placed.push(next); positions.set(widget.workspace.id, next);
  }
  return widgets.map(w => positions.get(w.workspace.id)!);
}

/** The dragged widget owns its drop slot; only obstructing tiles flow down. */
export function placeCanvasWidget(widgets: CanvasWidget[], id: string, wanted: Partial<WidgetLayout>): CanvasWidget[] {
  const target = widgets.find(w => w.workspace.id === id);
  if (!target) throw new Error(`Widget not found: ${id}. Inspect the canvas again.`);
  const moved = { ...target, workspace: { ...layout({ ...target.workspace, ...wanted }), id } };
  const others = widgets.filter(w => w !== target);
  const blocked = others.filter(w => overlap(moved.workspace, w.workspace));
  // Keep every non-intersecting widget anchored, including later rows. Moving
  // a full-width note must not displace an otherwise untouched neighbouring chart.
  const placed = [moved, ...others.filter(w => !overlap(moved.workspace, w.workspace))];
  const positions = new Map(placed.map(w => [w.workspace.id, w]));
  for (const other of blocked.sort((a, b) => a.workspace.y - b.workspace.y || a.workspace.x - b.workspace.x)) {
    const pos = freeSlot(other.workspace, placed);
    const next = { ...other, workspace: { ...pos, id: other.workspace.id } };
    placed.push(next); positions.set(other.workspace.id, next);
  }
  return widgets.map(w => positions.get(w.workspace.id)!);
}

export function canvasWidgets(canvasId: string, sections: CanvasSection[]): CanvasWidget[] {
  const widgets: CanvasWidget[] = [];
  const ids = new Set<string>();
  sections.forEach((section, i) => {
    const saved = section.workspace && typeof section.workspace === "object" ? section.workspace as Partial<WidgetLayout> & { id?: string } : {};
    let id = saved.id || `${canvasId}:${i}`;
    if (ids.has(id)) id = `${canvasId}:${i}`;
    ids.add(id);
    const wanted = layout({ w: section.kind === "note" ? 12 : 6, h: section.kind === "note" ? 3 : 6, ...saved });
    const pos = hasPosition(saved) ? freeSlot(wanted, widgets) : firstSlot(wanted, widgets);
    widgets.push({ ...section, workspace: { ...pos, id } });
  });
  return widgets;
}

/** Atomic edit batch: validate every operation before persisting anything. */
export function editCanvasWidgets(canvasId: string, sections: CanvasSection[], edits: WidgetEdit[], domain: string, makeId: () => string): CanvasWidget[] {
  if (!Array.isArray(edits) || !edits.length || edits.length > 30) throw new Error("Provide 1–30 widget edits.");
  let widgets = canvasWidgets(canvasId, sections);
  for (const edit of edits) {
    if (!edit || !["add", "update", "remove", "arrange"].includes(edit.action)) throw new Error("Unknown widget action.");
    if (edit.action === "arrange") { widgets = arrangeCanvasWidgets(widgets); continue; }
    const index = edit.action === "add" ? -1 : widgets.findIndex(w => w.workspace.id === edit.id);
    if (edit.action !== "add" && index < 0) throw new Error(`Widget not found: ${edit.id}. Inspect the canvas again.`);
    if (edit.action === "remove") { widgets = widgets.filter((_, i) => i !== index); continue; }
    const original = edit.action === "add" ? undefined : widgets[index];
    const section = { ...original, ...edit.section };
    // Models sometimes call a markdown note "markdown" with a text field.
    // Canonicalize that narrow alias before validating the entire atomic batch.
    if (section.kind === "markdown" && domain === "qc_showcase") {
      section.kind = "note";
      if (section.markdown === undefined) section.markdown = section.text;
      delete section.text;
    }
    if (!["dataChart", "dataTable", "dataCard", "note"].includes(String(section.kind))) throw new Error("Use a query-backed chart, table, card or note.");
    if (section.kind !== "note" && (section.domain !== domain || !section.query || typeof section.query !== "object")) throw new Error("Widgets must query the active workspace's domain.");
    if (section.kind === "note" && typeof section.markdown !== "string") throw new Error("Notes need markdown text.");
    // Never allow a client to smuggle rendered snapshots or raw widget trees into a query binding.
    if ("rows" in section || "widget" in section || "widgetTree" in section) throw new Error("Save query definitions, not rendered data.");
    const id = original?.workspace.id ?? makeId();
    const others = widgets.filter((_, i) => i !== index);
    const pos = layout({ w: section.kind === "note" ? 12 : 6, h: section.kind === "note" ? 3 : 6, ...original?.workspace, ...edit.layout });
    const next = { ...section, workspace: { ...pos, id } } as CanvasWidget;
    if (original) {
      widgets = widgets.map((w, i) => i === index ? next : w);
      if (edit.layout) widgets = placeCanvasWidget(widgets, id, pos);
    } else widgets.push({ ...next, workspace: { ...(hasPosition(edit.layout ?? {}) ? freeSlot(pos, others) : firstSlot(pos, others)), id } });
  }
  return widgets;
}

export type CanvasWorkspace = {
  route: string; domain: string; canvasId: string;
  inspect: () => { title: string; widgets: CanvasWidget[]; selectedId: string | null };
  edit: (edits: WidgetEdit[]) => Promise<SavedCanvasDetail>;
};
let active: CanvasWorkspace | null = null;
const listeners = new Set<() => void>();
export function subscribeCanvasWorkspace(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
export function registerCanvasWorkspace(workspace: CanvasWorkspace): () => void {
  active = workspace;
  listeners.forEach(listener => listener());
  return () => { if (active === workspace) { active = null; listeners.forEach(listener => listener()); } };
}
export function getCanvasWorkspace(path: string): CanvasWorkspace | null {
  return active && path.replace(/\/+$/, "") === active.route ? active : null;
}

/** A recoverable handoff, not permission to edit a different canvas. */
export class CanvasTargetError extends Error {
  constructor(readonly result: { ok: false; reason: "canvas_changed" | "canvas_not_open"; canvasId: string; activeCanvasId: string | null; openUrl?: string; error: string }) {
    super(result.error);
  }
}

/** One writer per mounted canvas; a queued edit cannot leak into the next route. */
export function canvasWriter(options: {
  canvasId: string; domain: string; active: () => boolean;
  read: () => Promise<SavedCanvasDetail>;
  save: (sections: CanvasSection[]) => Promise<SavedCanvasDetail>;
  applied: (saved: SavedCanvasDetail) => void;
}) {
  let pending: Promise<unknown> = Promise.resolve();
  return (edits: WidgetEdit[]): Promise<SavedCanvasDetail> => {
    const run = async () => {
      if (!options.active()) throw new Error("This canvas is no longer active.");
      const current = await options.read();
      if (!options.active() || current.id !== options.canvasId) throw new Error("The active canvas changed.");
      const sections = editCanvasWidgets(current.id, current.sections, edits, options.domain, () => `cw_${crypto.randomUUID()}`);
      const saved = await options.save(sections);
      if (options.active()) options.applied(saved);
      return saved;
    };
    const result = pending.then(run);
    pending = result.catch(() => undefined);
    return result;
  };
}
