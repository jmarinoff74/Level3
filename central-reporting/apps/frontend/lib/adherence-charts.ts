import type Highcharts from "highcharts";
import { baseDashboardChart, CHART_MINT } from "./chart-options";
import type { BridgePackFilter } from "./bridge-api";

function escapeTooltip(value: unknown): string {
  return String(value ?? "—").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]!);
}

export function batchTooltip(row: Record<string, unknown>, label: string): string {
  return [["Batch", row.batch_num], [label, row.value], ["Brand", row.brand],
    ["Plant", row.plant_name], ["Stage", row.stage], ["Status", row.status],
    ...(row.sample_date ? [["Reference date", row.sample_date]] : [])]
    .map(([key, value]) => `${escapeTooltip(key)}: <b>${escapeTooltip(value)}</b>`).join("<br/>");
}

/** Fixed filter bindings; the server validates these before selecting the top 200. */
export function batchChartFilters(selections: Record<string, string>): BridgePackFilter[] {
  const filters: BridgePackFilter[] = ([ ["brand", "ref_batch_dtl_glbl", "glbl_brand_nm"],
    ["stage", "ref_batch_dtl_glbl", "batch_stg_cd"],
    ["plant_id", "ref_po_dtl_glbl", "plant_id"],
    ["plant_name", "ref_po_dtl_glbl", "plant_nm"] ] as const)
    .filter(([key]) => selections[key])
    .map(([key, table, target]) => ({ column: "batch_num", value: selections[key],
      via: { schema: "po_adh", table, key: "batch_num", target } }));
  if (selections.batch) filters.push({ column: "batch_num", value: selections.batch });
  if (selections.status) filters.push({ column: "event_actual_dt", op: selections.status === "Complete" ? "notnull" : "null" });
  return filters;
}

export const BATCH_STAGE_OPTIONS = ["FG", "BDP", "API"];
export const BATCH_STAGE_CODES: Record<string, string> = { FG: "S", BDP: "B", API: "1" };
export function statusDimension(stage: string) {
  return stage === "FG"
    ? { column: "glbl_brand_nm", title: "Materials by brand and status" }
    : { column: "glbl_brand_nm", title: "Batches by brand and status" };
}

/** Semantic risk colors, not a count-intensity scale. Same report palette. */
export function statusColor(status: string): string {
  if (status === "urgent" || status === "late") return "#FFC7CE";
  if (["priority", "due_in_30", "due_in_60"].includes(status)) return "#FFEB84";
  return "#C6EFCE";
}

export function stageStatuses(stage: string): string[] {
  return stage === "FG" ? ["urgent", "priority", "in_progress"]
    : stage === "BDP" || stage === "API" ? ["late", "due_in_30", "due_in_60", "in_progress"] : [];
}

export function normalizeBatchStatus(value: unknown, stage = ""): string {
  const status = String(value ?? "").trim().toLowerCase().replace(/[ -]+/g, "_");
  if (status === "due_30_days") return "due_in_30";
  if (status === "due_60_days") return "due_in_60";
  if (status === "urgent" && (stage === "BDP" || stage === "API")) return "late";
  return status;
}

