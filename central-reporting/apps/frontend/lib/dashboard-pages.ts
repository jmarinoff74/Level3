"use client";

/**
 * Report pages within one dashboard.
 *
 * Ingesting a multi-page Power BI report produces a single dashboard whose
 * widgets are every page's visuals stacked vertically, each page introduced
 * by a "Report page: **<name>**" note. Widgets emitted by the current
 * pipeline also carry an explicit `page`; already-ingested dashboards do not,
 * so grouping falls back to walking those notes in canvas order.
 *
 * Grouping is purely presentational — it never rewrites the dashboard, so a
 * filtered canvas can be saved without losing the pages it isn't showing.
 */

import { useEffect, useReducer, useState } from "react";
import type { Widget } from "./sandbox-store";

const MARKER = /^\s*Report page:\s*\*\*(.+?)\*\*\s*$/;

/** Label for widgets that precede the first page marker and name no page. */
export const UNPAGED_PAGE = "Overview";

export type ReportPage = {
  name: string;
  /** Topmost grid row the page occupies — where new widgets are placed. */
  topRow: number;
  /** The page's own divider note, excluded from `widgets`. */
  markerId?: string;
  widgets: Widget[];
};

/** The page name a divider note announces, or null for any other widget. */
export function pageMarkerName(widget: Widget): string | null {
  if (widget.kind !== "note") return null;
  return MARKER.exec(widget.markdown ?? "")?.[1]?.trim() ?? null;
}

/**
 * Group widgets into report pages in canvas order. Divider notes are dropped
 * from their page — the selector already names the page, so keeping them
 * would just repeat it above every view. Any other note still renders.
 */
export function deriveReportPages(widgets: readonly Widget[]): ReportPage[] {
  const ordered = [...widgets].sort((a, b) => a.pos.y - b.pos.y || a.pos.x - b.pos.x);
  const pages: ReportPage[] = [];
  const byName = new Map<string, ReportPage>();
  const ensure = (name: string, topRow: number): ReportPage => {
    const existing = byName.get(name);
    if (existing) return existing;
    const page: ReportPage = { name, topRow, widgets: [] };
    byName.set(name, page);
    pages.push(page);
    return page;
  };

  let current: string | null = null;
  for (const widget of ordered) {
    const marker = pageMarkerName(widget);
    if (marker) {
      current = marker;
      ensure(marker, widget.pos.y).markerId = widget.id;
      continue;
    }
    ensure(widget.page ?? current ?? UNPAGED_PAGE, widget.pos.y).widgets.push(widget);
  }
  return pages;
}

/** The page to show, or null when this dashboard isn't a multi-page report
 * and must therefore behave exactly as an unfiltered dashboard. */
export function activeReportPage(pages: ReportPage[], selected: string | null): ReportPage | null {
  if (pages.length < 2) return null;
  return pages.find((page) => page.name === selected) ?? pages[0];
}

// ---------------------------------------------------------------------------
// Selected page, remembered per dashboard id
// ---------------------------------------------------------------------------

const KEY_PREFIX = "takgen-dashboard-page:";
const cache = new Map<string, string>();
const listeners = new Set<() => void>();

export function getSelectedPage(dashboardId: string): string | null {
  if (!dashboardId || typeof window === "undefined") return null;
  const cached = cache.get(dashboardId);
  if (cached !== undefined) return cached;
  let stored: string | null = null;
  try { stored = window.localStorage.getItem(KEY_PREFIX + dashboardId); } catch { /* ignore */ }
  if (stored) cache.set(dashboardId, stored);
  return stored;
}

export function setSelectedPage(dashboardId: string, name: string): void {
  if (!dashboardId) return;
  cache.set(dashboardId, name);
  try { window.localStorage.setItem(KEY_PREFIX + dashboardId, name); } catch { /* ignore */ }
  listeners.forEach((fn) => fn());
}

/** Reads localStorage only after mount, so the server and first client render
 * agree and the dashboard opens on its first page either way. */
export function useSelectedPage(dashboardId: string): string | null {
  const [, force] = useReducer((x: number) => x + 1, 0);
  const [mounted, setMounted] = useState(false);
  useEffect(() => {
    setMounted(true);
    listeners.add(force);
    return () => { listeners.delete(force); };
  }, []);
  return mounted ? getSelectedPage(dashboardId) : null;
}
