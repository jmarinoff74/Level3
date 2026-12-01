"use client";

import {
  COLS,
  GAP_PX,
  ROW_PX,
  getActiveDashboard,
  getSandbox,
  type DataBinding,
  type Widget,
} from "./sandbox-store";
import { getSelected } from "./selection-state";

export type DashboardWidgetContext = {
  id: string;
  kind: Widget["kind"];
  title?: string;
  pos: Widget["pos"];
  dataBinding?: DataBinding;
  metricName?: string;
  metricNames?: string[];
  filters?: Record<string, unknown>;
  table?: Record<string, unknown>;
  notePreview?: string;
  bounds?: Bounds;
};

export type Bounds = {
  x: number;
  y: number;
  width: number;
  height: number;
};

export type DashboardContext = {
  route: string;
  activeDashboard: {
    id: string;
    title: string;
    subtitle?: string;
    filters: Record<string, unknown>;
    updatedAt: number;
  } | null;
  dashboardCount: number;
  selectedWidgetId: string | null;
  selectedWidget?: DashboardWidgetContext;
  widgets: DashboardWidgetContext[];
  viewport: {
    width: number;
    height: number;
    devicePixelRatio: number;
  };
  canvas?: Bounds & {
    rows: number;
    cols: number;
    rowPx: number;
    gapPx: number;
  };
};

export type DashboardScreenshot = {
  id: string;
  storageKey: string;
  target: "sandbox-canvas";
  width: number;
  height: number;
  byteLength: number;
  capturedAt: string;
};

const CANVAS_SELECTOR = "[data-dashboard-canvas]";
const SCREENSHOT_PREFIX = "takgen-dashboard-screenshot:";

export function getDashboardContext(): DashboardContext {
  const route = typeof window === "undefined" ? "" : window.location.pathname;
  const sandbox = getSandbox();
  const dashboard = getActiveDashboard();
  const selectedWidgetId = getSelected();
  const canvasEl = typeof document === "undefined"
    ? null
    : document.querySelector<HTMLElement>(CANVAS_SELECTOR);
  const canvasBounds = canvasEl ? rectToBounds(canvasEl.getBoundingClientRect()) : undefined;
  const widgets = (dashboard?.widgets ?? []).map((widget) => widgetContext(widget, canvasEl));
  const selectedWidget = selectedWidgetId
    ? widgets.find((widget) => widget.id === selectedWidgetId)
    : undefined;

  return {
    route,
    activeDashboard: dashboard ? {
      id: dashboard.id,
      title: dashboard.title,
      subtitle: dashboard.subtitle,
      filters: compactRecord(dashboard.filters),
      updatedAt: dashboard.updatedAt,
    } : null,
    dashboardCount: sandbox.order.length,
    selectedWidgetId,
    selectedWidget,
    widgets,
    viewport: {
      width: typeof window === "undefined" ? 0 : window.innerWidth,
      height: typeof window === "undefined" ? 0 : window.innerHeight,
      devicePixelRatio: typeof window === "undefined" ? 1 : window.devicePixelRatio || 1,
    },
    canvas: canvasBounds ? {
      ...canvasBounds,
      rows: dashboard ? Math.max(8, ...dashboard.widgets.map((widget) => widget.pos.y + widget.pos.h)) : 0,
      cols: COLS,
      rowPx: ROW_PX,
      gapPx: GAP_PX,
    } : undefined,
  };
}

export async function captureDashboardScreenshot(): Promise<DashboardScreenshot> {
  if (typeof document === "undefined" || typeof window === "undefined") {
    throw new Error("Dashboard screenshots are only available in the browser.");
  }
  const target = document.querySelector<HTMLElement>(CANVAS_SELECTOR);
  if (!target) throw new Error("No sandbox dashboard canvas is visible.");

  const { default: html2canvas } = await import("html2canvas");
  const scale = Math.min(2, window.devicePixelRatio || 1);
  const canvas = await html2canvas(target, {
    backgroundColor: null,
    logging: false,
    scale,
    useCORS: true,
  });
  const dataUrl = canvas.toDataURL("image/png");
  const id = `ss_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
  const storageKey = `${SCREENSHOT_PREFIX}${id}`;
  window.sessionStorage.setItem(storageKey, dataUrl);
  return {
    id,
    storageKey,
    target: "sandbox-canvas",
    width: canvas.width,
    height: canvas.height,
    byteLength: Math.ceil((dataUrl.length * 3) / 4),
    capturedAt: new Date().toISOString(),
  };
}

function widgetContext(widget: Widget, canvasEl: HTMLElement | null): DashboardWidgetContext {
  const base: DashboardWidgetContext = {
    id: widget.id,
    kind: widget.kind,
    title: widget.title,
    pos: widget.pos,
    bounds: widgetBounds(widget.id, canvasEl),
  };
  if ("dataBinding" in widget && widget.dataBinding) base.dataBinding = widget.dataBinding;
  if ("metricName" in widget && widget.metricName) base.metricName = widget.metricName;
  if ("metricNames" in widget && widget.metricNames) base.metricNames = widget.metricNames;
  if (widget.kind === "note") base.notePreview = widget.markdown.replace(/\s+/g, " ").trim().slice(0, 160);
  if (widget.kind === "table") {
    base.table = compactRecord({
      tableKind: widget.tableKind,
      entityKind: widget.entityKind,
      columns: widget.columns,
      limit: widget.limit,
      sort: widget.sort,
    });
  }
  if (widget.kind === "dbxChart" || widget.kind === "dbxTable") {
    base.table = compactRecord({
      table: widget.table,
      filters: widget.filters,
      order: widget.order,
      limit: widget.limit,
      ...(widget.kind === "dbxChart"
        ? { chartType: widget.chartType, xColumn: widget.xColumn, yColumn: widget.yColumn, seriesColumn: widget.seriesColumn }
        : { columns: widget.columns }),
    });
  }
  base.filters = compactRecord({
    opu: "opu" in widget ? widget.opu : undefined,
    site: "site" in widget ? widget.site : undefined,
    brand: "brand" in widget ? widget.brand : undefined,
    category: "category" in widget ? widget.category : undefined,
    period: "period" in widget ? widget.period : undefined,
    rangeCd: "rangeCd" in widget ? widget.rangeCd : undefined,
  });
  return base;
}

function widgetBounds(id: string, canvasEl: HTMLElement | null): Bounds | undefined {
  if (!canvasEl) return undefined;
  const widgetEl = canvasEl.querySelector<HTMLElement>(`[data-dashboard-widget-id="${cssEscape(id)}"]`);
  if (!widgetEl) return undefined;
  const canvasRect = canvasEl.getBoundingClientRect();
  const widgetRect = widgetEl.getBoundingClientRect();
  return {
    x: Math.round(widgetRect.left - canvasRect.left),
    y: Math.round(widgetRect.top - canvasRect.top),
    width: Math.round(widgetRect.width),
    height: Math.round(widgetRect.height),
  };
}

function rectToBounds(rect: DOMRect): Bounds {
  return {
    x: Math.round(rect.left),
    y: Math.round(rect.top),
    width: Math.round(rect.width),
    height: Math.round(rect.height),
  };
}

function compactRecord<T extends Record<string, unknown>>(input: T): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(input).filter(([, value]) => {
      if (value === undefined || value === null || value === "") return false;
      if (Array.isArray(value)) return value.length > 0;
      return true;
    }),
  );
}

function cssEscape(value: string): string {
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") return CSS.escape(value);
  return value.replace(/["\\]/g, "\\$&");
}
