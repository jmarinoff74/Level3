"use client";
import { batchLatenessOptions, batchLatenessCaption } from "@/lib/adherence-charts";

/**
 * Dashboard widget renderer.
 *
 * Each widget self-fetches its data (no global data array passed down) —
 * metric widgets hit the FastAPI metric-warehouse endpoints (sliced by
 * OPU / site / range_cd); Databricks/EDB widgets hit /api/dbx/fetch using
 * their stored table/filters binding. Same "always rebuild from source on
 * render" contract the Studio canvas uses.
 */

import React from "react";
import type Highcharts from "highcharts";
import dynamic from "next/dynamic";
import { Settings2, Trash2 } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  baseDashboardChart,
  CHART_AMBER,
  CHART_CORAL,
  CHART_MINT,
  CHART_MUTED,
  dashboardTrendOptions,
  SERIES_COLORS,
  type TrendRow,
} from "@/lib/chart-options";
import { removeWidget, setFilters, useSandbox, type DbxFilter, type GlobalFilters, type Widget } from "@/lib/sandbox-store";
import { selectWidget, useSelected } from "@/lib/selection-state";
import { WidgetRenderer as GenericWidgetTreeRenderer } from "../WidgetRenderer";
import {
  useBridgeFetch,
  useBridgePackFetch,
  useDbxFetch,
  useEntities,
  useLeaderboard,
  useMetricForecast,
  useMetricHeatmap,
  useMetricLatest,
  useMetricTrend,
  useMetrics,
} from "@/lib/use-reporting-api";
import type { MetricHeatmapCell } from "@/lib/api";
import {
  CATEGORY_ONLY_TYPES,
  categoryChartOptions,
  DIMENSION_SWITCHABLE_TYPES,
  ribbonChartOptions,
  timeChartOptions,
  type CategoryItem,
} from "./power-chart-options";

type Props = Readonly<{ widget: Widget; filters: GlobalFilters; editable?: boolean }>;

const GenericChart = dynamic(
  () => import("../GenericChart").then((m) => ({ default: m.GenericChart })),
  { ssr: false },
);

function tone(value: number | null, target: number | null): "positive" | "warning" | "critical" | "neutral" {
  if (value == null || target == null) return "neutral";
  if (value >= target) return "positive";
  if (value >= target * 0.95) return "warning";
  return "critical";
}

const TONE_COLOR: Record<string, string> = {
  positive: "var(--mint)",
  warning:  "var(--amber)",
  critical: "var(--coral)",
  neutral:  "var(--bone-soft)",
};

const MULTI_TREND_MAX = 5;
const HEATMAP_CORAL = "#ff7a5c";
const HEATMAP_MID = "#191717";
const HEATMAP_MINT = "#7af3d0";

type MultiTrendSeries = {
  name: string;
  color: string;
  points: { period: string; value: number }[];
};

function dashboardForecastOptions({
  history,
  forecast,
  title,
}: {
  history: { periods: string[]; values: number[] };
  forecast: { periods: string[]; values: number[]; lower: number[]; upper: number[] };
  title: string;
}): Highcharts.Options {
  const categories = [...history.periods, ...forecast.periods].map((p) => p.slice(0, 7));
  const lastActual = history.values.length > 0 ? history.values[history.values.length - 1] : null;
  const actualData: (number | null)[] = [...history.values, ...forecast.periods.map(() => null)];
  const forecastData: (number | null)[] = [
    ...history.values.slice(0, -1).map(() => null),
    lastActual,
    ...forecast.values,
  ];
  const bandData: ([number, number] | null)[] = [
    ...history.values.map(() => null),
    ...forecast.lower.map((lo, i) => [lo, forecast.upper[i]] as [number, number]),
  ];

  const options = baseDashboardChart("line");
  options.tooltip = {
    ...(options.tooltip ?? {}),
    headerFormat: `<span style="font-size: 11px">{point.key}</span><br/>`,
    pointFormat: `<span style="color:{series.color}">●</span> {series.name}: <b>{point.y:,.2f}</b><br/>`,
  };
  options.xAxis = {
    ...(options.xAxis as Highcharts.XAxisOptions),
    categories,
    tickAmount: Math.min(5, categories.length),
  };
  options.series = [
    {
      type: "arearange",
      name: "Forecast range",
      data: bandData,
      color: "#9bb6ff",
      fillOpacity: 0.15,
      lineWidth: 0,
      marker: { enabled: false },
      zIndex: 0,
    },
    {
      type: "line",
      name: "Actual",
      data: actualData,
      color: CHART_MINT,
      marker: { enabled: true, radius: 2.4 },
      lineWidth: 2,
      zIndex: 1,
    },
    {
      type: "line",
      name: "Forecast",
      data: forecastData,
      color: "#9bb6ff",
      dashStyle: "Dash",
      marker: { enabled: true, radius: 2.4, symbol: "diamond" },
      lineWidth: 2,
      zIndex: 1,
    },
  ] as Highcharts.SeriesOptionsType[];
  options.accessibility = { description: `${title} forecast` };
  return options;
}

function dashboardSparklineOptions(rows: TrendRow[], color: string): Highcharts.Options {
  const options = baseDashboardChart("area");
  options.chart = { ...(options.chart ?? {}), spacing: [0, 0, 0, 0] };
  options.exporting = { enabled: false };
  options.legend = { enabled: false };
  options.tooltip = { enabled: false };
  options.xAxis = {
    visible: false,
    categories: rows.map((row) => row.period.slice(0, 7)),
  };
  options.yAxis = { visible: false };
  options.plotOptions = {
    series: {
      animation: false,
      enableMouseTracking: false,
      states: { inactive: { opacity: 1 } },
    },
  };
  options.series = [{
    type: "area",
    name: "Actual",
    data: rows.map((row) => row.actual ?? null),
    color,
    marker: { enabled: false },
    lineWidth: 1.6,
    fillOpacity: 0.16,
  }] as Highcharts.SeriesOptionsType[];
  return options;
}

function dashboardMultiTrendOptions(
  series: MultiTrendSeries[],
  periods: string[],
  normalize: boolean,
): Highcharts.Options {
  const options = baseDashboardChart("line");
  options.subtitle = normalize
    ? { text: "Index 100 = first point", align: "left", style: { color: CHART_MUTED, fontSize: "10px" } }
    : undefined;
  options.xAxis = {
    ...(options.xAxis as Highcharts.XAxisOptions),
    categories: periods.map((period) => period.slice(0, 7)),
    tickAmount: Math.min(5, periods.length),
  };
  options.yAxis = {
    ...(options.yAxis as Highcharts.YAxisOptions),
    title: { text: normalize ? "Indexed value" : undefined },
  };
  options.series = series.map((item) => {
    const byPeriod = new Map(item.points.map((point) => [point.period, point.value]));
    return {
      type: "line",
      name: item.name,
      data: periods.map((period) => byPeriod.get(period) ?? null),
      color: item.color,
      marker: { enabled: false },
      lineWidth: 2,
      connectNulls: false,
    };
  }) as Highcharts.SeriesOptionsType[];
  return options;
}

function dashboardGaugeOptions(
  value: number,
  target: number | null,
  max: number,
  color: string,
): Highcharts.Options {
  return {
    chart: {
      type: "solidgauge",
      height: "100%",
      backgroundColor: "transparent",
      spacing: [0, 0, 0, 0],
      margin: [0, 0, 0, 0],
    },
    title: { text: "" },
    credits: { enabled: false },
    exporting: { enabled: false },
    tooltip: { enabled: false },
    pane: {
      startAngle: -90,
      endAngle: 90,
      center: ["50%", "62%"],
      size: "92%",
      background: [{
        outerRadius: "92%",
        innerRadius: "74%",
        shape: "arc",
        backgroundColor: "rgba(79,70,59,0.10)",
        borderWidth: 0,
      }],
    },
    yAxis: {
      min: 0,
      max,
      lineWidth: 0,
      tickWidth: 0,
      minorTickInterval: undefined,
      tickAmount: 0,
      labels: { enabled: false },
      plotLines: target != null ? [{
        value: target,
        color: CHART_MUTED,
        width: 2,
        zIndex: 5,
      }] : [],
    },
    plotOptions: {
      solidgauge: {
        rounded: true,
        dataLabels: { enabled: false },
      },
    },
    series: [{
      type: "solidgauge",
      name: "Actual",
      data: [{ y: value, color }],
    }] as Highcharts.SeriesOptionsType[],
  };
}

function dashboardCompareOptions(items: { name: string; value: number; target: number | null }[]): Highcharts.Options {
  const options = baseDashboardChart("bar");
  options.xAxis = {
    ...(options.xAxis as Highcharts.XAxisOptions),
    categories: items.map((item) => item.name),
    labels: {
      style: { color: CHART_MUTED, fontSize: "11px" },
      autoRotation: undefined,
    },
  };
  options.yAxis = {
    ...(options.yAxis as Highcharts.YAxisOptions),
    title: { text: "" },
  };
  options.plotOptions = {
    bar: {
      borderRadius: 2,
      pointPadding: 0.1,
      groupPadding: 0.12,
    },
  };
  options.series = [
    {
      type: "bar",
      name: "Actual",
      data: items.map((item) => item.value),
      color: CHART_MINT,
    },
    {
      type: "bar",
      name: "Target",
      data: items.map((item) => item.target),
      color: "rgba(79,70,59,0.32)",
    },
  ] as Highcharts.SeriesOptionsType[];
  return options;
}

function dashboardHeatmapOptions({
  rowLabels,
  periodLabels,
  byMetric,
  min,
  max,
  onPeriodClick,
}: {
  rowLabels: string[];
  periodLabels: string[];
  byMetric: Map<string, { period: string; value: number }[]>;
  min: number;
  max: number;
  onPeriodClick?: (period: string) => void;
}): Highcharts.Options {
  const data: Array<Highcharts.PointOptionsObject & { period?: string; value?: number }> = [];
  rowLabels.forEach((name, y) => {
    const byPeriod = new Map((byMetric.get(name) ?? []).map((cell) => [cell.period, cell.value]));
    periodLabels.forEach((period, x) => {
      const value = byPeriod.get(period);
      if (value != null) data.push({ x, y, value, name, period, custom: { period } });
    });
  });

  const options = baseDashboardChart("heatmap");
  options.legend = {
    enabled: true,
    align: "right",
    layout: "vertical",
    verticalAlign: "middle",
    symbolHeight: 120,
  };
  options.xAxis = {
    ...(options.xAxis as Highcharts.XAxisOptions),
    categories: periodLabels,
    labels: { rotation: -45, style: { color: CHART_MUTED, fontSize: "9.5px" } },
  };
  options.yAxis = {
    ...(options.yAxis as Highcharts.YAxisOptions),
    categories: rowLabels,
    reversed: true,
    title: { text: "" },
    labels: { style: { color: CHART_MUTED, fontSize: "11px" } },
  };
  options.colorAxis = {
    min,
    max,
    stops: [
      [0, HEATMAP_CORAL],
      [0.5, HEATMAP_MID],
      [1, HEATMAP_MINT],
    ],
  };
  options.tooltip = {
    ...(options.tooltip ?? {}),
    pointFormat: "<b>{point.name}</b><br/>{point.period}: <b>{point.value:,.2f}</b>",
  };
  if (onPeriodClick) {
    options.plotOptions = {
      series: {
        cursor: "pointer",
        point: {
          events: {
            click: function () {
              const point = this as Highcharts.Point & { options?: { custom?: { period?: string } } };
              const period = point.options?.custom?.period;
              if (period) onPeriodClick(period);
            },
          },
        },
      },
    };
  }
  options.series = [{
    type: "heatmap",
    name: "Actual",
    data,
    borderWidth: 1,
    borderColor: "rgba(245,240,232,0.18)",
    dataLabels: {
      enabled: data.length <= 60,
      format: "{point.value:,.1f}",
      style: {
        color: "#f4efe6",
        textOutline: "none",
        fontSize: "10px",
      },
    },
  }] as Highcharts.SeriesOptionsType[];
  return options;
}

