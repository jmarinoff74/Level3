"use client";

/**
 * Convenience SWR hooks for the central-reporting-agent REST surface (metric
 * warehouse + DBX). Each one keys on the fully-qualified filter set so SWR
 * cache-shares matching calls across widgets on the same dashboard.
 */

import useSWR from "swr";
import {
  bridgeFetch,
  bridgePackFetch,
  describeBridgeTable,
  getAdherenceQuickInserts,
  getBridgeFilterCandidates,
  getPoAdherenceEntities,
  listBridgeDatasets,
  type BridgeDataset,
  type BridgeFilterCandidate,
  type BridgeFilterContext,
  type BridgePackFilter,
  type BridgeQuerySpec,
  type PoAdherenceEntityEntry,
} from "./bridge-api";
import {
  dbxFetch,
  domainDatasets,
  domainQuery,
  fetchAppConfig,
  fetchDashboardReadiness,
  fetchDbxEntities,
  fetchDbxInvestigations,
  fetchDbxInvestigationsTrend,
  fetchDbxMicrobiologyTrend,
  fetchDbxSummary,
  fetchDbxTables,
  fetchEntities,
  fetchLeaderboard,
  fetchMetricForecast,
  fetchMetricHeatmap,
  fetchMetricTrend,
  fetchMetrics,
  fetchPersona,
  fetchSummary,
  type AppConfig,
  type PersonaInfo,
  type DashboardReadiness,
  type DbxEntityKind,
  type DbxQuerySpec,
  type DbxSummary,
  type DbxTable,
  type EntityKind,
  type EntityFilters,
  type EntityValue,
  type HeatmapRowKind,
  type Investigation,
  type InvestigationTrendPoint,
  type Leaderboard,
  type MetricForecast,
  type MetricHeatmap,
  type MetricSlice,
  type MetricTrend,
  type MicrobiologyReading,
  type Summary,
  type DomainQuerySpec,
  type DomainResultSet,
} from "./api";

// Warehouse data only refreshes when ETL runs, so polling every few seconds
// is wasted work and competes with the /chatkit SSE stream. Stretch the
// cadence and let SSE (LiveFeed) provide the real-time feel.
const REFRESH_MS = 60_000;

// Dashboards must never show stale numbers, so revalidation is unconditional:
// on mount, on tab focus and on reconnect, in addition to the timer. The
// dedupe window keeps a burst of remounts down to one request.
const COMMON_SWR = {
  refreshInterval: REFRESH_MS,
  refreshWhenHidden: false,
  revalidateOnFocus: true,
  revalidateOnReconnect: true,
  revalidateIfStale: true,
  dedupingInterval: 5_000,
} as const;

// Keep same-key data on failed refreshes; never substitute another filter's
// values. Reconnect/mount still refresh, but tab focus must not stampede SQL.
const BRIDGE_SWR = {
  ...COMMON_SWR,
  revalidateOnFocus: false,
  dedupingInterval: 30_000,
  shouldRetryOnError: false,
  keepPreviousData: false,
} as const;

export function useSummary() {
  return useSWR<Summary>("/api/summary", fetchSummary, COMMON_SWR);
}

export function useAppConfig() {
  // The app rail comes from here, and a domain can be switched off at runtime,
  // so poll on the same cadence as the backend's feature-flag refresh.
  return useSWR<AppConfig>("/api/app-config", fetchAppConfig, COMMON_SWR);
}

export function usePersona() {
  // Personalization: absent/failed persona must read as "not onboarded yet"
  // and never block a surface — consumers treat undefined data as defaults.
  return useSWR<PersonaInfo>("/api/persona", fetchPersona, {
    ...COMMON_SWR,
    refreshInterval: REFRESH_MS * 5,
    shouldRetryOnError: false,
  });
}

export function useDashboardReadiness() {
  return useSWR<DashboardReadiness>("/api/dashboards/readiness", fetchDashboardReadiness, {
    ...COMMON_SWR,
    refreshInterval: REFRESH_MS * 5,
  });
}

export function useMetrics(filters: {
  metricName?: string;
  opu?: string;
  site?: string;
  brand?: string;
  category?: string;
  rangeCd?: string;
  hasActual?: boolean;
  limit?: number;
} = {}) {
  const key = [
    "metrics",
    filters.metricName ?? "",
    filters.opu ?? "",
    filters.site ?? "",
    filters.brand ?? "",
    filters.category ?? "",
    filters.rangeCd ?? "",
    filters.hasActual ? "1" : "0",
    filters.limit ?? "",
  ].join("|");
  return useSWR<MetricSlice[]>(
    key,
    () =>
      fetchMetrics({
        metric_name: filters.metricName,
        opu: filters.opu,
        site: filters.site,
        brand: filters.brand,
        category: filters.category,
        range_cd: filters.rangeCd,
        has_actual: filters.hasActual,
        limit: filters.limit,
      }),
    COMMON_SWR,
  );
}

