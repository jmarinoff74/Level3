"use client";

import { defaultDashboardDates } from "./dashboard-dates";

/**
 * Sandbox dashboard store — Power BI-style multi-dashboard editor.
 *
 * Each dashboard owns a list of widgets, a set of global filters (period,
 * therapy area, function, site, owning group) that widgets fall back to when
 * their own props are blank, and a free-form grid layout (every widget has
 * x/y/w/h in grid cells).
 *
 * State is module-level with a listener set. It is persisted immediately to
 * localStorage for resilience, then synced to DB-backed saved dashboards when
 * the signed-in user is available.
 */

import { useEffect, useReducer } from "react";
import {
  createSavedDashboard,
  deleteSavedDashboard,
  fetchSavedDashboards,
  openSavedDashboard,
  updateSavedDashboard,
  type EntityKind,
  type SavedDashboard,
} from "./api";
import { activeReportPage, deriveReportPages, getSelectedPage } from "./dashboard-pages";
import { appOwnsDashboards, dashboardIdForApp } from "./dashboard-ownership";
import type { WidgetNode } from "@/components/WidgetRenderer";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type GridPos = { x: number; y: number; w: number; h: number };

export type MetricSliceFilter = {
  metricName?: string;
  opu?: string;
  site?: string;
  brand?: string;
  category?: string;
  rangeCd?: string;
};

/** One allow-listed filter on a DBX table — see chat_backend/dbx_connector/query_spec.py. */
export type DbxFilter = { column: string; operator: string; value: string };

export type DataBindingType =
  | "metric-latest"
  | "metric-trend"
  | "metric-forecast"
  | "metric-multi-trend"
  | "metric-compare"
  | "metric-heatmap"
  | "metrics-table"
  | "entities-table"
  | "dbx-chart"
  | "dbx-table";

export type DataBinding = {
  type: DataBindingType;
  params: Record<string, unknown>;
};

type LiveWidgetMeta = {
  dataBinding?: DataBinding;
};

/** The Power BI-parity chart catalog rendered by the generic `chart` widget.
 * Time-axis types plot the metric's trend; category types plot the latest
 * value per site/brand/OPU (leaderboard); ribbon plots rank-over-time. */
export type PowerChartType =
  | "column" | "bar" | "line" | "area" | "combo" | "waterfall" | "ribbon" | "scatter"
  | "pie" | "donut" | "treemap" | "funnel" | "bubble" | "tilemap";

export type ChartDimension = "site" | "brand" | "opu";

/** Carried by every widget kind: the source report page it belongs to, for a
 * dashboard ingested from a multi-page report. See lib/dashboard-pages.ts. */
type WidgetPage = { page?: string };

