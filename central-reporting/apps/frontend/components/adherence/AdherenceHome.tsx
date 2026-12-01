"use client";

/**
 * The Order Adherence application's homepage. Everything on it reads LIVE
 * from the ingested PO-adherence dataset through the same governed paths the
 * dashboards use (curated packs, generic bridge fetch, entity vocabulary).
 */

import type Highcharts from "highcharts";
import dynamic from "next/dynamic";
import Link from "next/link";
import { ArrowRight, Clock, Loader2, PackageCheck, SlidersHorizontal, Truck, Upload } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { batchLatenessOptions, batchLatenessCaption, batchChartFilters, plantTrendOptions, signalTrendChart, coverageChart, sdnWeeklyChart, BATCH_STAGE_OPTIONS, BATCH_STAGE_CODES, stageStatuses, normalizeBatchStatus, statusDimension, statusColor } from "@/lib/adherence-charts";
import { AdherenceReport } from "./AdherenceReport";
import { ChatAwareContainer } from "@/components/ChatAwareContainer";
import { DashboardHeader } from "@/components/DashboardHeader";
import { ToleranceSlider } from "@/components/sandbox/FiltersBar";
import { baseDashboardChart, CHART_MINT, CHART_MUTED } from "@/lib/chart-options";
import { removeAdherenceCard, removeAdherenceChart, setAdherenceCard, setAdherenceChart, setAdherenceView, summarizeChartOptions } from "@/lib/adherence-context";
import { useAuth } from "@/lib/auth";
import { useTheme } from "@/lib/theme-state";
import type { PoAdherenceEntityEntry } from "@/lib/bridge-api";
import { presetRange, weeksBackRange } from "@/lib/dashboard-dates";
import {
  useBridgeFetch,
  useBridgePackFetch,
  useBridgeFilterCandidates,
  usePoAdherenceEntities,
  useAppConfig,
} from "@/lib/use-reporting-api";

// Client-supplied wording for the FG status mix.
const FG_STATUS_CAPTION = "Status as of today. Count reflects distinct material numbers. Urgent: Projected delivery to LOC occurs after stockout; Priority: Projected delivery occurs after falling below safety stock but before stock out. In Progress: Projected delivery occurs before falling below safety stock level.";

const GenericChart = dynamic(
  () => import("../GenericChart").then((m) => ({ default: m.GenericChart })),
  { ssr: false },
);

type Basis = "orig" | "upd";
type View = "delivery" | "release" | "signals";
type Row = Record<string, unknown>;
const EMPTY_FILTERS = { brand: "", plant_name: "", plant_id: "", stage: "", batch: "", status: "" };

// Batch-record data-quality flag — distinct from the Pending/Complete
// workflow state — that must never surface on any widget (client requirement).
const HIDDEN_STATUSES = new Set(["incomplete"]);

function dropIncomplete(rows: Row[]): Row[] {
  return rows.filter((r) => !HIDDEN_STATUSES.has(String(r.batch_stat_desc ?? "").trim().toLowerCase()));
}

const MONTHS_PRESETS = [
  { label: "3M", months: 3 },
  { label: "6M", months: 6 },
  { label: "12M", months: 12 },
] as const;

/** Default window of the weekly SDN/WL coverage trend, in ISO weeks including the current one. */
const SDN_WEEKS_DEFAULT = 26;

function formatDays(raw: unknown): string {
  if (raw == null) return "—";
  const value = typeof raw === "number" ? raw : Number(raw);
  if (!Number.isFinite(value)) return "—";
  return Number.isInteger(value) ? value.toString() : value.toFixed(2);
}

/** Recombine per-group averages into one figure using the group sizes. */
function weightedAvg(rows: Row[]): { value: number | null; n: number } {
  let sum = 0;
  let n = 0;
  for (const r of rows) {
    const v = Number(r.value);
    const c = Number(r.n);
    if (!Number.isFinite(v) || !Number.isFinite(c) || c <= 0) continue;
    sum += v * c;
    n += c;
  }
  return { value: n > 0 ? sum / n : null, n };
}

function StatCard({
  icon, label, value, hint, controls,
}: Readonly<{ icon: React.ReactNode; label: string; value: string; hint: string; controls?: React.ReactNode }>) {
  // The widget-specific word ("delivery" / "QA release") reads bolder than
  // the generic "Avg days late ·" prefix, so the two top cards scan fast.
  const [prefix, emphasis] = label.includes("·")
    ? [label.slice(0, label.lastIndexOf("·")).trim(), label.slice(label.lastIndexOf("·") + 1).trim()]
    : [label, ""];
  useEffect(() => {
    setAdherenceCard({ label, value, hint });
    return () => removeAdherenceCard(label);
  }, [label, value, hint]);
  return (
    <div className="surface-soft p-5">
      <div className="flex items-center gap-2 text-[var(--mint)]">
        {icon}
        <span className="kicker">
          {emphasis ? (
            <>{prefix} · <span className="font-bold text-[var(--bone)]">{emphasis}</span></>
          ) : (
            label
          )}
        </span>
      </div>
      <div className="hero-num mt-3">{value}</div>
      <div className="mt-2 text-[11px] text-[var(--muted)]">{hint}</div>
      {controls && <div className="mt-2.5 flex flex-wrap gap-2">{controls}</div>}
    </div>
  );
}