/** Dashboard uses a latest-dated sample; legacy Spaces retains batch order. */
export function batchLatenessOptions(
  input: Record<string, unknown>[], label: string, color = CHART_MINT,
): Highcharts.Options | null {
  if (!input.length) return null;
  const dated = input.some((row) => row.sample_date != null);
  const rows = [...input].sort((a, b) =>
    (dated ? String(a.sample_date ?? "").localeCompare(String(b.sample_date ?? "")) : 0)
      || String(a.batch_num).localeCompare(String(b.batch_num), "en", { numeric: true }));
  const values = rows.map((r) => r.value == null || !Number.isFinite(Number(r.value)) ? null : Number(r.value));
  const finite = values.filter((v): v is number => v != null);
  const low = Math.min(0, ...finite);
  const high = Math.max(0, ...finite);
  const padding = Math.max((high - low) * 0.04, 1);
  const options = baseDashboardChart("column");
  options.chart = { ...options.chart, scrollablePlotArea: { minWidth: Math.max(700, rows.length * 32), scrollPositionX: dated ? 1 : 0 }, zooming: { type: "y" } };
  options.legend = { enabled: false };
  options.xAxis = {
    ...options.xAxis, categories: rows.map((r) => String(r.batch_num)),
    title: { text: dated ? "Batch number · chronological by reference date · latest at right" : "Batch number · scroll horizontally to see more" },
    labels: { rotation: -55, step: 1, style: { fontSize: "11px" } },
  } as Highcharts.XAxisOptions;
  options.yAxis = {
    ...options.yAxis, title: { text: label }, min: low < 0 ? low - padding : 0,
    max: high > 0 ? high + padding : low === 0 ? 1 : 0, startOnTick: false, endOnTick: false,
    plotLines: [{ value: 0, color: "#7a7165", width: 1 }],
  } as Highcharts.YAxisOptions;
  options.tooltip = { ...options.tooltip, shared: false, formatter: function () {
    return batchTooltip(rows[this.index], label);
  } };
  options.series = [{ type: "column", name: label, data: values, color, maxPointWidth: 24, pointPadding: 0.1, groupPadding: 0.1 }];
  return options;
}

export function batchLatenessCaption(count: number, latest = false): string {
  if (latest) return `${count} latest batches (up to 200), ordered by reference date with the newest at the right—not the full population. Negative values mean early. Drag vertically to zoom; chart menu offers full screen.`;
  return `${count} batches with the greatest lateness (up to 200), shown in batch-number order—not the full population. Negative values mean early. Drag vertically to zoom; chart menu offers full screen.`;
}

/** Plant series share monthly categories; absent observations stay gaps, not zero. */
export const TREND_TOP_PLANTS = 8;

/** Top plants by volume, one validated hue each; a vertical shared tooltip lists
 * every plant at the hovered month, best first. Absent months stay gaps, not zero. */
export function plantTrendOptions(rows: Record<string, unknown>[], released = false, theme: ChartTheme = "light"): Highcharts.Options | null {
  if (!rows.length) return null;
  const plantOf = (row: Record<string, unknown>) => String(released ? row.row_label : row.label);
  // Release %: on time / (on time + late); batches not yet due are excluded.
  const countOf = (row: Record<string, unknown>) => released
    ? (Number(row.on_time_released) || 0) + (Number(row.late_released) || 0) : Number(row.total_count) || 0;
  const volume = new Map<string, number>();
  for (const row of rows) volume.set(plantOf(row), (volume.get(plantOf(row)) ?? 0) + countOf(row));
  const plants = [...volume.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, TREND_TOP_PLANTS).map(([plant]) => plant);
  const months = [...new Set(rows.map((row) => String(row.bucket)))].sort();
  const palette = CATEGORICAL_COLORS[theme];
  const options = baseDashboardChart("line");
  options.chart = { ...options.chart, scrollablePlotArea: { minWidth: Math.max(700, months.length * 72), scrollPositionX: 1 } };
  options.legend = { enabled: true };
  options.xAxis = { ...options.xAxis, categories: months, crosshair: { width: 1, color: NEUTRAL_SERIES[theme] } } as Highcharts.XAxisOptions;
  options.yAxis = { ...options.yAxis, min: 0, max: 100, startOnTick: false, endOnTick: false,
    labels: { format: "{value}%" }, title: { text: released ? "Released on time %" : "Delivered on time %" } } as Highcharts.YAxisOptions;
  options.tooltip = { ...options.tooltip, shared: true, useHTML: true, formatter: function () {
    const points = [...(this.points ?? [])].sort((a, b) => Number(b.y) - Number(a.y));
    const body = points.map((p) => {
      const n = (p as unknown as { custom?: { n?: number } }).custom?.n ?? 0;
      return `${lineKey(String(p.color))}<b>${Number(p.y).toFixed(1)}%</b> ${escapeTooltip(p.series.name)} <span style="opacity:0.65">· ${n.toLocaleString()} records</span>`;
    });
    return `<b>${escapeTooltip(this.x)}</b><br/>${body.join("<br/>") || "No records"}`;
  } };
  options.series = plants.map((plant, index) => ({
    type: "line", name: plant, color: palette[index],
    connectNulls: false, marker: { enabled: true, radius: 4 },
    data: months.map((month) => {
      const row = rows.find((item) => String(item.bucket) === month && plantOf(item) === plant);
      if (!row) return null;
      const n = countOf(row);
      const value = released ? 100 * Number(row.on_time_released) / n : Number(row.value);
      return n > 0 && Number.isFinite(value) ? { y: value, custom: { n } } : null;
    }),
  })) as Highcharts.SeriesOptionsType[];
  return options;
}