export type Widget = WidgetPage & (
  | ({ id: string; kind: "kpi";      pos: GridPos; title?: string; metricName: string; opu?: string; site?: string; period?: string } & LiveWidgetMeta)
  | ({ id: string; kind: "trend";     pos: GridPos; title?: string; metricName: string; opu?: string; site?: string; variant?: "area" | "line"; rangeCd?: string } & LiveWidgetMeta)
  | ({ id: string; kind: "forecast"; pos: GridPos; title?: string; metricName: string; opu?: string; site?: string; horizon?: number; rangeCd?: string } & LiveWidgetMeta)
  | ({ id: string; kind: "multiTrend"; pos: GridPos; title?: string; metricNames: string[]; opu?: string; site?: string; rangeCd?: string; normalize?: boolean } & LiveWidgetMeta)
  | ({ id: string; kind: "gauge";     pos: GridPos; title?: string; metricName: string; opu?: string; site?: string; period?: string } & LiveWidgetMeta)
  | ({ id: string; kind: "sparkline"; pos: GridPos; title?: string; metricName: string; opu?: string; site?: string; rangeCd?: string } & LiveWidgetMeta)
  | ({ id: string; kind: "heatmap";   pos: GridPos; title?: string; rowKind?: "metric_nm" | "kpi_category" | "opu_desc"; metricName?: string; opu?: string; site?: string; brand?: string; category?: string; rangeCd?: string } & LiveWidgetMeta)
  | ({ id: string; kind: "compare";   pos: GridPos; title?: string; metricNames: string[]; period?: string; opu?: string } & LiveWidgetMeta)
  | ({ id: string; kind: "metrics";   pos: GridPos; title?: string; metricName?: string; opu?: string; brand?: string; category?: string } & LiveWidgetMeta)
  | ({ id: string; kind: "entities";  pos: GridPos; title?: string; entityKind: "brand" | "site" | "opu" | "category" | "entity_type" | "metric" } & LiveWidgetMeta)
  | ({ id: string; kind: "table";     pos: GridPos; title?: string; tableKind?: "metrics" | "entities"; metricName?: string; opu?: string; brand?: string; category?: string; entityKind?: EntityKind; columns?: string[]; limit?: number; sort?: { field: string; direction: "asc" | "desc" } } & LiveWidgetMeta)
  | {
      /** Generic Power BI-parity chart over the metric warehouse. Category
       * types (pie/donut/treemap/funnel/bubble/tilemap — plus column/bar/
       * scatter when `dimension` is set) chart the latest value per
       * site/brand/OPU; time types chart the metric's own trend; ribbon
       * charts rank-over-time across OPUs. */
      id: string; kind: "chart"; pos: GridPos; title?: string;
      chartType: PowerChartType;
      metricName: string;
      /** Set = category axis (latest value per entity of this dimension);
       * unset = time axis over the metric's periods. */
      dimension?: ChartDimension;
      opu?: string; site?: string; rangeCd?: string;
      /** Category-axis row cap (leaderboard `limit`). */
      limit?: number;
      /** Per-widget series color — wins over the dashboard accentColor. */
      color?: string;
    }
  | {
      /** Power BI-style decomposition tree: click a node to break the
       * portfolio down Category → OPU → Metric, each level fetched live. */
      id: string; kind: "decomp"; pos: GridPos; title?: string;
      /** Optional metric focus — unset decomposes across all metrics. */
      metricName?: string;
      opu?: string;
    }
  | ({
      id: string; kind: "dbxChart"; pos: GridPos; title?: string;
      table: string; filters?: DbxFilter[];
      chartType: "line" | "bar" | "pie";
      xColumn: string; yColumn: string; seriesColumn?: string;
      order?: string; limit?: number;
    } & LiveWidgetMeta)
  | ({
      id: string; kind: "dbxTable"; pos: GridPos; title?: string;
      table: string; filters?: DbxFilter[]; columns?: string[];
      order?: string; limit?: number;
    } & LiveWidgetMeta)
  | {
      /** A Source Bridge-ingested live chart — see
       * central_reporting_agent.bridge.canvas.widget_mapper.build_visual_widgets.
       * Re-fetched live via POST /api/bridge/dashboards/fetch on every render,
       * never baked in at ingest time. */
      id: string; kind: "bridgeChart"; pos: GridPos; title?: string;
      schema_name: string; table: string;
      chartType: "line" | "bar" | "column" | "area" | "pie" | "donut" | "scatter" | "waterfall" | "funnel" | "treemap" | "bubble" | "tilemap" | "gauge";
      /** Omitted only for "gauge" — every other chart type groups by this
       * plain column (see widget_mapper._SINGLE_VALUE_CHART_TYPES). */
      groupBy?: string; groupByLabel?: string;
      valueExpr: string; valueLabel?: string;
      /** Updated-requested-date variant of valueExpr — used in place of
       * valueExpr while the dashboard's Days Late basis is "upd". */
      valueExprUpdated?: string;
      seriesColumn?: string; seriesLabel?: string;
      /** Real date/timestamp column on THIS widget's own table to apply the
       * dashboard's global date range (filters.dateStart/dateEnd) against —
       * unset means this widget ignores the global range entirely. Which
       * column is right varies per table (an actual-delivery-date column
       * for one widget, an expected/requested-date column for another), so
       * this is configured per widget (PropertiesPanel), never inferred. */
      dateFilterColumn?: string;
      /** Set when this visual had OTHER columns still unconfirmed/declined
       * at ingest time — this widget still renders live with whatever WAS
       * confirmed (see widget_mapper._build_one_widget), this just names
       * what's still missing so it isn't silently hidden. */
      partialNote?: string;
      /** Curated pack override (see bridgeTable.pack) — the pack query
       * returns the same wire shape as the generic binding (group column
       * under its real name + "value"), so rendering is identical. */
      pack?: string;
      /** Per-widget series color (hex) — wins over the dashboard's
       * accentColor; unset falls back to accent, then the theme default. */
      color?: string;
      /** One-line scope disclosure rendered under the title ("Top 200
       * batches by days late · last 18 months") — every bounded/curated
       * widget states its own scope instead of implying completeness. */
      caption?: string;
      order?: string; limit?: number;
    }
  | {
      /** Same live-fetch contract as bridgeChart, rendered as a table —
       * columns are exactly what the original report visual displayed,
       * never every column of the mapped source table. */
      id: string; kind: "bridgeTable"; pos: GridPos; title?: string;
      schema_name: string; table: string;
      columns: string[]; columnLabels?: Record<string, string>;
      /** Columns hidden from display (the fetch still returns them —
       * purely presentational, set from the widget's Columns editor). */
      hiddenColumns?: string[];
      /** Per-column display transform applied client-side after fetch:
       * min-max normalize to 0–100, percent of column total, or z-score.
       * Disclosed in the column header — never silently rescaled. */
      columnTransforms?: Record<string, "minmax" | "pctTotal" | "zscore">;
      /** Present only when the source visual mixed plain columns with
       * aggregated measures (e.g. a PowerBI pivotTable) — the fetch then
       * runs a GROUP BY query instead of a flat column SELECT. `columns`
       * still lists groupByColumns followed by each valueExprs alias, for
       * rendering. */
      groupByColumns?: string[];
      valueExprs?: { alias: string; expr: string }[];
      /** Bound to a curated server-authored adherence pack instead of the
       * generic binding above — data then comes from
       * POST /api/bridge/dashboards/pack-fetch; `columns`/`columnLabels`
       * still drive display order/headers. */
      pack?: string;
      /** Per-column conditional highlighting, mirroring the source report's
       * own conditional formatting: "lateness" (numeric >0 red / <=0 green),
       * "status" (Complete green / Pending amber), "adherence" (comment
       * strings containing Late red / On Time-Early green / else amber). */
      colorRules?: Record<string, "lateness" | "status" | "adherence">;
      /** See bridgeChart's caption — same scope-disclosure line. */
      caption?: string;
      /** See bridgeChart's dateFilterColumn — same per-widget opt-in. */
      dateFilterColumn?: string;
      /** See bridgeChart's partialNote. */
      partialNote?: string;
      order?: string; limit?: number;
    }
  | {
      /** Same live-fetch contract, a single aggregated value. Either a raw
       * valueExpr binding or a curated pack (see bridgeTable.pack). */
      id: string; kind: "bridgeCard"; pos: GridPos; title?: string;
      schema_name: string; table: string;
      valueExpr?: string; valueLabel?: string;
      pack?: string;
      /** See bridgeChart's caption — same scope-disclosure line. */
      caption?: string;
      /** See bridgeChart's dateFilterColumn — same per-widget opt-in. */
      dateFilterColumn?: string;
      /** See bridgeChart's partialNote. */
      partialNote?: string;
    }
  | {
      /** A PowerBI-style matrix (row dimension × month columns with measure
       * sub-rows), fed by a curated adherence pack whose rows come back as
       * `{row_label, bucket, <measure columns>}` — pivoted client-side. */
      id: string; kind: "bridgeMatrix"; pos: GridPos; title?: string;
      pack: string;
      /** Row-dimension header, e.g. "Plant Name". */
      rowLabel?: string;
      /** Measure sub-rows in display order. `percentOf: [a, b]` marks a
       * client-computed ratio row rendered as a/(a+b) percent, with the
       * source report's own green/yellow/red thresholds. */
      measures: { key: string; label: string; percentOf?: [string, string] }[];
      /** See bridgeChart's caption — same scope-disclosure line. */
      caption?: string;
    }
  | { id: string; kind: "note";      pos: GridPos; title?: string; markdown: string }
  | {
      id: string; kind: "staticSnapshot"; pos: GridPos; title?: string;
      /** A pre-rendered SDUI widget tree ingested as-is from a source report
       * (e.g. via Source Bridge) — rendered opaquely, never re-fetched. */
      widgetTree: WidgetNode;
    }
);

export type WidgetKind = Widget["kind"];