function MiniSelect({
  label, value, options, onChange, disabled = false, allowAll = true,
}: Readonly<{ label: string; value: string; options: string[]; onChange: (v: string) => void; disabled?: boolean; allowAll?: boolean }>) {
  return (
    <label className="flex items-center gap-1 text-[10.5px] text-[var(--bone-soft)]">
      <span className="font-mono text-[9.5px] uppercase tracking-wider text-[var(--muted)]">{label}</span>
      <select
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        className="bg-transparent border border-[var(--line-hi)] rounded-md px-1.5 py-0.5 text-[10.5px] text-[var(--bone)] hover:border-[var(--bone-soft)] focus:border-[var(--mint)] outline-none cursor-pointer max-w-[130px]"
      >
        {allowAll && <option value="" className="bg-[var(--ink-soft)]">all</option>}
        {value && !options.includes(value) && <option value={value}>{value} (unavailable in this scope)</option>}
        {options.map((o) => (
          <option key={o} value={o} className="bg-[var(--ink-soft)]">{o}</option>
        ))}
      </select>
    </label>
  );
}

function ChartPanel({
  kicker, title, options, height = 280, className, caption, controls, request,
}: Readonly<{ kicker: string; title: string; options: Highcharts.Options | null; height?: number; className?: string; caption?: string; controls?: React.ReactNode; request: { isLoading: boolean; error?: unknown; mutate: () => Promise<unknown> } }>) {
  const status = options ? "ready" : request.error ? "error" : request.isLoading ? "loading" : "empty";
  useEffect(() => {
    const summary = options ? summarizeChartOptions(options) : { series: [], truncated: false };
    setAdherenceChart({ kicker, title, caption, status, ...summary });
    return () => removeAdherenceChart(title);
  }, [kicker, title, caption, status, options]);
  return (
    <div className={`surface-soft min-w-0 p-4 ${className ?? ""}`}>
      <div className="kicker">[ {kicker} ]</div>
      <div className="font-display-stand text-[18px] mt-0.5">{title}</div>
      {caption && <p className="text-xs text-[var(--muted)] mt-1">{caption}</p>}
      {controls && <div className="mt-3 flex flex-wrap gap-3">{controls}</div>}
      <div style={{ height }} className="mt-2">
        {options ? <GenericChart options={options} /> : request.error ? (
          <div role="alert" className="text-xs text-[var(--muted)] p-6">
            Could not load this chart. <button className="underline text-[var(--mint)]" onClick={() => void request.mutate()}>Retry chart</button>
          </div>
        ) : request.isLoading ? (
          <div role="status" aria-label="Loading chart" className="p-6 text-[var(--mint)]">
            <Loader2 size={16} className="animate-spin" aria-hidden="true" />
          </div>
        ) : <div className="text-xs text-[var(--muted)] p-6">No matching data for the selected filters.</div>}
      </div>
    </div>
  );
}

/** Column chart of 0-100 percentages with delivery counts in the tooltip. */
function pctColumnOptions(rows: Row[], seriesName: string): Highcharts.Options | null {
  if (rows.length === 0) return null;
  const options = baseDashboardChart("column");
  options.legend = { enabled: false };
  options.xAxis = {
    ...(options.xAxis as Highcharts.XAxisOptions),
    categories: rows.map((r) => String(r.label ?? "")),
    labels: { rotation: -30, style: { fontSize: "9.5px" } },
  };
  options.yAxis = {
    ...(options.yAxis as Highcharts.YAxisOptions),
    min: 0,
    max: 100,
    startOnTick: false,
    endOnTick: false,
    labels: { format: "{value}%", style: { color: CHART_MUTED, fontSize: "10px" } },
  };
  options.tooltip = {
    ...options.tooltip,
    pointFormat: "<b>{point.y:.1f}%</b> on time · {point.custom.n} completed deliveries",
  };
  options.series = [{
    type: "column",
    name: seriesName,
    data: rows.map((r) => ({ y: Number(r.value) || 0, custom: { n: Number(r.total_count) || 0 } })),
    color: CHART_MINT,
    borderRadius: 2,
    dataLabels: { enabled: true, format: "{y:.0f}%", style: { fontSize: "9px", textOutline: "none" } },
  }] as Highcharts.SeriesOptionsType[];
  return options;
}

/** Column chart of a per-group weighted average days-late, from an
 * already-fetched breakdown pack's (label, value, n) rows — no extra fetch. */
function avgDaysLateGroupOptions(rows: Row[], groupKey: string, seriesName: string): Highcharts.Options | null {
  const groups = new Map<string, { sum: number; n: number }>();
  for (const r of rows) {
    const key = String(r[groupKey] ?? "").trim();
    const v = Number(r.value);
    const c = Number(r.n);
    if (!key || !Number.isFinite(v) || !Number.isFinite(c) || c <= 0) continue;
    const g = groups.get(key) ?? { sum: 0, n: 0 };
    g.sum += v * c;
    g.n += c;
    groups.set(key, g);
  }
  const entries = [...groups.entries()]
    .map(([label, g]) => ({ label, value: g.sum / g.n, n: g.n }))
    .sort((a, b) => b.n - a.n)
    .slice(0, 20);
  if (entries.length === 0) return null;
  const options = baseDashboardChart("column");
  options.legend = { enabled: false };
  options.xAxis = {
    ...(options.xAxis as Highcharts.XAxisOptions),
    categories: entries.map((e) => e.label),
    labels: { rotation: -30, style: { fontSize: "9.5px" } },
  };
  options.tooltip = {
    ...options.tooltip,
    pointFormat: "<b>{point.y:.2f} days</b> avg · {point.custom.n} completed usage decisions",
  };
  options.series = [{
    type: "column",
    name: seriesName,
    data: entries.map((e) => ({ y: Number(e.value.toFixed(2)), custom: { n: e.n } })),
    color: CHART_MINT,
    borderRadius: 2,
    dataLabels: { enabled: true, format: "{y:.1f}d", style: { fontSize: "9px", textOutline: "none" } },
  }] as Highcharts.SeriesOptionsType[];
  return options;
}

function pill(active: boolean): string {
  return `rounded px-2.5 py-1 font-mono text-[10.5px] uppercase tracking-wider transition-colors ${
    active ? "bg-[var(--mint)]/15 text-[var(--mint)]" : "text-[var(--muted-hi)] hover:text-[var(--bone-soft)]"
  }`;
}

