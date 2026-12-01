"use client";

/**
 * Home-page ("/") snapshot state — mirrors dashboard-context.ts so the chat
 * agent can see what's actually rendered on the Home page instead of only
 * ever seeing Sandbox. Home-page components push into this store as their
 * own SWR data resolves; agent-tools.ts reads it synchronously when
 * attaching context to a tool result.
 *
 * Home renders two independent sections — the metric warehouse (unprefixed
 * types/setters below) and Databricks/EDB (`Edb`-prefixed) — each with its
 * own KPI cards / featured trend / summary, since the two domains' shapes
 * don't overlap. `appConfig` is shared: one `/api/app-config` call already
 * returns fields for both domains, so there is only ever one `setHomeAppConfig`
 * call building one combined object, rather than two calls racing to
 * overwrite each other.
 */

export type HomeKpiCard = {
  metricId: string;
  metricName: string;
  opu?: string | null;
  category?: string | null;
  period?: string | null;
  value: number | null;
  target: number | null;
  delta: number | null;
  tone: "positive" | "warning" | "critical" | "neutral";
};

export type HomeLeaderboardRow = {
  rank: number;
  name: string;
  value: number | null;
  target?: number | null;
};

export type HomeLeaderboardPanel = {
  metric: string;
  dimension: string;
  direction: string;
  period: string | null;
  lowerIsBetter: boolean;
  rows: HomeLeaderboardRow[];
};

export type HomeGroupCoverageRow = {
  group: string;
  metricCount: number;
  sliceCount: number;
};

export type HomeProductRow = {
  metricId: string;
  metricName: string;
  opu?: string | null;
  category?: string | null;
  period?: string | null;
  actual: number | null;
};

export type HomeFeaturedTrend = {
  metricName: string;
  opu?: string | null;
  variant: "area" | "line";
  pointCount: number;
  firstPeriod?: string | null;
  lastPeriod?: string | null;
  lastValue?: number | null;
  deltaPct?: number | null;
  metricOptions: string[];
};

export type HomeSummary = {
  distinctMetrics: number;
  metricSlices: number;
  brands: number;
  sites: number;
  observations: number;
  latestPeriod: string | null;
  categories: string[];
};

// --- Databricks (EDB) side ---------------------------------------------

export type EdbHomeKpiCard = {
  key: string;
  label: string;
  value: number | null;
  tone: "positive" | "warning" | "critical" | "neutral";
};

export type EdbHomeFeaturedTrend = {
  testType: string;
  site?: string | null;
  pointCount: number;
  firstPeriod?: string | null;
  lastPeriod?: string | null;
  lastValue?: number | null;
  alertLimit?: number | null;
  actionLimit?: number | null;
};

export type EdbHomeInvestigationRow = {
  prId: number;
  title: string;
  status: string;
  owningGroup?: string | null;
  resultClassification?: string | null;
  openedDate?: string | null;
};

export type EdbHomeSummary = {
  openInvestigations: number;
  closedInvestigations: number;
  total: number;
  tamcOutOfLimit: number;
  tymcOutOfLimit: number;
};

// --- Shared -------------------------------------------------------------

export type HomeAppConfig = {
  dataSourceLabel?: string | null;
  businessUnitLabel?: string | null;
  defaultFeaturedMetric?: string | null;
  defaultOpu?: string | null;
  dbxDataSourceLabel?: string | null;
  dbxWarehouseLabel?: string | null;
  defaultTestType?: string | null;
  defaultSite?: string | null;
  defaultOwningGroup?: string | null;
};

export type HomeContext = {
  route: "/";
  summary: HomeSummary | null;
  appConfig: HomeAppConfig | null;
  featuredTrend: HomeFeaturedTrend | null;
  kpiCards: HomeKpiCard[];
  leaderboards: HomeLeaderboardPanel[];
  groupCoverage: HomeGroupCoverageRow[];
  productsTable: { rowCount: number; rows: HomeProductRow[] };
  edbSummary: EdbHomeSummary | null;
  edbFeaturedTrend: EdbHomeFeaturedTrend | null;
  edbKpiCards: EdbHomeKpiCard[];
  edbInvestigationsTable: { rowCount: number; rows: EdbHomeInvestigationRow[] };
  updatedAt: number;
};

const MAX_PRODUCT_ROWS = 15;
const MAX_INVESTIGATION_ROWS = 15;

let state: HomeContext = {
  route: "/",
  summary: null,
  appConfig: null,
  featuredTrend: null,
  kpiCards: [],
  leaderboards: [],
  groupCoverage: [],
  productsTable: { rowCount: 0, rows: [] },
  edbSummary: null,
  edbFeaturedTrend: null,
  edbKpiCards: [],
  edbInvestigationsTable: { rowCount: 0, rows: [] },
  updatedAt: 0,
};

export function getHomeContext(): HomeContext {
  return state;
}

export function setHomeSummary(summary: HomeSummary | null): void {
  state = { ...state, summary, updatedAt: Date.now() };
}

export function setHomeAppConfig(appConfig: HomeAppConfig | null): void {
  state = { ...state, appConfig, updatedAt: Date.now() };
}

export function setHomeFeaturedTrend(trend: HomeFeaturedTrend | null): void {
  state = { ...state, featuredTrend: trend, updatedAt: Date.now() };
}

export function setHomeKpiCards(cards: HomeKpiCard[]): void {
  state = { ...state, kpiCards: cards, updatedAt: Date.now() };
}

/** Leaderboard panels publish independently (one per metric); merge by metric name. */
export function setHomeLeaderboardPanel(panel: HomeLeaderboardPanel): void {
  const rest = state.leaderboards.filter((p) => p.metric !== panel.metric);
  state = { ...state, leaderboards: [...rest, panel], updatedAt: Date.now() };
}

export function setHomeGroupCoverage(rows: HomeGroupCoverageRow[]): void {
  state = { ...state, groupCoverage: rows, updatedAt: Date.now() };
}

export function setHomeProductsTable(rows: HomeProductRow[]): void {
  state = {
    ...state,
    productsTable: { rowCount: rows.length, rows: rows.slice(0, MAX_PRODUCT_ROWS) },
    updatedAt: Date.now(),
  };
}

export function setEdbSummary(summary: EdbHomeSummary | null): void {
  state = { ...state, edbSummary: summary, updatedAt: Date.now() };
}

export function setEdbFeaturedTrend(trend: EdbHomeFeaturedTrend | null): void {
  state = { ...state, edbFeaturedTrend: trend, updatedAt: Date.now() };
}

export function setEdbKpiCards(cards: EdbHomeKpiCard[]): void {
  state = { ...state, edbKpiCards: cards, updatedAt: Date.now() };
}

export function setEdbInvestigationsTable(rows: EdbHomeInvestigationRow[]): void {
  state = {
    ...state,
    edbInvestigationsTable: { rowCount: rows.length, rows: rows.slice(0, MAX_INVESTIGATION_ROWS) },
    updatedAt: Date.now(),
  };
}
