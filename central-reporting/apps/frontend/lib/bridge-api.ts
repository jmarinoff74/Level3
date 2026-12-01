/**
 * REST client for Source Bridge (central_reporting_agent.bridge), proxied
 * via the generic /api/:path* rewrite in next.config.mjs — served by the
 * same agent-orchestrator process as lib/api.ts, just a distinct route group.
 */

import { authFetch } from "@/lib/auth";
import { boundedRequest } from "./bounded-request";

export type BridgeSessionStatus =
  | "uploaded"
  | "extracting"
  | "tracing"
  | "awaiting_human"
  | "resolved"
  | "ingesting"
  | "ingested"
  | "failed"
  | "cancelled";

export type BridgeSession = {
  id: string;
  owner_id: string;
  upload_id: string;
  status: BridgeSessionStatus;
  claude_session_id: string | null;
  error_text: string | null;
  state: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

export type BridgeCandidateSourceKind = "postgres_table" | "ambiguous" | "unsupported_source";

export type BridgeCandidate = {
  id: string;
  session_id: string;
  field_id: string;
  /** Set only for a DAX-measure column/SQL proposal (see propose_measure_sql)
   * — null for an ordinary table-level candidate. */
  measure_name: string | null;
  dax_expression: string | null;
  candidate_rank: number;
  source_kind: BridgeCandidateSourceKind;
  schema_name: string | null;
  table_name: string | null;
  column_name: string | null;
  confidence: number | null;
  evidence_json: string;
  status: "proposed" | "confirmed" | "rejected";
  created_at: string;
};

export type BridgeQuestion = {
  id: string;
  session_id: string;
  field_id: string;
  question: string;
  status: "open" | "answered";
  answer: string | null;
  asked_at: string;
  answered_at: string | null;
};

export type BridgeMapping = {
  id: string;
  session_id: string;
  field_id: string;
  resolved_schema: string;
  resolved_table: string;
  resolved_column: string | null;
  candidate_id: string | null;
  confirmed_by: string;
  notes: string | null;
  confirmed_at: string;
};

/** A human-approved DAX-measure column + SQL aggregate translation — see
 * central_reporting_agent.bridge.mappings.resolve_measure. Purely additive:
 * never gates session status, only unlocks a real chart at ingest time. */
export type BridgeMeasureMapping = BridgeMapping & {
  measure_name: string;
  sql_expression: string;
};

export type BridgeFieldStatus = "confirmed" | "needs_input" | "not_reached";

export type BridgeCoverageField = {
  field_id: string;
  status: BridgeFieldStatus;
  resolved_schema: string | null;
  resolved_table: string | null;
  resolved_column: string | null;
  unsupported: boolean;
};

export type BridgeCoverage = {
  total: number;
  confirmed: number;
  needs_input: number;
  not_reached: number;
  unsupported_count: number;
  congruency_pct: number;
  fields: BridgeCoverageField[];
};

export type BridgeVisualCategory = "chart" | "table" | "card" | "filter" | "other";
export type BridgeVisualStatus = BridgeFieldStatus | "no_fields";

export type BridgeLayoutVisual = {
  id: string;
  visual_type: string;
  category: BridgeVisualCategory;
  x: number;
  y: number;
  width: number;
  height: number;
  title: string | null;
  field_ids: string[];
  status: BridgeVisualStatus;
};

export type BridgeLayoutPage = {
  name: string;
  display_name: string;
  width: number;
  height: number;
  visuals: BridgeLayoutVisual[];
};

export type BridgeLayout = {
  available: boolean;
  pages: BridgeLayoutPage[];
};

async function bridgeJson<T>(path: string, init?: RequestInit): Promise<T> {
  const read = async (signal?: AbortSignal): Promise<T> => {
    const response = await authFetch(`/api/bridge${path}`, { ...init, ...(signal ? { signal } : {}) });
    if (!response.ok) {
      let detail = "";
      try {
        const body = (await response.json()) as { detail?: unknown };
        if (typeof body.detail === "string") detail = `: ${body.detail}`;
      } catch {
        // non-JSON error body — status code alone is still useful
      }
      throw new Error(`${path} returned ${response.status}${detail}`);
    }
    return response.json();
  };
  // Do not impose dashboard deadlines on uploads or streaming lineage work.
  return path.startsWith("/dashboards/") ? boundedRequest(read) : read();
}

/** ``contextFiles``/``contextNotes`` are optional supplementary context the
 * agent can consult via read_context_doc during tracing — for calculated
 * columns whose business rule has no DAX/M-code equivalent at all (e.g. a
 * value pre-computed upstream in a spreadsheet). Never required; omit for a
 * plain report trace. */
export async function uploadReport(file: File, contextFiles?: File[], contextNotes?: string[]): Promise<BridgeSession> {
  const form = new FormData();
  form.append("file", file);
  for (const contextFile of contextFiles ?? []) {
    form.append("context_files", contextFile);
  }
  for (const note of contextNotes ?? []) {
    form.append("context_notes", note);
  }
  return bridgeJson<BridgeSession>("/uploads", { method: "POST", body: form });
}

export type BridgeContextDoc = {
  id: string;
  session_id: string;
  original_filename: string;
  file_kind: string;
  extracted_text: string | null;
  extraction_error: string | null;
  created_at: string;
};

export const listContextDocs = (sessionId: string) =>
  bridgeJson<BridgeContextDoc[]>(`/sessions/${encodeURIComponent(sessionId)}/context-docs`);

/** Adds a free-text note the agent can consult at any point in an active
 * session (not just at upload time) — triggers an immediate resume turn so
 * the agent can act on it right away (see orchestrator.resume_after_note). */
export const addContextNote = (sessionId: string, text: string) =>
  bridgeJson<BridgeContextDoc>(`/sessions/${encodeURIComponent(sessionId)}/notes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });

/** Attaches a supplementary document (Excel/Word/Markdown/PDF/text) at any
 * point in an active session — not just at upload time — triggers an
 * immediate resume turn so the agent can consult it right away (see
 * orchestrator.resume_after_context_doc). */
export const addContextDoc = (sessionId: string, file: File) => {
  const form = new FormData();
  form.append("file", file);
  return bridgeJson<BridgeContextDoc>(`/sessions/${encodeURIComponent(sessionId)}/context-docs`, {
    method: "POST",
    body: form,
  });
};

export const listSessions = () => bridgeJson<BridgeSession[]>("/sessions");

export const deleteSession = (sessionId: string) =>
  bridgeJson<{ ok: boolean }>(`/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });

export const getSession = (sessionId: string) =>
  bridgeJson<BridgeSession>(`/sessions/${encodeURIComponent(sessionId)}`);

export const listCandidates = (sessionId: string) =>
  bridgeJson<BridgeCandidate[]>(`/sessions/${encodeURIComponent(sessionId)}/candidates`);

export const listQuestions = (sessionId: string) =>
  bridgeJson<BridgeQuestion[]>(`/sessions/${encodeURIComponent(sessionId)}/questions`);

/** Confirmed/needs-input/not-reached field congruency for one session — see
 * central_reporting_agent.bridge.coverage for what each bucket means. */
export const getCoverage = (sessionId: string) =>
  bridgeJson<BridgeCoverage>(`/sessions/${encodeURIComponent(sessionId)}/coverage`);

/** The parsed original-report wireframe (pages/visuals/positions), each
 * visual pre-annotated with a live mapped-status. `available: false` means
 * the Report/Layout entry couldn't be parsed for this upload — a wireframe
 * preview just isn't possible, not an error to surface to the user. */
export const getLayout = (sessionId: string) =>
  bridgeJson<BridgeLayout>(`/sessions/${encodeURIComponent(sessionId)}/layout`);

/** Answers a free-text question the agent asked (e.g. "which schema should I
 * look in?") — distinct from resolveMapping, since there's no concrete
 * schema/table yet; the answer just feeds the agent's next investigation turn. */
export const answerQuestion = (sessionId: string, questionId: string, answer: string) =>
  bridgeJson<BridgeQuestion>(
    `/sessions/${encodeURIComponent(sessionId)}/questions/${encodeURIComponent(questionId)}/answer`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ answer }) },
  );

export type ResolveMappingInput = {
  resolved_schema: string;
  resolved_table: string;
  resolved_column?: string;
  candidate_id?: string;
  notes?: string;
};

export type BridgeSearchMatch = {
  schema_name: string;
  table_name: string;
  column_name: string | null;
  score: number;
};

/** Typo-tolerant table/column search for the conversational mapping UI — a
 * read-only lookup, not a resolution; the user still confirms via resolveMapping. */
export const searchMapping = (sessionId: string, fieldId: string, query: string) =>
  bridgeJson<BridgeSearchMatch[]>(
    `/sessions/${encodeURIComponent(sessionId)}/mappings/${encodeURIComponent(fieldId)}/search`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ query }) },
  );