export function useLeaderboard(filters: {
  metric: string;
  dimension?: "site" | "brand" | "opu";
  period?: string;
  direction?: "best" | "worst";
  limit?: number;
}) {
  // Null key = disabled — lets a caller that only sometimes needs a
  // leaderboard (the generic chart widget) keep the hook unconditional.
  const key = !filters.metric
    ? null
    : [
        "lb",
        filters.metric,
        filters.dimension ?? "site",
        filters.period ?? "",
        filters.direction ?? "best",
        filters.limit ?? 8,
      ].join("|");
  return useSWR<Leaderboard>(key, () => fetchLeaderboard(filters), {
    refreshInterval: REFRESH_MS,
  });
}

export function useMetricTrend(filters: {
  metricName?: string;
  opu?: string;
  site?: string;
  rangeCd?: string;
  startDate?: string;
  endDate?: string;
}) {
  const enabled = !!filters.metricName;
  const key = !enabled
    ? null
    : [
        "trend",
        filters.metricName,
        filters.opu ?? "",
        filters.site ?? "",
        filters.rangeCd ?? "",
        filters.startDate ?? "",
        filters.endDate ?? "",
      ].join("|");
  return useSWR<MetricTrend>(
    key,
    () =>
      fetchMetricTrend({
        metric_name: filters.metricName!,
        opu: filters.opu,
        site: filters.site,
        range_cd: filters.rangeCd,
        start_date: filters.startDate,
        end_date: filters.endDate,
      }),
    COMMON_SWR,
  );
}

export function useMetricForecast(filters: {
  metricName?: string;
  opu?: string;
  site?: string;
  rangeCd?: string;
  horizon?: number;
}) {
  const enabled = !!filters.metricName;
  const key = !enabled
    ? null
    : [
        "forecast",
        filters.metricName,
        filters.opu ?? "",
        filters.site ?? "",
        filters.rangeCd ?? "",
        filters.horizon ?? "",
      ].join("|");
  return useSWR<MetricForecast>(
    key,
    () =>
      fetchMetricForecast({
        metric_name: filters.metricName!,
        opu: filters.opu,
        site: filters.site,
        range_cd: filters.rangeCd,
        horizon: filters.horizon,
      }),
    COMMON_SWR,
  );
}

export function useMetricHeatmap(filters: {
  rowKind?: HeatmapRowKind;
  metricName?: string;
  opu?: string;
  site?: string;
  brand?: string;
  category?: string;
  rangeCd?: string;
  startDate?: string;
  endDate?: string;
  periods?: number;
  /** false = don't fetch (null SWR key) — for callers whose need for the
   * heatmap depends on widget config (ribbon charts, decomposition levels). */
  enabled?: boolean;
}) {
  const key = filters.enabled === false ? null : [
    "heatmap",
    filters.rowKind ?? "metric_nm",
    filters.metricName ?? "",
    filters.opu ?? "",
    filters.site ?? "",
    filters.brand ?? "",
    filters.category ?? "",
    filters.rangeCd ?? "",
    filters.startDate ?? "",
    filters.endDate ?? "",
    filters.periods ?? 18,
  ].join("|");
  return useSWR<MetricHeatmap>(
    key,
    () =>
      fetchMetricHeatmap({
        row_kind: filters.rowKind,
        metric_name: filters.metricName,
        opu: filters.opu,
        site: filters.site,
        brand: filters.brand,
        category: filters.category,
        range_cd: filters.rangeCd,
        start_date: filters.startDate,
        end_date: filters.endDate,
        periods: filters.periods,
      }),
    COMMON_SWR,
  );
}

export function useEntities(kind: EntityKind, query?: string, filters: EntityFilters = {}, enabled = true) {
  const filterKey = [
    filters.metricName ?? "",
    filters.opu ?? "",
    filters.site ?? "",
    filters.brand ?? "",
    filters.category ?? "",
    filters.rangeCd ?? "",
    filters.period ?? "",
    filters.hasActual ? "1" : "",
  ].join("|");
  return useSWR<EntityValue[]>(
    enabled ? ["entities", kind, query ?? "", filterKey].join("|") : null,
    () => fetchEntities(kind, query, 200, filters),
    { ...COMMON_SWR, refreshInterval: REFRESH_MS * 6 }, // entities barely change
  );
}