function MonthsBackControl({
  value, onChange,
}: Readonly<{ value: number | undefined; onChange: (v: number | undefined) => void }>) {
  return (
    <div className="flex items-center gap-1.5">
      <span className="font-mono text-[10px] tracking-wider uppercase text-[var(--muted)]">Date</span>
      <div className="inline-flex rounded-md border border-[var(--line-hi)] p-0.5">
        {MONTHS_PRESETS.map((p) => (
          <button
            key={p.label}
            onClick={() => onChange(p.months)}
            title={`Last ${p.months} months`}
            className={pill(value === p.months)}
          >
            {p.label}
          </button>
        ))}
        <button
          onClick={() => onChange(undefined)}
          title="Full report window (~18 months)"
          className={pill(value === undefined)}
        >
          18M
        </button>
        <button onClick={() => onChange(24)} title="Last 24 months" className={pill(value === 24)}>24M</button>
      </div>
    </div>
  );
}

export function AdherenceHome() {
  const { identity } = useAuth();
  const [theme] = useTheme();
  const appConfig = useAppConfig();

  // Page-wide controls: which widget family shows, late tolerance + basis
  // (Material Delivered only), and the report window length.
  const [view, setView] = useState<View>("delivery");
  const [tolerance, setTolerance] = useState(0);
  const [basis, setBasis] = useState<Basis>("orig");
  const [monthsBack, setMonthsBack] = useState<number | undefined>(12);
  const [selections, setSelections] = useState(EMPTY_FILTERS);
  const [customDates, setCustomDates] = useState<{ start: string; end: string } | null>(null);
  const [statusStage, setStatusStage] = useState("FG");
  const [signalSelections, setSignalSelections] = useState({ brand: "", plant_name: "" });
  const [signalStatus, setSignalStatus] = useState("urgent");
  const [coverageDimension, setCoverageDimension] = useState("brand");
  // The weekly SDN/WL trend has its own window (ISO weeks); the snapshot packs above ignore dates.
  const [sdnWeeklyDates, setSdnWeeklyDates] = useState<{ start: string; end: string }>(() => weeksBackRange(SDN_WEEKS_DEFAULT));
  const sdnWeeklyValid = !!sdnWeeklyDates.start && !!sdnWeeklyDates.end && sdnWeeklyDates.start <= sdnWeeklyDates.end;
  const statusGrouping = statusDimension(statusStage);

  const reportFilters = batchChartFilters(selections);
  const now = new Date();
  const chartRange = customDates ?? presetRange(monthsBack ?? 18, new Date(now.getFullYear(), now.getMonth() + 1, 0));
  const validDates = !!chartRange.start && !!chartRange.end && chartRange.start <= chartRange.end;
  const reportDates = { dateStart: chartRange.start, dateEnd: chartRange.end };
  const udBreakdown = useBridgePackFetch(validDates ? "ud_primary_avg_days_late_breakdown" : null, "orig", 0, reportFilters, monthsBack, reportDates);
  const mdBreakdown = useBridgePackFetch(validDates ? "md_primary_avg_days_late_breakdown" : null, basis, 0, reportFilters, monthsBack, reportDates);
  const chartFacets = useBridgeFilterCandidates(validDates ? "po_adh" : null, {
    family: view === "delivery" ? "md_primary" : "ud_primary", basis: view === "delivery" ? basis : "orig",
    brand: selections.brand || undefined, plant_nm: selections.plant_name || undefined,
    plant_id: selections.plant_id || undefined, batch: selections.batch || undefined,
    stage: selections.stage || undefined, status: selections.status || undefined,
    date_start: chartRange.start, date_end: chartRange.end,
  });
  const udChart = useBridgePackFetch(validDates && view === "release" ? "ud_primary_days_late_chart" : null, "orig", 0, reportFilters, monthsBack, reportDates);
  const mdWorstChart = useBridgePackFetch(validDates && view === "delivery" ? "md_primary_days_late_chart" : null, basis, 0, reportFilters, monthsBack, reportDates);
  const onTimeTrend = useBridgePackFetch(validDates && view === "delivery" ? "md_primary_on_time_plant_trend" : null, basis, tolerance, reportFilters, monthsBack, reportDates);
  const releaseTrend = useBridgePackFetch(validDates && view === "release" ? "ud_primary_release_matrix" : null, "orig", 0, reportFilters, monthsBack, reportDates);
  const onTimeByPlant = useBridgePackFetch(validDates && view === "delivery" ? "md_primary_on_time_by_plant" : null, basis, tolerance, reportFilters, monthsBack, reportDates);
  const onTimeByBrand = useBridgePackFetch(validDates && view === "delivery" ? "md_primary_on_time_by_brand" : null, basis, tolerance, reportFilters, monthsBack, reportDates);
  const statusCountsRaw = useBridgeFetch({
    schema_name: "po_adh",
    table: "ref_batch_dtl_glbl",
    group_by: "batch_stat_desc",
    value_expr: "COUNT(DISTINCT batch_num)",
    value_alias: "value",
    order: "value desc",
    limit: 10,
  });
  const urgentMarketsRaw = useBridgePackFetch("fg_urgent_markets_summary");
  const signalFilters = batchChartFilters({ ...signalSelections, stage: BATCH_STAGE_CODES[statusStage] ?? "" });
  const brandStatusRaw = useBridgePackFetch(view === "signals" ? "pred_signals" : null, "orig", 0, signalFilters,
    undefined, { dateStart: "2025-01-01" });
  const sdnWeeklyRaw = useBridgePackFetch(view === "signals" && sdnWeeklyValid ? "pred_signals_sdn_weekly" : null, "orig", 0, signalFilters,
    undefined, { dateStart: sdnWeeklyDates.start, dateEnd: sdnWeeklyDates.end });
  const signalGroups = useMemo(() => {
    const groups: Record<string, Row[]> = {};
    for (const group of brandStatusRaw.data?.rows ?? []) {
      groups[String(group.kind)] = Array.isArray(group.rows) ? group.rows as Row[] : [];
    }
    return groups;
  }, [brandStatusRaw.data]);
  const entities = usePoAdherenceEntities();

  // 'incomplete' is a data-quality flag on the batch record, not a workflow
  // state — it must never surface on any homepage widget.
  const statusRows = useMemo(() => dropIncomplete(statusCountsRaw.data?.rows ?? []), [statusCountsRaw.data]);
  const brandStatusRows = useMemo<Row[]>(() => (signalGroups.status ?? []).map((row) => ({
    glbl_brand_nm: row.brand, batch_stat_desc: row.status, value: row.value,
  })), [signalGroups]);

  const brands = useMemo(
    () => (Array.isArray(entities.data?.brands) ? (entities.data?.brands as PoAdherenceEntityEntry[]) : []),
    [entities.data],
  );
  const urgentSummary = urgentMarketsRaw.data?.rows?.[0];
  const urgentMarketCount = urgentSummary ? Number(urgentSummary.value) : null;
  const urgentMaterialCount = urgentSummary?.material_count == null ? null : Number(urgentSummary.material_count);
  const signalSummary = signalGroups.summary?.[0];
  const signalsScoped = Boolean(signalSelections.brand || signalSelections.plant_name);
  const totalBatches = useMemo(
    () => statusRows.reduce((sum, r) => sum + (Number(r.value) || 0), 0),
    [statusRows],
  );

  // Filterable avg-days-late cards: weighted recombination of the grouped packs.
  const udRows = useMemo(() => udBreakdown.data?.rows ?? [], [udBreakdown.data]);
  const udAvg = weightedAvg(udRows);
  const mdRows = mdBreakdown.data?.rows ?? [];
  const mdAvg = weightedAvg(mdRows);

  const signalTrendOptions = useMemo(
    () => signalTrendChart(signalGroups.monthly ?? [], { status: signalStatus, stage: statusStage, theme }),
    [signalGroups, signalStatus, statusStage, theme],
  );
  const coverageOptions = useMemo(
    () => coverageChart(signalGroups.coverage ?? [], coverageDimension, statusStage, theme),
    [signalGroups, coverageDimension, statusStage, theme],
  );
  const sdnWeeklyRows = useMemo(() => sdnWeeklyRaw.data?.rows ?? [], [sdnWeeklyRaw.data]);
  const sdnWeeklyOptions = useMemo(
    () => sdnWeeklyChart(sdnWeeklyRows, { stage: statusStage, theme }),
    [sdnWeeklyRows, statusStage, theme],
  );


  const trendOptions = useMemo(() => plantTrendOptions(onTimeTrend.data?.rows ?? [], false, theme), [onTimeTrend.data, theme]);
  const releaseTrendOptions = useMemo(() => plantTrendOptions(releaseTrend.data?.rows ?? [], true, theme), [releaseTrend.data, theme]);

  const byPlantOptions = useMemo(
    () => pctColumnOptions(onTimeByPlant.data?.rows ?? [], "Delivered on time %"),
    [onTimeByPlant.data],
  );
  const byBrandOptions = useMemo(
    () => pctColumnOptions(onTimeByBrand.data?.rows ?? [], "Delivered on time %"),
    [onTimeByBrand.data],
  );

  // Usage-Decision counterpart to the Delivery-On-Time breakdowns, built
  // client-side from the already-fetched avg-days-late breakdown pack — no
  // extra round trip for the Release view.
  const udByPlantOptions = useMemo(
    () => avgDaysLateGroupOptions(udRows, "plant_name", "Avg days late"),
    [udRows],
  );
  const udByBrandOptions = useMemo(
    () => avgDaysLateGroupOptions(udRows, "brand", "Avg days late"),
    [udRows],
  );

  // FG counts distinct materials per brand/status; BDP/API retain batch counts.
  // Cell colors encode risk, never magnitude (urgent is red even at count 1).
  const brandStatusOptions = useMemo<Highcharts.Options | null>(() => {
    const allowedStatuses = stageStatuses(statusStage);
    const rows = brandStatusRows.filter((r) => !allowedStatuses.length || allowedStatuses.includes(normalizeBatchStatus(r.batch_stat_desc, statusStage)));
    if (rows.length === 0) return null;
    const brandTotals = new Map<string, number>();
    const urgentTotals = new Map<string, number>();
    const statusTotals = new Map<string, number>();
    for (const r of rows) {
      const b = String(r[statusGrouping.column] ?? "").trim();
      const s = normalizeBatchStatus(r.batch_stat_desc, statusStage);
      const v = Number(r.value) || 0;
      if (!b || !s) continue;
      brandTotals.set(b, (brandTotals.get(b) ?? 0) + v);
      if (s === "urgent" || s === "late") urgentTotals.set(b, (urgentTotals.get(b) ?? 0) + v);
      statusTotals.set(s, (statusTotals.get(s) ?? 0) + v);
    }
    const topBrands = [...brandTotals.entries()].sort((a, b) =>
      (urgentTotals.get(b[0]) ?? 0) - (urgentTotals.get(a[0]) ?? 0)
        || b[1] - a[1] || a[0].localeCompare(b[0])).map(([b]) => b);
    const statuses = allowedStatuses.length ? allowedStatuses : [...statusTotals.keys()].sort();
    const data: Highcharts.PointOptionsObject[] = [];
    for (const r of rows) {
      const bx = topBrands.indexOf(String(r[statusGrouping.column] ?? "").trim());
      const sy = statuses.indexOf(normalizeBatchStatus(r.batch_stat_desc, statusStage));
      const v = Number(r.value) || 0;
      if (bx >= 0 && sy >= 0 && v > 0) data.push({ x: bx, y: sy, value: v, color: statusColor(statuses[sy]) });
    }
    if (data.length === 0) return null;
    const options = baseDashboardChart("heatmap");
    options.chart = { ...options.chart, scrollablePlotArea: { minWidth: Math.max(700, topBrands.length * 110) } };
    options.legend = { enabled: false };
    options.xAxis = {
      ...(options.xAxis as Highcharts.XAxisOptions),
      categories: topBrands,
      title: { text: "Brand · scroll horizontally to see more" },
      labels: { rotation: -30, step: 1, style: { fontSize: "9.5px" } },
    };
    options.yAxis = {
      ...(options.yAxis as Highcharts.YAxisOptions),
      categories: statuses.map((status) => status.replaceAll("_", " ")),
      title: { text: "" },
      reversed: true,
    };
    options.tooltip = {
      ...options.tooltip,
      formatter: function (this: unknown) {
        const p = (this as { point: { x: number; y: number; value: number } }).point;
        return `<b>${topBrands[p.x]}</b> · ${statuses[p.y]}: <b>${p.value.toLocaleString()}</b> ${statusStage === "FG" ? "materials" : "batches"}`;
      },
    };
    options.series = [{
      type: "heatmap",
      name: statusStage === "FG" ? "Materials" : "Batches",
      colorAxis: false,
      data,
      borderWidth: 1,
      borderColor: "rgba(0,0,0,0.08)",
      dataLabels: { enabled: true, style: { color: "#262626", fontSize: "14px", textOutline: "none", fontWeight: "bold" } },
    }] as Highcharts.SeriesOptionsType[];
    return options;
  }, [brandStatusRows, statusStage, statusGrouping.column]);

  const udDaysLateOptions = useMemo(() => batchLatenessOptions(udChart.data?.rows ?? [], "Days late (workdays)"), [udChart.data]);
  const mdDaysLateOptions = useMemo(() => batchLatenessOptions(mdWorstChart.data?.rows ?? [], "Days late (calendar days)"), [mdWorstChart.data]);
  const facetSelect = (field: "brand" | "stage" | "plant_name" | "plant_id" | "status", label: string, id: string) => (
    <MiniSelect key={field} label={label} value={selections[field]}
      options={chartFacets.data?.filters.find((filter) => filter.id === id)?.options ?? []}
      disabled={!chartFacets.data}
      onChange={(value) => setSelections((current) => ({ ...current, [field]: value }))} />
  );
  // Order follows the agreed layout: Brand, Stage, Plant name, Plant ID, Batch number, Status.
  const reportControls = <>
    {facetSelect("brand", "Brand", "cf_brand")}
    {facetSelect("stage", "Stage", "cf_stage")}
    {facetSelect("plant_name", "Plant name", "cf_plant")}
    {facetSelect("plant_id", "Plant ID", "cf_plant_id")}
    <label className="flex items-center gap-1 text-[10.5px] text-[var(--bone-soft)]">
      <span className="font-mono text-[9.5px] uppercase tracking-wider text-[var(--muted)]">Batch number</span>
      <input aria-label="Batch number" value={selections.batch} placeholder="Exact value…"
        className="w-36 rounded-md border border-[var(--line-hi)] bg-transparent px-1.5 py-0.5 text-[10.5px] text-[var(--bone)]"
        onChange={(event) => setSelections((current) => ({ ...current, batch: event.target.value }))} />
    </label>
    {facetSelect("status", "Status", "cf_status")}
    {Object.values(selections).some(Boolean) && <button type="button" className="text-xs text-[var(--mint)]"
      onClick={() => setSelections(EMPTY_FILTERS)}>Clear filters</button>}
    {chartFacets.isLoading && <span role="status" className="inline-flex items-center text-[var(--muted)]">
      <Loader2 size={14} className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
      <span className="sr-only">Loading filter options</span>
    </span>}
    {chartFacets.error && <span role="alert">Could not load filter options. <button type="button" onClick={() => void chartFacets.mutate()}>Retry</button></span>}
  </>;

  const windowLabel = customDates ? `${chartRange.start} to ${chartRange.end}` : `last ${monthsBack ?? 18} months`;
  const dateBasisLabel = basis === "upd" ? "based on updated date (original date when no update exists)" : "based on original date";
  const deliveryScope = `Manufacturing and packaging sites · ${dateBasisLabel}`;
  const requests = [udBreakdown, mdBreakdown, udChart, mdWorstChart, onTimeTrend, releaseTrend, onTimeByPlant, onTimeByBrand, statusCountsRaw, urgentMarketsRaw, brandStatusRaw, sdnWeeklyRaw];
  const failed = requests.filter((r) => r.error);
  const loading = requests.some((r) => r.isLoading);

  const assistantPrompts = (
    appConfig.data?.assistants?.find((a) => a.id === "po_adherence")?.prompts ?? []
  ).slice(0, 4);

  const viewLabel = view === "delivery" ? "Material Delivered" : view === "release" ? "Usage Decision" : "PRED Signals";
  useEffect(() => {
    setAdherenceView(viewLabel, view === "signals"
      ? { stage: statusStage, brand: signalSelections.brand || "all", site: signalSelections.plant_name || "all",
          trendStatus: signalStatus, coverageGroupBy: coverageDimension,
          sdnWeeklyWindow: sdnWeeklyValid ? `${sdnWeeklyDates.start} to ${sdnWeeklyDates.end}` : "invalid range" }
      : { window: windowLabel, ...(view === "delivery" ? { dateBasis: basis, toleranceDays: tolerance } : {}),
          filters: Object.fromEntries(Object.entries(selections).filter(([, v]) => v)) });
  }, [viewLabel, view, statusStage, signalSelections, signalStatus, coverageDimension, sdnWeeklyDates, sdnWeeklyValid, windowLabel, basis, tolerance, selections]);

  const ask = (prompt: string) =>
    window.dispatchEvent(new CustomEvent("takgen:ask-ai", { detail: { prompt } }));

  return (
    <main className="relative min-h-screen bg-[var(--ink)]">
      <ChatAwareContainer>
      <div className="mx-auto w-full max-w-[2240px] px-5 pb-16 lg:px-8 2xl:px-10">
        <DashboardHeader identity={identity} isFetching={false} refreshSec={60} />

        <section className="relative pt-6 pb-2 reveal">
          <div className="kicker kicker-mint">[ PRED ORDER ADHERENCE ]</div>
          <h1 className="mt-2 font-display text-[40px] leading-[0.95] tracking-[-0.03em] text-[var(--bone)] lg:text-[48px]">
            Pred <span className="text-[var(--mint)]">Order Adherence</span>, live.
          </h1>
          <p className="mt-3 max-w-[720px] text-[14.5px] leading-snug text-[var(--bone-soft)]">
            End-to-end visibility of delivery performance, QA release cycle times, and patient supply
            risk to ensure medicines reach our patients on time, every time.
          </p>
        </section>

        <section aria-label="Summary metrics" className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4 reveal">
          <StatCard
            icon={<Truck size={14} />}
            label="Avg days late · delivery"
            value={formatDays(mdAvg.value)}
            hint={`${mdAvg.n.toLocaleString()} measured deliveries · ${windowLabel} · calendar days · ${deliveryScope} · missing internal GR evaluated today`}
          />
          <StatCard
            icon={<PackageCheck size={14} />}
            label="Avg days late · QA release"
            value={formatDays(udAvg.value)}
            hint={`${udAvg.n.toLocaleString()} completed usage decisions · ${windowLabel} · workdays · Manufacturing and packaging sites · based on expected QA release date`}
          />
          <StatCard
            icon={<Clock size={14} />}
            label="Urgent markets"
            value={urgentMarketCount == null ? "—" : urgentMarketCount.toLocaleString()}
            hint={`Markets at Risk of Stockout Before Delivery to LOC${urgentMaterialCount == null ? "" : ` · ${urgentMaterialCount.toLocaleString()} FG material numbers`}`}
          />
          <StatCard
            icon={<PackageCheck size={14} />}
            label="Tracked batches"
            value={totalBatches ? totalBatches.toLocaleString() : "—"}
            hint={`End-to-end supply chain visibility, tracking batches from Active Ingredient manufacturing through Finished Goods packaging across ${brands.length || "…"} global brands.`}
          />
        </section>

        <section aria-label="Report view and filters" className="mt-4 reveal">
          <div className="surface-soft px-3 py-2 flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-1.5 text-[var(--muted-hi)] px-1">
              <SlidersHorizontal size={12} />
              <span className="kicker">[ View ]</span>
            </div>
            <div className="inline-flex rounded-md border border-[var(--line-hi)] p-0.5">
              <button onClick={() => setView("delivery")} className={pill(view === "delivery")}>
                Material Delivered
              </button>
              <button onClick={() => setView("release")} className={pill(view === "release")}>
                Usage Decision
              </button>
              <button onClick={() => setView("signals")} className={pill(view === "signals")}>PRED Signals</button>
            </div>

            {view === "delivery" && (
              <>
                <label
                  className="flex items-center gap-1.5 text-[11px] text-[var(--bone-soft)]"
                  title="Which requested delivery date the on-time figures measure against"
                >
                  <span className="font-mono text-[10px] tracking-wider uppercase text-[var(--muted)]">Days late vs</span>
                  <select
                    value={basis}
                    onChange={(e) => setBasis(e.target.value === "upd" ? "upd" : "orig")}
                    className="bg-transparent border border-[var(--line-hi)] rounded-md px-2 py-1 text-[11.5px] text-[var(--bone)] hover:border-[var(--bone-soft)] focus:border-[var(--mint)] outline-none cursor-pointer"
                  >
                    <option value="orig" className="bg-[var(--ink-soft)]">Requested original date</option>
                    <option value="upd" className="bg-[var(--ink-soft)]">Requested updated date</option>
                  </select>
                </label>
                <ToleranceSlider value={tolerance} onCommit={setTolerance} />
              </>
            )}

            {view !== "signals" && <><MonthsBackControl value={customDates ? -1 : monthsBack} onChange={(value) => { setMonthsBack(value); setCustomDates(null); }} />
            <label className="flex items-center gap-1 text-xs text-[var(--muted)]">From
              <input type="date" aria-label="Report start date" value={chartRange.start}
                className="rounded border border-[var(--line-hi)] bg-transparent px-2 py-1 text-[var(--bone)]"
                onChange={(event) => setCustomDates({ ...chartRange, start: event.target.value })} />
            </label>
            <label className="flex items-center gap-1 text-xs text-[var(--muted)]">To
              <input type="date" aria-label="Report end date" value={chartRange.end}
                className="rounded border border-[var(--line-hi)] bg-transparent px-2 py-1 text-[var(--bone)]"
                onChange={(event) => setCustomDates({ ...chartRange, end: event.target.value })} />
            </label></>}
          </div>
          {view !== "signals" && <div className="surface-soft mt-2 px-4 py-3 flex flex-wrap items-center gap-3" aria-label="Shared report filters">
            {reportControls}
            <span className="text-xs text-[var(--muted)]">Applies to both delivery and QA measures, charts and batch details.</span>
          </div>}
          {view !== "signals" && !validDates && <p role="alert" className="mt-2 text-xs text-[var(--coral)]">Choose a start date on or before the end date.</p>}
        </section>

        {loading && <p role="status" className="mt-4 text-sm text-[var(--muted)]">Loading report data… previously loaded results remain visible.</p>}
        {failed.length > 0 && <div role="alert" className="mt-4 text-sm text-[var(--coral)]">
          Some report data could not be loaded. {String(failed[0].error?.message ?? "Please retry.")}{" "}
          <button type="button" className="underline" onClick={() => failed.forEach((r) => void r.mutate())}>Retry failed queries</button>
        </div>}
        {view === "delivery" ? (
          <section key="delivery" className="mt-6 reveal">
            <div className="kicker kicker-mint">[ DELIVERY ON TIME ]</div>
            <div className="font-display-stand text-[22px] mt-0.5 text-[var(--bone)]">
              Material delivered on time, at your tolerance
            </div>

            <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
              <ChartPanel kicker="By plant" title="Delivered on time % by plant" options={byPlantOptions} caption={deliveryScope} request={onTimeByPlant} />
              <ChartPanel kicker="By brand" title="Delivered on time % by brand" options={byBrandOptions} caption={deliveryScope} request={onTimeByBrand} />
            </div>

            <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
              <ChartPanel
                kicker="Trend"
                title={`Delivered on time % — ${windowLabel}`}
                options={trendOptions}
                request={onTimeTrend}
                caption={`${deliveryScope} · top 8 sites by measured volume · hover a month for every site`}
                height={360}
              />
              <ChartPanel
                kicker="Delivery lateness — latest batches"
                title="Days late per batch (calendar days)"
                options={mdDaysLateOptions}
                request={mdWorstChart}
                height={360}
                caption={`${deliveryScope} · ${batchLatenessCaption(mdWorstChart.data?.rows?.length ?? 0, true)}`}
              />
            </div>
            <AdherenceReport key="delivery" view="delivery" kind="matrix" basis={basis} tolerance={tolerance} filters={reportFilters} monthsBack={monthsBack} dates={reportDates} enabled={validDates} />
          </section>
        ) : view === "release" ? (
          <section key="release" className="mt-6 reveal">
            <div className="kicker kicker-mint">[ USAGE DECISION ]</div>
            <div className="font-display-stand text-[22px] mt-0.5 text-[var(--bone)]">
              QA release performance against the expected usage decision
            </div>

            <div className="mt-3 grid grid-cols-1 gap-4 xl:grid-cols-2">
              <ChartPanel kicker="By plant" title="Avg days late by plant (workdays)" options={udByPlantOptions} request={udBreakdown} />
              <ChartPanel kicker="By brand" title="Avg days late by brand (workdays)" options={udByBrandOptions} request={udBreakdown} />
            </div>

            <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
              <ChartPanel kicker="Trend" title={`Released on time % — ${windowLabel}`}
                options={releaseTrendOptions} request={releaseTrend} height={360}
                caption="Completed QA decisions · by expected QA date · top 8 sites by completed volume · hover a month for every site" />
              <ChartPanel
                kicker="Release lateness — latest batches"
                title="Days late per batch (workdays)"
                options={udDaysLateOptions}
                request={udChart}
                height={360}
                caption={`Manufacturing and packaging sites · ${batchLatenessCaption(udChart.data?.rows?.length ?? 0, true)}`}
              />
            </div>
            <AdherenceReport key="release" view="release" kind="matrix" basis="orig" tolerance={0} filters={reportFilters} monthsBack={monthsBack} dates={reportDates} enabled={validDates} />
          </section>
        ) : null}

        {view === "signals" && <section key="signals" className="mt-4 space-y-4 reveal" aria-label="PRED Signals">
          <div className="surface-soft p-4 flex flex-wrap gap-3" aria-label="PRED Signals filters">
            <MiniSelect label="Stage" value={statusStage} options={BATCH_STAGE_OPTIONS} allowAll={false}
              onChange={(value) => { setStatusStage(value); setSignalStatus(value === "FG" ? "urgent" : "late"); }} />
            <MiniSelect label="Brand" value={signalSelections.brand}
              options={Array.isArray(signalGroups.facets?.[0]?.brands) ? signalGroups.facets[0].brands.filter((brand): brand is string => typeof brand === "string") : []}
              onChange={(value) => setSignalSelections((current) => ({ ...current, brand: value }))} />
            <MiniSelect label="Site" value={signalSelections.plant_name}
              options={Array.isArray(signalGroups.facets?.[0]?.sites) ? signalGroups.facets[0].sites.filter((site): site is string => typeof site === "string" && site !== "(Unassigned)") : []}
              onChange={(value) => setSignalSelections((current) => ({ ...current, plant_name: value }))} />
            <button type="button" className="text-xs text-[var(--mint)]" onClick={() => setSignalSelections({ brand: "", plant_name: "" })}>Clear filters</button>
            <p className="text-xs text-[var(--muted)]">Current status snapshot · every current batch record, the same population as the Urgent markets card · independent of delivery/QA date controls.</p>
          </div>
          <ChartPanel kicker={statusStage === "FG" ? "Material status mix" : "Batch status mix"} title={statusGrouping.title} options={brandStatusOptions}
            request={brandStatusRaw}
            caption={statusStage === "FG" ? FG_STATUS_CAPTION
              : "Current active statuses as of today · distinct batch numbers · brands sorted by urgent/late count · Red: urgent/late; yellow: priority/due soon; green: in progress"} />
          {signalSummary && <div role="status" className="surface-soft px-4 py-3 flex flex-wrap items-baseline gap-x-6 gap-y-1" aria-label="Urgent totals">
            {statusStage === "FG" ? <>
              <span className="text-[var(--bone)]"><span className="font-display text-[28px]">{Number(signalSummary.urgent_markets ?? 0).toLocaleString()}</span> urgent markets</span>
              <span className="text-[var(--bone)]"><span className="font-display text-[28px]">{Number(signalSummary.urgent_materials ?? 0).toLocaleString()}</span> urgent FG material numbers (the urgent row above totals this)</span>
            </> : <span className="text-[var(--bone)]"><span className="font-display text-[28px]">{Number(signalSummary.urgent_units ?? 0).toLocaleString()}</span> late batches (the late row above totals this)</span>}
            <span className="text-xs text-[var(--muted)]">{statusStage !== "FG"
              ? "The Urgent markets card counts Finished Goods only."
              : signalsScoped ? "Filtered by brand/site; the Urgent markets card above is unfiltered." : "Same figures as the Urgent markets card above."}</span>
          </div>}
          <ChartPanel kicker="Monthly cohorts" title="Current statuses by creation month and brand" options={signalTrendOptions} request={brandStatusRaw}
            caption="Batches created since 1 Jan 2025 · current status grouped by batch-creation month—not the number that was urgent at each historical month-end. A material may occur in more than one month."
            controls={<MiniSelect label="Status" value={signalStatus} options={stageStatuses(statusStage)} onChange={setSignalStatus} allowAll={false} />} />
          <ChartPanel kicker="SDN / watchlist coverage" title={statusStage === "FG" ? "Urgent material numbers with SDN/WL" : "Late batches with SDN/WL"} options={coverageOptions} request={brandStatusRaw}
            caption={`Per ${coverageDimension}: all ${statusStage === "FG" ? "urgent material numbers" : "late batches"}, and those linked by material number to an SDN/watchlist entry (any link status). Hover for ${statusStage === "FG" ? "urgent markets and " : ""}the linked share.`}
            controls={<MiniSelect label="Group by" value={coverageDimension} options={["brand", "site"]} onChange={(value) => setCoverageDimension(value || "brand")} allowAll={false} />} />
          <ChartPanel kicker="SDN / watchlist trend"
            title={statusStage === "FG" ? "Weekly SDN/WL coverage for urgent material numbers" : "Weekly SDN/WL coverage for late batches"}
            options={sdnWeeklyValid ? sdnWeeklyOptions : null} request={sdnWeeklyRaw} height={320}
            caption={`Current ${statusStage === "FG" ? "urgent material numbers" : "late batches"} only (the same population as the coverage chart above), placed in the ISO week of their first SDN/watchlist entry (first warehouse load date). Columns: share newly linked that week. Line: cumulative share linked to date, which ends at today's coverage when the end date is today. Weeks with no new SDN/WL show 0%.`}
            controls={<>
              <label className="flex items-center gap-1 text-xs text-[var(--muted)]">From
                <input type="date" aria-label="SDN/WL trend start date" value={sdnWeeklyDates.start}
                  className="rounded border border-[var(--line-hi)] bg-transparent px-2 py-1 text-[var(--bone)]"
                  onChange={(event) => setSdnWeeklyDates((current) => ({ ...current, start: event.target.value }))} />
              </label>
              <label className="flex items-center gap-1 text-xs text-[var(--muted)]">To
                <input type="date" aria-label="SDN/WL trend end date" value={sdnWeeklyDates.end}
                  className="rounded border border-[var(--line-hi)] bg-transparent px-2 py-1 text-[var(--bone)]"
                  onChange={(event) => setSdnWeeklyDates((current) => ({ ...current, end: event.target.value }))} />
              </label>
              <button type="button" className="text-xs text-[var(--mint)]" onClick={() => setSdnWeeklyDates(weeksBackRange(SDN_WEEKS_DEFAULT))}>Last {SDN_WEEKS_DEFAULT} weeks</button>
              {!sdnWeeklyValid && <span role="alert" className="text-xs text-[var(--coral)]">Choose both dates, with the start on or before the end.</span>}
            </>} />
        </section>}

        <section className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-3 reveal">
          <div className="surface-soft p-4 xl:col-span-2">
            <div className="kicker">[ Brands ]</div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {brands.slice(0, 24).map((b) => (
                <button
                  key={b.value}
                  onClick={() => ask(`From the ingested PO Adherence data, summarize batch status and lateness for the brand ${b.value}.`)}
                  title={`Ask about ${b.value}`}
                  className="rounded-full border border-[var(--line-hi)] px-2.5 py-1 text-[11px] text-[var(--bone-soft)] hover:border-[var(--mint)] hover:text-[var(--mint)] transition-colors"
                >
                  {b.value}{b.alias ? ` · ${b.alias}` : ""}
                  <span className="ml-1 text-[var(--muted)]">{(b.occurrences ?? 0).toLocaleString()}</span>
                </button>
              ))}
              {brands.length === 0 && <span className="text-[12px] text-[var(--muted)]">Loading live vocabulary…</span>}
            </div>
          </div>
          <div className="surface-soft p-4">
            <div className="kicker">[ Ask the assistant ]</div>
            <div className="mt-2 space-y-1.5">
              {assistantPrompts.map((p) => (
                <button
                  key={p.label}
                  onClick={() => ask(p.prompt)}
                  className="flex w-full items-center justify-between gap-2 rounded-md border border-[var(--line-hi)] px-3 py-2 text-left text-[12px] text-[var(--bone-soft)] hover:border-[var(--mint)] hover:text-[var(--bone)] transition-colors"
                >
                  {p.label}
                  <ArrowRight size={12} className="shrink-0 text-[var(--mint)]" />
                </button>
              ))}
            </div>
            <div className="mt-3 flex items-center gap-3">
              <Link href="/spaces" className="font-mono text-[10.5px] tracking-[0.16em] uppercase text-[var(--mint)] hover:text-[var(--bone)]">
                Open spaces →
              </Link>
              <Link href="/bridge" className="inline-flex items-center gap-1 font-mono text-[10.5px] tracking-[0.16em] uppercase text-[var(--mint)] hover:text-[var(--bone)]">
                <Upload size={11} /> Upload a PBIX →
              </Link>
            </div>
          </div>
        </section>
      </div>
      </ChatAwareContainer>
    </main>
  );
}
