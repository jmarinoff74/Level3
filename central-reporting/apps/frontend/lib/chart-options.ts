/**
 * Shared Highcharts option builders for metric time-series charts.
 *
 * Extracted so the home-page featured trend (TrendChart) and the dashboard
 * grid's trend widget (sandbox WidgetRenderer) render the same chart shape
 * instead of drifting between a Recharts version and a Highcharts version.
 */

import type Highcharts from "highcharts";

export const CHART_TEXT = "#4f463b";
export const CHART_MUTED = "#7a7165";
export const CHART_GRID = "rgba(79,70,59,0.13)";
export const CHART_MINT = "#7af3d0";
export const CHART_CORAL = "#ff7a5c";
export const CHART_AMBER = "#f0c267";
export const SERIES_COLORS = ["#7af3d0", "#ff8a7a", "#9bb6ff", "#f0c267", "#c490ff"];

export type TrendRow = { period: string; actual?: number | null; target?: number | null; trend?: number | null };

/**
 * Base chart chrome shared by every dashboard/home Highcharts widget.
 * Exporting/export-data/accessibility modules are loaded globally in
 * GenericChart; enabling `exporting` here just surfaces the menu
 * (download PNG/JPEG/PDF/SVG, print, view data table, full screen).
 */
export function baseDashboardChart(type: Highcharts.ChartOptions["type"]): Highcharts.Options {
  return {
    chart: {
      type,
      height: "100%",
      backgroundColor: "transparent",
      spacing: [6, 8, 6, 8],
    },
    title: { text: "" },
    credits: { enabled: false },
    exporting: {
      enabled: true,
      buttons: { contextButton: { theme: { fill: "transparent" } } },
    },
    legend: {
      enabled: true,
      align: "left",
      verticalAlign: "bottom",
      itemStyle: { color: CHART_MUTED, fontWeight: "normal", fontSize: "11px" },
      symbolHeight: 8,
      symbolWidth: 16,
    },
    tooltip: {
      shared: true,
      borderColor: "rgba(79,70,59,0.22)",
      backgroundColor: "rgba(255,255,255,0.97)",
      style: { color: CHART_TEXT },
    },
    xAxis: {
      lineColor: CHART_GRID,
      tickColor: CHART_GRID,
      labels: { style: { color: CHART_MUTED, fontSize: "10px" } },
    },
    yAxis: {
      title: { text: "" },
      gridLineColor: CHART_GRID,
      labels: { style: { color: CHART_MUTED, fontSize: "10px" } },
    },
  };
}

export function dashboardTrendOptions({
  rows,
  title,
  variant,
  onPeriodClick,
}: {
  rows: TrendRow[];
  title: string;
  variant: "area" | "line";
  onPeriodClick?: (period: string) => void;
}): Highcharts.Options {
  const categories = rows.map((row) => row.period.slice(0, 7));
  const target = rows.map((row) => row.target ?? null);
  const hasTarget = target.some((value) => value != null);
  const trendLine = rows.map((row) => row.trend ?? null);
  const hasTrend = trendLine.some((value) => value != null);
  const options = baseDashboardChart(variant);
  options.tooltip = {
    ...(options.tooltip ?? {}),
    headerFormat: `<span style="font-size: 11px">{point.key}</span><br/>`,
    pointFormat: `<span style="color:{series.color}">●</span> {series.name}: <b>{point.y:,.2f}</b><br/>`,
  };
  options.xAxis = {
    ...(options.xAxis as Highcharts.XAxisOptions),
    categories,
    tickAmount: Math.min(4, categories.length),
  };
  options.series = [
    {
      type: variant,
      name: "Actual",
      data: rows.map((row) => row.actual ?? null),
      color: CHART_MINT,
      marker: { enabled: true, radius: 2.4 },
      lineWidth: 2,
      fillOpacity: variant === "area" ? 0.18 : undefined,
    },
    ...(hasTarget ? [{
      type: "line" as const,
      name: "Target",
      data: target,
      color: "#8f8a82",
      dashStyle: "Dash" as const,
      marker: { enabled: false },
      lineWidth: 1.4,
    }] : []),
    ...(hasTrend ? [{
      type: "line" as const,
      name: "Trend (smoothed)",
      data: trendLine,
      color: "#6f8fd6",
      marker: { enabled: false },
      lineWidth: 2,
    }] : []),
  ] as Highcharts.SeriesOptionsType[];
  if (onPeriodClick) {
    options.plotOptions = {
      series: {
        cursor: "pointer",
        point: {
          events: {
            click: function () {
              const point = this as Highcharts.Point;
              const period = rows[point.index]?.period;
              if (period) onPeriodClick(period);
            },
          },
        },
      },
    };
  }
  options.accessibility = { description: `${title} trend` };
  return options;
}