export const resolveMapping = (sessionId: string, fieldId: string, input: ResolveMappingInput) =>
  bridgeJson<BridgeMapping>(
    `/sessions/${encodeURIComponent(sessionId)}/mappings/${encodeURIComponent(fieldId)}/resolve`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) },
  );

export type ResolveMeasureInput = {
  resolved_column: string;
  sql_expression: string;
  candidate_id?: string;
  notes?: string;
};

/** Human approval of one DAX measure's agent-proposed column + SQL
 * aggregate translation — purely additive, never gates session status (see
 * central_reporting_agent.bridge.mappings.resolve_measure). */
export const resolveMeasure = (sessionId: string, fieldId: string, measureName: string, input: ResolveMeasureInput) =>
  bridgeJson<BridgeMeasureMapping>(
    `/sessions/${encodeURIComponent(sessionId)}/mappings/${encodeURIComponent(fieldId)}/measures/${encodeURIComponent(measureName)}/resolve`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) },
  );

/** Human declines a proposed measure translation — permanent for this
 * session; the ingested dashboard shows a table for that value instead of a
 * chart, never silently retried on a later turn. */
export const rejectMeasure = (sessionId: string, fieldId: string, measureName: string) =>
  bridgeJson<{ ok: boolean }>(
    `/sessions/${encodeURIComponent(sessionId)}/mappings/${encodeURIComponent(fieldId)}/measures/${encodeURIComponent(measureName)}/reject`,
    { method: "POST" },
  );

export const ingestSession = (sessionId: string) =>
  bridgeJson<{ id: string; title: string }>(`/sessions/${encodeURIComponent(sessionId)}/ingest`, {
    method: "POST",
  });

/** Resumes a failed session for another turn — for when a turn errored
 * (typically hitting max_turns) before leaving any mapping/question the user
 * could otherwise act on to trigger a resume themselves. */
export const retrySession = (sessionId: string) =>
  bridgeJson<BridgeSession>(`/sessions/${encodeURIComponent(sessionId)}/retry`, { method: "POST" });

export type BridgeQuerySpec = {
  schema_name: string;
  table: string;
  columns?: string[];
  group_by?: string;
  value_expr?: string;
  value_alias?: string;
  /** General grouped shape — used instead of columns/group_by/value_expr
   * when the widget mixes plain group-by columns with multiple aggregated
   * values (e.g. a PowerBI pivotTable). See widget_mapper._table_widget. */
  group_by_columns?: string[];
  value_exprs?: { alias: string; expr: string }[];
  order?: string;
  limit?: number;
  /** The dashboard's global date range (see FiltersBar), applied only when
   * this widget names its own date_column — see routes.py's
   * bridge_dashboard_fetch/_date_filter_where_clause. */
  date_column?: string;
  date_start?: string;
  date_end?: string;
  /** Dashboard custom-filter chips: plain equality on a real column, a
   * semi-join (`via`) for dimensions living on a lookup table, or a
   * presence check (`op`) for derived statuses like Pending/Complete. */
  equals?: {
    column: string;
    value?: string;
    op?: "null" | "notnull";
    via?: { schema: string; table: string; key: string; target: string };
  }[];
};

/** Live re-fetch for one ingested bridgeTable/bridgeChart/bridgeCard widget's
 * own stored binding — replayed on every dashboard render (see
 * useBridgeFetch), never baked in at ingest time. Mirrors dbxFetch's shape
 * exactly, just against Postgres via pg_bridge_connector instead of
 * Databricks — see bridge/routes.py's bridge_dashboard_fetch. */
export const bridgeFetch = (spec: BridgeQuerySpec) =>
  bridgeJson<{ columns: string[]; rows: Record<string, unknown>[] }>("/dashboards/fetch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(spec),
  });

/** Live fetch for a widget bound to a curated adherence PACK (bridgeMatrix,
 * or bridgeTable/bridgeCard carrying a `pack` key) — the widget names WHICH
 * fixed server-authored query runs, never its SQL. See routes.py's
 * bridge_dashboard_pack_fetch / canvas/adherence_packs.py. */
export type BridgePackFilter = NonNullable<BridgeQuerySpec["equals"]>[number];

