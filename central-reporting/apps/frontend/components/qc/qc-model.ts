/** Shared, deterministic presentation rules; all business rows come from QuerySpec. */
import type { WidgetNode } from "@/components/WidgetRenderer";
import type { Theme } from "@/lib/theme-state";
import type { ChartPalette } from "@/lib/chart-palette";

/** Resolved dark visualization tokens from takOS PR #3440. */
export const QC_DARK_CHART_PALETTE: ChartPalette = {
  text: "#ffffff", soft: "#cbcbcb", line: "#454343", lineHi: "#454343", surface: "#000000",
  tooltip: { surface: "#ffffff", text: "#242424", lineHi: "#454343" },
};

export const QC_DOMAIN = "qc_showcase";
export type QcRow = Record<string, unknown>;
export const text = (row: QcRow, key: string): string => String(row[key] ?? "—");
export const number = (row: QcRow, key: string): number => Number(row[key] ?? 0);
export const caseFilter = (id: string) => [{ column: "Exception ID", op: "eq" as const, value: id }];
export const caseHref = (page: "exception" | "decision", id: string) => `/qc/${page}?id=${encodeURIComponent(id)}`;
export const qcAsset = (name: string) => `${(process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "")}/qc/${name}`;

/** Curated demo cases are QC-001…; anything else is a live ODBR batch number. */
export const isDemoCase = (id: string) => /^QC-\d+$/i.test(id);
export const releaseFilter = (batch: string) => [{ column: "Batch ID", op: "eq" as const, value: batch }];
export type QcReleaseCard = { key: string; title: string; severity: string; summary: string; headers: string[]; lines: QcRow[] };

/** Group the flat release_exception_cards rows back into cards, keeping the server's order. */
export function releaseCards(rows: QcRow[]): QcReleaseCard[] {
  const cards = new Map<string, QcReleaseCard>();
  for (const row of [...rows].sort((a, b) => number(a, "Line") - number(b, "Line"))) {
    const key = text(row, "Card");
    const card = cards.get(key) ?? { key, title: text(row, "Card Title"), severity: text(row, "Card Severity"),
      summary: text(row, "Card Summary"), headers: text(row, "Headers").split("|"), lines: [] };
    card.lines.push(row);
    cards.set(key, card);
  }
  return [...cards.values()];
}

export function featuredRelease(rows: QcRow[]): QcRow | undefined {
  // Show the next decision still within reach. If every target passed, show the most recent miss.
  return rows.find(row => number(row, "Days To Target") >= 0) ?? rows.at(-1);
}

export function releaseHomeHref(product: string): string {
  return product ? `/qc?${new URLSearchParams({ product })}` : "/qc";
}

export function releaseDetailHref(batch: string, product: string, evidence?: string): string {
  const params = new URLSearchParams({ id: batch });
  if (product) params.set("product", product);
  if (evidence) params.set("evidence", evidence);
  return `/qc/exception?${params}`;
}

/** Use the oldest known row date for the selected queue, so a newer row cannot mask an older snapshot. */
export function releaseSnapshot(rows: QcRow[]) {
  const dates = rows.map(row => text(row, "Loaded At").slice(0, 10)).filter(date => /^\d{4}-\d{2}-\d{2}$/.test(date));
  return releaseFreshness(dates.sort()[0] ?? "");
}

/** "2026-10-13" as "13 Oct 2026", the way the cards write dates. */
export function formatDay(value: string): string {
  const day = new Date(`${value.slice(0, 10)}T00:00:00Z`);
  return Number.isNaN(day.getTime()) ? value : day.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" });
}

/** Days to a target as people say it: "39 days late", "due today", "3 days left". */
export function daysToTarget(days: number): string {
  if (days === 0) return "due today";
  const n = Math.abs(days);
  return `${n} day${n === 1 ? "" : "s"} ${days < 0 ? "late" : "left"}`;
}

