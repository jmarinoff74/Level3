/**
 * Highcharts option builders for the generic Power BI-parity `chart` widget.
 *
 * Three data shapes cover the whole catalog:
 *  - category items (name/value/target — leaderboard latest values) for
 *    pie/donut/treemap/funnel/bubble/tilemap and column/bar/scatter-by-dimension
 *  - trend rows (period/actual/target) for line/area/column/bar/combo/
 *    waterfall/scatter over time
 *  - period×entity values for the ribbon (rank-over-time) chart
 */

import type Highcharts from "highcharts";
import {
  baseDashboardChart,
  CHART_CORAL,
  CHART_MINT,
  CHART_MUTED,
  SERIES_COLORS,
  type TrendRow,
} from "@/lib/chart-options";
import type { PowerChartType } from "@/lib/sandbox-store";

export type CategoryItem = { name: string; value: number; target: number | null };

/** Chart types that always plot latest-value-per-entity (leaderboard). */
export const CATEGORY_ONLY_TYPES: ReadonlySet<PowerChartType> = new Set([
  "pie", "donut", "treemap", "funnel", "bubble", "tilemap",
]);

/** Chart types that flip to the category axis when a dimension is set. */
export const DIMENSION_SWITCHABLE_TYPES: ReadonlySet<PowerChartType> = new Set([
  "column", "bar", "scatter",
]);

const TILE_TEXT = "#f4efe6";

function shortPeriod(period: string): string {
  return period.slice(0, 7);
}

export function categoryChartOptions({
  items, chartType, valueLabel, color,
}: {
  items: CategoryItem[];
  chartType: PowerChartType;
  valueLabel: string;
  color?: string;
}): Highcharts.Options {
  const seriesColor = color || CHART_MINT;

  if (chartType === "pie" || chartType === "donut") {
    const options = baseDashboardChart("pie");
    options.series = [{
      type: "pie",
      name: valueLabel,
      innerSize: chartType === "donut" ? "58%" : undefined,
      data: items.map((it) => ({ name: it.name, y: it.value })),
      colors: SERIES_COLORS,
    }] as Highcharts.SeriesOptionsType[];
    return options;
  }

  if (chartType === "funnel") {
    const options = baseDashboardChart("funnel");
    options.series = [{
      type: "funnel",
      name: valueLabel,
      data: items.map((it) => ({ name: it.name, y: it.value })),
      colors: SERIES_COLORS,
    }] as Highcharts.SeriesOptionsType[];
    return options;
  }

  if (chartType === "treemap") {
    const options = baseDashboardChart("treemap");
    options.legend = { enabled: false };
    options.series = [{
      type: "treemap",
      name: valueLabel,
      layoutAlgorithm: "squarified",
      colorByPoint: true,
      colors: SERIES_COLORS,
      dataLabels: { enabled: true, style: { fontSize: "11px", textOutline: "none" } },
      data: items.map((it) => ({ name: it.name, value: Math.abs(it.value), custom: { raw: it.value } })),
    }] as Highcharts.SeriesOptionsType[];
    options.tooltip = {
      ...(options.tooltip ?? {}),
      pointFormat: "<b>{point.name}</b>: {point.custom.raw:,.2f}",
    };
    return options;
  }

  if (chartType === "tilemap") {
    // Geography-free "shape map": every entity is one hexagon tile, colored
    // by its latest value — the Power BI shape-map analog for a metric
    // warehouse that carries no lat/long columns.
    const cols = Math.max(2, Math.ceil(Math.sqrt(items.length * 1.6)));
    const values = items.map((it) => it.value);
    const options = baseDashboardChart("tilemap");
    options.legend = { enabled: false };
    options.xAxis = { visible: false };
    options.yAxis = { visible: false, reversed: true };
    options.colorAxis = {
      min: Math.min(...values),
      max: Math.max(...values),
      stops: [
        [0, "#ff7a5c"],
        [0.5, "#191717"],
        [1, "#7af3d0"],
      ],
    };
    options.tooltip = {
      ...(options.tooltip ?? {}),
      pointFormat: "<b>{point.name}</b>: {point.value:,.2f}",
    };
    options.series = [{
      type: "tilemap",
      name: valueLabel,
      tileShape: "hexagon",
      pointPadding: 2,
      data: items.map((it, i) => ({
        x: i % cols,
        y: Math.floor(i / cols),
        name: it.name,
        value: it.value,
      })),
      dataLabels: {
        enabled: true,
        format: "{point.name}",
        style: { color: TILE_TEXT, textOutline: "none", fontSize: "9.5px", fontWeight: "normal" },
      },
    }] as Highcharts.SeriesOptionsType[];
    return options;
  }

  if (chartType === "bubble" || chartType === "scatter") {
    const hasTargets = items.some((it) => it.target != null);
    const options = baseDashboardChart(chartType);
    options.legend = { enabled: false };
    options.xAxis = {
      ...(options.xAxis as Highcharts.XAxisOptions),
      title: { text: hasTargets ? "Target" : "Rank order", style: { color: CHART_MUTED, fontSize: "10px" } },
      gridLineColor: "rgba(79,70,59,0.13)",
      gridLineWidth: 1,
    };
    options.yAxis = {
      ...(options.yAxis as Highcharts.YAxisOptions),
      title: { text: valueLabel, style: { color: CHART_MUTED, fontSize: "10px" } },
    };
    options.tooltip = {
      ...(options.tooltip ?? {}),
      pointFormat: hasTargets
        ? "<b>{point.name}</b><br/>Actual {point.y:,.2f} · Target {point.x:,.2f}"
        : "<b>{point.name}</b><br/>Actual {point.y:,.2f}",
    };
    options.series = [{
      type: chartType,
      name: valueLabel,
      data: items.map((it, i) => ({
        x: hasTargets ? (it.target ?? it.value) : i,
        y: it.value,
        // Bubble size = distance from target (or magnitude when untargeted).
        ...(chartType === "bubble"
          ? { z: Math.max(Math.abs(it.value - (it.target ?? 0)), Math.abs(it.value) * 0.05, 0.01) }
          : {}),
        name: it.name,
        color: SERIES_COLORS[i % SERIES_COLORS.length],
      })),
      marker: chartType === "scatter" ? { radius: 5 } : undefined,
    }] as Highcharts.SeriesOptionsType[];
    return options;
  }

  // column / bar across the dimension's entities.
  const axisType = chartType === "bar" ? "bar" : "column";
  const hasTargets = items.some((it) => it.target != null);
  const options = baseDashboardChart(axisType);
  options.xAxis = {
    ...(options.xAxis as Highcharts.XAxisOptions),
    categories: items.map((it) => it.name),
    labels: { style: { color: CHART_MUTED, fontSize: "10.5px" }, autoRotation: [-30, -45] },
  };
  options.series = [
    {
      type: axisType,
      name: valueLabel,
      data: items.map((it) => it.value),
      color: seriesColor,
      borderRadius: 2,
    },
    ...(hasTargets ? [{
      type: axisType,
      name: "Target",
      data: items.map((it) => it.target),
      color: "rgba(79,70,59,0.32)",
      borderRadius: 2,
    }] : []),
  ] as Highcharts.SeriesOptionsType[];
  return options;
}