/** Self-excluding facets: choosing a brand narrows sites and stages, not brands. */
export function adherenceFacet(rows: Record<string, unknown>[], selections: Record<string, string>, field: string): string[] {
  return [...new Set(rows.filter((r) => Object.entries(selections).every(([key, value]) =>
    key === field || !value || String(r[key] ?? "") === value,
  )).map((r) => String(r[field] ?? "")).filter(Boolean))].sort((a, b) => a.localeCompare(b, "en", { sensitivity: "base" }));
}

export type ChartTheme = "light" | "dark";

// Eight validated categorical slots per theme surface; a ninth hue is never generated.
export const CATEGORICAL_COLORS: Record<ChartTheme, readonly string[]> = {
  light: ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"],
  dark: ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767"],
};
const NEUTRAL_SERIES: Record<ChartTheme, string> = { light: "#b8b0a3", dark: "#5f5c56" };

function lineKey(color: string): string {
  return `<span style="display:inline-block;width:10px;height:2px;margin-right:6px;vertical-align:middle;background:${color}"></span>`;
}

/** Monthly urgents by brand: the eight largest brands keep a hue, the rest stay neutral.
 * One shared tooltip lists every brand at the hovered month, largest first. */
export function signalTrendChart(
  monthly: Record<string, unknown>[],
  { status, stage, theme = "light" }: { status: string; stage: string; theme?: ChartTheme },
): Highcharts.Options | null {
  const rows = monthly.filter((row) => !status || normalizeBatchStatus(row.status, stage) === status);
  if (!rows.length) return null;
  const months = [...new Set(monthly.map((row) => String(row.bucket)))].sort();
  const totals = new Map<string, number>();
  for (const row of rows) totals.set(String(row.brand), (totals.get(String(row.brand)) ?? 0) + Number(row.value));
  const brands = [...totals.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([brand]) => brand);
  const palette = CATEGORICAL_COLORS[theme];
  const unit = stage === "FG" ? "material numbers" : "batches";
  const options = baseDashboardChart("line");
  options.chart = { ...options.chart, scrollablePlotArea: { minWidth: Math.max(700, months.length * 72), scrollPositionX: 1 } };
  options.legend = { enabled: true };
  options.xAxis = { ...options.xAxis, categories: months, crosshair: { width: 1, color: NEUTRAL_SERIES[theme] } } as Highcharts.XAxisOptions;
  options.yAxis = { ...options.yAxis, min: 0, allowDecimals: false,
    title: { text: stage === "FG" ? "Material numbers / SKUs" : "Batches" } } as Highcharts.YAxisOptions;
  options.tooltip = { ...options.tooltip, shared: true, useHTML: true, formatter: function () {
    const points = [...(this.points ?? [])].filter((p) => Number(p.y) > 0).sort((a, b) => Number(b.y) - Number(a.y));
    const body = points.map((p) => `${lineKey(String(p.color))}<b>${Number(p.y).toLocaleString()}</b> ${escapeTooltip(p.series.name)}`);
    return `<b>${escapeTooltip(this.x)}</b> · ${escapeTooltip(status.replaceAll("_", " "))} ${unit}<br/>${body.join("<br/>") || "None"}`;
  } };
  options.series = brands.map((brand, index) => {
    const color = index < palette.length ? palette[index] : NEUTRAL_SERIES[theme];
    return {
      type: "line", name: brand, color, zIndex: index < palette.length ? 2 : 1,
      lineWidth: index < palette.length ? 2 : 1,
      marker: { enabled: true, radius: index < palette.length ? 4 : 2 },
      data: months.map((bucket) => rows.filter((row) => String(row.brand) === brand && String(row.bucket) === bucket)
        .reduce((total, row) => total + Number(row.value), 0)),
    };
  }) as Highcharts.SeriesOptionsType[];
  return options;
}

