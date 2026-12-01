import type { WidgetInput } from "./sandbox-store";

export type DashboardTemplateId =
  | "operational_review"
  | "kpi_posture"
  | "site_comparison"
  | "exception_watchlist";

export type DashboardTemplateContext = {
  primaryMetric: string;
  secondaryMetric?: string;
  defaultOpu?: string;
};

export type DashboardTemplate = {
  id: DashboardTemplateId;
  label: string;
  description: string;
  title: string;
  subtitle: string;
  widgets: WidgetInput[];
};

/**
 * Templates are compositions of the same generic widget/query contract used
 * everywhere else.  They are intentionally not a parallel widget system.
 */
export function dashboardTemplates(context: DashboardTemplateContext): DashboardTemplate[] {
  const metric = context.primaryMetric;
  const second = context.secondaryMetric;
  const opu = context.defaultOpu;
  const metricKpi = metric
    ? { kind: "kpi" as const, metricName: metric, opu }
    : { kind: "metrics" as const };
  const metricTrend = metric
    ? { kind: "trend" as const, metricName: metric, opu }
    : { kind: "metrics" as const };

  return [
    {
      id: "operational_review",
      label: "Operational review",
      description: "Posture, latest KPI, movement, and live detail.",
      title: "Operational review",
      subtitle: "Decision-ready KPI posture, trend, and live detail review.",
      widgets: [
        { kind: "note", title: "Decision context", markdown: "Use the filters to focus the decision. Prioritise exceptions before release.", pos: { x: 0, y: 0, w: 12, h: 1 } },
        metric ? { kind: "heatmap", title: "Decision posture by period", metricName: metric, pos: { x: 0, y: 1, w: 8, h: 4 } } : { kind: "heatmap", title: "Decision posture by period", pos: { x: 0, y: 1, w: 8, h: 4 } },
        { ...metricKpi, title: "Current decision metric", pos: { x: 8, y: 1, w: 4, h: 3 } },
        { ...metricTrend, title: "Performance by reporting period", pos: { x: 0, y: 5, w: 8, h: 3 } },
        { kind: "table", title: "Metric detail review", tableKind: "metrics", limit: 100, pos: { x: 0, y: 8, w: 12, h: 4 } },
      ],
    },
    {
      id: "kpi_posture",
      label: "KPI posture",
      description: "Executive KPI status with target and recent movement.",
      title: "KPI posture",
      subtitle: "Executive summary of current performance and target coverage.",
      widgets: [
        { ...metricKpi, title: "Current KPI", pos: { x: 0, y: 0, w: 4, h: 3 } },
        metric ? { kind: "gauge", title: "Target attainment", metricName: metric, opu, pos: { x: 4, y: 0, w: 4, h: 3 } } : { kind: "metrics", title: "Target attainment", pos: { x: 4, y: 0, w: 4, h: 3 } },
        { ...metricTrend, title: "KPI movement", pos: { x: 8, y: 0, w: 4, h: 3 } },
        metric ? { kind: "heatmap", title: "Period posture", metricName: metric, pos: { x: 0, y: 3, w: 12, h: 4 } } : { kind: "heatmap", title: "Period posture", pos: { x: 0, y: 3, w: 12, h: 4 } },
      ],
    },
    {
      id: "site_comparison",
      label: "Site comparison",
      description: "Compare site-level coverage, movement, and exceptions.",
      title: "Site comparison",
      subtitle: "Find performance variation across the valid site set.",
      widgets: [
        { kind: "note", title: "How to use", markdown: "Choose an OPU or site. Available values are constrained to live observations.", pos: { x: 0, y: 0, w: 12, h: 1 } },
        metric ? { kind: "heatmap", title: "Site posture over time", metricName: metric, rowKind: "opu_desc", pos: { x: 0, y: 1, w: 8, h: 4 } } : { kind: "heatmap", title: "Site posture over time", rowKind: "opu_desc", pos: { x: 0, y: 1, w: 8, h: 4 } },
        { kind: "table", title: "Live site detail", tableKind: "metrics", metricName: metric || undefined, limit: 100, pos: { x: 8, y: 1, w: 4, h: 4 } },
        { ...metricTrend, title: "Selected scope trend", pos: { x: 0, y: 5, w: 12, h: 3 } },
      ],
    },
    {
      id: "exception_watchlist",
      label: "Exception watchlist",
      description: "Focus attention on target misses and data gaps.",
      title: "Exception watchlist",
      subtitle: "Monitor exceptions, freshness, and the next operational checks.",
      widgets: [
        { kind: "note", title: "Watchlist", markdown: "Review non-green measures first. Use the readiness panel to distinguish a performance exception from a data-availability issue.", pos: { x: 0, y: 0, w: 12, h: 1 } },
        metric ? { kind: "heatmap", title: "Exceptions by period", metricName: metric, pos: { x: 0, y: 1, w: 8, h: 4 } } : { kind: "heatmap", title: "Exceptions by period", pos: { x: 0, y: 1, w: 8, h: 4 } },
        { ...metricKpi, title: "Current exception signal", pos: { x: 8, y: 1, w: 4, h: 3 } },
        second && metric ? { kind: "compare", title: "Priority comparison", metricNames: [metric, second], opu, pos: { x: 8, y: 4, w: 4, h: 3 } } : { kind: "metrics", title: "Priority catalogue", pos: { x: 8, y: 4, w: 4, h: 3 } },
        { kind: "table", title: "Exception review detail", tableKind: "metrics", metricName: metric || undefined, limit: 100, pos: { x: 0, y: 5, w: 8, h: 4 } },
      ],
    },
  ];
}

export function getDashboardTemplate(id: string, context: DashboardTemplateContext): DashboardTemplate | undefined {
  return dashboardTemplates(context).find((template) => template.id === id);
}