export type WidgetInput = WidgetPage & (
  | { kind: "kpi";      title?: string; metricName: string; opu?: string; site?: string; period?: string;       pos?: Partial<GridPos> }
  | { kind: "trend";     title?: string; metricName: string; opu?: string; site?: string; variant?: "area" | "line"; pos?: Partial<GridPos> }
  | { kind: "forecast";  title?: string; metricName: string; opu?: string; site?: string; horizon?: number;          pos?: Partial<GridPos> }
  | { kind: "multiTrend"; title?: string; metricNames: string[]; opu?: string; site?: string; rangeCd?: string; normalize?: boolean; pos?: Partial<GridPos> }
  | { kind: "gauge";     title?: string; metricName: string; opu?: string; site?: string; period?: string;       pos?: Partial<GridPos> }
  | { kind: "sparkline"; title?: string; metricName: string; opu?: string; site?: string;                         pos?: Partial<GridPos> }
  | { kind: "heatmap";   title?: string; rowKind?: "metric_nm" | "kpi_category" | "opu_desc"; metricName?: string; opu?: string; site?: string; brand?: string; category?: string; rangeCd?: string; pos?: Partial<GridPos> }
  | { kind: "compare";   title?: string; metricNames: string[]; period?: string; opu?: string;                   pos?: Partial<GridPos> }
  | { kind: "metrics";   title?: string; metricName?: string; opu?: string; brand?: string; category?: string;   pos?: Partial<GridPos> }
  | { kind: "entities";  title?: string; entityKind: "brand" | "site" | "opu" | "category" | "entity_type" | "metric"; pos?: Partial<GridPos> }
  | { kind: "table";     title?: string; tableKind?: "metrics" | "entities"; metricName?: string; opu?: string; brand?: string; category?: string; entityKind?: EntityKind; columns?: string[]; limit?: number; sort?: { field: string; direction: "asc" | "desc" }; pos?: Partial<GridPos> }
  | { kind: "chart";     title?: string; chartType: PowerChartType; metricName: string; dimension?: ChartDimension; opu?: string; site?: string; rangeCd?: string; limit?: number; color?: string; pos?: Partial<GridPos> }
  | { kind: "decomp";    title?: string; metricName?: string; opu?: string; pos?: Partial<GridPos> }
  | {
      kind: "dbxChart"; title?: string; table: string; filters?: DbxFilter[];
      chartType: "line" | "bar" | "pie"; xColumn: string; yColumn: string;
      seriesColumn?: string; order?: string; limit?: number; pos?: Partial<GridPos>;
    }
  | {
      kind: "dbxTable"; title?: string; table: string; filters?: DbxFilter[];
      columns?: string[]; order?: string; limit?: number; pos?: Partial<GridPos>;
    }
  | {
      kind: "bridgeChart"; title?: string; schema_name: string; table: string;
      chartType: "line" | "bar" | "column" | "area" | "pie" | "donut" | "scatter" | "waterfall" | "funnel" | "treemap" | "bubble" | "tilemap" | "gauge";
      groupBy?: string; groupByLabel?: string;
      valueExpr: string; valueExprUpdated?: string; valueLabel?: string; seriesColumn?: string; seriesLabel?: string;
      pack?: string;
      color?: string;
      caption?: string;
      dateFilterColumn?: string;
      order?: string; limit?: number; pos?: Partial<GridPos>;
    }
  | {
      kind: "bridgeTable"; title?: string; schema_name: string; table: string;
      columns: string[]; columnLabels?: Record<string, string>;
      hiddenColumns?: string[];
      columnTransforms?: Record<string, "minmax" | "pctTotal" | "zscore">;
      groupByColumns?: string[];
      valueExprs?: { alias: string; expr: string }[];
      pack?: string;
      colorRules?: Record<string, "lateness" | "status" | "adherence">;
      caption?: string;
      dateFilterColumn?: string;
      order?: string; limit?: number; pos?: Partial<GridPos>;
    }
  | {
      kind: "bridgeCard"; title?: string; schema_name: string; table: string;
      valueExpr?: string; valueLabel?: string; pack?: string; caption?: string; dateFilterColumn?: string; pos?: Partial<GridPos>;
    }
  | {
      kind: "bridgeMatrix"; title?: string; pack: string; rowLabel?: string;
      measures: { key: string; label: string; percentOf?: [string, string] }[];
      caption?: string;
      pos?: Partial<GridPos>;
    }
  | { kind: "note";      title?: string; markdown: string;                                                        pos?: Partial<GridPos> }
  | { kind: "staticSnapshot"; title?: string; widgetTree: WidgetNode;                                              pos?: Partial<GridPos> }
);

/** Semi-join spec for a custom filter whose dimension lives on a lookup
 * table — rows match when their `column` value appears in via.table rows
 * where via.target equals the selected value (brand/plant/status keyed by
 * batch_num in the PO-adherence family). */
export type CustomFilterVia = { schema: string; table: string; key: string; target: string };

/** One dynamic, dashboard-specific filter chip. Rendered in the filter bar;
 * its value applies live to bridge widgets whose table carries `column`.
 * Typically configured by the agent (configure_dashboard_filters) or seeded
 * at Source Bridge ingest from the domain's live entity vocabulary. */
export type DashboardCustomFilter = {
  id: string;
  label: string;
  column: string;
  via?: CustomFilterVia;
  options: string[];
  /** Render a text input instead of a dropdown — for high-cardinality
   * dimensions like batch numbers where an options list is useless. */
  freeText?: boolean;
  /** Derived-status chip: maps each option to a NULL-ness operator on
   * `column` instead of an equality match — e.g. the adherence report's
   * Status (Pending → event_actual_dt IS NULL, Complete → IS NOT NULL). */
  presence?: Record<string, "null" | "notnull">;
  /** Auto-managed by the live filter-candidates sync (PowerBI-slicer
   * parity): seeded chips may be added/refreshed/removed as the data and
   * widget set change; chips a human or the agent configured never are. */
  seeded?: boolean;
  value?: string;
};

export type GlobalFilters = {
  period?: string;
  opu?: string;
  category?: string;
  site?: string;
  brand?: string;
  owningGroup?: string;
  /** ISO yyyy-mm-dd, inclusive on both ends. A Source Bridge widget only
   * honors these when it names its own dateFilterColumn (see bridgeChart/
   * bridgeTable/bridgeCard) — which real column that range applies to
   * varies per widget/table (an "actual date" for one, an "expected date"
   * for another), so the RANGE is global but the COLUMN is per-widget. */
  dateStart?: string;
  dateEnd?: string;
  /** Distinguishes an intentionally cleared range from an old unspecific dashboard. */
  dateRangeInitialized?: boolean;
};

/**
 * A dashboard deliberately has a calm consumption mode in addition to the
 * Power BI-like editing surface.  It is persisted with the dashboard so a
 * saved executive view reopens as intended, while authors can switch back to
 * edit mode at any time.
 */
export type DashboardMode = "view" | "edit";

/** Local dashboard metadata for the in-app exception attention signal. */
export type DashboardWatch = {
  enabled: boolean;
  onNoData: boolean;
};

export type Dashboard = {
  id: string;
  title: string;
  subtitle?: string;
  widgets: Widget[];
  filters: GlobalFilters;
  mode: DashboardMode;
  watch: DashboardWatch;
  /** Dashboard-wide chart series color (hex). A widget's own `color` wins;
   * unset means the theme default. */
  accentColor?: string;
  /** Dynamic per-dashboard filter chips — see DashboardCustomFilter. */
  customFilters?: DashboardCustomFilter[];
  /** Which shell app created this dashboard. Widget kinds alone cannot say —
   * a snapshot-only dashboard looks identical whichever app built it — so the
   * owner is recorded at creation and honoured by dashboardAppId. */
  appId?: string;
  /** Days-Late requested-date basis for Material Delivered widgets (the
   * end-user dropdown): "orig" = requested original delivery date (default),
   * "upd" = requested updated date, falling back to original where no
   * update exists. */
  daysLateBasis?: "orig" | "upd";
  /** Late tolerance in calendar days — deliveries up to this many days past
   * the requested date still classify as on time. Unset means 0 (strict). */
  lateToleranceDays?: number;
  updatedAt: number;
};

export type SandboxState = {
  dashboards: Record<string, Dashboard>;
  order: string[];   // display order in sidebar
  activeId: string;
};

// ---------------------------------------------------------------------------
// Constants — grid system
// ---------------------------------------------------------------------------

