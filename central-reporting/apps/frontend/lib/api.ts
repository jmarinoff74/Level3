/**
 * REST clients for the TakGen FastAPI backend.
 *
 * Endpoints:
 *   GET  /api/summary                   → headline counters (metric warehouse)
 *   GET  /api/metrics                   → ref_metric × latest observation
 *   GET  /api/metric-trend              → time series for one metric slice
 *   GET  /api/metric-heatmap            → grouped metric × period matrix
 *   GET  /api/entities?kind=...         → distinct dimensional values
 *   GET  /api/dbx/summary               → headline counters (Databricks/EDB)
 *   GET  /api/dbx/investigations        → Lab Investigation rows
 *   GET  /api/dbx/investigations/trend  → monthly opened-vs-closed counts
 *   GET  /api/dbx/microbiology/trend    → TAMC/TYMC readings vs. limits
 *   GET  /api/dbx/tables                → approved table catalogue
 *   GET  /api/dbx/entities?kind=...     → distinct dimensional values
 *   POST /api/dbx/query                 → ad hoc natural-language question
 */

import type { WidgetNode } from "@/components/WidgetRenderer";
import { authFetch } from "@/lib/auth";

export type Summary = {
  metric_slices: number;
  distinct_metrics: number;
  brands: number;
  sites: number;
  observations: number;
  latest_period: string | null;
  categories: { value: string; frequency: number }[];
};

export type MetricSlice = {
  metric_id: number;
  metric: string;
  range_cd: string | null;
  brand: string | null;
  opu: string | null;
  site: string | null;
  category: string | null;
  latest_period: string | null;
  latest_actual: number | null;
  latest_target: number | null;
  latest_delta: number | null;
};

export type MetricTrendPoint = {
  period: string;
  actual: number | null;
  target: number | null;
};

export type MetricTrend = {
  metric: string;
  opu: string | null;
  site: string | null;
  rows: MetricTrendPoint[];
  /** LOWESS-smoothed trend line, aligned 1:1 with `rows`. Null where not computable. */
  trend?: (number | null)[];
};

export type MetricForecast = {
  metric: string;
  opu: string | null;
  site: string | null;
  history: { periods: string[]; values: number[] };
  forecast: { periods: string[]; values: number[]; lower: number[]; upper: number[] };
  model: string | null;
  modelReason: string;
};

export type HeatmapRowKind = "metric_nm" | "kpi_category" | "opu_desc";

export type MetricHeatmapCell = {
  name: string | null;
  period: string | null;
  value: number | null;
  target: number | null;
};

export type MetricHeatmap = {
  row_kind: HeatmapRowKind;
  rows: MetricHeatmapCell[];
};

export type EntityValue = { value: string; frequency: number };

export type DbxSummary = {
  open_investigations: number;
  closed_investigations: number;
  total: number;
  tamc_out_of_limit: number;
  tymc_out_of_limit: number;
};

/** One Lab Investigation row. Only the commonly-displayed fields are typed;
 * the backend returns ~35 approved columns — see describe_dbx_table. */
export type Investigation = {
  pr_id: number;
  Title: string;
  Status_Name: string;
  opened_dt: string | null;
  Target_Date: string | null;
  closed_dt: string | null;
  originator: string | null;
  AssignedTo: string | null;
  "LI Type": string | null;
  "Result Classification": string | null;
  "Owning Group": string | null;
  "Owning Dept.": string | null;
  [column: string]: unknown;
};

export type InvestigationTrendPoint = {
  period: string;
  opened: number;
  closed: number;
};

export type MicrobiologyReading = {
  start_date: string;
  test_result_number_value: number | null;
  alert_limit_value: number | null;
  action_limit_value: number | null;
  site_name: string | null;
  test_type_desc: string | null;
};

export type DbxTable = {
  table: string;
  schema: string;
  description: string;
};

/** Dimensional kinds accepted by /api/dbx/entities. */
export type DbxEntityKind = "site" | "test_type" | "owning_group" | "result_classification" | "status";

export type CanvasSection = Record<string, unknown>;

export type AppPrompt = {
  label: string;
  prompt: string;
  icon?: string;
};

export type AppAssistant = {
  id: string;
  label: string;
  shortLabel?: string;
  icon?: string;
  placeholder?: string;
  greeting?: string;
  prompts?: AppPrompt[];
};

export type PersonaInfo = {
  onboarded: boolean;
  persona: {
    owner_id: string;
    summary: {
      declared?: Record<string, unknown>;
      derived?: Record<string, unknown>;
      onboarding?: { status?: string; source?: string; completed_at?: string };
    };
    updated_at?: string;
  } | null;
  suggestedPrompts: AppPrompt[];
};