/** Two bars per brand/site: all urgent units and those linked to SDN/WL. */
const COVERAGE_TOOLTIP_ITEMS = 8;

/** Urgent units without an SDN/WL link as "unit · market, market", in unit order. */
export function coverageMissing(row: Record<string, unknown>): string[] {
  const markets = new Map<string, Set<string>>();
  for (const item of Array.isArray(row.missing) ? row.missing as Record<string, unknown>[] : []) {
    const unit = String(item?.unit ?? "");
    if (!unit) continue;
    const set = markets.get(unit) ?? new Set<string>();
    if (item.market != null && item.market !== "") set.add(String(item.market));
    markets.set(unit, set);
  }
  return [...markets.entries()].sort(([a], [b]) => a.localeCompare(b, "en", { numeric: true }))
    .map(([unit, set]) => set.size ? `${unit} · ${[...set].sort().join(", ")}` : unit);
}

export function coverageChart(
  coverage: Record<string, unknown>[], dimension: string, stage: string, theme: ChartTheme = "light",
): Highcharts.Options | null {
  const rows = coverage.filter((row) => row.dimension === dimension && Number(row.total_count) > 0)
    .sort((a, b) => Number(b.total_count) - Number(a.total_count) || String(a.label).localeCompare(String(b.label)));
  if (!rows.length) return null;
  const fg = stage === "FG";
  const unit = fg ? "urgent material numbers" : "late batches";
  const [total, covered] = CATEGORICAL_COLORS[theme];
  const missingHeader = `Without SDN/WL (${fg ? "Mat No" : "Batch"} · Mkt)`;
  const missingByLabel = new Map(rows.map((row) => [String(row.label ?? ""), coverageMissing(row)]));
  const options = baseDashboardChart("column");
  options.chart = { ...options.chart, scrollablePlotArea: { minWidth: Math.max(700, rows.length * 64), scrollPositionX: 0 },
    events: { ...options.chart?.events, exportData: (event) => {
      // Adds the unlinked units to the data table and CSV; header rows get the title.
      for (const dataRow of event.dataRows) {
        const missing = missingByLabel.get(String(dataRow[0]));
        dataRow.push(missing ? missing.join("; ") : missingHeader);
      }
    } } };
  options.legend = { enabled: true };
  options.xAxis = { ...options.xAxis, categories: rows.map((row) => String(row.label ?? "")),
    labels: { rotation: -30, step: 1, style: { fontSize: "9.5px" } } } as Highcharts.XAxisOptions;
  options.yAxis = { ...options.yAxis, min: 0, allowDecimals: false,
    title: { text: fg ? "Material numbers / SKUs" : "Batches" } } as Highcharts.YAxisOptions;
  options.tooltip = { ...options.tooltip, shared: true, useHTML: true, formatter: function () {
    const row = rows[this.points?.[0]?.index ?? 0];
    const n = Number(row.total_count);
    const linked = Number(row.covered_count);
    const markets = fg && row.market_count != null ? ` · <b>${Number(row.market_count).toLocaleString()}</b> urgent markets` : "";
    const missing = missingByLabel.get(String(row.label ?? "")) ?? [];
    const more = missing.length > COVERAGE_TOOLTIP_ITEMS ? `<br/>and ${missing.length - COVERAGE_TOOLTIP_ITEMS} more` : "";
    const unlinked = missing.length ? `<br/><span style="opacity:0.75">${escapeTooltip(missingHeader)}:</span><br/>`
      + missing.slice(0, COVERAGE_TOOLTIP_ITEMS).map(escapeTooltip).join("<br/>") + more : "";
    return `<b>${escapeTooltip(row.label)}</b><br/>${lineKey(total)}<b>${n.toLocaleString()}</b> ${unit}${markets}`
      + `<br/>${lineKey(covered)}<b>${linked.toLocaleString()}</b> with SDN/WL (${(100 * linked / n).toFixed(0)}%)${unlinked}`;
  } };
  const label = { enabled: true, style: { fontSize: "9px", textOutline: "none" } };
  options.series = [
    { type: "column", name: fg ? "Urgent material numbers" : "Late batches", color: total, borderRadius: 2, dataLabels: label,
      data: rows.map((row) => Number(row.total_count)) },
    { type: "column", name: "With SDN/WL", color: covered, borderRadius: 2, dataLabels: label,
      data: rows.map((row) => Number(row.covered_count)) },
  ] as Highcharts.SeriesOptionsType[];
  return options;
}

