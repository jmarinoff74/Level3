/** Highcharts options for one My Reports visual, built from its page-data rows. */
import type Highcharts from "highcharts";
import type { ReportFormat, ReportVisual, VisualResult } from "@/lib/reports-api";

const COLORS = ["#497d9c", "#29836c", "#7562a0", "#a87c2d", "#ba3148", "#a55d33", "#3867b0", "#716c6c"];
const DARK: Record<string, string> = {
  "#497d9c": "#a8cbff", "#29836c": "#acddac", "#7562a0": "#c39bff", "#a87c2d": "#e8cb58",
  "#ba3148": "#f78c85", "#a55d33": "#eeb281", "#3867b0": "#8fb3ff", "#716c6c": "#cbcbcb",
};
const DATE = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeZone: "UTC" });
const MONTH = new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
const DATE_TIME = new Intl.DateTimeFormat("en-GB", {
  day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  timeZone: "UTC", timeZoneName: "short",
});

export function palette(dark: boolean): string[] {
  return dark ? COLORS.map((c) => DARK[c] ?? c) : COLORS;
}

export function formatValue(value: unknown, format: ReportFormat | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  if (format === "date") {
    const raw = String(value);
    const iso = raw.replace(" ", "T");
    const date = new Date(iso.length > 10 && !/(Z|[+-]\d{2}:?\d{2})$/.test(iso) ? `${iso}Z` : iso);
    if (Number.isNaN(date.getTime())) return raw;
    return (iso.length > 10 ? DATE_TIME : DATE).format(date);
  }
  const number = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(number)) return String(value);
  if (format === "percent") return `${number.toFixed(1)}%`;
  if (format === "hours") return `${number.toFixed(1)} h`;
  return Number.isInteger(number) ? number.toLocaleString("en-GB") : number.toLocaleString("en-GB", { maximumFractionDigits: 2 });
}

const label = (value: unknown) => (value === null || value === undefined ? "(blank)" : String(value));

function periodLabel(value: unknown, grain: string | undefined) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}/.test(value)) return label(value);
  if (grain === "year") return value.slice(0, 4);
  if (grain === "month") {
    const date = new Date(value.slice(0, 10));
    if (!Number.isNaN(date.getTime())) return MONTH.format(date);
  }
  return label(value);
}

export function chartOptions(
  visual: ReportVisual,
  result: VisualResult,
  { dark, selected, onSelect }: { dark: boolean; selected: unknown; onSelect?: (value: unknown) => void },
): Highcharts.Options {
  const colors = palette(dark);
  const category = result.columns.find((c) => c.role === "category");
  const series = result.columns.find((c) => c.role === "series");
  const values = result.columns.filter((c) => c.role === "value");
  const value = values[0];
  const format = value?.format;
  const click = onSelect
    ? { events: { click(this: Highcharts.Point) { onSelect((this.options as { custom?: { raw?: unknown } }).custom?.raw ?? this.name); } } }
    : {};
  const base: Highcharts.Options = {
    chart: { animation: false, spacing: [8, 8, 8, 8], style: { fontFamily: "inherit" } },
    title: { text: undefined }, credits: { enabled: false }, colors,
    legend: { enabled: Boolean(series) || visual.kind === "PIE_CHART" || visual.kind === "COMBO_CHART", itemStyle: { fontWeight: "400", fontSize: "11px" } },
    exporting: { enabled: true }, accessibility: { enabled: true },
    tooltip: { valueDecimals: format === "percent" ? 1 : undefined, valueSuffix: format === "percent" ? "%" : format === "hours" ? " h" : undefined },
    plotOptions: { series: { cursor: onSelect ? "pointer" : undefined, point: click, animation: false } },
  };
  if (!category || !value) return base;
  const rows = result.rows;

  if (visual.kind === "PIE_CHART") {
    return { ...base, series: [{
      type: "pie", name: value.label, innerSize: visual.donut ? "58%" : undefined,
      dataLabels: {
        enabled: true, distance: 16, format: "{point.name}: {point.percentage:.0f}%",
        filter: rows.length > 8 ? { property: "percentage", operator: ">=", value: 5 } : undefined,
        style: { fontWeight: "400", fontSize: "11px" },
      },
      data: rows.map((row, index) => ({
        name: label(row[category.key]), y: Number(row[value.key] ?? 0), custom: { raw: row[category.key] },
        color: colors[index % colors.length], sliced: selected !== undefined && row[category.key] === selected,
        selected: selected !== undefined && row[category.key] === selected,
        opacity: selected === undefined || row[category.key] === selected ? 1 : 0.35,
      })),
    }] };
  }

  const categories: unknown[] = [];
  for (const row of rows) if (!categories.includes(row[category.key])) categories.push(row[category.key]);
  const type = visual.kind === "LINE_CHART" ? "line" : visual.horizontal ? "bar" : "column";
  const groups: unknown[] = [];
  if (series) for (const row of rows) if (!groups.includes(row[series.key])) groups.push(row[series.key]);
  const point = (raw: unknown, y: unknown) => ({
    y: y === null || y === undefined ? null : Number(y), custom: { raw },
    opacity: selected === undefined || raw === selected ? 1 : 0.35,
  });
  const plottedValues = visual.kind === "COMBO_CHART" ? values : [value];
  const data = plottedValues.flatMap((metric, metricIndex) => {
    const seriesType = metric.chart_type ?? type;
    return series
      ? groups.map((group, index) => ({
        type: seriesType, name: plottedValues.length > 1 ? `${metric.label} · ${label(group)}` : label(group),
        color: colors[(metricIndex * groups.length + index) % colors.length],
        data: categories.map((c) => point(c, rows.find((r) => r[category.key] === c && r[series.key] === group)?.[metric.key])),
      }))
      : [{ type: seriesType, name: metric.label, color: colors[metricIndex % colors.length], data: rows.map((r) => point(r[category.key], r[metric.key])) }];
  });
  const target = value.target ?? undefined;
  return {
    ...base,
    xAxis: { categories: categories.map(value => periodLabel(value, category.grain)), labels: { style: { fontSize: "11px" } } },
    yAxis: {
      title: { text: undefined }, max: format === "percent" ? 100 : undefined, min: format === "percent" ? undefined : 0,
      labels: { format: format === "percent" ? "{value}%" : undefined, style: { fontSize: "11px" } },
      plotLines: target !== undefined ? [{ value: target, color: "#e1242a", dashStyle: "Dash", width: 1, zIndex: 4,
        label: { text: `Target ${formatValue(target, format)}`, align: "right", style: { color: "#e1242a", fontSize: "10px" } } }] : [],
    },
    plotOptions: {
      ...base.plotOptions,
      column: { stacking: visual.kind === "STACKED_BAR_CHART" || (visual.kind === "COMBO_CHART" && visual.source_type === "lineStackedColumnComboChart") ? "normal" : undefined, borderRadius: 2, borderWidth: 0 },
      bar: { stacking: visual.kind === "STACKED_BAR_CHART" ? "normal" : undefined, borderRadius: 2, borderWidth: 0 },
      line: { marker: { radius: 3 } },
    },
    series: data as Highcharts.SeriesOptionsType[],
  };
}
