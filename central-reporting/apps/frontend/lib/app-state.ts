"use client";

/**
 * The active APPLICATION — the top-level split between the enabled data
 * domains (MetriqHub's metric warehouse, Order Adherence's overview/bridge
 * dashboards, …). Mirrors takOS insights-center's shell rail: an app registry,
 * route-driven selection, one thin left rail to switch. Selecting an app also
 * selects its chat/voice assistant, so every surface speaks the same domain.
 *
 * The registry itself is served by the backend (`/api/app-config`.apps) from
 * the enabled domains, so disabling a domain removes its app everywhere.
 */

import { useEffect, useSyncExternalStore } from "react";
import { useAppConfig } from "./use-reporting-api";
import { setSelectedAssistantId } from "./assistant-state";
import { appRoute } from "./route-path";
export { appOwnsDashboards, dashboardAppId, dashboardVisibleInApp } from "./dashboard-ownership";

/** A backend-declared app id — dynamic, so not a closed union. */
export type AppId = string;

export type AppDef = {
  id: AppId;
  label: string;
  shortLabel: string;
  /** The app's landing route. */
  home: string;
  /** Composer assistant to steer chat + voice when this app is active. */
  assistantId: string;
};

const FALLBACK_APP: AppId = "metriqhub";

/** Shown until `/api/app-config` answers, and kept if it never does. Losing
 * navigation because a config fetch was slow or a token expired is worse than
 * briefly offering an app the backend later removes. */
const DEFAULT_APPS: readonly AppDef[] = [
  { id: "metriqhub", label: "MetriqHub", shortLabel: "MH", home: "/", assistantId: "metriqhub" },
  { id: "po_adherence", label: "Order Adherence", shortLabel: "OA", home: "/adherence", assistantId: "po_adherence" },
  { id: "gsq_leadership", label: "GSQ Leadership", shortLabel: "LD", home: "/leadership", assistantId: "gsq_leadership" },
  { id: "gsq_quality", label: "GSQ Quality", shortLabel: "QA", home: "/quality", assistantId: "gsq_quality" },
  { id: "qc_showcase", label: "QC Workspace", shortLabel: "QC", home: "/qc", assistantId: "qc_showcase" },
  { id: "rieti_pisa", label: "Data Office Rieti/Pisa", shortLabel: "RP", home: "/rieti-pisa", assistantId: "rieti_pisa" },
];

/** Route prefixes shipped in this bundle and the app each belongs to. Which
 * apps exist comes from the backend; which route belongs to which app is a
 * fact about this frontend's own pages, and is what lets a deep link into a
 * disabled app be recognised and bounced. */
const ROUTE_OWNERS: readonly (readonly [string, AppId])[] = [
  ["/qc", "qc_showcase"],
  ["/adherence", "po_adherence"],
  ["/leadership", "gsq_leadership"],
  ["/quality", "gsq_quality"],
  ["/bridge", "po_adherence"],
  ["/rieti-pisa", "rieti_pisa"],
];

export function appIdForPath(pathname: string): AppId | undefined {
  const route = appRoute(pathname);
  // The root/index document opens the remembered app. Giving it a fixed owner
  // would reset that selection before the entry page can open its overview.
  for (const [prefix, id] of ROUTE_OWNERS) {
    if (route === prefix || route.startsWith(`${prefix}/`)) return id;
  }
  return undefined;
}

const KEY = "takgen-active-app";
let apps: readonly AppDef[] = DEFAULT_APPS;
let activeApp: AppId = FALLBACK_APP;
let initialized = false;
const listeners = new Set<() => void>();

function init(): void {
  if (initialized || typeof window === "undefined") return;
  initialized = true;
  try {
    const stored = window.localStorage.getItem(KEY);
    if (stored) activeApp = stored;
  } catch { /* default */ }
  steerAssistant(activeApp);
}

function steerAssistant(id: AppId): void {
  const app = apps.find((a) => a.id === id);
  if (app) setSelectedAssistantId(app.assistantId);
}

export function getApps(): readonly AppDef[] {
  return apps;
}

/** Adopt the backend's app registry, falling back to its first app when the
 * remembered one is no longer enabled. */
export function setApps(next: readonly AppDef[]): void {
  init();
  // An empty list means app-config failed or hasn't answered; keep what we have
  // rather than stranding the user with no navigation.
  if (next === apps || !next.length) return;
  apps = next;
  if (next.length && !next.some((app) => app.id === activeApp)) {
    setActiveApp(next[0].id);
    return;
  }
  steerAssistant(activeApp);
  listeners.forEach((fn) => fn());
}

export function getActiveApp(): AppId {
  init();
  return activeApp;
}

export function setActiveApp(id: AppId): void {
  init();
  if (id === activeApp) return;
  activeApp = id;
  try { window.localStorage.setItem(KEY, id); } catch { /* ignore */ }
  steerAssistant(id);
  listeners.forEach((fn) => fn());
}

function subscribe(callback: () => void): () => void {
  init();
  listeners.add(callback);
  return () => listeners.delete(callback);
}

export function useActiveApp(): AppId {
  return useSyncExternalStore(subscribe, () => activeApp, () => FALLBACK_APP);
}

/** The enabled apps, kept in sync with the backend config. */
export function useApps(): readonly AppDef[] {
  const { data } = useAppConfig();
  const configured = data?.apps;
  useEffect(() => {
    if (configured) setApps(configured);
  }, [configured]);
  return useSyncExternalStore(subscribe, getApps, getApps);
}