export const COLS = 12;       // canvas is 12 cells wide
export const ROW_PX = 80;     // each row is 80px tall
export const GAP_PX = 8;      // gap between cells
export const MIN_W = 2;
export const MIN_H = 1;
export const DEFAULT_SIZE: Record<WidgetKind, { w: number; h: number }> = {
  kpi:       { w: 3, h: 3 },
  trend:     { w: 7, h: 3 },
  forecast:  { w: 7, h: 3 },
  multiTrend:{ w: 9, h: 4 },
  gauge:     { w: 4, h: 4 },
  sparkline: { w: 4, h: 3 },
  heatmap:   { w: 8, h: 4 },
  compare:   { w: 4, h: 4 },
  metrics:   { w: 6, h: 4 },
  entities:  { w: 6, h: 4 },
  table:      { w: 8, h: 3 },
  chart:     { w: 6, h: 4 },
  decomp:    { w: 12, h: 5 },
  dbxChart: { w: 7, h: 3 },
  dbxTable: { w: 8, h: 3 },
  bridgeChart: { w: 7, h: 4 },
  bridgeTable: { w: 8, h: 4 },
  bridgeCard:  { w: 3, h: 2 },
  bridgeMatrix: { w: 12, h: 5 },
  note:      { w: 12, h: 1 },
  staticSnapshot: { w: 12, h: 6 },
};

/**
 * Presentation-safe dimensions used only by Auto arrange.  They deliberately
 * give charts and data-dense widgets more room than the compact insertion
 * defaults, while still allowing authors to resize individual widgets after
 * the reflow.
 */
const AUTO_ARRANGE_SIZE: Record<WidgetKind, { w: number; h: number }> = {
  kpi:       { w: 4, h: 3 },
  trend:     { w: 8, h: 4 },
  forecast:  { w: 8, h: 4 },
  multiTrend:{ w: 12, h: 5 },
  gauge:     { w: 4, h: 4 },
  sparkline: { w: 4, h: 3 },
  heatmap:   { w: 8, h: 5 },
  compare:   { w: 4, h: 5 },
  metrics:   { w: 6, h: 4 },
  entities:  { w: 6, h: 4 },
  table:     { w: 12, h: 5 },
  chart:     { w: 8, h: 4 },
  decomp:    { w: 12, h: 5 },
  dbxChart:  { w: 8, h: 4 },
  dbxTable:  { w: 12, h: 5 },
  bridgeChart: { w: 8, h: 4 },
  bridgeTable: { w: 12, h: 5 },
  bridgeCard:  { w: 4, h: 3 },
  bridgeMatrix: { w: 12, h: 5 },
  note:      { w: 12, h: 1 },
  staticSnapshot: { w: 12, h: 6 },
};

// ---------------------------------------------------------------------------
// Persistence
// ---------------------------------------------------------------------------

const KEY = "takgen-sandbox-v3";
const LEGACY_KEY = "takgen-sandbox-v2";
const AUTOSAVE_MS = 800;

function genId(prefix: string): string {
  return `${prefix}_${Math.random().toString(36).slice(2, 10)}`;
}

function blankDashboard(title = "Untitled dashboard", subtitle?: string, appId?: string): Dashboard {
  return {
    id: genId("dash"),
    title,
    subtitle,
    ...(appId ? { appId } : {}),
    widgets: [],
    filters: defaultDashboardDates({}),
    mode: "edit",
    watch: { enabled: false, onNoData: true },
    updatedAt: Date.now(),
  };
}

function defaultState(): SandboxState {
  const d = blankDashboard(
    "Untitled dashboard",
    "Pick widgets from the menu — or ask the assistant.",
  );
  return { dashboards: { [d.id]: d }, order: [d.id], activeId: d.id };
}

let state: SandboxState = defaultState();
const listeners = new Set<() => void>();
let syncStatus: "local" | "loading" | "synced" | "saving" | "error" = "local";
let syncError: string | null = null;
let initialized = false;
let remoteReady = false;
let hydrating = false;
let saveTimer: number | null = null;
let suppressRemoteSave = false;

function init(): void {
  if (initialized || typeof window === "undefined") return;
  initialized = true;
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as SandboxState;
      if (parsed && parsed.dashboards && parsed.activeId) {
        state = normalizeState(parsed);
        return;
      }
    }
    // Migrate from v1: single dashboard with un-positioned widgets.
    const legacy = window.localStorage.getItem(LEGACY_KEY);
    if (legacy) {
      const p = JSON.parse(legacy) as { title?: string; subtitle?: string; widgets?: any[] };
      const d = blankDashboard(p.title ?? "Untitled dashboard", p.subtitle);
      const widgets = (p.widgets ?? []).map((w, i) => positionForMigration(w, i));
      d.widgets = widgets;
      state = normalizeState({ dashboards: { [d.id]: d }, order: [d.id], activeId: d.id });
      persist();
    }
  } catch {
    /* ignore */
  }
}

function positionForMigration(w: any, i: number): Widget {
  const size = DEFAULT_SIZE[w.kind as WidgetKind] ?? { w: 4, h: 3 };
  // Auto-place in a simple 2-up flow.
  const x = (i % 2) * 6;
  const y = Math.floor(i / 2) * size.h;
  return withDataBinding({ ...w, pos: { x, y, w: size.w, h: size.h } } as Widget);
}

function persist(opts: { touchActive?: boolean; remote?: boolean } = {}): void {
  if (opts.touchActive !== false) {
    state = patchActive((d) => ({ ...d, updatedAt: Date.now() }));
  }
  if (typeof window !== "undefined") {
    try { window.localStorage.setItem(KEY, JSON.stringify(state)); } catch { /* ignore */ }
  }
  listeners.forEach((fn) => fn());
  if (opts.remote !== false && !suppressRemoteSave) scheduleRemoteSave();
}

function setSync(next: typeof syncStatus, error: string | null = null): void {
  syncStatus = next;
  syncError = error;
  listeners.forEach((fn) => fn());
}

// ---------------------------------------------------------------------------
// Read helpers
// ---------------------------------------------------------------------------

export function getSandbox(): SandboxState { return state; }

export function getSandboxSync(): { status: typeof syncStatus; error: string | null } {
  return { status: syncStatus, error: syncError };
}

export function getActiveDashboard(): Dashboard {
  return state.dashboards[state.activeId];
}

function patchActive(fn: (d: Dashboard) => Dashboard): SandboxState {
  const d = state.dashboards[state.activeId];
  if (!d) return state;
  const next = fn(d);
  return {
    ...state,
    dashboards: { ...state.dashboards, [d.id]: next },
  };
}

function normalizeState(input: SandboxState): SandboxState {
  const dashboards: Record<string, Dashboard> = {};
  const order = input.order.filter((id) => !!input.dashboards[id]);
  for (const id of order) dashboards[id] = normalizeDashboard(input.dashboards[id]);
  if (order.length === 0) {
    const d = blankDashboard();
    return { dashboards: { [d.id]: d }, order: [d.id], activeId: d.id };
  }
  return {
    dashboards,
    order,
    activeId: dashboards[input.activeId] ? input.activeId : order[0],
  };
}