function dashboardSeriesOptions({
  rows, chartType, xColumn, yColumn, seriesColumn,
}: {
  rows: Record<string, unknown>[];
  chartType: "line" | "bar";
  xColumn: string;
  yColumn: string;
  seriesColumn?: string;
}): Highcharts.Options {
  const options = baseDashboardChart(chartType);
  let categories: string[];
  let series: Highcharts.SeriesOptionsType[];

  if (seriesColumn) {
    categories = Array.from(new Set(rows.map((r) => String(r[xColumn]))));
    const bySeries = new Map<string, Map<string, number | null>>();
    for (const r of rows) {
      const key = String(r[seriesColumn]);
      const values = bySeries.get(key) ?? new Map<string, number | null>();
      const raw = r[yColumn];
      values.set(String(r[xColumn]), typeof raw === "number" ? raw : null);
      bySeries.set(key, values);
    }
    series = Array.from(bySeries.entries()).map(([name, values], i) => ({
      type: chartType,
      name,
      data: categories.map((c) => values.get(c) ?? null),
      color: SERIES_COLORS[i % SERIES_COLORS.length],
    })) as Highcharts.SeriesOptionsType[];
  } else {
    categories = rows.map((r) => String(r[xColumn]));
    series = [{
      type: chartType,
      name: yColumn,
      data: rows.map((r) => (typeof r[yColumn] === "number" ? (r[yColumn] as number) : null)),
      color: CHART_MINT,
    }] as Highcharts.SeriesOptionsType[];
  }

  options.xAxis = { ...(options.xAxis as Highcharts.XAxisOptions), categories, tickAmount: Math.min(6, categories.length) };
  options.series = series;
  return options;
}

function dashboardPieOptions(rows: Record<string, unknown>[], xColumn: string, yColumn: string): Highcharts.Options {
  const totals = new Map<string, number>();
  for (const r of rows) {
    const key = String(r[xColumn]);
    const raw = r[yColumn];
    const amount = typeof raw === "number" ? raw : 1;
    totals.set(key, (totals.get(key) ?? 0) + amount);
  }
  const options = baseDashboardChart("pie");
  options.series = [{
    type: "pie",
    name: yColumn,
    data: Array.from(totals.entries()).map(([name, y]) => ({ name, y })),
    colors: SERIES_COLORS,
  }] as Highcharts.SeriesOptionsType[];
  return options;
}

export function WidgetRenderer({ widget, filters, editable = true }: Props) {
  const selected = useSelected();
  const isSelected = selected === widget.id;

  // Effective slice values for metric widgets — widget wins, global filter falls back.
  const opu      = (widget as any).opu      ?? filters.opu;
  const category = (widget as any).category ?? filters.category;
  const site     = (widget as any).site     ?? filters.site;
  const brand    = (widget as any).brand    ?? filters.brand;
  const period   = (widget as any).period   ?? filters.period;

  return (
    <div className="surface-soft relative h-full w-full overflow-hidden">
      <div className="absolute top-2 left-3 z-10 flex items-center gap-2 font-mono text-[9.5px] tracking-[0.2em] uppercase text-[var(--muted)] pointer-events-none">
        <span>{widget.kind.replace(/^bridge/, "").toUpperCase()}</span>
        {widget.kind !== "note" && widget.kind !== "staticSnapshot" && (
          <span className="text-[var(--mint)] tracking-[0.12em]">LIVE · 60S</span>
        )}
      </div>

      {editable && <div
        data-no-drag
        className={`absolute top-2 right-2 z-10 flex items-center gap-0.5 transition-opacity ${
          isSelected ? "opacity-100" : "opacity-0 hover:opacity-100"
        }`}
      >
        <button
          onClick={(e) => { e.stopPropagation(); selectWidget(widget.id); }}
          title="Edit"
          className="p-1 rounded hover:bg-[var(--surface-hi)] text-[var(--muted-hi)]"
        >
          <Settings2 size={12} />
        </button>
        <button
          onClick={(e) => { e.stopPropagation(); removeWidget(widget.id); }}
          title="Remove"
          className="p-1 rounded hover:bg-[var(--coral)]/15 hover:text-[var(--coral)] text-[var(--muted-hi)]"
        >
          <Trash2 size={12} />
        </button>
      </div>}

      <Body widget={widget} filters={filters} opu={opu} category={category} site={site} brand={brand} period={period} />
    </div>
  );
}

/** Tables known to carry each global-filter dimension, and how to filter on it. */
const SITE_FILTER_TABLES = new Set(["gmsgq_moda_ripa_rpt_sample_mart_t"]);
const OWNING_GROUP_FILTER_TABLES = new Set(["trkw_glbl_lab_investigation_vw", "trkw_lab_investigation_gsqm_vw"]);

function mergeFilters(widget: Widget, globalFilters: GlobalFilters): DbxFilter[] {
  if (widget.kind !== "dbxChart" && widget.kind !== "dbxTable") return [];
  const own = widget.filters ?? [];
  const hasOwn = (column: string) => own.some((f) => f.column === column);
  const inherited: DbxFilter[] = [];
  if (globalFilters.site && SITE_FILTER_TABLES.has(widget.table) && !hasOwn("site_name")) {
    inherited.push({ column: "site_name", operator: "eq", value: globalFilters.site });
  }
  if (globalFilters.owningGroup && OWNING_GROUP_FILTER_TABLES.has(widget.table) && !hasOwn("Owning Group")) {
    inherited.push({ column: "Owning Group", operator: "ilike", value: `*${globalFilters.owningGroup}*` });
  }
  return [...own, ...inherited];
}

function Body({
  widget, filters, opu, category, site, brand, period,
}: Readonly<{ widget: Widget; filters: GlobalFilters; opu?: string; category?: string; site?: string; brand?: string; period?: string }>) {
  switch (widget.kind) {
    case "kpi":
    case "gauge":
      return <KpiBody widget={widget as Extract<Widget, { kind: "kpi" | "gauge" }>} opu={opu} site={site} period={period} />;
    case "sparkline":
      return <SparklineBody widget={widget as Extract<Widget, { kind: "sparkline" }>} opu={opu} site={site} />;
    case "trend":
      return <TrendBody widget={widget as Extract<Widget, { kind: "trend" }>} opu={opu} site={site} />;
    case "forecast":
      return <ForecastBody widget={widget as Extract<Widget, { kind: "forecast" }>} opu={opu} site={site} />;
    case "multiTrend":
      return <MultiTrendBody widget={widget as Extract<Widget, { kind: "multiTrend" }>} opu={opu} site={site} />;
    case "compare":
      return <CompareBody widget={widget as Extract<Widget, { kind: "compare" }>} opu={opu} period={period} />;
    case "heatmap":
      return <HeatmapBody widget={widget as Extract<Widget, { kind: "heatmap" }>} opu={opu} category={category} site={site} brand={brand} />;
    case "metrics":
      return <MetricsBody widget={widget as Extract<Widget, { kind: "metrics" }>} opu={opu} category={category} brand={brand} />;
    case "entities":
      return <EntitiesBody widget={widget as Extract<Widget, { kind: "entities" }>} />;
    case "table":
      return <TableBody widget={widget as Extract<Widget, { kind: "table" }>} opu={opu} category={category} brand={brand} />;
    case "chart":
      return <ChartBody widget={widget as Extract<Widget, { kind: "chart" }>} opu={opu} site={site} />;
    case "decomp":
      return <DecompBody widget={widget as Extract<Widget, { kind: "decomp" }>} opu={opu} />;
    case "dbxChart":
      return <DbxChartBody widget={widget} filters={filters} />;
    case "dbxTable":
      return <DbxTableBody widget={widget} filters={filters} />;
    case "bridgeChart":
      return <BridgeChartBody widget={widget} filters={filters} />;
    case "bridgeTable":
      return <BridgeTableBody widget={widget} filters={filters} />;
    case "bridgeCard":
      return <BridgeCardBody widget={widget} filters={filters} />;
    case "bridgeMatrix":
      return <BridgeMatrixBody widget={widget} />;
    case "staticSnapshot":
      return (
        <div className="h-full overflow-auto px-4 py-3">
          <GenericWidgetTreeRenderer node={widget.widgetTree} />
        </div>
      );
    case "note":
      return (
        <div className="h-full px-5 py-4 flex items-center gap-4 overflow-hidden">
          {widget.title && (
            <div className="kicker shrink-0 text-[var(--mint)]">[ {widget.title.toUpperCase()} ]</div>
          )}
          <div
            className="canvas-prose min-w-0 text-[13.5px] text-[var(--bone-soft)] leading-snug [&_p]:m-0"
            style={{
              display: "-webkit-box",
              WebkitLineClamp: widget.pos.h <= 1 ? 2 : 5,
              WebkitBoxOrient: "vertical",
              overflow: "hidden",
            }}
          >
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{widget.markdown}</ReactMarkdown>
          </div>
        </div>
      );
  }
}

function bindingParam(widget: Widget, key: string): unknown {
  return widget.kind !== "note" &&
    widget.kind !== "staticSnapshot" &&
    widget.kind !== "chart" &&
    widget.kind !== "decomp" &&
    widget.kind !== "bridgeChart" &&
    widget.kind !== "bridgeTable" &&
    widget.kind !== "bridgeCard" &&
    widget.kind !== "bridgeMatrix"
    ? widget.dataBinding?.params?.[key]
    : undefined;
}

function stringParam(widget: Widget, key: string, fallback?: string): string | undefined {
  const value = bindingParam(widget, key);
  return typeof value === "string" && value ? value : fallback;
}

