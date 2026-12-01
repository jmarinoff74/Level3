/**
 * REST client for My Reports (/api/reports) and BYOP (/api/report-ingestions),
 * served by the agent-orchestrator's report service. The definition carries
 * layout and interactions only; every query stays on the server.
 */

import { authFetch } from "@/lib/auth";

export type ReportFormat = "number" | "percent" | "hours" | "date";
export type VisualKind = "KPI_CARD" | "TABLE" | "BAR_CHART" | "STACKED_BAR_CHART" | "LINE_CHART" | "COMBO_CHART" | "PIE_CHART" | "NAVIGATION_BUTTON" | "NOTE";
export type VisualStatus = "READY" | "UNBOUND" | "UNSUPPORTED";

export type ReportSummary = {
  id: string; title: string; description: string | null; source: string; owner: string; version: number;
  file_name: string | null; updated_at: string; pages: string[]; visuals: number; ready: number; filters: number;
  catalog?: { owner?: string; site?: string; functions?: string[] } | null;
};

export type ReportValue = { label: string; format: ReportFormat; target?: number | null; higher_is_better?: boolean | null };
export type RowAction = { id: string; label: string; page_id: string; source_column: string; filter_id: string };

export type ReportVisual = {
  id: string; title: string; kind: VisualKind | null; source_type: string; fit: string; status: VisualStatus;
  widget_kind?: string | null;
  widget_id?: string | null;
  row_actions?: RowAction[];
  config?: { action?: { type: "navigate" | "back" | "apply_filters" }; content?: string };
  reason: string | null; grid: { x: number; y: number; w: number; h: number }; horizontal: boolean; donut: boolean;
  category: string | null; series: string | null; values: ReportValue[]; accepts_filters: string[];
  cross_filter_targets: string[]; top_n: number | null; approximate: boolean; notes: string[];
};

export type ReportFilter = { id: string; label: string; default: unknown[]; status: VisualStatus; reason: string | null };

export type ReportPage = {
  id: string; name: string; filters: ReportFilter[]; visuals: ReportVisual[];
  dashboard_id?: string | null;
  notes: { id: string; text: string }[];
};

export type ReportDefinition = {
  report_id: string; version: number; title: string; domain: string; published_at: string;
  draft?: boolean;
  data_unavailable?: boolean;
  source: { kind: string; file_name: string; format: string } | null; pages: ReportPage[];
  widget_definitions?: Record<string, { template_config: { renderer: string } }>;
};

export type FilterState = Record<string, unknown[]>;
export type CrossFilter = { visual_id: string; value: unknown; column?: string };

export type ResultColumn = {
  key: string; label: string; role: "category" | "series" | "value" | "column"; format?: ReportFormat;
  grain?: string;
  chart_type?: "column" | "line";
  target?: number | null; higher_is_better?: boolean | null;
};

export type VisualResult = {
  status: "ok" | "empty" | "truncated" | "error" | "unbound" | "unsupported";
  message?: string | null; columns: ResultColumn[]; rows: Record<string, unknown>[]; row_count: number;
  truncated: boolean; cached: boolean; cross_filtered?: boolean; applied_filters: string[];
  skipped_filters: { filter: string; label: string; reason: string }[];
};

export type PageData = {
  report_id: string; version: number; page_id: string; cross_filter: CrossFilter | null;
  visuals: Record<string, VisualResult>;
  filter_state?: FilterState;
};

export type FilterOptions = { filter_id: string; values: { value: unknown; count: number }[]; truncated: boolean; narrowed_by?: string[] };

export type ReviewField = {
  key: string; table: string | null; name: string; kind: "COLUMN" | "MEASURE"; dataset: string | null;
  target: string | null; target_label?: string | null; status: "MAPPED" | "UNMAPPED"; source: "auto" | "user" | "memory" | "agent";
  used_by: string[]; note?: string | null; not_in_l3?: string | null; dax?: string | null; choices?: { value: string; label: string }[]; home_dataset?: string | null;
};

export type ReviewVisual = {
  id: string; title: string; source_type: string; kind: VisualKind | null; fit: string; status: VisualStatus;
  reason: string | null; skipped_fields: string[] | null; ignored_filters: { scope: string; reason: string }[] | null;
  approximate: boolean | null; grid: { x: number; y: number; w: number; h: number };
};

export type IngestionReview = {
  format: string; verdict: "READY" | "NEEDS_REVIEW" | "NOTHING_TO_SHOW";
  counts: Record<"pages" | "visuals" | "ready" | "needs_review" | "unsupported" | "filters" | "unmapped_fields", number>;
  tables: { table: string; dataset: string | null; score: number | null; source: string; suggested?: string | null; suggested_by?: "refresh" | "model" | null; note?: string | null; columns_used?: number; not_in_l3?: string | null;
    filters?: { column: string; op: string; value: unknown }[] }[];
  fields: ReviewField[];
  pages: { id: string; name: string; visuals: ReviewVisual[];
    filters: { id: string; label: string; field: string | null; column: string | null; status: VisualStatus; reason: string | null }[] }[];
  options: { datasets: Record<string, string[]>; measures: { id: string; label: string; dataset: string }[] };
};