function normalizeDashboard(d: Dashboard): Dashboard {
  const widgets = Array.isArray(d.widgets)
    ? resolveWidgetLayout(d.widgets.map((w) => withDataBinding(w)).filter(Boolean) as Widget[])
    : [];
  return {
    id: d.id || genId("dash"),
    title: d.title || "Untitled dashboard",
    subtitle: d.subtitle,
    appId: typeof d.appId === "string" && d.appId ? d.appId : undefined,
    widgets,
    filters: defaultDashboardDates(d.filters && typeof d.filters === "object" ? d.filters : {}),
    accentColor: typeof d.accentColor === "string" && d.accentColor ? d.accentColor : undefined,
    customFilters: Array.isArray(d.customFilters)
      ? d.customFilters
          .filter((f) => f && typeof f.label === "string" && typeof f.column === "string")
          .map((f) => ({
            ...f,
            id: typeof f.id === "string" && f.id ? f.id : genId("cf"),
            options: Array.isArray(f.options) ? f.options.filter((o): o is string => typeof o === "string") : [],
            value: typeof f.value === "string" && f.value ? f.value : undefined,
          }))
      : undefined,
    daysLateBasis: d.daysLateBasis === "upd" ? "upd" : undefined,
    lateToleranceDays: cleanTolerance(d.lateToleranceDays),
    mode: d.mode === "view" ? "view" : "edit",
    watch: {
      enabled: d.watch?.enabled === true,
      onNoData: d.watch?.onNoData !== false,
    },
    updatedAt: typeof d.updatedAt === "number" ? d.updatedAt : Date.now(),
  };
}

function withDataBinding<T extends Widget>(widget: T): T {
  // bridgeChart/bridgeTable/bridgeCard read their own top-level fields
  // directly (schema_name/table/columns/...), same as dbxChart/dbxTable's
  // *rendering* already does — no generic dataBinding.params indirection
  // needed for these, same as note/staticSnapshot.
  if (
    !widget ||
    widget.kind === "note" ||
    widget.kind === "staticSnapshot" ||
    widget.kind === "chart" ||
    widget.kind === "decomp" ||
    widget.kind === "bridgeChart" ||
    widget.kind === "bridgeTable" ||
    widget.kind === "bridgeCard" ||
    widget.kind === "bridgeMatrix"
  ) {
    return widget;
  }
  const params = compactParams(paramsForWidget(widget));
  const type = bindingTypeForWidget(widget);
  return { ...widget, dataBinding: { type, params } } as T;
}

function bindingTypeForWidget(widget: Widget): DataBindingType {
  switch (widget.kind) {
    case "kpi":
    case "gauge":
      return "metric-latest";
    case "trend":
    case "sparkline":
      return "metric-trend";
    case "forecast":
      return "metric-forecast";
    case "multiTrend":
      return "metric-multi-trend";
    case "compare":
      return "metric-compare";
    case "heatmap":
      return "metric-heatmap";
    case "metrics":
      return "metrics-table";
    case "entities":
      return "entities-table";
    case "table":
      return (widget.tableKind ?? "metrics") === "entities" ? "entities-table" : "metrics-table";
    case "dbxChart":
      return "dbx-chart";
    case "dbxTable":
      return "dbx-table";
    case "note":
    case "staticSnapshot":
    case "chart":
    case "decomp":
    case "bridgeChart":
    case "bridgeTable":
    case "bridgeCard":
    case "bridgeMatrix":
      // Never actually reached — withDataBinding() early-returns for these
      // kinds before calling this — present only so this exhaustive switch
      // still type-checks over the full Widget["kind"] union.
      return "metrics-table";
  }
}

function paramsForWidget(widget: Widget): Record<string, unknown> {
  switch (widget.kind) {
    case "kpi":
    case "gauge":
      return {
        metricName: widget.metricName,
        opu: widget.opu,
        site: widget.site,
        period: widget.period,
      };
    case "trend":
    case "sparkline":
      return {
        metricName: widget.metricName,
        opu: widget.opu,
        site: widget.site,
        rangeCd: widget.rangeCd,
      };
    case "forecast":
      return {
        metricName: widget.metricName,
        opu: widget.opu,
        site: widget.site,
        rangeCd: widget.rangeCd,
        horizon: widget.horizon,
      };
    case "multiTrend":
      return {
        metricNames: widget.metricNames,
        opu: widget.opu,
        site: widget.site,
        rangeCd: widget.rangeCd,
        normalize: widget.normalize,
      };
    case "compare":
      return {
        metricNames: widget.metricNames,
        opu: widget.opu,
        period: widget.period,
      };
    case "heatmap":
      return {
        rowKind: widget.rowKind,
        metricName: widget.metricName,
        opu: widget.opu,
        site: widget.site,
        brand: widget.brand,
        category: widget.category,
        rangeCd: widget.rangeCd,
      };
    case "metrics":
      return {
        metricName: widget.metricName,
        opu: widget.opu,
        brand: widget.brand,
        category: widget.category,
        limit: 200,
      };
    case "entities":
      return {
        entityKind: widget.entityKind,
        limit: 80,
      };
    case "table":
      return {
        tableKind: widget.tableKind ?? "metrics",
        metricName: widget.metricName,
        opu: widget.opu,
        brand: widget.brand,
        category: widget.category,
        entityKind: widget.entityKind ?? "metric",
        columns: widget.columns,
        sort: widget.sort,
        limit: widget.limit ?? 100,
      };
    case "dbxChart":
      return {
        table: widget.table,
        filters: widget.filters,
        chartType: widget.chartType,
        xColumn: widget.xColumn,
        yColumn: widget.yColumn,
        seriesColumn: widget.seriesColumn,
        order: widget.order,
        limit: widget.limit ?? 200,
      };
    case "dbxTable":
      return {
        table: widget.table,
        filters: widget.filters,
        columns: widget.columns,
        order: widget.order,
        limit: widget.limit ?? 100,
      };
    case "note":
    case "staticSnapshot":
    case "chart":
    case "decomp":
    case "bridgeChart":
    case "bridgeTable":
    case "bridgeCard":
    case "bridgeMatrix":
      // Never actually reached — see bindingTypeForWidget's comment above.
      return {};
  }
}

function compactParams(params: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(params).filter(([, value]) => {
      if (value === undefined || value === null || value === "") return false;
      if (Array.isArray(value)) return value.length > 0;
      return true;
    }),
  );
}

// ---------------------------------------------------------------------------
// Remote persistence
// ---------------------------------------------------------------------------

export async function hydrateSandboxFromBackend(): Promise<void> {
  init();
  if (hydrating) return;
  hydrating = true;
  setSync("loading");
  try {
    const localSnapshot = normalizeState(state);
    const saved = await fetchSavedDashboards<Dashboard>();
    suppressRemoteSave = true;
    try {
      if (saved.length > 0) {
        const next = stateFromSaved(saved);
        state = next;
        remoteReady = true;
        persist({ touchActive: false, remote: false });
        if (state.activeId) void openSavedDashboard<Dashboard>(state.activeId).catch(() => undefined);
      } else {
        state = localSnapshot;
        remoteReady = true;
        persist({ touchActive: false, remote: false });
        await importLocalDashboards(localSnapshot);
      }
    } finally {
      suppressRemoteSave = false;
    }
    setSync("synced");
  } catch (error) {
    remoteReady = false;
    setSync("error", String(error));
  } finally {
    hydrating = false;
  }
}

function stateFromSaved(saved: SavedDashboard<Dashboard>[]): SandboxState {
  const dashboards: Record<string, Dashboard> = {};
  const order: string[] = [];
  for (const row of saved) {
    const dashboard = normalizeDashboard({
      ...row.dashboard,
      id: row.id,
      title: row.title,
      subtitle: row.subtitle ?? row.dashboard.subtitle,
    });
    dashboards[dashboard.id] = dashboard;
    order.push(dashboard.id);
  }
  return normalizeState({
    dashboards,
    order,
    activeId: order[0] ?? "",
  });
}