/** When the L3 tables last loaded; ODBR counts a load a day or more old as out of date. */
export function releaseFreshness(loadedAt: string, now = new Date()): { label: string; stale: boolean } | null {
  const loaded = new Date(`${loadedAt.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(loaded.getTime())) return null;
  const days = Math.floor((Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()) - loaded.getTime()) / 86_400_000);
  const date = formatDay(loadedAt);
  return { label: days >= 1 ? `${date} · ${days} day${days === 1 ? "" : "s"} ago` : date, stale: days >= 1 };
}
export function signalValue(row: QcRow): string {
  const unit = ({ "Assay result": "%", "System suitability RSD": "%", "Mixing speed": "rpm",
    "Preparation to injection": "min", "Suite B viable count": "CFU", "Evidence completeness": "%" } as Record<string, string>)[text(row, "Element")];
  return `${text(row, "Current Value")}${unit ? ` ${unit}` : ""}`;
}

/** Unwrap the canvas's layout containers into independent, inspectable tiles. */
export function qcCanvasTiles(node: WidgetNode): WidgetNode[] {
  if (node.type === "Row" || node.type === "Col" || node.type === "Box" ||
    node.type === "Card" && node.children?.some(child => ["Card", "Row", "Col", "Box"].includes(child.type))) {
    return node.children?.flatMap(qcCanvasTiles) ?? [];
  }
  return [node];
}
export function qcHasNode(node: WidgetNode, type: WidgetNode["type"]): boolean {
  return node.type === type || "children" in node && Boolean(node.children?.some(child => qcHasNode(child, type)));
}
export function qcTileTitle(node: WidgetNode): string {
  if (node.type === "Title") return node.value;
  if ("children" in node) return node.children?.map(qcTileTitle).find(Boolean) ?? "";
  return "";
}
export function severityRank(value: unknown): number {
  return ({ Critical: 0, High: 1, Medium: 2 } as Record<string, number>)[String(value)] ?? 3;
}
export function scopedCases(rows: QcRow[], site: string): QcRow[] {
  return rows.filter((row) => !site || row.Site === site)
    .sort((a, b) => severityRank(a.Severity) - severityRank(b.Severity));
}
export function qcSections(id: string) {
  return [
    { kind: "dataChart", domain: QC_DOMAIN, title: "QC observations and specification limits", chartType: "line",
      query: { dataset: "observations", filters: caseFilter(id), dimensions: ["Period"],
        measures: [{ column: "Actual", agg: "avg", label: "Actual" },
          { column: "Lower Limit", agg: "avg", label: "Lower Limit" },
          { column: "Upper Limit", agg: "avg", label: "Upper Limit" }], order: ["Period"] },
      x: "Period", y: "Actual", values: ["Actual", "Lower Limit", "Upper Limit"] },
    { kind: "dataTable", domain: QC_DOMAIN, title: "Observations and specification limits",
      query: { dataset: "observations", filters: caseFilter(id), dimensions: ["Period", "Actual", "Lower Limit", "Upper Limit", "Unit", "Source Record"], order: ["Period"] } },
    { kind: "dataTable", domain: QC_DOMAIN, title: "Evidence and verification",
      query: { dataset: "evidence", filters: caseFilter(id), dimensions: ["Evidence Item", "Source System", "Source Record", "Status", "Owner", "Finding"] } },
  ];
}

/** Apply QC's chart contrast without changing a saved query or another app. */
const STATUS_COLORS: Record<string, string> = {
  Completed: "#29836c", Closed: "#29836c", "Within limits": "#29836c",
  "In progress": "#497d9c", Implementation: "#497d9c",
  "Awaiting review": "#a87c2d", "Effectiveness review": "#a87c2d", Alert: "#a87c2d",
  "On hold": "#ba3148", "Action excursion": "#ba3148",
};
const DARK_COLORS: Record<string, string> = {
  "#29836c": "#acddac", "#497d9c": "#a8cbff", "#a87c2d": "#e8cb58",
  "#ba3148": "#f78c85", "#7562a0": "#c39bff", "#a55d33": "#eeb281",
};
export function qcCanvasPresentation(node: WidgetNode, theme: Theme = "light"): WidgetNode {
  const color = (name: string, index: number) => {
    const light = STATUS_COLORS[name] ?? (name === "Actual" ? "#ba3148" : ["#497d9c", "#29836c", "#7562a0", "#a87c2d", "#ba3148", "#a55d33"][index % 6]);
    return theme === "dark" ? DARK_COLORS[light] : light;
  };
  if (node.type === "Chart") return { ...node, options: { ...node.options,
    exporting: { ...node.options.exporting, enabled: true },
    accessibility: { ...node.options.accessibility, enabled: true },
    series: node.options.series?.map((series, index) => "type" in series && series.type === "heatmap" ? series : ({ ...series,
      color: series.custom?.userColor && "color" in series ? series.color : color(String(series.name), index),
      ...(["Lower Limit", "Upper Limit"].includes(String(series.name)) ? { dashStyle: "Dash" as const, marker: { enabled: false } } : {}),
    })),
  } };
  if ("children" in node) return { ...node, children: node.children?.map(child => qcCanvasPresentation(child, theme)) };
  return node;
}