/** Weekly SDN/WL adoption for the CURRENT urgent population: columns are the share first
 * linked in each ISO week, the line the cumulative share linked to date. Zero weeks stay 0
 * (never null) so both series keep one point per row and the shared tooltip can index rows. */
export function sdnWeeklyChart(
  weekly: Record<string, unknown>[],
  { stage, theme = "light" }: { stage: string; theme?: ChartTheme },
): Highcharts.Options | null {
  const rows = [...weekly].sort((a, b) => String(a.week_start ?? "").localeCompare(String(b.week_start ?? "")));
  if (!rows.length || !rows.some((row) => Number(row.urgent_units) > 0)) return null;
  const fg = stage === "FG";
  const unit = fg ? "urgent material numbers" : "late batches";
  // Slot 0 is the coverage chart's "all urgent" bar, slot 1 its "With SDN/WL" bar.
  const [line, columns] = CATEGORICAL_COLORS[theme];
  const options = baseDashboardChart("column");
  options.chart = { ...options.chart, scrollablePlotArea: { minWidth: Math.max(700, rows.length * 40), scrollPositionX: 1 } };
  options.legend = { enabled: true };
  options.xAxis = { ...options.xAxis, categories: rows.map((row) => String(row.iso_week ?? row.week_start ?? "")),
    crosshair: { width: 1, color: NEUTRAL_SERIES[theme] },
    labels: { rotation: -45, step: 1, style: { fontSize: "9.5px" } } } as Highcharts.XAxisOptions;
  options.yAxis = { ...options.yAxis, min: 0, max: 100, startOnTick: false, endOnTick: false,
    labels: { format: "{value}%" }, title: { text: `% of ${unit}` } } as Highcharts.YAxisOptions;
  options.tooltip = { ...options.tooltip, shared: true, useHTML: true, formatter: function () {
    const row = rows[this.points?.[0]?.index ?? 0];
    const total = Number(row.urgent_units) || 0;
    const added = Number(row.new_linked_units) || 0;
    const linked = Number(row.cumulative_linked_units) || 0;
    return `<b>${escapeTooltip(row.iso_week)}</b> · week of ${escapeTooltip(row.week_start)}<br/>`
      + `${lineKey(columns)}<b>${added.toLocaleString()}</b> new SDN/WL this week `
      + `(${(Number(row.new_linked_pct) || 0).toFixed(1)}% of ${total.toLocaleString()} ${unit})<br/>`
      + `${lineKey(line)}<b>${linked.toLocaleString()}</b> / ${total.toLocaleString()} linked to date `
      + `(<b>${(Number(row.cumulative_linked_pct) || 0).toFixed(1)}%</b>)`;
  } };
  options.series = [
    { type: "column", name: "New SDN/WL per week", color: columns, borderRadius: 2, maxPointWidth: 28, zIndex: 1,
      data: rows.map((row) => ({ y: Number(row.new_linked_pct) || 0, custom: { n: Number(row.new_linked_units) || 0 } })) },
    { type: "line", name: "Cumulative coverage", color: line, lineWidth: 2, zIndex: 2, connectNulls: false,
      marker: { enabled: true, radius: 3 },
      data: rows.map((row) => ({ y: Number(row.cumulative_linked_pct) || 0,
        custom: { n: Number(row.cumulative_linked_units) || 0, total: Number(row.urgent_units) || 0 } })) },
  ] as Highcharts.SeriesOptionsType[];
  return options;
}