async function importLocalDashboards(snapshot: SandboxState): Promise<void> {
  for (const id of snapshot.order) {
    const dashboard = snapshot.dashboards[id];
    if (!dashboard) continue;
    await upsertRemoteDashboard(dashboard);
  }
}

function scheduleRemoteSave(id = state.activeId): void {
  if (!remoteReady || !id || typeof window === "undefined") return;
  if (saveTimer) window.clearTimeout(saveTimer);
  saveTimer = window.setTimeout(() => {
    saveTimer = null;
    const dashboard = state.dashboards[id];
    if (!dashboard) return;
    void upsertRemoteDashboard(dashboard);
  }, AUTOSAVE_MS);
}

async function upsertRemoteDashboard(dashboard: Dashboard): Promise<void> {
  setSync("saving");
  const payload = normalizeDashboard(dashboard);
  try {
    await updateSavedDashboard<Dashboard>(payload.id, {
      title: payload.title,
      subtitle: payload.subtitle ?? null,
      dashboard: payload,
    });
  } catch {
    try {
      await createSavedDashboard<Dashboard>({
        id: payload.id,
        title: payload.title,
        subtitle: payload.subtitle ?? null,
        dashboard: payload,
      });
    } catch (error) {
      setSync("error", String(error));
      return;
    }
  }
  setSync("synced");
}

// ---------------------------------------------------------------------------
// Dashboard-level mutations
// ---------------------------------------------------------------------------

export function setActiveDashboard(id: string): void {
  if (!state.dashboards[id]) return;
  state = { ...state, activeId: id };
  persist({ touchActive: false, remote: false });
  if (remoteReady) void openSavedDashboard<Dashboard>(id).catch(() => undefined);
}

export function newDashboard(title = "Untitled dashboard", subtitle?: string, appId?: string): Dashboard {
  const d = blankDashboard(title, subtitle, appId);
  state = {
    ...state,
    dashboards: { ...state.dashboards, [d.id]: d },
    order: [...state.order, d.id],
    activeId: d.id,
  };
  persist();
  return d;
}

/** Run after workspace hydration, independently of sidebar visibility or mode.
 * Reading fresh store state makes repeated effects reuse the same draft. */
export function ensureDashboardForApp(appId: string): void {
  init();
  if (!appOwnsDashboards(appId)) return;
  const id = dashboardIdForApp(state, appId);
  if (!id) {
    newDashboard("Untitled dashboard", undefined, appId);
    return;
  }
  if (state.activeId !== id) setActiveDashboard(id);
  const dashboard = state.dashboards[id];
  if (!dashboard.appId && dashboard.widgets.length === 0) {
    state = { ...state, dashboards: { ...state.dashboards, [id]: { ...dashboard, appId } } };
    persist();
  }
}

export function renameDashboard(id: string, title: string, subtitle?: string): void {
  if (!state.dashboards[id]) return;
  state = {
    ...state,
    dashboards: {
      ...state.dashboards,
      [id]: { ...state.dashboards[id], title, subtitle: subtitle ?? state.dashboards[id].subtitle },
    },
  };
  persist();
  if (id !== state.activeId) scheduleRemoteSave(id);
}

export function duplicateDashboard(id: string): Dashboard | null {
  const src = state.dashboards[id];
  if (!src) return null;
  const copy: Dashboard = normalizeDashboard({
    ...src,
    id: genId("dash"),
    title: src.title + " (copy)",
    widgets: src.widgets.map((w) => ({ ...w, id: genId("w") } as Widget)),
    updatedAt: Date.now(),
  });
  state = {
    ...state,
    dashboards: { ...state.dashboards, [copy.id]: copy },
    order: [...state.order, copy.id],
    activeId: copy.id,
  };
  persist();
  return copy;
}

export function deleteDashboard(id: string): void {
  if (!state.dashboards[id]) return;
  const { [id]: _, ...rest } = state.dashboards;
  const newOrder = state.order.filter((x) => x !== id);
  if (newOrder.length === 0) {
    // Always keep at least one dashboard.
    const d = blankDashboard();
    state = { dashboards: { [d.id]: d }, order: [d.id], activeId: d.id };
  } else {
    const activeId = state.activeId === id ? newOrder[0] : state.activeId;
    state = { dashboards: rest, order: newOrder, activeId };
  }
  persist({ touchActive: false, remote: false });
  if (remoteReady) void deleteSavedDashboard(id).catch(() => undefined);
  if (state.activeId) scheduleRemoteSave(state.activeId);
}

export function deleteAllDashboards(): void {
  const ids = [...state.order];
  const d = blankDashboard();
  state = { dashboards: { [d.id]: d }, order: [d.id], activeId: d.id };
  persist({ touchActive: false, remote: false });
  if (remoteReady) {
    for (const id of ids) void deleteSavedDashboard(id).catch(() => undefined);
  }
  scheduleRemoteSave(state.activeId);
}

export function setFilters(patch: Partial<GlobalFilters>): void {
  if ("dateStart" in patch || "dateEnd" in patch) patch = { ...patch, dateRangeInitialized: true };
  state = patchActive((d) => ({ ...d, filters: { ...d.filters, ...patch } }));
  persist();
}

export function setAccentColor(color: string | undefined): void {
  state = patchActive((d) => ({ ...d, accentColor: color || undefined }));
  persist();
}

/** Days-Late basis dropdown (Material Delivered widgets): "orig" is the
 * default and stored as undefined so pre-existing dashboards are unchanged. */
export function setDaysLateBasis(basis: "orig" | "upd"): void {
  state = patchActive((d) => ({ ...d, daysLateBasis: basis === "upd" ? "upd" : undefined }));
  persist();
}

/** 0 (strict, the default) is stored as undefined; valid range 0..30. */
function cleanTolerance(raw: unknown): number | undefined {
  const n = typeof raw === "number" ? Math.round(raw) : NaN;
  return Number.isFinite(n) && n >= 1 && n <= 30 ? n : undefined;
}

export function setLateToleranceDays(days: number): void {
  state = patchActive((d) => ({ ...d, lateToleranceDays: cleanTolerance(days) }));
  persist();
}

export function clearFilters(): void {
  state = patchActive((d) => ({
    ...d,
    filters: { dateRangeInitialized: true },
    customFilters: d.customFilters?.map((f) => ({ ...f, value: undefined })),
  }));
  persist();
}

export function setCustomFilterValue(id: string, value: string | undefined): void {
  state = patchActive((d) => ({
    ...d,
    customFilters: d.customFilters?.map((f) => (f.id === id ? { ...f, value: value || undefined } : f)),
  }));
  persist();
}

/** Replace (or merge into) the active dashboard's dynamic filter chips —
 * the agent's configure_dashboard_filters tool lands here. */
export function setDashboardCustomFilters(
  filters: Array<Omit<DashboardCustomFilter, "id"> & { id?: string }>,
  mode: "replace" | "merge" = "replace",
): void {
  state = patchActive((d) => {
    const incoming = filters.map((f) => ({ ...f, id: f.id || genId("cf") }));
    if (mode === "replace") return { ...d, customFilters: incoming };
    const byLabel = new Map((d.customFilters ?? []).map((f) => [f.label.toLowerCase(), f]));
    for (const f of incoming) byLabel.set(f.label.toLowerCase(), f);
    return { ...d, customFilters: Array.from(byLabel.values()) };
  });
  persist();
}