export function timeChartOptions({
  rows, trendLine, chartType, valueLabel, color,
}: {
  rows: TrendRow[];
  /** LOWESS-smoothed values aligned 1:1 with rows (MetricTrend.trend). */
  trendLine?: (number | null)[];
  chartType: PowerChartType;
  valueLabel: string;
  color?: string;
}): Highcharts.Options {
  const seriesColor = color || CHART_MINT;
  const withActual = rows.filter((r) => r.actual != null);
  const categories = withActual.map((r) => shortPeriod(r.period));

  if (chartType === "waterfall") {
    // Power BI-style running total: first period absolute, then
    // period-over-period change, closed by a summed "Latest" column.
    const options = baseDashboardChart("waterfall");
    options.legend = { enabled: false };
    options.tooltip = {
      ...(options.tooltip ?? {}),
      pointFormat: "{point.name}: <b>{point.y:,.2f}</b>",
    };
    options.series = [{
      type: "waterfall",
      name: valueLabel,
      upColor: CHART_MINT,
      color: CHART_CORAL,
      borderWidth: 0,
      lineColor: CHART_MUTED,
      dashStyle: "ShortDot",
      data: [
        ...withActual.map((r, i) => ({
          name: shortPeriod(r.period),
          y: i === 0 ? (r.actual as number) : (r.actual as number) - (withActual[i - 1].actual as number),
        })),
        { name: "Latest", isSum: true, color: "#9bb6ff" },
      ],
      dataLabels: { enabled: withActual.length <= 14, format: "{point.y:,.1f}", style: { textOutline: "none", fontSize: "9.5px" } },
    }] as Highcharts.SeriesOptionsType[];
    return options;
  }

  const target = rows.map((r) => r.target ?? null).filter((_, i) => rows[i].actual != null);
  const hasTarget = target.some((v) => v != null);
  const smoothed = trendLine
    ? trendLine.filter((_, i) => rows[i]?.actual != null)
    : [];
  const hasSmoothed = smoothed.some((v) => v != null);

  if (chartType === "combo") {
    // Column actuals + line target (Power BI's classic combo pairing);
    // without targets the LOWESS trend takes the line role.
    const options = baseDashboardChart("column");
    options.xAxis = { ...(options.xAxis as Highcharts.XAxisOptions), categories, tickAmount: Math.min(6, categories.length) };
    options.series = [
      {
        type: "column",
        name: valueLabel,
        data: withActual.map((r) => r.actual as number),
        color: seriesColor,
        borderRadius: 2,
      },
      ...(hasTarget ? [{
        type: "line" as const,
        name: "Target",
        data: target,
        color: "#8f8a82",
        dashStyle: "Dash" as const,
        marker: { enabled: false },
        lineWidth: 1.6,
      }] : hasSmoothed ? [{
        type: "line" as const,
        name: "Trend (smoothed)",
        data: smoothed,
        color: "#6f8fd6",
        marker: { enabled: false },
        lineWidth: 2,
      }] : []),
    ] as Highcharts.SeriesOptionsType[];
    return options;
  }

  const axisType =
    chartType === "bar" ? "bar"
    : chartType === "column" ? "column"
    : chartType === "area" ? "area"
    : chartType === "scatter" ? "scatter"
    : "line";
  const options = baseDashboardChart(axisType);
  options.xAxis = { ...(options.xAxis as Highcharts.XAxisOptions), categories, tickAmount: Math.min(6, categories.length) };
  options.series = [
    {
      type: axisType,
      name: valueLabel,
      data: withActual.map((r) => r.actual as number),
      color: seriesColor,
      marker: axisType === "scatter" ? { radius: 4.5 } : { enabled: true, radius: 2.4 },
      lineWidth: axisType === "scatter" ? 0 : 2,
      borderRadius: axisType === "bar" || axisType === "column" ? 2 : undefined,
      fillOpacity: axisType === "area" ? 0.18 : undefined,
    },
    ...(hasTarget && axisType !== "scatter" ? [{
      type: "line" as const,
      name: "Target",
      data: target,
      color: "#8f8a82",
      dashStyle: "Dash" as const,
      marker: { enabled: false },
      lineWidth: 1.4,
    }] : []),
  ] as Highcharts.SeriesOptionsType[];
  return options;
}

