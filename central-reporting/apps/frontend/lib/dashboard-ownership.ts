/** Pure application-scoping rules, shared by the editor and dashboard list. */
type ScopedDashboard = { widgets: { kind: string }[]; appId?: string };
type DashboardWorkspace = {
  activeId: string;
  order: string[];
  dashboards: Record<string, ScopedDashboard>;
};

const BRIDGE_KINDS = new Set(["bridgeChart", "bridgeTable", "bridgeCard", "bridgeMatrix"]);
const SNAPSHOT_KINDS = new Set(["staticSnapshot", "note"]);
const DASHBOARD_OWNING_APPS = new Set(["metriqhub", "po_adherence", "gsq_leadership", "gsq_quality"]);

export function appOwnsDashboards(app: string): boolean {
  return DASHBOARD_OWNING_APPS.has(app);
}

export function dashboardAppId(dashboard: ScopedDashboard | undefined): string {
  // An explicitly scoped empty draft must not leak into another app.
  if (dashboard?.appId) return dashboard.appId;
  const widgets = dashboard?.widgets ?? [];
  if (widgets.length === 0) return "both";
  if (widgets.some((widget) => BRIDGE_KINDS.has(widget.kind))) return "po_adherence";
  // Preserve legacy untagged snapshot dashboards.
  if (widgets.every((widget) => SNAPSHOT_KINDS.has(widget.kind))) return "both";
  return "metriqhub";
}

export function dashboardVisibleInApp(dashboard: ScopedDashboard | undefined, app: string): boolean {
  if (!dashboard || !appOwnsDashboards(app)) return false;
  const owner = dashboardAppId(dashboard);
  return owner === "both" || owner === app;
}

/** Keep a valid selection; otherwise select an existing in-app dashboard. */
export function dashboardIdForApp(workspace: DashboardWorkspace, app: string): string | undefined {
  if (!appOwnsDashboards(app)) return undefined;
  const active = workspace.dashboards[workspace.activeId];
  if (active && dashboardAppId(active) === app) return workspace.activeId;
  // Prefer an app's saved dashboard over an unassigned legacy blank draft.
  const owned = workspace.order.find((id) => workspace.dashboards[id] && dashboardAppId(workspace.dashboards[id]) === app);
  if (owned) return owned;
  if (dashboardVisibleInApp(active, app)) return workspace.activeId;
  return workspace.order.find((id) => dashboardVisibleInApp(workspace.dashboards[id], app));
}