/** Reconcile the active dashboard's SEEDED filter chips against the live
 * candidate set (GET /api/bridge/dashboards/filter-candidates) — how the
 * filter row mirrors PowerBI slicers: options track the data, chips appear
 * as bridge widgets are added, all without a re-ingest. Matching is by
 * label: an existing chip keeps its id and the user's selected value while
 * its options/via refresh; a seeded chip whose dimension disappeared from
 * the candidates is dropped; chips a human or the agent configured
 * (no `seeded`) are never touched. No-ops (deep-equal) skip persist so the
 * SWR poll doesn't churn saves. */
export function syncSeededCustomFilters(candidates: Array<Omit<DashboardCustomFilter, "id"> & { id?: string }>): void {
  const d = getActiveDashboard();
  if (!d) return;
  const current = d.customFilters ?? [];
  const byLabel = new Map(current.map((f) => [f.label.toLowerCase(), f]));
  const candidateIds = new Set(candidates.map((c) => c.id).filter(Boolean));
  const next: DashboardCustomFilter[] = current.filter((f) => !f.seeded && !candidateIds.has(f.id));
  for (const cand of candidates) {
    const existing = byLabel.get(cand.label.toLowerCase());
    // Pre-flag dashboards: chips seeded at ingest before `seeded` existed
    // still carry the candidate's own stable id (cf_brand, cf_status, …) —
    // recognize those as ours so they refresh too.
    const managed = existing && (existing.seeded || existing.id === cand.id);
    if (existing && !managed) continue; // manually-configured chip of the same name wins
    if (existing) {
      next.push({ ...existing, column: cand.column, via: cand.via, options: cand.options, freeText: cand.freeText, presence: cand.presence, seeded: true });
    } else {
      next.push({ ...cand, id: cand.id || genId("cf"), seeded: true });
    }
  }
  if (JSON.stringify(next) === JSON.stringify(current)) return;
  state = patchActive((dash) => ({ ...dash, customFilters: next }));
  persist();
}

export function setSandboxMeta(patch: { title?: string; subtitle?: string }): void {
  state = patchActive((d) => ({
    ...d,
    title: patch.title ?? d.title,
    subtitle: patch.subtitle ?? d.subtitle,
  }));
  persist();
}

export function setDashboardMode(mode: DashboardMode): void {
  state = patchActive((d) => ({ ...d, mode }));
  persist();
}

export function setDashboardWatch(patch: Partial<DashboardWatch>): void {
  state = patchActive((d) => ({ ...d, watch: { ...d.watch, ...patch } }));
  persist();
}

// ---------------------------------------------------------------------------
// Widget-level mutations
// ---------------------------------------------------------------------------

function nextFreeRow(widgets: Widget[]): number {
  return widgets.reduce((m, w) => Math.max(m, w.pos.y + w.pos.h), 0);
}

function placeFor(kind: WidgetKind, widgets: Widget[], hint?: Partial<GridPos>): GridPos {
  const def = DEFAULT_SIZE[kind] ?? { w: 4, h: 3 };
  const w = clamp(hint?.w ?? def.w, MIN_W, COLS);
  const h = clamp(hint?.h ?? def.h, MIN_H, 99);
  const x = clamp(hint?.x ?? 0, 0, COLS - w);
  const y = Math.max(0, hint?.y ?? nextFreeRow(widgets));
  const hinted = { x, y, w, h };
  if (!collides(hinted, widgets)) return hinted;
  return firstOpenSlot(widgets, { w, h });
}

function sanitizePos(pos: GridPos): GridPos {
  const w = clamp(pos.w, MIN_W, COLS);
  const h = Math.max(MIN_H, pos.h);
  const x = clamp(pos.x, 0, COLS - w);
  const y = Math.max(0, pos.y);
  return { x, y, w, h };
}

function rectsOverlap(a: GridPos, b: GridPos): boolean {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
}

function collides(pos: GridPos, widgets: Widget[]): boolean {
  return widgets.some((widget) => rectsOverlap(pos, widget.pos));
}

function firstOpenSlot(widgets: Widget[], size: Pick<GridPos, "w" | "h">): GridPos {
  const w = clamp(size.w, MIN_W, COLS);
  const h = Math.max(MIN_H, size.h);
  const searchRows = Math.max(24, nextFreeRow(widgets) + h + 8);
  for (let y = 0; y <= searchRows; y++) {
    for (let x = 0; x <= COLS - w; x++) {
      const candidate = { x, y, w, h };
      if (!collides(candidate, widgets)) return candidate;
    }
  }
  return { x: 0, y: nextFreeRow(widgets), w, h };
}

export function nearestOpenSlot(widgets: Widget[], preferred: GridPos): GridPos {
  const safe = sanitizePos(preferred);
  if (!collides(safe, widgets)) return safe;

  const xCandidates = Array.from({ length: COLS - safe.w + 1 }, (_, x) => x).sort((a, b) => {
    const da = Math.abs(a - safe.x);
    const db = Math.abs(b - safe.x);
    return da === db ? a - b : da - db;
  });
  const searchRows = Math.max(safe.y + safe.h + 12, nextFreeRow(widgets) + safe.h + 8);

  for (let radius = 1; radius <= searchRows + safe.h; radius++) {
    const rows = [safe.y + radius, safe.y - radius].filter((y) => y >= 0 && y <= searchRows);
    for (const y of rows) {
      for (const x of xCandidates) {
        const candidate = { ...safe, x, y };
        if (!collides(candidate, widgets)) return candidate;
      }
    }
  }

  return firstOpenSlot(widgets, safe);
}

function resolveWidgetLayout(widgets: Widget[]): Widget[] {
  const placed: Widget[] = [];
  for (const widget of widgets) {
    const safe = sanitizePos(widget.pos);
    const pos = collides(safe, placed) ? firstOpenSlot(placed, safe) : safe;
    placed.push(withDataBinding({ ...widget, pos } as Widget));
  }
  return placed;
}

function clamp(n: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, n));
}

export function addWidget(input: WidgetInput): Widget {
  const widgets = state.dashboards[state.activeId]?.widgets ?? [];
  // On a multi-page report dashboard the canvas only shows the selected page,
  // so a new widget joins THAT page (and is placed from its top row) rather
  // than landing invisibly at the bottom of some other page.
  const page = input.page
    ? null
    : activeReportPage(deriveReportPages(widgets), getSelectedPage(state.activeId));
  const def = DEFAULT_SIZE[input.kind] ?? { w: 4, h: 3 };
  const pos = page
    ? nearestOpenSlot(widgets, { x: 0, y: page.topRow, w: def.w, h: def.h, ...input.pos })
    : placeFor(input.kind, widgets, input.pos);
  const { pos: _ignored, ...rest } = input as WidgetInput & { pos?: unknown };
  const widget = withDataBinding({
    ...(rest as object),
    ...(page ? { page: page.name } : {}),
    id: genId("w"),
    pos,
  } as Widget);
  state = patchActive((d) => ({ ...d, widgets: [...d.widgets, widget] }));
  persist();
  return widget;
}