export type AppConfig = {
  appName: string;
  productTitle: string;
  dataSourceLabel: string;
  sourceSystemLabel: string;
  businessUnitLabel: string;
  warehouseLabel: string;
  sourceFilterLabel: string;
  defaultFeaturedMetric: string;
  defaultOpu: string;
  leaderboardMetrics: string[];
  lowerIsBetterMetrics: string[];
  demoPrompts: AppPrompt[];
  /** Curated chat assistants (rendered as ChatKit composer tools) — each
   * with its own greeting, composer placeholder, and starter prompts.
   * Backend-configurable via takgen.local.json's `assistants`. */
  assistants: AppAssistant[];
  dashboardTemplates: Record<string, unknown>[];
  loginFallbackRows: Record<string, unknown>[];
  metricNames: string[];
  categories: string[];
  /** Enabled applications for the shell rail, one per enabled data domain
   * that declares an app (see framework/registry.apps). */
  apps?: AppRailEntry[];
};

export type AppRailEntry = {
  id: string;
  label: string;
  shortLabel: string;
  home: string;
  assistantId: string;
};

/** Report-generator parameters: a from/till date range plus the same
 * enterprise dimensions every metric-warehouse query already understands
 * (see canvas_builder.REPORT_PARAM_KEYS). Applied live to every widget on
 * render — nothing here is ever baked into a stored snapshot. */
export type ReportParams = {
  fromDate?: string;
  tillDate?: string;
  brand?: string;
  opu?: string;
  site?: string;
  category?: string;
};

export type SavedCanvas = {
  id: string;
  owner_id: string;
  title: string;
  thread_id: string | null;
  created_at: string;
  updated_at: string;
  last_opened_at: string | null;
  /** Persisted "state as of" parameters — reopening the canvas reproduces
   * this view live rather than replaying today's default query. */
  report_params: ReportParams;
};

export type SavedCanvasDetail = SavedCanvas & {
  sections: CanvasSection[];
};

export type RenderedCanvas = SavedCanvasDetail & {
  widget: WidgetNode;
};

export type SavedDashboard<TDashboard = Record<string, unknown>> = {
  id: string;
  owner_id: string;
  title: string;
  subtitle: string | null;
  dashboard: TDashboard;
  created_at: string;
  updated_at: string;
  last_opened_at: string | null;
};

export type DashboardReadinessDetail = {
  surface: "dashboard";
  surface_id: string;
  binding: string;
  kind: string;
  status: "ready" | "no_data" | "error" | "invalid" | "unsupported";
  detail?: string;
};

export type DashboardReadiness = {
  status: "ready" | "attention" | "error" | "not_run" | "unknown";
  run_date: string | null;
  finished_at: string | null;
  checked: number;
  ready: number;
  no_data: number;
  errors: number;
  details: DashboardReadinessDetail[];
};

/** Dimensional kinds accepted by /api/entities. */
export type EntityKind =
  | "brand"
  | "site"
  | "opu"
  | "category"
  | "entity_type"
  | "metric"
  | "range_cd"
  | "period";

export type EntityFilters = {
  metricName?: string;
  opu?: string;
  site?: string;
  brand?: string;
  category?: string;
  rangeCd?: string;
  period?: string;
  /** Return only values represented by a non-null actual observation. */
  hasActual?: boolean;
};

function baseUrl(): string {
  if (typeof window !== "undefined") {
    // Browser. Empty locally, where the dev server proxies /api/* itself.
    // In the deployed build this is the same-origin prefix that reaches the
    // HTTP API gateway (see next.config.mjs) — NOT bare /api/*, which on the
    // metriqhub-dev distribution is routed to a different API.
    return (process.env.NEXT_PUBLIC_API_BASE ?? "").replace(/\/$/, "");
  }
  // Server (RSC / route handlers): rewrites do NOT fire, need an absolute URL.
  return process.env.BACKEND_URL ?? "http://127.0.0.1:8000";
}

const API_TIMEOUT_MS = (() => {
  const configured = Number(process.env.NEXT_PUBLIC_API_TIMEOUT_MS ?? "15000");
  return Number.isFinite(configured) && configured > 0 ? configured : 15_000;
})();

async function apiFetch(path: string, init: RequestInit): Promise<Response> {
  const controller = new AbortController();
  let timedOut = false;
  const upstreamSignal = init.signal;
  const abortFromUpstream = () => controller.abort(upstreamSignal?.reason);
  if (upstreamSignal?.aborted) abortFromUpstream();
  else upstreamSignal?.addEventListener("abort", abortFromUpstream, { once: true });
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, API_TIMEOUT_MS);

  try {
    return await authFetch(`${baseUrl()}${path}`, { ...init, signal: controller.signal });
  } catch (error) {
    if (timedOut) {
      throw new Error(`${path} timed out after ${Math.round(API_TIMEOUT_MS / 1000)} seconds`);
    }
    throw error;
  } finally {
    clearTimeout(timer);
    upstreamSignal?.removeEventListener("abort", abortFromUpstream);
  }
}