/** Pick the latest value for a metric slice — convenience for KPI / gauge cards. */
export function useMetricLatest(filters: {
  metricName?: string;
  opu?: string;
  site?: string;
  period?: string;
}): { value: number | null; target: number | null; period: string | null; loading: boolean } {
  const t = useMetricTrend({
    metricName: filters.metricName,
    opu: filters.opu,
    site: filters.site,
    startDate: filters.period,
    endDate: filters.period,
  });
  const rows = t.data?.rows ?? [];
  // If a period was specified we already constrained the query.
  // Otherwise pull the last row by date.
  if (rows.length === 0) {
    return { value: null, target: null, period: null, loading: t.isLoading };
  }
  const last = rows[rows.length - 1];
  return {
    value: last.actual ?? null,
    target: last.target ?? null,
    period: last.period,
    loading: false,
  };
}

// ---------------------------------------------------------------------------
// DBX (Databricks/EDB) hooks
// ---------------------------------------------------------------------------

export function useDbxSummary() {
  return useSWR<DbxSummary>("/api/dbx/summary", fetchDbxSummary, COMMON_SWR);
}

export function useDbxInvestigations(filters: {
  status?: string;
  owningGroup?: string;
  resultClassification?: string;
  limit?: number;
} = {}) {
  const key = [
    "investigations",
    filters.status ?? "",
    filters.owningGroup ?? "",
    filters.resultClassification ?? "",
    filters.limit ?? "",
  ].join("|");
  return useSWR<Investigation[]>(
    key,
    () =>
      fetchDbxInvestigations({
        status: filters.status,
        owning_group: filters.owningGroup,
        result_classification: filters.resultClassification,
        limit: filters.limit,
      }),
    COMMON_SWR,
  );
}

export function useDbxInvestigationsTrend(filters: { owningGroup?: string; status?: string } = {}) {
  const key = ["investigations-trend", filters.owningGroup ?? "", filters.status ?? ""].join("|");
  return useSWR<InvestigationTrendPoint[]>(
    key,
    () => fetchDbxInvestigationsTrend({ owning_group: filters.owningGroup, status: filters.status }),
    COMMON_SWR,
  );
}

export function useDbxMicrobiologyTrend(filters: {
  testType?: string;
  site?: string;
  limit?: number;
} = {}) {
  const key = ["microbiology-trend", filters.testType ?? "", filters.site ?? "", filters.limit ?? ""].join("|");
  return useSWR<MicrobiologyReading[]>(
    key,
    () => fetchDbxMicrobiologyTrend({ test_type: filters.testType, site: filters.site, limit: filters.limit }),
    COMMON_SWR,
  );
}

export function useDbxTables() {
  return useSWR<DbxTable[]>("/api/dbx/tables", fetchDbxTables, {
    ...COMMON_SWR,
    refreshInterval: REFRESH_MS * 6,
  });
}

export function useDbxEntities(kind: DbxEntityKind) {
  return useSWR<string[]>(
    ["dbx-entities", kind].join("|"),
    () => fetchDbxEntities(kind),
    { ...COMMON_SWR, refreshInterval: REFRESH_MS * 6 }, // entities barely change
  );
}

/** Structured (non-NL) fetch — powers Sandbox dbxChart/dbxTable widgets, which
 * store an explicit table/filters spec rather than a natural-language question. */
export function useDbxFetch(spec: DbxQuerySpec | null) {
  const key = spec?.table ? ["dbx-fetch", JSON.stringify(spec)].join("|") : null;
  return useSWR<{ table: string; rows: Record<string, unknown>[] }>(
    key,
    () => dbxFetch(spec as DbxQuerySpec),
    COMMON_SWR,
  );
}

/** Live re-fetch for a Source Bridge-ingested bridgeTable/bridgeChart/
 * bridgeCard widget's own stored binding — same "client self-fetches, no
 * baked data" contract as useDbxFetch, just against Postgres via
 * pg_bridge_connector. */
export function useBridgeFetch(spec: BridgeQuerySpec | null) {
  const key = spec?.table ? ["bridge-fetch", JSON.stringify(spec)].join("|") : null;
  return useSWR<{ columns: string[]; rows: Record<string, unknown>[] }>(
    key,
    () => bridgeFetch(spec as BridgeQuerySpec),
    BRIDGE_SWR,
  );
}

/** Live fetch for a widget bound to a curated adherence pack (bridgeMatrix,
 * or bridgeTable/bridgeCard with a `pack` key) — same live-refresh contract
 * as useBridgeFetch; the pack id is the whole spec. */