/**
 * Swap a widget's whole configuration in place — same id, same grid position,
 * title preserved unless the input names one. Unlike updateWidget (a merge),
 * this DROPS the old kind's fields, so converting e.g. a warehouse `chart`
 * into a `bridgeChart` doesn't leave stale metric props behind.
 */
export function replaceWidgetConfig(id: string, input: WidgetInput): void {
  state = patchActive((d) => ({
    ...d,
    widgets: d.widgets.map((w) => {
      if (w.id !== id) return w;
      const { pos: _ignored, ...rest } = input as WidgetInput & { pos?: unknown };
      return withDataBinding({
        ...(rest as object),
        title: (input as { title?: string }).title ?? w.title,
        id: w.id,
        pos: w.pos,
      } as Widget);
    }),
  }));
  persist();
}

export function removeWidget(id: string): void {
  state = patchActive((d) => ({ ...d, widgets: d.widgets.filter((w) => w.id !== id) }));
  persist();
}

export function updateWidget(id: string, patch: Partial<Widget>): void {
  state = patchActive((d) => ({
    ...d,
    widgets: d.widgets.map((w) => {
      if (w.id !== id) return w;
      const next = withDataBinding({ ...w, ...patch } as Widget);
      if (!patch.pos) return next;
      const others = d.widgets.filter((candidate) => candidate.id !== id);
      const safe = sanitizePos(next.pos);
      return withDataBinding({
        ...next,
        pos: nearestOpenSlot(others, safe),
      } as Widget);
    }),
  }));
  persist();
}

export function moveWidgetTo(id: string, pos: GridPos): void {
  const safe = sanitizePos(pos);
  state = patchActive((d) => ({
    ...d,
    widgets: d.widgets.map((w) => {
      if (w.id !== id) return w;
      const others = d.widgets.filter((candidate) => candidate.id !== id);
      return withDataBinding({
        ...w,
        pos: nearestOpenSlot(others, safe),
      } as Widget);
    }),
  }));
  persist();
}

/**
 * Commit a resize independently from a move. Keeping the two interactions
 * separate avoids a resize being treated as a re-positioning operation when a
 * chart is made smaller from its edge handle or the properties rail.
 */
export function resizeWidget(id: string, pos: GridPos): void {
  const safe = sanitizePos(pos);
  state = patchActive((d) => ({
    ...d,
    widgets: d.widgets.map((w) => {
      if (w.id !== id) return w;
      const others = d.widgets.filter((candidate) => candidate.id !== id);
      return withDataBinding({
        ...w,
        pos: collides(safe, others) ? nearestOpenSlot(others, safe) : safe,
      } as Widget);
    }),
  }));
  persist();
}

/**
 * Left-to-right, wrap-at-COLS shelf packing, strictly in the widgets'
 * existing array order — never scans backward into an earlier row's
 * leftover gap. `resolveWidgetLayout`'s generic gap-backfilling
 * `firstOpenSlot` is right for a single ad-hoc placement (a resize, a drag,
 * a new widget), but wrong here: since most widget kinds aren't full-width
 * (a bridgeChart is only 8 of 12 columns in AUTO_ARRANGE_SIZE), a narrower
 * widget appearing LATER in the array (e.g. a different report page's
 * content, ordered after a page-title divider) could get gap-filled into
 * an EARLIER widget's unused columns — visually scrambling a Source
 * Bridge-ingested dashboard's page order (divider, chart, divider, chart, …)
 * into something that reads as "all over the place", a real reported bug.
 */
function packSequentially(widgets: Widget[]): Widget[] {
  let x = 0;
  let y = 0;
  let rowHeight = 0;
  const placed: Widget[] = [];
  for (const widget of widgets) {
    const w = clamp(widget.pos.w, MIN_W, COLS);
    const h = Math.max(MIN_H, widget.pos.h);
    if (x + w > COLS && x > 0) {
      x = 0;
      y += rowHeight;
      rowHeight = 0;
    }
    placed.push(withDataBinding({ ...widget, pos: { x, y, w, h } } as Widget));
    x += w;
    rowHeight = Math.max(rowHeight, h);
  }
  return placed;
}

export function autoArrangeDashboard(): void {
  state = patchActive((d) => ({
    ...d,
    widgets: packSequentially(d.widgets.map((widget) => ({
      ...widget,
      // Auto arrange is intentionally a reflow, not merely a position reset:
      // compact widgets often clip a chart or dense data table after a layout
      // changes. Use a stable, kind-specific presentation size before packing.
      pos: { x: 0, y: 0, ...AUTO_ARRANGE_SIZE[widget.kind] },
    } as Widget))),
  }));
  persist();
}

export function reorderWidgets(_fromId: string, _toId: string): void {
  // No-op in the grid layout; kept for back-compat with WidgetRenderer.
  // Drag-and-drop now moves widgets by changing pos directly.
}

export function moveWidget(_id: string, _direction: -1 | 1): void {
  // Legacy up/down buttons — also no-ops on the grid. Kept so old callers
  // don't crash; the renderer no longer shows these buttons.
}

export function replaceSandbox(input: {
  title?: string;
  subtitle?: string;
  widgets?: ReadonlyArray<WidgetInput | Widget>;
}): Dashboard {
  const widgets: Widget[] = [];
  for (const w of input.widgets ?? []) {
    const hasPos = !!(w as Widget).pos && typeof (w as Widget).pos?.x === "number";
    if (hasPos && (w as Widget).id) {
      widgets.push(withDataBinding(w as Widget));
    } else {
      const pos = placeFor((w as WidgetInput).kind, widgets, (w as WidgetInput).pos);
      const { pos: _ignored, ...rest } = w as any;
      widgets.push(withDataBinding({ ...(rest as object), id: genId("w"), pos } as Widget));
    }
  }
  state = patchActive((d) => ({
    ...d,
    title: input.title ?? d.title,
    subtitle: input.subtitle ?? d.subtitle,
    widgets: resolveWidgetLayout(widgets),
    updatedAt: Date.now(),
  }));
  persist();
  return getActiveDashboard();
}

/** Clears the whole dashboard, or only `ids` when the canvas is showing a
 * single report page — clearing pages the user can't see would be a surprise. */
export function clearSandbox(ids?: readonly string[]): void {
  const drop = ids ? new Set(ids) : null;
  state = patchActive((d) => ({
    ...d,
    widgets: drop ? d.widgets.filter((w) => !drop.has(w.id)) : [],
    updatedAt: Date.now(),
  }));
  persist();
}

// ---------------------------------------------------------------------------
// Hooks
// ---------------------------------------------------------------------------

export function useSandboxState(): SandboxState {
  const [, force] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    init();
    listeners.add(force);
    force();
    return () => { listeners.delete(force); };
  }, []);
  return state;
}

export function useSandboxSyncStatus(): { status: typeof syncStatus; error: string | null } {
  const [, force] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    init();
    listeners.add(force);
    force();
    return () => { listeners.delete(force); };
  }, []);
  return getSandboxSync();
}

export function useSandbox(): Dashboard {
  useSandboxState();
  return getActiveDashboard();
}