export const bridgePackFetch = (
  pack: string, basis: "orig" | "upd" = "orig", tolerance = 0, filters?: BridgePackFilter[],
  monthsBack?: number,
  dates?: { dateStart?: string; dateEnd?: string },
) =>
  bridgeJson<{ columns: string[]; rows: Record<string, unknown>[] }>("/dashboards/pack-fetch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      pack, basis, tolerance,
      ...(filters?.length ? { filters } : {}),
      ...(monthsBack ? { months_back: monthsBack } : {}),
      date_start: dates?.dateStart,
      date_end: dates?.dateEnd,
    }),
  });

export type BridgeDataset = {
  schema_name: string;
  table: string;
  dashboards: string[];
  widget_count: number;
};

/** Every ingested dataset any bridge dashboard reads from — the source
 * picker's non-warehouse options (PO adherence today, any future domain). */
export const listBridgeDatasets = () =>
  bridgeJson<BridgeDataset[]>("/dashboards/datasets");

export type PoAdherenceEntityEntry = {
  value: string;
  occurrences?: number;
  /** Curated brand alias (e.g. BRIGATINIB↔ALUNBRIG) — either may be spoken. */
  alias?: string;
  /** Section-specific companion value (plant id, stage description). */
  attribute?: string;
};

/** Live PO-adherence vocabulary (brands + aliases, plants, statuses, stages,
 * markets, site types, event names) — grounds entity recognition so a spoken
 * "brigatinib" resolves as a BRAND, not a request for a site. */
export const getPoAdherenceEntities = () =>
  bridgeJson<Record<string, PoAdherenceEntityEntry[] | unknown>>("/po-adherence/entity-lookup");

export type AdherenceQuickInsertBinding = {
  schemaName: string;
  table: string;
  groupBy: string;
  groupByLabel: string;
  chartTitle: string;
  chartPack: string;
  chartValueExpr: string;
  chartCaption: string;
  cardTitle: string;
  cardPack: string;
  cardValueExpr: string;
  cardCaption: string;
  detailTitle: string;
  detailPack: string;
  detailCaption: string;
  detailColumns: string[];
  detailColumnLabels: Record<string, string>;
  detailColorRules: Record<string, "lateness" | "status" | "adherence">;
};

/** The Order Adherence +CHARTS quick-insert bindings (Days Late · Release /
 * Delivery), sourced from the same crosswalk the curated Pred Overview
 * replica uses — the menu never hardcodes these column names itself. */
export const getAdherenceQuickInserts = () =>
  bridgeJson<{ release: AdherenceQuickInsertBinding; delivery: AdherenceQuickInsertBinding }>(
    "/po-adherence/quick-inserts",
  );

export type BridgeColumnInfo = { name: string; data_type: string };

/** Real columns of one ingested widget's own table — used by PropertiesPanel
 * to offer a real dropdown when a human sets a widget's date_column, rather
 * than a free-text field with no idea what columns actually exist. */
export const describeBridgeTable = (schemaName: string, table: string) =>
  bridgeJson<{ columns: BridgeColumnInfo[] }>(
    `/dashboards/describe?schema_name=${encodeURIComponent(schemaName)}&table=${encodeURIComponent(table)}`,
  );

export type BridgeFilterCandidate = {
  id: string;
  label: string;
  column: string;
  via?: { schema: string; table: string; key: string; target: string };
  options: string[];
  freeText?: boolean;
  presence?: Record<string, "null" | "notnull">;
  seeded?: boolean;
};

/** Live global-filter chips for a bridge dashboard's schema — the
 * PowerBI-slicer parity feed. Options come straight from the current data
 * (server-cached entity vocabulary), so the FiltersBar can keep a
 * dashboard's chips in step with the data and its widget set instead of
 * freezing them at ingest — see routes.py's filter-candidates route and
 * sandbox-store's syncSeededCustomFilters. */
export type BridgeFilterContext = {
  family: "md" | "md_primary" | "ud" | "ud_primary";
  basis: "orig" | "upd";
  brand?: string;
  stage?: string;
  plant_nm?: string;
  plant_id?: string;
  batch?: string;
  status?: string;
  date_start?: string;
  date_end?: string;
};

export const getBridgeFilterCandidates = (schemaName: string, context?: BridgeFilterContext) =>
  bridgeJson<{ filters: BridgeFilterCandidate[] }>(
    context ? "/dashboards/filter-options" : `/dashboards/filter-candidates?schema_name=${encodeURIComponent(schemaName)}`,
    context ? {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ schema_name: schemaName, ...context }),
    } : undefined,
  );