export function ribbonChartOptions({
  periods, valuesByName,
}: {
  periods: string[];
  valuesByName: Map<string, Map<string, number>>;
}): Highcharts.Options {
  // Power BI's ribbon chart is fundamentally a rank-over-time visual — this
  // renders the same story as a bump chart: y = rank per period (1 = highest
  // value), thick lines so rank crossings read like ribbons.
  const names = Array.from(valuesByName.keys());
  const ranksByPeriod = new Map<string, Map<string, number>>();
  for (const period of periods) {
    const ranked = names
      .map((name) => ({ name, value: valuesByName.get(name)?.get(period) }))
      .filter((entry): entry is { name: string; value: number } => entry.value != null)
      .sort((a, b) => b.value - a.value);
    ranksByPeriod.set(period, new Map(ranked.map((entry, i) => [entry.name, i + 1])));
  }

  const options = baseDashboardChart("line");
  options.xAxis = {
    ...(options.xAxis as Highcharts.XAxisOptions),
    categories: periods.map(shortPeriod),
    tickAmount: Math.min(6, periods.length),
  };
  options.yAxis = {
    ...(options.yAxis as Highcharts.YAxisOptions),
    reversed: true,
    allowDecimals: false,
    title: { text: "Rank (1 = highest)", style: { color: CHART_MUTED, fontSize: "10px" } },
    min: 1,
  };
  options.tooltip = {
    ...(options.tooltip ?? {}),
    pointFormat:
      `<span style="color:{series.color}">●</span> {series.name}: rank <b>{point.y}</b> · {point.custom.value:,.2f}<br/>`,
  };
  options.series = names.map((name, i) => ({
    type: "line",
    name,
    data: periods.map((period) => {
      const rank = ranksByPeriod.get(period)?.get(name);
      if (rank == null) return null;
      return { y: rank, custom: { value: valuesByName.get(name)?.get(period) ?? null } };
    }),
    color: SERIES_COLORS[i % SERIES_COLORS.length],
    lineWidth: 5,
    opacity: 0.9,
    marker: { enabled: true, radius: 5, symbol: "circle" },
    connectNulls: false,
  })) as Highcharts.SeriesOptionsType[];
  return options;
}
