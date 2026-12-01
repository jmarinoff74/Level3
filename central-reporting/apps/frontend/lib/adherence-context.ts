"use client";

/**
 * Order Adherence page ("/adherence") snapshot for the chat agent, mirroring
 * home-context.ts: cards and chart panels publish what they render, and
 * inspect_workspace returns it so "what's on this page" reads the screen.
 */

import type Highcharts from "highcharts";

export type AdherenceCardSnapshot = { label: string; value: string; hint: string };

export type AdherenceChartSeries = { name: string; points: Array<{ category: string; value: number | null; group?: string }> };

export type AdherenceChartSnapshot = {
  kicker: string;
  title: string;
  caption?: string;
  status: "ready" | "loading" | "error" | "empty";
  series: AdherenceChartSeries[];
  truncated: boolean;
};

export type AdherenceContext = {
  route: "/adherence";
  view: string | null;
  controls: Record<string, unknown>;
  cards: AdherenceCardSnapshot[];
  charts: AdherenceChartSnapshot[];
  updatedAt: number;
};

const MAX_SERIES = 12;
const MAX_POINTS = 40;

let state: AdherenceContext = { route: "/adherence", view: null, controls: {}, cards: [], charts: [], updatedAt: 0 };

export function getAdherenceContext(): AdherenceContext {
  return state;
}

export function setAdherenceView(view: string, controls: Record<string, unknown>): void {
  state = { ...state, view, controls, updatedAt: Date.now() };
}

export function setAdherenceCard(card: AdherenceCardSnapshot): void {
  state = { ...state, cards: [...state.cards.filter((c) => c.label !== card.label), card], updatedAt: Date.now() };
}

export function removeAdherenceCard(label: string): void {
  state = { ...state, cards: state.cards.filter((c) => c.label !== label), updatedAt: Date.now() };
}

export function setAdherenceChart(chart: AdherenceChartSnapshot): void {
  state = { ...state, charts: [...state.charts.filter((c) => c.title !== chart.title), chart], updatedAt: Date.now() };
}

export function removeAdherenceChart(title: string): void {
  state = { ...state, charts: state.charts.filter((c) => c.title !== title), updatedAt: Date.now() };
}

function categoriesOf(axis: Highcharts.Options["xAxis"] | Highcharts.Options["yAxis"]): string[] {
  const first = Array.isArray(axis) ? axis[0] : axis;
  return (first?.categories ?? []).map(String);
}

/** Flattens rendered Highcharts options to category/value points, capped so the payload stays small. */
export function summarizeChartOptions(options: Highcharts.Options): { series: AdherenceChartSeries[]; truncated: boolean } {
  const xCats = categoriesOf(options.xAxis);
  const yCats = categoriesOf(options.yAxis);
  const all = (options.series ?? []) as Array<{ name?: string; type?: string; data?: unknown[] }>;
  let truncated = all.length > MAX_SERIES;
  const series = all.slice(0, MAX_SERIES).map((s, index) => {
    const points = (s.data ?? []).flatMap((raw, i) => {
      if (raw == null) return [];
      if (typeof raw === "number") return [{ category: xCats[i] ?? String(i), value: raw }];
      if (Array.isArray(raw)) return [{ category: String(raw[0]), value: Number(raw[1]) }];
      const p = raw as { x?: number; y?: number | null; value?: number | null; name?: string };
      if (s.type === "heatmap") {
        return [{ category: xCats[p.x ?? -1] ?? String(p.x), group: yCats[p.y ?? -1] ?? String(p.y), value: p.value ?? null }];
      }
      return [{ category: p.name ?? xCats[p.x ?? i] ?? String(i), value: p.y ?? null }];
    });
    // A heatmap holds one point per cell (brand x status), so it gets a larger cap.
    const cap = s.type === "heatmap" ? MAX_POINTS * 4 : MAX_POINTS;
    if (points.length > cap) truncated = true;
    const visible = s.type === "line" ? points.slice(-cap) : points.slice(0, cap);
    return { name: s.name ?? `Series ${index + 1}`, points: visible };
  });
  return { series, truncated };
}
