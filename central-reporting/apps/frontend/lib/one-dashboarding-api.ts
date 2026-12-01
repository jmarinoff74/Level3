import { authFetch } from "@/lib/auth";

export type OnePage = {
  dashboard_id: string;
  dashboard_title: string;
  description: string | null;
  dashboard_type: "DASHBOARD" | "SPACE";
};
export type OneWidget = {
  widget_id: string;
  widget_kind: string;
  widget_title: string;
  config_metadata: { layouts: { x: number; y: number; w: number; h: number }[] };
};
export type OneWidgetData = {
  widget_kind: string;
  config: { content?: string; mapping?: Record<string, unknown> } | null;
  chart_data: Record<string, unknown>[];
  row_limit_applied: boolean;
};

async function read<T>(route: string, params: Record<string, string>, signal: AbortSignal): Promise<T> {
  const response = await authFetch(`/api/v1/${route}?${new URLSearchParams(params)}`, { signal, cache: "no-store" });
  if (!response.ok) throw new Error(`ONE Dashboarding returned ${response.status}.`);
  return ((await response.json()) as { data: T }).data;
}

export async function readOnePages(type: OnePage["dashboard_type"], signal: AbortSignal) {
  const result = await read<{ dashboards: OnePage[] }>("one-dashboards", { dashboard_type: type }, signal);
  return result.dashboards;
}

export async function readOneWidgets(pageId: string, signal: AbortSignal) {
  const widgets: OneWidget[] = [];
  let cursor: string | null = null;
  do {
    const params: Record<string, string> = { dashboard_id: pageId };
    if (cursor) params.cursor = cursor;
    const result = await read<{ widgets: OneWidget[]; next_cursor: string | null }>("one-widgets", params, signal);
    widgets.push(...result.widgets);
    cursor = result.next_cursor;
  } while (cursor && !signal.aborted);
  return widgets;
}

export const readOneWidgetData = (widgetId: string, signal: AbortSignal) =>
  read<OneWidgetData>("one-widget-data", { widget_id: widgetId }, signal);