async function responseError(path: string, response: Response): Promise<Error> {
  let detail = "";
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") detail = `: ${body.detail}`;
  } catch {
    // Non-JSON proxy errors still carry a useful status code.
  }
  return new Error(`${path} returned ${response.status}${detail}`);
}

async function get<T>(path: string): Promise<T> {
  const r = await apiFetch(path, { cache: "no-store" });
  if (!r.ok) throw await responseError(path, r);
  return r.json();
}

async function request<T>(
  path: string,
  init: RequestInit & { json?: unknown } = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  const r = await apiFetch(path, {
    ...init,
    headers,
    body: init.json === undefined ? init.body : JSON.stringify(init.json),
    cache: "no-store",
  });
  if (!r.ok) throw await responseError(path, r);
  return r.json();
}

function qs(params: Record<string, string | number | undefined>): string {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== "");
  if (entries.length === 0) return "";
  return "?" + entries.map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`).join("&");
}

/** One QuerySpec against any installed domain that offers datasets — the
 * generic contract, so a new domain needs no new client function. */
export type DomainQuerySpec = {
  dataset: string;
  dimensions?: string[];
  measures?: { column: string; agg?: string; label?: string }[];
  filters?: { column: string; op?: string; value?: unknown }[];
  order?: string[];
  limit?: number;
};

export type DomainResultSet = {
  columns: { name: string; type: string; label: string | null }[];
  rows: Record<string, unknown>[];
  meta: Record<string, unknown>;
};

/** Render one canvas section spec to a widget tree, without saving. Used to
 * snapshot a section whose kind has no live dashboard-widget equivalent. */
export const renderCanvasSection = (section: Record<string, unknown>, reportParams?: unknown) =>
  request<{ widgetTree: unknown }>("/api/canvases/render-section", {
    method: "POST",
    json: { section, report_params: reportParams ?? null },
  });

/** What a domain offers to query right now (some datasets appear only when their source is configured). */
export const domainDatasets = (domainId: string) =>
  request<{ name: string; label: string; description: string }[]>(`/api/domain/${encodeURIComponent(domainId)}/datasets`);

export const domainQuery = (domainId: string, spec: DomainQuerySpec) =>
  request<DomainResultSet>(`/api/domain/${encodeURIComponent(domainId)}/query`, {
    method: "POST",
    json: spec,
  });

export const fetchSummary = () => get<Summary>("/api/summary");
export const fetchAppConfig = () => get<AppConfig>("/api/app-config");
export const fetchPersona = () => get<PersonaInfo>("/api/persona");
export const setPersonaOnboarding = (status: "completed" | "skipped", source = "frontend") =>
  request<PersonaInfo>("/api/persona/onboarding", { method: "POST", json: { status, source } });

export const fetchMetrics = (filters: {
  metric_name?: string;
  opu?: string;
  site?: string;
  brand?: string;
  category?: string;
  range_cd?: string;
  has_actual?: boolean;
  limit?: number;
} = {}) => get<MetricSlice[]>("/api/metrics" + qs({
  ...filters,
  has_actual: filters.has_actual ? "true" : undefined,
}));

// ---------------------------------------------------------------------------
// Leaderboards
// ---------------------------------------------------------------------------

export type LeaderboardRow = {
  name: string;
  opu: string | null;
  value: number | null;
  target: number | null;
  category: string | null;
};

export type Leaderboard = {
  metric: string;
  dimension: "site" | "brand" | "opu";
  period: string | null;
  direction?: "best" | "worst";
  lower_is_better?: boolean;
  rows: LeaderboardRow[];
};

export const fetchLeaderboard = (filters: {
  metric: string;
  dimension?: "site" | "brand" | "opu";
  period?: string;
  direction?: "best" | "worst";
  limit?: number;
}) => get<Leaderboard>("/api/leaderboard" + qs(filters));

export const fetchMetricTrend = (filters: {
  metric_name: string;
  opu?: string;
  site?: string;
  range_cd?: string;
  start_date?: string;
  end_date?: string;
  limit?: number;
}) => get<MetricTrend>("/api/metric-trend" + qs(filters));

export const fetchMetricForecast = (filters: {
  metric_name: string;
  opu?: string;
  site?: string;
  range_cd?: string;
  horizon?: number;
}) => get<MetricForecast>("/api/metric-forecast" + qs(filters));

export const fetchMetricHeatmap = (filters: {
  row_kind?: HeatmapRowKind;
  metric_name?: string;
  opu?: string;
  site?: string;
  brand?: string;
  category?: string;
  range_cd?: string;
  start_date?: string;
  end_date?: string;
  periods?: number;
}) => get<MetricHeatmap>("/api/metric-heatmap" + qs(filters));

export const fetchEntities = (kind: EntityKind, q?: string, limit = 200, filters: EntityFilters = {}) =>
  get<EntityValue[]>("/api/entities" + qs({
    kind,
    q,
    limit,
    metric_name: filters.metricName,
    opu: filters.opu,
    site: filters.site,
    brand: filters.brand,
    category: filters.category,
    range_cd: filters.rangeCd,
    period: filters.period,
    has_actual: filters.hasActual ? "true" : undefined,
  }));

// ---------------------------------------------------------------------------
// DBX (Databricks/EDB) data
// ---------------------------------------------------------------------------

export const fetchDbxSummary = () => get<DbxSummary>("/api/dbx/summary");

export const fetchDbxInvestigations = (filters: {
  status?: string;
  owning_group?: string;
  result_classification?: string;
  limit?: number;
} = {}) => get<Investigation[]>("/api/dbx/investigations" + qs(filters));

export const fetchDbxInvestigationsTrend = (filters: {
  owning_group?: string;
  status?: string;
} = {}) => get<InvestigationTrendPoint[]>("/api/dbx/investigations/trend" + qs(filters));

export const fetchDbxMicrobiologyTrend = (filters: {
  test_type?: string;
  site?: string;
  limit?: number;
} = {}) => get<MicrobiologyReading[]>("/api/dbx/microbiology/trend" + qs(filters));

export const fetchDbxTables = () => get<DbxTable[]>("/api/dbx/tables");

export const fetchDbxEntities = (kind: DbxEntityKind, limit = 200) =>
  get<string[]>("/api/dbx/entities" + qs({ kind, limit }));

export const dbxQuery = (question: string) =>
  request<{ table: string | null; rows: Record<string, unknown>[] }>("/api/dbx/query", {
    method: "POST",
    json: { question },
  });

export type DbxQuerySpec = {
  table: string;
  columns?: string[];
  filters?: { column: string; operator: string; value: string }[];
  order?: string;
  limit?: number;
};

/** Structured (non-NL) fetch — used to replay a Sandbox widget's stored binding. */
export const dbxFetch = (spec: DbxQuerySpec) =>
  request<{ table: string; rows: Record<string, unknown>[] }>("/api/dbx/fetch", {
    method: "POST",
    json: spec,
  });

export const fetchSavedCanvases = () =>
  request<SavedCanvas[]>("/api/canvases");

export const createSavedCanvas = (input: {
  title?: string | null;
  sections: CanvasSection[];
  thread_id?: string | null;
}) =>
  request<SavedCanvasDetail>("/api/canvases", {
    method: "POST",
    json: input,
  });

export const updateSavedCanvas = (
  id: string,
  input: {
    title?: string | null;
    sections?: CanvasSection[];
    append_sections?: CanvasSection[];
    report_params?: ReportParams;
  },
) =>
  request<SavedCanvasDetail>(`/api/canvases/${encodeURIComponent(id)}`, {
    method: "PATCH",
    json: input,
  });

/** report_params, when given, previews that date range/filter set for this
 * render only — pass nothing to use whatever's saved on the canvas. */
export const renderSavedCanvas = (id: string, reportParams?: ReportParams) =>
  request<RenderedCanvas>(`/api/canvases/${encodeURIComponent(id)}/render`, {
    method: "POST",
    json: reportParams ? { report_params: reportParams } : undefined,
  });

export const deleteSavedCanvas = (id: string) =>
  request<{ ok: boolean }>(`/api/canvases/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });

export const fetchSavedDashboards = <TDashboard = Record<string, unknown>>() =>
  request<SavedDashboard<TDashboard>[]>("/api/dashboards");

export const fetchDashboardReadiness = () => get<DashboardReadiness>("/api/dashboards/readiness");

export const createSavedDashboard = <TDashboard = Record<string, unknown>>(input: {
  id?: string | null;
  title?: string | null;
  subtitle?: string | null;
  dashboard: TDashboard;
}) =>
  request<SavedDashboard<TDashboard>>("/api/dashboards", {
    method: "POST",
    json: input,
  });

export const updateSavedDashboard = <TDashboard = Record<string, unknown>>(
  id: string,
  input: {
    title?: string | null;
    subtitle?: string | null;
    dashboard?: TDashboard;
  },
) =>
  request<SavedDashboard<TDashboard>>(`/api/dashboards/${encodeURIComponent(id)}`, {
    method: "PATCH",
    json: input,
  });

export const openSavedDashboard = <TDashboard = Record<string, unknown>>(id: string) =>
  request<SavedDashboard<TDashboard>>(`/api/dashboards/${encodeURIComponent(id)}/open`, {
    method: "POST",
  });

export const deleteSavedDashboard = (id: string) =>
  request<{ ok: boolean }>(`/api/dashboards/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