function numberParam(widget: Widget, key: string, fallback: number): number {
  const value = bindingParam(widget, key);
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function stringArrayParam(widget: Widget, key: string, fallback: string[]): string[] {
  const value = bindingParam(widget, key);
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : fallback;
}

// ---------------------------------------------------------------------------
// KPI / gauge
// ---------------------------------------------------------------------------

function KpiBody({
  widget, opu, site, period,
}: Readonly<{ widget: Extract<Widget, { kind: "kpi" | "gauge" }>; opu?: string; site?: string; period?: string }>) {
  const { value, target, period: usedPeriod, loading } = useMetricLatest({
    metricName: widget.metricName,
    opu: widget.opu ?? opu,
    site: widget.site ?? site,
    period: widget.period ?? period,
  });
  if (loading) return <Loading />;
  if (value == null) return <NotFound>{widget.metricName} · {opu ?? "all OPUs"}</NotFound>;
  const t = tone(value, target);
  const delta = target != null ? Math.round((value - target) * 100) / 100 : null;
  const display = Math.abs(value) >= 1000 ? value.toFixed(0) : value.toFixed(2);
  return (
    <div className="p-5 pt-7 h-full flex flex-col">
      <div className="kicker">{[opu ?? widget.opu, usedPeriod].filter(Boolean).join(" · ")}</div>
      <div className="text-[13px] text-[var(--bone-soft)] mt-2">{widget.title ?? widget.metricName}</div>
      <div className="mt-3 flex items-baseline gap-2">
        <span className={`hero-num tone-${t}`}>{display}</span>
      </div>
      {target != null && (
        <div className="mt-3 font-mono text-[10.5px] tracking-wider text-[var(--muted)]">
          TARGET <span className="text-[var(--bone-soft)] tabular ml-1">{target.toFixed(2)}</span>
          {delta != null && (
            <span className={`tone-${t} tabular ml-3`}>
              {delta > 0 ? "+" : ""}{delta}
            </span>
          )}
        </div>
      )}
      <button
        type="button"
        data-no-drag
        onClick={() => setFilters({
          opu: widget.opu ?? opu,
          site: widget.site ?? site,
          period: widget.period ?? usedPeriod ?? undefined,
        })}
        className="mt-auto self-start font-mono text-[9px] tracking-[0.14em] uppercase text-[var(--mint)] hover:text-[var(--bone)]"
      >
        Focus this scope ↗
      </button>
      {widget.kind === "gauge" && value != null && (
        <GaugeArc value={value} target={target} className="mt-2" />
      )}
    </div>
  );
}

function GaugeArc({ value, target, className }: Readonly<{ value: number; target: number | null; className?: string }>) {
  const max = target != null ? Math.max(value, target) * 1.2 : value * 1.2;
  const t = tone(value, target);
  const color = t === "critical" ? CHART_CORAL : t === "warning" ? CHART_AMBER : CHART_MINT;
  const options = dashboardGaugeOptions(value, target, max, color);
  return (
    <div className={`h-24 min-h-0 w-full overflow-hidden ${className ?? ""}`}>
      <GenericChart options={options} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Sparkline
// ---------------------------------------------------------------------------

function SparklineBody({
  widget, opu, site,
}: Readonly<{ widget: Extract<Widget, { kind: "sparkline" }>; opu?: string; site?: string }>) {
  const trend = useMetricTrend({
    metricName: widget.metricName,
    opu: widget.opu ?? opu,
    site: widget.site ?? site,
  });
  const series = (trend.data?.rows ?? []).filter((r) => r.actual != null);
  if (trend.isLoading) return <Loading />;
  if (series.length === 0) return <NotFound>{widget.metricName}</NotFound>;
  const latest = series[series.length - 1];
  const first  = series[0];
  const values = series.map((s) => s.actual as number);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = Math.max(1e-9, max - min);

  const delta = first.actual && latest.actual
    ? Math.round(((latest.actual - first.actual) / first.actual) * 1000) / 10
    : null;
  const t = tone(latest.actual ?? null, latest.target ?? null);
  const color = TONE_COLOR[t];
  const chartColor = t === "critical" ? CHART_CORAL : t === "warning" ? CHART_AMBER : CHART_MINT;
  const options = dashboardSparklineOptions(series, chartColor);

  return (
    <div className="p-5 pt-7">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="kicker">{[widget.opu ?? opu, `${series.length} pts`].filter(Boolean).join(" · ")}</div>
          <div className="text-[13px] text-[var(--bone-soft)] mt-1 truncate" title={widget.metricName}>{widget.metricName}</div>
        </div>
        {delta != null && (
          <span className={`font-mono text-[11px] tabular tracking-wider uppercase tone-${delta >= 0 ? "positive" : "critical"}`}>
            {delta >= 0 ? "▲" : "▼"} {Math.abs(delta)}%
          </span>
        )}
      </div>
      <div className="mt-3 flex items-baseline gap-2">
        <span className={`hero-num tone-${t}`}>
          {latest.actual != null ? (Math.abs(latest.actual) >= 1000 ? latest.actual.toFixed(0) : latest.actual.toFixed(2)) : "—"}
        </span>
      </div>
      <div className="mt-3 h-16">
        <GenericChart options={options} />
      </div>
      <div className="mt-2 flex items-center justify-between font-mono text-[10px] tracking-wider text-[var(--muted)]">
        <span>{first.period}</span>
        <span>{latest.period}</span>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Trend (full chart)
// ---------------------------------------------------------------------------

function TrendBody({
  widget, opu, site,
}: Readonly<{ widget: Extract<Widget, { kind: "trend" }>; opu?: string; site?: string }>) {
  const trend = useMetricTrend({
    metricName: widget.metricName,
    opu: widget.opu ?? opu,
    site: widget.site ?? site,
  });
  const trendLine = trend.data?.trend ?? [];
  const series = (trend.data?.rows ?? [])
    .map((r, i) => ({ ...r, trend: trendLine[i] ?? null }))
    .filter((r) => r.actual != null);
  if (trend.isLoading) return <Loading />;
  if (series.length === 0) return <NotFound>{widget.metricName}</NotFound>;
  const latest = series[series.length - 1];
  const prior = series.length > 1 ? series[series.length - 2] : undefined;
  const change = prior?.actual != null && latest.actual != null ? latest.actual - prior.actual : null;
  const coverage = `${series.length}/${trend.data?.rows.length ?? series.length}`;
  const options = dashboardTrendOptions({
    rows: series,
    title: widget.title ?? widget.metricName,
    variant: widget.variant ?? "area",
    onPeriodClick: (selectedPeriod) => setFilters({ period: selectedPeriod }),
  });

  return (
    <div className="h-full w-full flex flex-col p-3 pt-7">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="kicker">{[widget.opu ?? opu, `${series.length} pts`].filter(Boolean).join(" · ")}</div>
          <div className="font-display-stand text-[18px] mt-0.5 truncate">{widget.title ?? widget.metricName}</div>
        </div>
        <DecisionSignal
          value={latest.actual}
          target={latest.target}
          change={change}
          coverage={coverage}
        />
      </div>
      <div className="flex-1 min-h-0 mt-2">
        <GenericChart options={options} />
      </div>
      <div className="shrink-0 pt-1 font-mono text-[9px] uppercase tracking-wider text-[var(--muted)]">Click a point to filter the dashboard period</div>
    </div>
  );
}

function DecisionSignal({
  value,
  target,
  change,
  coverage,
}: Readonly<{ value: number | null | undefined; target: number | null | undefined; change: number | null; coverage: string }>) {
  const status = tone(value ?? null, target ?? null);
  return (
    <div className="shrink-0 text-right font-mono text-[9px] tracking-wider uppercase text-[var(--muted)] leading-relaxed">
      <div className={`tone-${status}`}>{status === "neutral" ? "Unbenchmarked" : status}</div>
      <div>Coverage {coverage}</div>
      {change != null && <div className={change >= 0 ? "tone-positive" : "tone-critical"}>{change >= 0 ? "▲" : "▼"} {Math.abs(change).toFixed(2)} vs prior</div>}
    </div>
  );
}

function ForecastBody({
  widget, opu, site,
}: Readonly<{ widget: Extract<Widget, { kind: "forecast" }>; opu?: string; site?: string }>) {
  const forecast = useMetricForecast({
    metricName: widget.metricName,
    opu: widget.opu ?? opu,
    site: widget.site ?? site,
    horizon: widget.horizon,
  });
  if (forecast.isLoading) return <Loading />;
  const data = forecast.data;
  if (!data || data.history.values.length === 0) return <NotFound>{widget.metricName}</NotFound>;
  const options = dashboardForecastOptions({
    history: data.history,
    forecast: data.forecast,
    title: widget.title ?? widget.metricName,
  });

  return (
    <div className="h-full w-full flex flex-col p-3 pt-7">
      <div className="kicker">{[widget.opu ?? opu, data.model ?? "forecast"].filter(Boolean).join(" · ")}</div>
      <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? widget.metricName}</div>
      <div className="flex-1 min-h-0 mt-2">
        <GenericChart options={options} />
      </div>
    </div>
  );
}

function MultiTrendBody({
  widget, opu, site,
}: Readonly<{ widget: Extract<Widget, { kind: "multiTrend" }>; opu?: string; site?: string }>) {
  const names = Array.from(new Set(widget.metricNames.filter(Boolean))).slice(0, MULTI_TREND_MAX);
  const slot0 = useMetricTrend({ metricName: names[0], opu: widget.opu ?? opu, site: widget.site ?? site, rangeCd: widget.rangeCd });
  const slot1 = useMetricTrend({ metricName: names[1], opu: widget.opu ?? opu, site: widget.site ?? site, rangeCd: widget.rangeCd });
  const slot2 = useMetricTrend({ metricName: names[2], opu: widget.opu ?? opu, site: widget.site ?? site, rangeCd: widget.rangeCd });
  const slot3 = useMetricTrend({ metricName: names[3], opu: widget.opu ?? opu, site: widget.site ?? site, rangeCd: widget.rangeCd });
  const slot4 = useMetricTrend({ metricName: names[4], opu: widget.opu ?? opu, site: widget.site ?? site, rangeCd: widget.rangeCd });
  const slots = [slot0, slot1, slot2, slot3, slot4];
  const loading = names.some((_, index) => slots[index].isLoading);
  if (loading) return <Loading />;

  const rawSeries = names.map((name, index) => ({
    name,
    color: SERIES_COLORS[index % SERIES_COLORS.length],
    rows: (slots[index].data?.rows ?? []).filter((row) => row.actual != null),
  })).filter((series) => series.rows.length > 0);

  if (rawSeries.length === 0) return <NotFound>{names.join(", ") || "multi trend"}</NotFound>;

  const normalize = widget.normalize !== false;
  const pointsBySeries = rawSeries.map((series) => {
    const first = series.rows.find((row) => typeof row.actual === "number")?.actual ?? null;
    return {
      ...series,
      points: series.rows.map((row) => {
        const actual = row.actual as number;
        const value = normalize && first ? (actual / first) * 100 : actual;
        return { period: row.period, value };
      }),
    };
  });
  const periods = Array.from(new Set(pointsBySeries.flatMap((series) => series.points.map((point) => point.period)))).sort();
  const options = dashboardMultiTrendOptions(pointsBySeries, periods, normalize);

  return (
    <div className="h-full w-full flex flex-col p-3 pt-7">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="kicker">[ MULTI TREND · {normalize ? "INDEXED" : "RAW"} · {(widget.opu ?? opu) ?? "ALL OPUs"} ]</div>
          <div className="font-display-stand text-[18px] mt-0.5 truncate">{widget.title ?? "Combined trend comparison"}</div>
        </div>
      </div>
      <div className="flex-1 min-h-0 mt-2">
        <GenericChart options={options} />
      </div>
      <div className="shrink-0 flex flex-wrap gap-x-3 gap-y-1 px-1 pt-1">
        {pointsBySeries.map((series) => (
          <span key={series.name} className="inline-flex items-center gap-1.5 text-[10.5px] text-[var(--bone-soft)]">
            <span className="h-1.5 w-4 rounded-full" style={{ background: series.color }} />
            <span className="truncate max-w-[180px]" title={series.name}>{series.name}</span>
          </span>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Compare (multi-metric bars)
// ---------------------------------------------------------------------------

const COMPARE_MAX = 4;

function CompareBody({
  widget, opu, period,
}: Readonly<{ widget: Extract<Widget, { kind: "compare" }>; opu?: string; period?: string }>) {
  // Deduplicate before slicing so two identical names don't produce twin bars.
  // Always call exactly COMPARE_MAX hooks so React's hook-ordering rule holds.
  const names = Array.from(new Set(widget.metricNames)).slice(0, COMPARE_MAX);
  const slot0 = useMetricLatest({ metricName: names[0], opu: widget.opu ?? opu, period: widget.period ?? period });
  const slot1 = useMetricLatest({ metricName: names[1], opu: widget.opu ?? opu, period: widget.period ?? period });
  const slot2 = useMetricLatest({ metricName: names[2], opu: widget.opu ?? opu, period: widget.period ?? period });
  const slot3 = useMetricLatest({ metricName: names[3], opu: widget.opu ?? opu, period: widget.period ?? period });
  const slots = [slot0, slot1, slot2, slot3];
  const items = names.map((name, i) => ({ name, state: slots[i] }));

  if (items.some((it) => it.state.loading)) return <Loading />;
  const resolved = items.filter((it) => it.state.value != null);
  if (resolved.length === 0) {
    return <NotFound>{widget.metricNames.join(", ")}</NotFound>;
  }
  const options = dashboardCompareOptions(resolved.map((it) => ({
    name: it.name,
    value: it.state.value!,
    target: it.state.target,
  })));

  return (
    <div className="h-full w-full flex flex-col p-0 pt-6">
      <div className="px-4 pb-2 border-b border-[var(--line)]">
        <div className="kicker">[ COMPARE · {widget.period ?? period ?? "latest"} ]</div>
        <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? "Side-by-side"}</div>
      </div>
      <div className="flex-1 min-h-0 p-3">
        <GenericChart options={options} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Heatmap (metrics × periods)
// ---------------------------------------------------------------------------

function HeatmapBody({
  widget, opu, category, site, brand,
}: Readonly<{ widget: Extract<Widget, { kind: "heatmap" }>; opu?: string; category?: string; site?: string; brand?: string }>) {
  const rowKind = widget.rowKind ?? "metric_nm";
  const m = useMetricHeatmap({
    rowKind,
    metricName: widget.metricName,
    opu: widget.opu ?? opu,
    site: widget.site ?? site,
    brand: widget.brand ?? brand,
    category: widget.category ?? category,
    rangeCd: widget.rangeCd,
    periods: 18,
  });
  if (m.isLoading) return <Loading />;
  const rows = m.data?.rows ?? [];
  if (rows.length === 0) return <NotFound>no metrics</NotFound>;

  const byMetric = new Map<string, { period: string; value: number }[]>();
  for (const r of rows) {
    if (!r.name || !r.period || r.value == null) continue;
    const existing = byMetric.get(r.name) ?? [];
    existing.push({ period: r.period, value: r.value });
    byMetric.set(r.name, existing);
  }
  for (const [name, cells] of byMetric.entries()) {
    byMetric.set(name, cells.sort((a, b) => a.period.localeCompare(b.period)));
  }

  const metricNames = Array.from(byMetric.keys()).sort();
  if (metricNames.length === 0) return <NotFound>no actuals</NotFound>;
  const periodLabels = Array.from(new Set(
    Array.from(byMetric.values()).flatMap((cells) => cells.map((c) => c.period)),
  )).sort().slice(-18);
  const shownRows = metricNames.slice(0, 10);
  const visibleCells = shownRows.flatMap((name) => {
    const byPeriod = new Map((byMetric.get(name) ?? []).map((cell) => [cell.period, cell]));
    return periodLabels.map((period) => byPeriod.get(period)).filter((cell): cell is { period: string; value: number } => !!cell);
  });
  const allValues = visibleCells.map((cell) => cell.value);
  const globalLo = allValues.length ? Math.min(...allValues) : 0;
  const globalHi = allValues.length ? Math.max(...allValues) : 0;
  const options = dashboardHeatmapOptions({
    rowLabels: shownRows,
    periodLabels,
    byMetric,
    min: globalLo,
    max: globalHi,
    onPeriodClick: (period) => setFilters({ period }),
  });

  return (
    <div className="h-full w-full flex flex-col p-3 pt-6 overflow-hidden">
      <div className="shrink-0 flex items-baseline justify-between gap-3 border-b border-[var(--line)] pb-2">
        <div className="min-w-0">
          <div className="kicker">[ HEATMAP · {(widget.opu ?? opu) ?? "ALL OPUs"}{(widget.category ?? category) ? ` · ${widget.category ?? category}` : ""} ]</div>
          <div className="font-display-stand text-[17px] mt-0.5 truncate">{widget.title ?? "Performance heatmap"}</div>
        </div>
        <div className="font-mono text-[9.5px] tracking-wider text-[var(--muted)] uppercase shrink-0 text-right">
          <div>{shownRows.length} rows</div>
          <div className="text-[var(--mint)] mt-0.5">Click a cell to filter period</div>
        </div>
      </div>
      <div className="flex-1 min-h-0 pt-3">
        <GenericChart options={options} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Metrics catalogue table
// ---------------------------------------------------------------------------

function MetricsBody({
  widget, opu, category, brand,
}: Readonly<{ widget: Extract<Widget, { kind: "metrics" }>; opu?: string; category?: string; brand?: string }>) {
  const m = useMetrics({
    metricName: widget.metricName,
    opu: widget.opu ?? opu,
    brand: widget.brand ?? brand,
    category: widget.category ?? category,
  });
  if (m.isLoading) return <Loading />;
  const rows = m.data ?? [];
  return (
    <div className="h-full w-full flex flex-col p-0 pt-6">
      <div className="px-4 pb-2 border-b border-[var(--line)]">
        <div className="kicker">[ CATALOGUE · {rows.length.toString().padStart(2, "0")} ]</div>
        <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? "Metrics"}</div>
      </div>
      <div className="flex-1 min-h-0 overflow-auto" data-no-drag="">
        <table className="w-full text-[12.5px]">
          <tbody>
            {rows.slice(0, 200).map((r) => (
              <tr key={r.metric_id} className="border-t border-[var(--line)]">
                <td className="px-4 py-2 font-display-stand text-[14px]">{r.metric}</td>
                <td className="py-2 pr-3 font-mono text-[10px] uppercase tracking-wider text-[var(--bone-soft)]">{r.range_cd ?? "—"}</td>
                <td className="py-2 pr-3 text-[var(--bone-soft)] truncate max-w-[160px]" title={r.opu ?? undefined}>{r.opu ?? "—"}</td>
                <td className="py-2 pr-4 text-right font-mono text-[11px] tabular text-[var(--bone)]">
                  {r.latest_actual != null ? r.latest_actual.toFixed(2) : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Entities table
// ---------------------------------------------------------------------------

function EntitiesBody({
  widget,
}: Readonly<{ widget: Extract<Widget, { kind: "entities" }> }>) {
  const e = useEntities(widget.entityKind);
  if (e.isLoading) return <Loading />;
  const rows = e.data ?? [];
  return (
    <div className="h-full w-full flex flex-col p-0 pt-6">
      <div className="px-4 pb-2 border-b border-[var(--line)]">
        <div className="kicker">[ {(widget.entityKind ?? "BRAND").toUpperCase()} · {rows.length.toString().padStart(2, "0")} ]</div>
        <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? widget.entityKind}</div>
      </div>
      <div className="flex-1 min-h-0 overflow-auto" data-no-drag="">
        <table className="w-full text-[13px]">
          <tbody>
            {rows.slice(0, 80).map((r) => (
              <tr key={r.value} className="border-t border-[var(--line)]">
                <td className="px-4 py-2 text-[var(--bone)]">{r.value}</td>
                <td className="py-2 pr-4 text-right font-mono text-[11px] tabular text-[var(--muted-hi)]">
                  {r.frequency.toLocaleString()}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Generic live table (metric catalogue / entities)
// ---------------------------------------------------------------------------

function TableBody({
  widget, opu, category, brand,
}: Readonly<{ widget: Extract<Widget, { kind: "table" }>; opu?: string; category?: string; brand?: string }>) {
  const tableKind = stringParam(widget, "tableKind", widget.tableKind ?? "metrics") === "entities" ? "entities" : "metrics";
  const limit = Math.max(1, Math.min(200, numberParam(widget, "limit", widget.limit ?? 100)));
  const metricRows = useMetrics({
    metricName: stringParam(widget, "metricName", widget.metricName),
    opu: stringParam(widget, "opu", widget.opu ?? opu),
    brand: stringParam(widget, "brand", widget.brand ?? brand),
    category: stringParam(widget, "category", widget.category ?? category),
    limit,
  });
  const entityKind = stringParam(widget, "entityKind", widget.entityKind ?? "metric") as Parameters<typeof useEntities>[0];
  const entityRows = useEntities(entityKind);

  if (tableKind === "entities") {
    if (entityRows.isLoading) return <Loading />;
    const columns = stringArrayParam(widget, "columns", widget.columns ?? ["value", "frequency"]);
    const rows = sortRows((entityRows.data ?? []).slice(0, limit), widget);
    return (
      <LiveTableShell title={widget.title ?? `${entityKind} table`} kicker={`ENTITIES · ${rows.length.toString().padStart(2, "0")}`}>
        <LiveTable columns={columns} rows={rows} />
      </LiveTableShell>
    );
  }

  if (metricRows.isLoading) return <Loading />;
  const columns = stringArrayParam(
    widget,
    "columns",
    widget.columns ?? ["metric", "range_cd", "opu", "site", "latest_period", "latest_actual", "latest_target"],
  );
  const rows = sortRows((metricRows.data ?? []).slice(0, limit), widget);
  return (
    <LiveTableShell title={widget.title ?? "Metrics table"} kicker={`METRICS · ${rows.length.toString().padStart(2, "0")}`}>
      <LiveTable columns={columns} rows={rows} />
    </LiveTableShell>
  );
}

function LiveTableShell({
  title, kicker, children,
}: Readonly<{ title: string; kicker: string; children: React.ReactNode }>) {
  return (
    <div className="h-full w-full flex flex-col p-0 pt-6">
      <div className="px-4 pb-2 border-b border-[var(--line)]">
        <div className="kicker">[ TABLE · {kicker} ]</div>
        <div className="font-display-stand text-[18px] mt-0.5">{title}</div>
      </div>
      <div className="flex-1 min-h-0 overflow-auto" data-no-drag="">
        {children}
      </div>
    </div>
  );
}

function sortRows<T extends Record<string, unknown>>(rows: T[], widget: Extract<Widget, { kind: "table" }>): T[] {
  const sort = widget.sort;
  if (!sort?.field) return rows;
  return [...rows].sort((a, b) => {
    const av = a[sort.field];
    const bv = b[sort.field];
    const result = compareCell(av, bv);
    return sort.direction === "desc" ? -result : result;
  });
}

function compareCell(a: unknown, b: unknown): number {
  if (typeof a === "number" && typeof b === "number") return a - b;
  return formatCell(a).localeCompare(formatCell(b));
}

// ---------------------------------------------------------------------------
// Databricks/EDB chart + table
// ---------------------------------------------------------------------------

function DbxChartBody({ widget, filters }: Readonly<{ widget: Extract<Widget, { kind: "dbxChart" }>; filters: GlobalFilters }>) {
  const result = useDbxFetch({
    table: widget.table,
    filters: mergeFilters(widget, filters),
    order: widget.order,
    limit: widget.limit ?? 200,
  });
  if (result.isLoading) return <Loading />;
  const rows = result.data?.rows ?? [];
  if (rows.length === 0) return <NotFound>{widget.table}</NotFound>;

  const options = widget.chartType === "pie"
    ? dashboardPieOptions(rows, widget.xColumn, widget.yColumn)
    : dashboardSeriesOptions({
        rows, chartType: widget.chartType, xColumn: widget.xColumn, yColumn: widget.yColumn, seriesColumn: widget.seriesColumn,
      });

  return (
    <div className="h-full w-full flex flex-col p-3 pt-7">
      <div className="kicker">{[widget.table, `${rows.length} rows`].filter(Boolean).join(" · ")}</div>
      <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? widget.table}</div>
      <div className="flex-1 min-h-0 mt-2">
        <GenericChart options={options} />
      </div>
    </div>
  );
}

function DbxTableBody({ widget, filters }: Readonly<{ widget: Extract<Widget, { kind: "dbxTable" }>; filters: GlobalFilters }>) {
  const result = useDbxFetch({
    table: widget.table,
    columns: widget.columns,
    filters: mergeFilters(widget, filters),
    order: widget.order,
    limit: widget.limit ?? 100,
  });
  if (result.isLoading) return <Loading />;
  const rows = result.data?.rows ?? [];
  const columns = widget.columns ?? (rows[0] ? Object.keys(rows[0]) : []);
  return (
    <div className="h-full w-full flex flex-col p-0 pt-6">
      <div className="px-4 pb-2 border-b border-[var(--line)]">
        <div className="kicker">[ TABLE · {rows.length.toString().padStart(2, "0")} ]</div>
        <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? widget.table}</div>
      </div>
      <div className="flex-1 min-h-0 overflow-auto" data-no-drag="">
        <LiveTable columns={columns} rows={rows} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Source Bridge — live chart/table/card from an ingested PowerBI report.
// Same "client self-fetches its own stored binding" contract as
// DbxChartBody/DbxTableBody above, just against Postgres via
// pg_bridge_connector (see useBridgeFetch/POST /api/bridge/dashboards/fetch)
// instead of Databricks.
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Generic Power BI-parity chart (metric warehouse)
// ---------------------------------------------------------------------------

const RIBBON_TOP_N = 8;

function ChartBody({
  widget, opu, site,
}: Readonly<{ widget: Extract<Widget, { kind: "chart" }>; opu?: string; site?: string }>) {
  const dashboard = useSandbox();
  const chartType = widget.chartType;
  const categorical =
    CATEGORY_ONLY_TYPES.has(chartType) ||
    (!!widget.dimension && DIMENSION_SWITCHABLE_TYPES.has(chartType));
  const ribbon = chartType === "ribbon";
  const timeBased = !categorical && !ribbon;

  // All three sources are unconditional hooks; the two not needed by this
  // chart type resolve to a null SWR key and never fetch.
  const trend = useMetricTrend({
    metricName: timeBased ? widget.metricName : undefined,
    opu: widget.opu ?? opu,
    site: widget.site ?? site,
    rangeCd: widget.rangeCd,
  });
  const leaderboard = useLeaderboard({
    metric: categorical ? widget.metricName : "",
    dimension: widget.dimension ?? "site",
    limit: widget.limit ?? (chartType === "tilemap" ? 14 : 10),
  });
  const heatmap = useMetricHeatmap({
    enabled: ribbon,
    rowKind: "opu_desc",
    metricName: widget.metricName,
    site: widget.site ?? site,
    rangeCd: widget.rangeCd,
  });
  const color = widget.color ?? dashboard.accentColor;

  let options: Highcharts.Options;
  let scope: string;
  if (categorical) {
    if (leaderboard.isLoading) return <Loading />;
    const items: CategoryItem[] = (leaderboard.data?.rows ?? [])
      .filter((r) => r.value != null)
      .map((r) => ({ name: r.name, value: r.value as number, target: r.target }));
    if (items.length === 0) return <NotFound>{widget.metricName}</NotFound>;
    options = categoryChartOptions({ items, chartType, valueLabel: widget.metricName, color });
    scope = `by ${widget.dimension ?? "site"} · latest values · top ${items.length}`;
  } else if (ribbon) {
    if (heatmap.isLoading) return <Loading />;
    const byName = new Map<string, Map<string, number>>();
    const periodSet = new Set<string>();
    for (const cell of heatmap.data?.rows ?? []) {
      if (!cell.name || !cell.period || cell.value == null) continue;
      periodSet.add(cell.period);
      const values = byName.get(cell.name) ?? new Map<string, number>();
      values.set(cell.period, cell.value);
      byName.set(cell.name, values);
    }
    const periods = Array.from(periodSet).sort();
    const top = Array.from(byName.entries())
      .map(([name, values]) => {
        const lastPeriod = Array.from(values.keys()).sort().pop() as string;
        return { name, latest: values.get(lastPeriod) as number };
      })
      .sort((a, b) => b.latest - a.latest)
      .slice(0, RIBBON_TOP_N);
    if (periods.length === 0 || top.length === 0) return <NotFound>{widget.metricName}</NotFound>;
    options = ribbonChartOptions({
      periods,
      valuesByName: new Map(top.map((t) => [t.name, byName.get(t.name) as Map<string, number>])),
    });
    scope = `rank across OPUs · top ${top.length} by latest value`;
  } else {
    if (trend.isLoading) return <Loading />;
    const rows = trend.data?.rows ?? [];
    if (!rows.some((r) => r.actual != null)) return <NotFound>{widget.metricName}</NotFound>;
    options = timeChartOptions({
      rows,
      trendLine: trend.data?.trend,
      chartType,
      valueLabel: widget.metricName,
      color,
    });
    scope = chartType === "waterfall" ? "period-over-period change" : "over time";
  }

  return (
    <div className="h-full w-full flex flex-col p-3 pt-7">
      <div className="kicker">{[chartType.toUpperCase(), scope].filter(Boolean).join(" · ")}</div>
      <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? widget.metricName}</div>
      <div className="flex-1 min-h-0 mt-2">
        <GenericChart options={options} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Decomposition tree (metric warehouse)
// ---------------------------------------------------------------------------

/** Each entity's most recent non-null value — decomposition nodes always
 * speak "latest", never a sum over time (metric values aren't additive
 * across periods). */
function latestPerName(cells: MetricHeatmapCell[]): { name: string; value: number }[] {
  const best = new Map<string, { period: string; value: number }>();
  for (const cell of cells) {
    if (!cell.name || !cell.period || cell.value == null) continue;
    const prev = best.get(cell.name);
    if (!prev || cell.period > prev.period) best.set(cell.name, { period: cell.period, value: cell.value });
  }
  return Array.from(best.entries())
    .map(([name, v]) => ({ name, value: v.value }))
    .sort((a, b) => b.value - a.value);
}

function DecompColumn({
  label, items, selected, onPick, loading,
}: Readonly<{
  label: string;
  items: { name: string; value: number }[];
  selected?: string | null;
  onPick?: (name: string) => void;
  loading?: boolean;
}>) {
  const maxAbs = Math.max(...items.map((it) => Math.abs(it.value)), 1e-9);
  return (
    <div className="flex-1 min-w-0 flex flex-col border-l border-[var(--line)] pl-3 first:border-l-0 first:pl-0">
      <div className="font-mono text-[9.5px] tracking-[0.2em] uppercase text-[var(--muted)] mb-1.5 shrink-0">{label}</div>
      {loading ? (
        <div className="text-[11px] text-[var(--muted)]">Loading…</div>
      ) : (
        <div className="flex-1 min-h-0 overflow-y-auto space-y-1 pr-1" data-no-drag>
          {items.map((it) => {
            const isSelected = selected === it.name;
            return (
              <button
                key={it.name}
                type="button"
                onClick={onPick ? () => onPick(it.name) : undefined}
                className={`w-full text-left rounded-md border px-2 py-1.5 transition-colors ${
                  isSelected
                    ? "border-[var(--mint)] bg-[var(--mint)]/10"
                    : "border-[var(--line-hi)] hover:border-[var(--bone-soft)]"
                } ${onPick ? "cursor-pointer" : "cursor-default"}`}
              >
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-[12px] text-[var(--bone-soft)] truncate" title={it.name}>{it.name}</span>
                  <span className="font-mono text-[11px] tabular text-[var(--bone)]">{it.value.toFixed(2)}</span>
                </div>
                <div className="mt-1 h-[3px] rounded bg-[var(--line)] overflow-hidden">
                  <div
                    className="h-full rounded bg-[var(--mint)]"
                    style={{ width: `${Math.max(4, (Math.abs(it.value) / maxAbs) * 100)}%` }}
                  />
                </div>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

function DecompBody({
  widget, opu,
}: Readonly<{ widget: Extract<Widget, { kind: "decomp" }>; opu?: string }>) {
  const [selCategory, setSelCategory] = React.useState<string | null>(null);
  const [selOpu, setSelOpu] = React.useState<string | null>(null);
  const effectiveOpu = widget.opu ?? opu;
  const lvl1 = useMetricHeatmap({
    rowKind: "kpi_category",
    metricName: widget.metricName,
    opu: effectiveOpu,
  });
  const lvl2 = useMetricHeatmap({
    enabled: !!selCategory,
    rowKind: "opu_desc",
    metricName: widget.metricName,
    category: selCategory ?? undefined,
  });
  // The metric level only adds information when the tree isn't already
  // pinned to a single metric.
  const showMetricLevel = !!selCategory && !!selOpu && !widget.metricName;
  const lvl3 = useMetricHeatmap({
    enabled: showMetricLevel,
    rowKind: "metric_nm",
    category: selCategory ?? undefined,
    opu: selOpu ?? undefined,
  });

  if (lvl1.isLoading) return <Loading />;
  const level1 = latestPerName(lvl1.data?.rows ?? []);
  if (level1.length === 0) return <NotFound>{widget.metricName ?? "metric portfolio"}</NotFound>;
  const rootValue = level1.reduce((sum, it) => sum + it.value, 0) / level1.length;
  const rootLabel = widget.metricName ?? "All metrics";

  return (
    <div className="h-full w-full flex flex-col p-3 pt-7">
      <div className="kicker">DECOMPOSITION · avg of latest values per node</div>
      <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? `Decompose · ${rootLabel}`}</div>
      <div className="text-[11px] text-[var(--muted)] mt-0.5">Click a node to break it down — Category → OPU{widget.metricName ? "" : " → Metric"}</div>
      <div className="flex-1 min-h-0 mt-2 flex gap-3">
        <div className="w-[150px] shrink-0 flex flex-col justify-start">
          <div className="rounded-md border border-[var(--line-hi)] px-3 py-2.5">
            <div className="font-mono text-[9.5px] tracking-[0.18em] uppercase text-[var(--muted)]">{rootLabel}</div>
            <div className="hero-num text-[22px] mt-1">{rootValue.toFixed(2)}</div>
          </div>
        </div>
        <DecompColumn
          label="Category"
          items={level1}
          selected={selCategory}
          onPick={(name) => {
            setSelCategory(name === selCategory ? null : name);
            setSelOpu(null);
          }}
        />
        {selCategory && (
          <DecompColumn
            label="OPU"
            items={latestPerName(lvl2.data?.rows ?? [])}
            selected={selOpu}
            loading={lvl2.isLoading}
            onPick={widget.metricName ? undefined : (name) => setSelOpu(name === selOpu ? null : name)}
          />
        )}
        {showMetricLevel && (
          <DecompColumn
            label="Metric"
            items={latestPerName(lvl3.data?.rows ?? [])}
            loading={lvl3.isLoading}
          />
        )}
      </div>
    </div>
  );
}

const VALUE_ALIAS = "value";

function bridgeChartOptions({
  rows, chartType, groupByColumn, seriesColumn, groupByLabel, valueLabel, color,
}: {
  rows: Record<string, unknown>[];
  chartType: Extract<Widget, { kind: "bridgeChart" }>["chartType"];
  groupByColumn?: string;
  seriesColumn?: string;
  groupByLabel?: string;
  valueLabel?: string;
  /** Per-widget override, falling back to the dashboard accent, then the
   * default mint — see BridgeChartBody. */
  color?: string;
}): Highcharts.Options {
  const seriesColor = color || CHART_MINT;
  if (chartType === "gauge") {
    const raw = rows[0]?.[VALUE_ALIAS];
    const value = typeof raw === "number" ? raw : 0;
    return dashboardGaugeOptions(value, null, Math.max(value * 1.2, 1), seriesColor);
  }

  if ((CATEGORY_ONLY_TYPES as ReadonlySet<string>).has(chartType)) {
    // pie / donut / treemap / funnel / bubble / tilemap — one shared builder
    // with the generic warehouse chart, so every source renders the whole
    // catalog identically (rows are already {group, value}).
    const items: CategoryItem[] = rows.map((r) => ({
      name: groupByColumn ? String(r[groupByColumn]) : (valueLabel ?? "Value"),
      value: typeof r[VALUE_ALIAS] === "number" ? (r[VALUE_ALIAS] as number) : 0,
      target: null,
    }));
    return categoryChartOptions({
      items,
      chartType: chartType as Parameters<typeof categoryChartOptions>[0]["chartType"],
      valueLabel: valueLabel ?? "Value",
      color,
    });
  }

  // bar / line / area / scatter / waterfall — category axis + one or more series
  const categories = groupByColumn
    ? Array.from(new Set(rows.map((r) => String(r[groupByColumn]))))
    : rows.map((_, i) => String(i));

  let series: Highcharts.SeriesOptionsType[];
  if (seriesColumn) {
    const bySeries = new Map<string, Map<string, number | null>>();
    for (const r of rows) {
      const key = String(r[seriesColumn]);
      const values = bySeries.get(key) ?? new Map<string, number | null>();
      const raw = r[VALUE_ALIAS];
      values.set(groupByColumn ? String(r[groupByColumn]) : "", typeof raw === "number" ? raw : null);
      bySeries.set(key, values);
    }
    series = Array.from(bySeries.entries()).map(([name, values], i) => ({
      type: chartType,
      name,
      data: categories.map((c) => values.get(c) ?? null),
      color: SERIES_COLORS[i % SERIES_COLORS.length],
    })) as Highcharts.SeriesOptionsType[];
  } else {
    series = [{
      type: chartType,
      name: valueLabel ?? "Value",
      data: rows.map((r) => (typeof r[VALUE_ALIAS] === "number" ? (r[VALUE_ALIAS] as number) : null)),
      color: seriesColor,
    }] as Highcharts.SeriesOptionsType[];
  }

  const options = baseDashboardChart(chartType);
  options.xAxis = { ...(options.xAxis as Highcharts.XAxisOptions), categories, title: { text: groupByLabel ?? "" } };
  options.yAxis = { ...(options.yAxis as Highcharts.YAxisOptions), title: { text: valueLabel ?? "" } };
  options.series = series;
  return options;
}

/** A widget only honors the dashboard's global date range when it names its
 * own dateFilterColumn — which real column that range applies to (an
 * actual-delivery-date column for one widget, an expected/requested-date
 * column for another) varies per table, so this is never inferred. */
function bridgeDateFilterParams(
  widget: Readonly<{ dateFilterColumn?: string }>,
  filters: GlobalFilters,
): { date_column?: string; date_start?: string; date_end?: string } {
  if (!widget.dateFilterColumn) return {};
  return { date_column: widget.dateFilterColumn, date_start: filters.dateStart, date_end: filters.dateEnd };
}

function PartialNoteBadge({ note }: Readonly<{ note?: string }>) {
  if (!note) return null;
  return (
    <div className="mt-0.5 text-[10.5px] text-[var(--amber)]" title={note}>
      {note}
    </div>
  );
}

/** A failed bridge fetch must say WHY — rendering an error identically to
 * genuinely-empty rows has repeatedly masked real backend rejections
 * (invalid expression, ambiguous column, Lambda timeout) as "no data". */
function BridgeFetchError({ error, retry }: Readonly<{ error: unknown; retry?: () => void }>) {
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div className="h-full w-full flex items-center justify-center p-4">
      <div className="text-[11px] text-[var(--red,#c0392b)] font-mono break-all max-w-full" title={message}>
        ▲ QUERY FAILED · {message.slice(0, 300)}
        {retry && <button type="button" className="block mt-2 underline" onClick={retry}>Retry query</button>}
      </div>
    </div>
  );
}

function BridgeRefreshNotice({ result }: Readonly<{ result: { error?: unknown; isValidating: boolean; mutate: () => Promise<unknown> } }>) {
  if (!result.error && !result.isValidating) return null;
  return <div role="status" className="px-3 text-xs text-[var(--amber)]">
    {result.error ? <>Refresh failed — showing last loaded data for these filters. <button type="button" className="underline" onClick={() => void result.mutate()}>Retry refresh</button></> : "Refreshing… showing last loaded data."}
  </div>;
}

/** Empty-string order/limit (seen live from an agent-added widget) must not
 * reach the backend — `limit: ""` fails int validation with a 422 that used
 * to render as NO DATA. */
function bridgeOrderLimit(widget: Readonly<{ order?: string; limit?: number }>, fallbackLimit: number) {
  return {
    order: typeof widget.order === "string" && widget.order.trim() ? widget.order : undefined,
    limit: typeof widget.limit === "number" && Number.isFinite(widget.limit) ? widget.limit : fallbackLimit,
  };
}

/** The dashboard's active custom-filter chips as fetch `equals` conditions.
 * A presence chip (derived Pending/Complete status) sends the NULL-ness
 * operator its selected option maps to instead of an equality value. */
function activeCustomEquals(dashboard: ReturnType<typeof useSandbox>) {
  return (dashboard.customFilters ?? [])
    .filter((f) => typeof f.value === "string" && f.value)
    .map((f) => {
      const op = f.presence?.[f.value as string];
      if (op) return { column: f.column, op };
      return { column: f.column, value: f.value as string, via: f.via };
    });
}

function BridgeChartBody({
  widget, filters,
}: Readonly<{ widget: Extract<Widget, { kind: "bridgeChart" }>; filters: GlobalFilters }>) {
  const dashboard = useSandbox();
  // Curated packs apply the dashboard's filter chips server-side; the
  // generic binding is only for widgets without a pack.
  const equals = activeCustomEquals(dashboard);
  const basis = dashboard.daysLateBasis ?? "orig";
  const usePack = !!widget.pack;
  const packResult = useBridgePackFetch(usePack ? widget.pack ?? null : null, basis, dashboard.lateToleranceDays ?? 0, equals, undefined, dashboard.filters);
  const bindingResult = useBridgeFetch(
    usePack
      ? null
      : {
          schema_name: widget.schema_name,
          table: widget.table,
          group_by: widget.groupBy,
          value_expr: basis === "upd" && widget.valueExprUpdated ? widget.valueExprUpdated : widget.valueExpr,
          value_alias: VALUE_ALIAS,
          ...bridgeOrderLimit(widget, 200),
          ...bridgeDateFilterParams(widget, filters),
          ...(equals.length > 0 ? { equals } : {}),
        },
  );
  const result = usePack ? packResult : bindingResult;
  if (result.isLoading && !result.data) return <Loading />;
  if (result.error && !result.data) return <BridgeFetchError error={result.error} retry={() => void result.mutate()} />;
  const rows = result.data?.rows ?? [];
  if (rows.length === 0) return <NotFound>{widget.table}</NotFound>;

  const batchChart = widget.pack === "md_days_late_chart" || widget.pack === "ud_days_late_chart";
  const options = batchChart ? batchLatenessOptions(rows, widget.valueLabel ?? "Days late", widget.color ?? dashboard.accentColor)! : bridgeChartOptions({
    rows,
    chartType: widget.chartType,
    groupByColumn: widget.groupBy,
    seriesColumn: widget.seriesColumn,
    groupByLabel: widget.groupByLabel,
    valueLabel: widget.valueLabel,
    color: widget.color ?? dashboard.accentColor,
  });

  return (
    <div className="h-full w-full flex flex-col p-3 pt-7 overflow-auto">
      <BridgeRefreshNotice result={result} />
      {!batchChart && <div className="kicker">{[widget.table, `${rows.length} rows`].filter(Boolean).join(" · ")}</div>}
      <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? widget.table}</div>
      {(batchChart || widget.caption) && <div className="text-[11px] text-[var(--muted)] mt-0.5">{batchChart ? batchLatenessCaption(rows.length) : widget.caption}</div>}
      <PartialNoteBadge note={widget.partialNote} />
      <div className="flex-1 min-h-0 mt-2" data-no-drag={batchChart ? true : undefined}>
        <GenericChart options={options} />
      </div>
    </div>
  );
}

// The source report's own Excel conditional-formatting pairs — the classic
// "light fill, dark text" trios (light red/#9C0006, green/#006100,
// yellow/#9C6500). Fill at ~65% with the dark text reads on the light AND
// dark app themes; the earlier faint dark-theme tints were illegible on the
// light theme (a real complaint — "the yellow is too light").
const ADHERENCE_RED = "bg-[#FFC7CE]/65 text-[#9C0006]";
const ADHERENCE_GREEN = "bg-[#C6EFCE]/65 text-[#006100]";
const ADHERENCE_AMBER = "bg-[#FFEB84]/70 text-[#9C6500]";

function adherenceCellClass(
  rule: "lateness" | "status" | "adherence" | undefined, value: unknown,
): string | undefined {
  if (!rule || value == null || value === "") return undefined;
  if (rule === "lateness") {
    const n = typeof value === "number" ? value : Number(value);
    if (!Number.isFinite(n)) return undefined;
    return n > 0 ? ADHERENCE_RED : ADHERENCE_GREEN;
  }
  const text = String(value);
  if (rule === "status") {
    if (text === "Complete") return ADHERENCE_GREEN;
    if (text === "Pending") return ADHERENCE_AMBER;
    return undefined;
  }
  // "adherence" — comment strings ("Late Release", "Outstanding Delivery -
  // Late", "Delivery On Time", "Early Release", ...).
  if (text.includes("Late")) return ADHERENCE_RED;
  if (text.includes("On Time") || text.includes("Early")) return ADHERENCE_GREEN;
  return ADHERENCE_AMBER;
}

function BridgeTableBody({
  widget, filters,
}: Readonly<{ widget: Extract<Widget, { kind: "bridgeTable" }>; filters: GlobalFilters }>) {
  // A pack-bound table fetches its curated server-authored query instead of
  // a generic binding — both hooks are always called (null disables one).
  // The dashboard's filter chips ride along and apply inside the pack SQL.
  const tableDashboard = useSandbox();
  const tableEquals = activeCustomEquals(tableDashboard);
  const packResult = useBridgePackFetch(widget.pack ?? null, tableDashboard.daysLateBasis ?? "orig", tableDashboard.lateToleranceDays ?? 0, tableEquals, undefined, tableDashboard.filters);
  const bindingResult = useBridgeFetch(
    widget.pack
      ? null
      : widget.valueExprs
        ? {
            schema_name: widget.schema_name,
            table: widget.table,
            group_by_columns: widget.groupByColumns ?? [],
            value_exprs: widget.valueExprs,
            ...bridgeOrderLimit(widget, 100),
            ...bridgeDateFilterParams(widget, filters),
            ...(tableEquals.length > 0 ? { equals: tableEquals } : {}),
          }
        : {
            schema_name: widget.schema_name,
            table: widget.table,
            columns: widget.columns,
            ...bridgeOrderLimit(widget, 100),
            ...bridgeDateFilterParams(widget, filters),
            ...(tableEquals.length > 0 ? { equals: tableEquals } : {}),
          },
  );
  const result = widget.pack ? packResult : bindingResult;
  return <BridgeTableView widget={widget} result={result} />;
}

/** Shared presentation for saved Spaces and the read-only Dashboard. */
export function BridgeTableView({ widget, result }: Readonly<{
  widget: Extract<Widget, { kind: "bridgeTable" }>;
  result: ReturnType<typeof useBridgePackFetch>;
}>) {
  if (result.isLoading && !result.data) return <Loading />;
  if (result.error && !result.data) return <BridgeFetchError error={result.error} retry={() => void result.mutate()} />;
  const rows = applyColumnTransforms(result.data?.rows ?? [], widget.columnTransforms);
  const labels = widget.columnLabels ?? {};
  const colorRules = widget.colorRules ?? {};
  const hidden = new Set(widget.hiddenColumns ?? []);
  // Pack-bound tables pinned from the canvas may store no column list —
  // fall back to the pack result's own column order.
  const baseColumns = widget.columns.length > 0 ? widget.columns : Object.keys(rows[0] ?? {});
  const visibleColumns = baseColumns.filter((c) => !hidden.has(c));
  // A transformed column's header discloses the rescale — a "Days Late" of
  // 87 that is secretly a 0–100 normalization would be a lie.
  const labelFor = (c: string) => {
    const base = labels[c] ?? c;
    const suffix = TRANSFORM_HEADER_SUFFIX[widget.columnTransforms?.[c] ?? ""];
    return suffix ? `${base} (${suffix})` : base;
  };
  const displayColumns = visibleColumns.map(labelFor);
  const displayRows = rows.map((row) =>
    Object.fromEntries(visibleColumns.map((c) => [labelFor(c), row[c]])),
  );
  const cellClassByDisplayColumn = Object.fromEntries(
    visibleColumns.map((c) => [labelFor(c), widget.columnTransforms?.[c] ? undefined : colorRules[c]]),
  );
  return (
    <div className="h-full w-full flex flex-col p-0 pt-6">
      <div className="px-4 pb-2 border-b border-[var(--line)]">
        <BridgeRefreshNotice result={result} />
        <div className="kicker">[ TABLE · {rows.length.toString().padStart(2, "0")} ]</div>
        <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? widget.table}</div>
        {widget.caption && <div className="text-[11px] text-[var(--muted)] mt-0.5">{widget.caption}</div>}
        <PartialNoteBadge note={widget.partialNote} />
      </div>
      <div className="flex-1 min-h-0 overflow-auto" data-no-drag="">
        <LiveTable
          columns={displayColumns}
          rows={displayRows}
          cellClass={(col, value) => adherenceCellClass(cellClassByDisplayColumn[col], value)}
        />
      </div>
    </div>
  );
}

function BridgeCardBody({
  widget, filters,
}: Readonly<{ widget: Extract<Widget, { kind: "bridgeCard" }>; filters: GlobalFilters }>) {
  const cardDashboard = useSandbox();
  // Pack cards apply the dashboard's filter chips server-side.
  const cardEquals = activeCustomEquals(cardDashboard);
  const cardUsePack = !!widget.pack;
  const packResult = useBridgePackFetch(cardUsePack ? widget.pack ?? null : null, cardDashboard.daysLateBasis ?? "orig", cardDashboard.lateToleranceDays ?? 0, cardEquals, undefined, cardDashboard.filters);
  const bindingResult = useBridgeFetch(
    cardUsePack || !widget.valueExpr
      ? null
      : {
          schema_name: widget.schema_name,
          table: widget.table,
          value_expr: widget.valueExpr,
          value_alias: VALUE_ALIAS,
          limit: 1,
          ...bridgeDateFilterParams(widget, filters),
          ...(cardEquals.length > 0 ? { equals: cardEquals } : {}),
        },
  );
  const result = cardUsePack ? packResult : bindingResult;
  if (result.isLoading && !result.data) return <Loading />;
  if (result.error && !result.data) return <BridgeFetchError error={result.error} retry={() => void result.mutate()} />;
  const raw = result.data?.rows?.[0]?.[VALUE_ALIAS];
  // Numerics can arrive as strings depending on the transport (Postgres
  // NUMERIC over the lambda gateway) — coerce before deciding "no data".
  const value = typeof raw === "number" ? raw : raw != null && raw !== "" && Number.isFinite(Number(raw)) ? Number(raw) : null;
  if (value == null) return <NotFound>{widget.table}</NotFound>;
  // Same honesty rule as formatCell: whole numbers stay whole (8, not
  // 8.00); genuine fractions keep their two decimals (-0.13).
  const display = Number.isInteger(value) ? value.toString() : Math.abs(value) >= 1000 ? value.toFixed(0) : value.toFixed(2);
  return (
    <div className="p-5 pt-7 h-full flex flex-col">
      <BridgeRefreshNotice result={result} />
      <div className="kicker">{widget.table}</div>
      <div className="text-[13px] text-[var(--bone-soft)] mt-2">{widget.title ?? widget.valueLabel ?? "Value"}</div>
      {widget.caption && <div className="text-[11px] text-[var(--muted)] mt-0.5">{widget.caption}</div>}
      <div className="mt-3 flex items-baseline gap-2">
        <span className="hero-num">{display}</span>
      </div>
      <PartialNoteBadge note={widget.partialNote} />
    </div>
  );
}

/** Month bucket "2025-03" → "Mar 2025", matching the source report's own
 * Month-Year axis labels. Anything unexpected passes through raw. */
function monthBucketLabel(bucket: string): string {
  const m = /^(\d{4})-(\d{2})$/.exec(bucket);
  if (!m) return bucket;
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${names[Number(m[2]) - 1] ?? m[2]} ${m[1]}`;
}

// The source report's own %-cell thresholds (its "% ... Colour" DAX):
// >= 90% green, >= 10% amber, below red.
function percentCellClass(pct: number): string {
  if (pct >= 0.9) return ADHERENCE_GREEN;
  if (pct >= 0.1) return ADHERENCE_AMBER;
  return ADHERENCE_RED;
}

function BridgeMatrixBody({ widget }: Readonly<{ widget: Extract<Widget, { kind: "bridgeMatrix" }> }>) {
  const matrixDashboard = useSandbox();
  const matrixEquals = activeCustomEquals(matrixDashboard);
  const result = useBridgePackFetch(widget.pack, matrixDashboard.daysLateBasis ?? "orig", matrixDashboard.lateToleranceDays ?? 0, matrixEquals, undefined, matrixDashboard.filters);
  return <BridgeMatrixView widget={widget} result={result} />;
}

/** Shared scrollable report matrix; no Sandbox context required. */
export function BridgeMatrixView({ widget, result, latestAtRight = false }: Readonly<{
  widget: Extract<Widget, { kind: "bridgeMatrix" }>;
  result: ReturnType<typeof useBridgePackFetch>;
  latestAtRight?: boolean;
}>) {
  const scrollContainer = React.useRef<HTMLDivElement>(null);
  React.useEffect(() => {
    if (latestAtRight && scrollContainer.current) {
      scrollContainer.current.scrollLeft = scrollContainer.current.scrollWidth;
    }
  }, [latestAtRight, result.data]);
  if (result.isLoading && !result.data) return <Loading />;
  if (result.error && !result.data) return <BridgeFetchError error={result.error} retry={() => void result.mutate()} />;
  const rows = (result.data?.rows ?? []) as { row_label?: unknown; bucket?: unknown }[];
  if (rows.length === 0) return <NotFound>{widget.pack}</NotFound>;

  const buckets = Array.from(new Set(rows.map((r) => String(r.bucket ?? "")))).sort();
  const byRow = new Map<string, Map<string, Record<string, unknown>>>();
  for (const row of rows) {
    const label = String(row.row_label ?? "");
    if (!byRow.has(label)) byRow.set(label, new Map());
    byRow.get(label)?.set(String(row.bucket ?? ""), row as Record<string, unknown>);
  }
  const firstMeasure = widget.measures.find((m) => !m.percentOf)?.key;
  const rowTotals = new Map<string, number>();
  for (const [label, cells] of byRow) {
    let total = 0;
    for (const cell of cells.values()) total += Number(cell[firstMeasure ?? ""] ?? 0) || 0;
    rowTotals.set(label, total);
  }
  const rowLabels = Array.from(byRow.keys()).sort(
    (a, b) => (rowTotals.get(b) ?? 0) - (rowTotals.get(a) ?? 0),
  );

  const measureCell = (
    cells: Map<string, Record<string, unknown>> | undefined,
    bucket: string,
    measure: Extract<Widget, { kind: "bridgeMatrix" }>["measures"][number],
  ): { text: string; className?: string } => {
    const cell = cells?.get(bucket);
    if (!cell) return { text: "" };
    if (measure.percentOf) {
      const a = Number(cell[measure.percentOf[0]] ?? 0) || 0;
      const b = Number(cell[measure.percentOf[1]] ?? 0) || 0;
      if (a + b === 0) return { text: "" };
      const pct = a / (a + b);
      return { text: `${Math.round(pct * 100)}%`, className: percentCellClass(pct) };
    }
    const value = cell[measure.key];
    if (value == null) return { text: "" };
    return { text: String(value) };
  };

  return (
    <div className="h-full w-full flex flex-col p-0 pt-6">
      <div className="px-4 pb-2 border-b border-[var(--line)]">
        <BridgeRefreshNotice result={result} />
        <div className="kicker">[ MATRIX · {rowLabels.length.toString().padStart(2, "0")} ]</div>
        <div className="font-display-stand text-[18px] mt-0.5">{widget.title ?? widget.pack}</div>
        {widget.caption && <div className="text-[11px] text-[var(--muted)] mt-0.5">{widget.caption}</div>}
      </div>
      <div ref={scrollContainer} className="flex-1 min-h-0 overflow-auto" data-no-drag="">
        <table className="w-full text-[11.5px] border-collapse">
          <thead className="sticky top-0 bg-[var(--surface)] z-10">
            <tr>
              <th className="px-3 py-2 text-left font-mono text-[9.5px] tracking-[0.16em] uppercase text-[var(--muted)] border-b border-[var(--line)] sticky left-0 bg-[var(--surface)] z-20 min-w-[220px]">
                {widget.rowLabel ?? "Row"}
              </th>
              {buckets.map((bucket) => (
                <th key={bucket} className="px-3 py-2 text-right font-mono text-[9.5px] tracking-[0.12em] uppercase text-[var(--muted)] border-b border-[var(--line)] whitespace-nowrap">
                  {monthBucketLabel(bucket)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rowLabels.map((label) => (
              <React.Fragment key={label}>
                <tr className="border-t border-[var(--line)]">
                  {/* The group label gets its OWN sticky first cell — a
                      full-width colSpan cell can't stick (the cell is as
                      wide as the table, so sticky left-0 never engages) and
                      the plant name scrolled away while the measure labels
                      below stayed pinned. */}
                  <td className="px-3 py-1.5 font-semibold text-[var(--bone)] whitespace-nowrap sticky left-0 bg-[var(--surface)]">
                    {label}
                  </td>
                  <td colSpan={buckets.length} />
                </tr>
                {widget.measures.map((measure) => (
                  <tr key={`${label}:${measure.key}`}>
                    <td className="pl-7 pr-3 py-1 text-[var(--bone-soft)] whitespace-nowrap sticky left-0 bg-[var(--surface)]">
                      {measure.label}
                    </td>
                    {buckets.map((bucket) => {
                      const cell = measureCell(byRow.get(label), bucket, measure);
                      return (
                        <td key={bucket} className={`px-3 py-1 text-right tabular-nums ${cell.className ?? ""}`}>
                          {cell.text}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </React.Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const TRANSFORM_HEADER_SUFFIX: Record<string, string> = {
  minmax: "0–100",
  pctTotal: "% of total",
  zscore: "σ",
};

/** Client-side per-column display transforms for table widgets (the widget
 * Columns editor): min-max normalize to 0–100, percent of column total, or
 * z-score. Stats come from the rows actually fetched (the widget's own
 * scope). Non-numeric cells pass through untouched; degenerate columns
 * (constant / zero-sum) map to 0 instead of NaN. */
function applyColumnTransforms(
  rows: Record<string, unknown>[],
  transforms: Record<string, "minmax" | "pctTotal" | "zscore"> | undefined,
): Record<string, unknown>[] {
  const entries = Object.entries(transforms ?? {}).filter(([, t]) => t);
  if (entries.length === 0 || rows.length === 0) return rows;
  const stats = new Map<string, { min: number; max: number; sum: number; mean: number; std: number }>();
  for (const [column] of entries) {
    const values = rows.map((r) => Number(r[column])).filter((v) => Number.isFinite(v));
    if (values.length === 0) continue;
    const min = Math.min(...values);
    const max = Math.max(...values);
    const sum = values.reduce((a, v) => a + v, 0);
    const mean = sum / values.length;
    const std = Math.sqrt(values.reduce((a, v) => a + (v - mean) ** 2, 0) / values.length);
    stats.set(column, { min, max, sum, mean, std });
  }
  return rows.map((row) => {
    const next = { ...row };
    for (const [column, transform] of entries) {
      const s = stats.get(column);
      const v = Number(row[column]);
      if (!s || !Number.isFinite(v)) continue;
      if (transform === "minmax") next[column] = s.max === s.min ? 0 : Math.round(((v - s.min) / (s.max - s.min)) * 10000) / 100;
      else if (transform === "pctTotal") next[column] = s.sum === 0 ? 0 : Math.round((v / s.sum) * 10000) / 100;
      else next[column] = s.std === 0 ? 0 : Math.round(((v - s.mean) / s.std) * 100) / 100;
    }
    return next;
  });
}

/** Numbers numerically, ISO dates/strings lexically, empties ('-'/null) last
 * regardless of direction — the ordering a person expects from a data grid. */
function compareCellValues(a: unknown, b: unknown): number {
  const aEmpty = a === null || a === undefined || a === "" || a === "-";
  const bEmpty = b === null || b === undefined || b === "" || b === "-";
  if (aEmpty && bEmpty) return 0;
  if (aEmpty) return 1;
  if (bEmpty) return -1;
  const na = typeof a === "number" ? a : Number(a);
  const nb = typeof b === "number" ? b : Number(b);
  if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
  return String(a).localeCompare(String(b));
}

function LiveTable({
  columns, rows, cellClass,
}: Readonly<{
  columns: string[];
  rows: Record<string, unknown>[];
  /** Optional per-cell conditional class (column, value) — see
   * adherenceCellClass; undefined leaves the default styling untouched. */
  cellClass?: (column: string, value: unknown) => string | undefined;
}>) {
  // Click a header to sort client-side over the fetched rows: asc → desc →
  // back to the query's own order. Requested for the ingested detail grids;
  // every LiveTable consumer (metrics, entities, DBX) gets it for free.
  const [sort, setSort] = React.useState<{ col: string; dir: "asc" | "desc" } | null>(null);
  const sortedRows = React.useMemo(() => {
    if (!sort) return rows;
    const dir = sort.dir === "asc" ? 1 : -1;
    return [...rows].sort((a, b) => {
      const base = compareCellValues(a[sort.col], b[sort.col]);
      // Empties stay last in BOTH directions — compareCellValues already
      // pins them, so don't let the direction flip re-float them to the top.
      const aEmpty = a[sort.col] == null || a[sort.col] === "" || a[sort.col] === "-";
      const bEmpty = b[sort.col] == null || b[sort.col] === "" || b[sort.col] === "-";
      if (aEmpty !== bEmpty) return base;
      return base * dir;
    });
  }, [rows, sort]);
  if (rows.length === 0) return <NotFound>table query</NotFound>;
  const visibleColumns = Array.from(new Set(columns.filter(Boolean)));
  const cycle = (col: string) =>
    setSort((current) => {
      if (current?.col !== col) return { col, dir: "asc" };
      if (current.dir === "asc") return { col, dir: "desc" };
      return null;
    });
  return (
    <table className="w-full text-[12px]">
      <thead className="sticky top-0 bg-[var(--surface)] z-10">
        <tr>
          {visibleColumns.map((col) => (
            <th
              key={col}
              data-no-drag
              onClick={() => cycle(col)}
              title={`Sort by ${col.replaceAll("_", " ")}`}
              aria-sort={sort?.col === col ? (sort.dir === "asc" ? "ascending" : "descending") : undefined}
              className={`px-4 py-2 text-left font-mono text-[9.5px] tracking-[0.16em] uppercase border-b border-[var(--line)] cursor-pointer select-none transition-colors ${
                sort?.col === col ? "text-[var(--mint)]" : "text-[var(--muted)] hover:text-[var(--bone-soft)]"
              }`}
            >
              {col.replaceAll("_", " ")}
              {sort?.col === col && <span className="ml-1">{sort.dir === "asc" ? "▲" : "▼"}</span>}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {sortedRows.map((row, i) => (
          <tr key={rowKey(row, i)} className="border-t border-[var(--line)]">
            {visibleColumns.map((col) => (
              <td
                key={col}
                className={`px-4 py-2 text-[var(--bone-soft)] max-w-[220px] truncate tabular-nums ${cellClass?.(col, row[col]) ?? ""}`}
                title={formatCell(row[col])}
              >
                {formatCell(row[col])}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function formatCell(value: unknown): string {
  if (value === null || value === undefined || value === "") return "-";
  if (typeof value === "number") {
    // Whole numbers never grow a fake ".00" — a days-late count of 382
    // must read as 382, not 382.00 (real complaint from the adherence
    // detail grids). Only genuine fractions keep two decimals.
    if (Number.isInteger(value)) return value.toString();
    return Math.abs(value) >= 1000 ? value.toFixed(0) : value.toFixed(2);
  }
  return String(value);
}

function rowKey(row: Record<string, unknown>, index: number): string {
  return `${String(row.metric_id ?? row.value ?? row.pr_id ?? row.rpt_sample_mart_id ?? row.sample_number ?? "row")}-${index}`;
}

// ---------------------------------------------------------------------------
// Misc
// ---------------------------------------------------------------------------

function Loading() {
  return <div className="p-5 pt-7 font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted)]">loading…</div>;
}

function NotFound({ children }: { children: React.ReactNode }) {
  return (
    <div className="p-5 pt-7 font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--coral)]">
      ▲ no data · {children}
    </div>
  );
}