export function useBridgePackFetch(
  pack: string | null | undefined,
  basis: "orig" | "upd" = "orig",
  tolerance = 0,
  filters?: BridgePackFilter[],
  monthsBack?: number,
  dates?: { dateStart?: string; dateEnd?: string },
) {
  const filterKey = filters?.length ? JSON.stringify(filters) : "";
  const key = pack ? ["bridge-pack-fetch", pack, basis, tolerance, filterKey, monthsBack ?? "", dates?.dateStart ?? "", dates?.dateEnd ?? ""].join("|") : null;
  return useSWR<{ columns: string[]; rows: Record<string, unknown>[] }>(
    key,
    () => bridgePackFetch(pack as string, basis, tolerance, filters, monthsBack, dates),
    {
      ...BRIDGE_SWR,
      // A timed-out HTTP waiter does not cancel the shared server cache fill.
      // Retry twice so a slow cold fill can be collected; never retry auth or
      // validation errors, and never loop indefinitely on a failing backend.
      shouldRetryOnError: (error: Error) => /returned 504/.test(error.message),
      errorRetryCount: 2,
      errorRetryInterval: 5_000,
    },
  );
}

/** Live filter chips for a bridge dashboard's schema (PowerBI-slicer
 * parity): options reflect values that actually exist in the data right
 * now. Pass null while the dashboard has no bridge widgets — the fetch
 * (and hence any chip seeding) simply doesn't happen. The candidate feed
 * is keyed by selections/page/date basis, with a six-hour server cache for
 * dependent PO-adherence options. No previous-key data is shown while a
 * new combination loads. Other schemas retain the legacy candidate feed. */
export function useBridgeFilterCandidates(schemaName: string | null, context?: BridgeFilterContext) {
  return useSWR<{ filters: BridgeFilterCandidate[] }>(
    schemaName ? ["bridge-filter-candidates", schemaName, JSON.stringify(context ?? {})].join("|") : null,
    () => getBridgeFilterCandidates(schemaName as string, context),
    { ...BRIDGE_SWR, refreshInterval: 6 * 60 * 60 * 1000, keepPreviousData: false },
  );
}

/** Live PO-adherence vocabulary — server-cached 15min; changes only with the
 * daily ETL, so one fetch per session (with a slow refresh) is plenty. */
export function usePoAdherenceEntities() {
  return useSWR<Record<string, PoAdherenceEntityEntry[] | unknown>>(
    "po-adh-entities",
    getPoAdherenceEntities,
    { ...COMMON_SWR, refreshInterval: REFRESH_MS * 15 },
  );
}

/** The Order Adherence +CHARTS quick-insert bindings — sourced from the
 * backend crosswalk, not hardcoded in the menu. Changes only if the pack
 * definitions change, so a long dedupe window is fine. */
export function useAdherenceQuickInserts() {
  return useSWR("adherence-quick-inserts", getAdherenceQuickInserts, {
    revalidateOnFocus: false,
    dedupingInterval: 5 * 60 * 1000,
  });
}

/** Every ingested Source Bridge dataset — the generic chart's non-warehouse
 * source options. Changes only on ingest, so a slow refresh is fine. */
export function useBridgeDatasets() {
  return useSWR<BridgeDataset[]>("bridge-datasets", listBridgeDatasets, {
    ...COMMON_SWR,
    refreshInterval: REFRESH_MS * 6,
  });
}

/** A bridge widget's own real columns — used by PropertiesPanel's
 * date_column picker. Static per schema/table (doesn't need the 60s live
 * refresh other bridge data does), so a longer dedupe window is fine. */
export function useBridgeDescribe(schemaName: string | undefined, table: string | undefined) {
  const key = schemaName && table ? ["bridge-describe", schemaName, table].join("|") : null;
  return useSWR(key, () => describeBridgeTable(schemaName as string, table as string), {
    revalidateOnFocus: false,
    dedupingInterval: 5 * 60 * 1000,
  });
}

/** The datasets a domain offers now; some appear only where their source is configured. */
export function useDomainDatasets(domainId: string) {
  return useSWR(["domain-datasets", domainId].join("|"), () => domainDatasets(domainId), COMMON_SWR);
}

/** Live read of any domain dataset through the generic QuerySpec contract.
 * Pass null to skip the fetch (e.g. before a filter is chosen). */
export function useDomainQuery(domainId: string, spec: DomainQuerySpec | null) {
  const key = spec ? ["domain-query", domainId, JSON.stringify(spec)].join("|") : null;
  return useSWR<DomainResultSet>(key, () => domainQuery(domainId, spec as DomainQuerySpec), COMMON_SWR);
}