export type Ingestion = {
  id: string; file_name: string; domain: string; status: string; report_id: string | null;
  created_at: string; updated_at: string; context: string | null; review: IngestionReview;
  publish_blocker?: string | null;
  measure_step?: { status: "running" | "done" | "failed"; phase?: "tables" | "measures" | "design"; count: number } | null;
};

export type IngestionSummary = {
  ingestion_id: string; file_nm: string; status_cd: string; report_id: string | null; crt_dtz: string;
  verdict: IngestionReview["verdict"]; needs_input: boolean;
};

export type MappingPatch = {
  tables?: Record<string, string | null>; columns?: Record<string, string | null>; measures?: Record<string, string | null>;
};

async function call<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.json !== undefined) headers.set("Content-Type", "application/json");
  const response = await authFetch(path, {
    ...init, headers, cache: "no-store",
    body: init.json === undefined ? init.body : JSON.stringify(init.json),
  });
  if (!response.ok) {
    let detail = "";
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // A proxy error has no JSON body; the status still says what failed.
    }
    throw new Error(detail || `${path} returned ${response.status}`);
  }
  return response.json() as Promise<T>;
}

const enc = encodeURIComponent;

/** BYOP maps uploads onto L3 and My Reports reads L3, both through the Databricks MCP. */
export const REPORTS_DOMAIN = "l3";

export const listReports = (domain: string) => call<ReportSummary[]>(`/api/reports?domain=${enc(domain)}`);

const DEFINITION_KEY = "qc-report-definition:";

/** The definition is immutable per version, so a reopen sends its ETag and reuses the copy on 304. */
export async function getReportDefinition(reportId: string): Promise<ReportDefinition> {
  const path = `/api/reports/${enc(reportId)}`;
  let cached: { etag: string; definition: ReportDefinition } | null = null;
  try {
    const raw = sessionStorage.getItem(DEFINITION_KEY + reportId);
    cached = raw ? JSON.parse(raw) : null;
  } catch {
    cached = null;
  }
  const response = await authFetch(path, { cache: "no-store", headers: cached ? { "If-None-Match": cached.etag } : {} });
  if (response.status === 304 && cached) return cached.definition;
  if (!response.ok) throw new Error(response.status === 404 ? "This report no longer exists." : `${path} returned ${response.status}`);
  const definition = (await response.json()) as ReportDefinition;
  const etag = response.headers.get("ETag");
  try {
    if (etag) sessionStorage.setItem(DEFINITION_KEY + reportId, JSON.stringify({ etag, definition }));
  } catch {
    // Storage may be unavailable; the next open simply downloads the definition again.
  }
  return definition;
}

export const dispatchReport = (reportId: string, body: {
  page_id: string; version: number; filter_state: FilterState; cross_filter?: CrossFilter | null; visual_ids?: string[];
  widget_id?: string; previous_page_id?: string;
  drill?: { action_id: string; value: string | number | boolean }; destination_filter_state?: FilterState;
}, signal?: AbortSignal) => call<PageData>(`/api/reports/${enc(reportId)}/dispatch`,
  { method: "POST", json: body, signal });

export const fetchFilterOptions = (reportId: string, filterId: string, body: {
  version: number; filter_state: FilterState; search?: string;
}, signal?: AbortSignal) => call<FilterOptions>(`/api/reports/${enc(reportId)}/filters/${enc(filterId)}/options`,
  { method: "POST", json: body, signal });

export const listIngestions = (domain: string) => call<IngestionSummary[]>(`/api/report-ingestions?domain=${enc(domain)}`);
export const getIngestion = (id: string) => call<Ingestion>(`/api/report-ingestions/${enc(id)}`);

export function uploadPbix(domain: string, file: File, context?: string): Promise<Ingestion> {
  const form = new FormData();
  form.append("file", file);
  form.append("domain", domain);
  if (context?.trim()) form.append("context", context.trim());
  return call<Ingestion>("/api/report-ingestions", { method: "POST", body: form });
}

export const updateMapping = (id: string, patch: MappingPatch) =>
  call<Ingestion>(`/api/report-ingestions/${enc(id)}/mapping`, { method: "PATCH", json: patch });

export const publishIngestion = (id: string, title?: string) =>
  call<{ report_id: string; version: number }>(`/api/report-ingestions/${enc(id)}/publish`, { method: "POST", json: { title } });
