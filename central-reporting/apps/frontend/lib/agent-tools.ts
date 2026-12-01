"use client";

/**
 * Agent-facing tool definitions (client-side).
 *
 * Executed in the browser — they manipulate the sandbox-store, the studio
 * canvas, and route the user. Both the voice agent (Realtime API, via the
 * data channel `session.update`) and the text agent (ChatKit `clientTools`)
 * call into these.
 *
 * The two surfaces want slightly different shapes:
 *   • Realtime API tools: { type: "function", name, description, parameters }
 *   • ChatKit clientTools: { description, parameters, handler(args) }
 * so we keep the schema in one place and adapt at the call sites.
 */

import { pushClientActivity } from "./activity-store";
import {
  createSavedCanvas,
  dbxQuery,
  fetchAppConfig,
  fetchMetrics,
  renderSavedCanvas,
  updateSavedCanvas,
  type CanvasSection,
} from "./api";
import { domainQuery, renderCanvasSection } from "./api";
import type { WidgetNode } from "@/components/WidgetRenderer";
import { dashboardVisibleInApp, getActiveApp } from "./app-state";
import { getPoAdherenceEntities } from "./bridge-api";
import { getDashboardTemplate } from "./dashboard-templates";
import {
  addWidget,
  autoArrangeDashboard,
  clearSandbox,
  deleteDashboard,
  duplicateDashboard,
  getActiveDashboard,
  getSandbox,
  newDashboard,
  removeWidget,
  renameDashboard,
  replaceSandbox,
  setActiveDashboard,
  setDashboardCustomFilters,
  setFilters,
  setSandboxMeta,
  updateWidget,
  type Widget,
  type WidgetInput,
  type WidgetKind,
} from "./sandbox-store";
import { getSelected, selectWidget } from "./selection-state";
import { appendCanvas, getStudio, setCanvasId, updateCanvas } from "./studio-state";
import { captureDashboardScreenshot, getDashboardContext } from "./dashboard-context";
import { getAdherenceContext } from "./adherence-context";
import { getRietiPisaContext } from "./rieti-pisa-context";
import { appRoute } from "@/lib/route-path";
import { getHomeContext } from "./home-context";
import { CanvasTargetError, getCanvasWorkspace, type WidgetEdit } from "./canvas-workspace";

const ROUTES = ["/", "/spaces", "/dashboard", "/sandbox"] as const;
type Route = (typeof ROUTES)[number];

const WIDGET_KINDS: WidgetKind[] = [
  "kpi", "trend", "forecast", "multiTrend", "gauge", "sparkline", "heatmap", "compare", "metrics", "entities", "table",
  "chart", "decomp",
  "dbxChart", "dbxTable", "note",
  "bridgeChart", "bridgeTable", "bridgeCard",
];

const DBX_FILTER_SCHEMA = {
  type: "object",
  required: ["column", "operator", "value"],
  properties: {
    column: { type: "string", description: "Approved column name on the target table." },
    operator: {
      type: "string",
      enum: ["eq", "neq", "gt", "gte", "lt", "lte", "like", "ilike", "in", "is"],
    },
    value: {
      type: "string",
      description: "Filter value. For like/ilike use '*' as the wildcard (PostgREST syntax), never SQL '%'.",
    },
  },
} as const;

/** JSON-Schema fragment for a Widget. Used by both Realtime + ChatKit. */
const WIDGET_SCHEMA = {
  type: "object",
  required: ["kind"],
  properties: {
    kind: { type: "string", enum: WIDGET_KINDS },
    title: { type: "string", description: "Optional widget title shown in the header." },
    metricName: {
      type: "string",
      description:
        "For kind in {kpi, trend, gauge, sparkline, chart, decomp}. Use a metric name returned by the catalogue/tools.",
    },
    variant: {
      type: "string",
      enum: ["area", "line"],
      description:
        "For kind=trend. 'area' is the default filled-area chart; 'line' renders the same series without fill.",
    },
    metricNames: {
      type: "array",
      items: { type: "string" },
      minItems: 2,
      maxItems: 5,
      description:
        "For kind=compare or kind=multiTrend. 2-5 metric names to compare.",
    },
    period: {
      type: "string",
      description: "For kind in {kpi, gauge, compare}. ISO date (yyyy-mm-dd, end-of-month).",
    },
    opu: {
      type: "string",
      description:
        "Operating unit filter. Use values returned by the entity catalogue.",
    },
    site: { type: "string", description: "Site filter on ref_metric.site_nm." },
    brand: { type: "string", description: "Brand filter on ref_metric.prod_brand_nm." },
    category: {
      type: "string",
      description: "Metric category filter. Use values returned by the entity catalogue.",
    },
    rangeCd: {
      type: "string",
      enum: ["LM", "PM", "RM", "RYTD"],
      description: "Metric range code filter.",
    },
    normalize: {
      type: "boolean",
      description: "For kind=multiTrend. If true, index each series to 100 at its first available point so differently scaled metrics can be compared by movement.",
    },
    rowKind: {
      type: "string",
      enum: ["metric_nm", "kpi_category", "opu_desc"],
      description: "For kind=heatmap. Y-axis grouping; defaults to metric_nm.",
    },
    entityKind: {
      type: "string",
      enum: ["brand", "site", "opu", "category", "entity_type", "metric"],
      description: "For kind in {entities, table when tableKind=entities}. Which dimension to enumerate.",
    },
    tableKind: {
      type: "string",
      enum: ["metrics", "entities"],
      description: "For kind=table. metrics uses /api/metrics; entities uses /api/entities.",
    },
    horizon: {
      type: "integer",
      minimum: 1,
      maximum: 24,
      description: "For kind=forecast. Number of future periods to project. Defaults to 6.",
    },
    table: {
      type: "string",
      description:
        "For kind in {dbxChart, dbxTable}: an approved Databricks table returned by list_dbx_tables. For kind in {bridgeChart, bridgeTable, bridgeCard}: a Source Bridge dataset table returned by list_bridge_datasets (pair with schema_name).",
    },
    filters: {
      type: "array",
      items: DBX_FILTER_SCHEMA,
      description: "For kind in {dbxChart, dbxTable}. Optional row filters.",
    },
    chartType: {
      type: "string",
      enum: ["line", "bar", "column", "area", "combo", "waterfall", "ribbon", "scatter", "pie", "donut", "treemap", "funnel", "bubble", "tilemap", "gauge"],
      description:
        "For kind=chart (metric-warehouse Power BI catalog): any value except gauge. For kind=bridgeChart (Source Bridge/ingested dataset, any domain): any value except combo/ribbon. For kind=dbxChart: line/bar/pie only. column is vertical bars (the usual PowerBI default), bar is horizontal.",
    },
    dimension: {
      type: "string",
      enum: ["site", "brand", "opu"],
      description:
        "For kind=chart. Set = category axis charting the metric's latest value per entity of this dimension; omit = the metric over time. pie/donut/treemap/funnel/bubble/tilemap always use it (default site).",
    },
    xColumn: { type: "string", description: "For kind=dbxChart. Column for the x-axis / category." },
    yColumn: { type: "string", description: "For kind=dbxChart. Numeric column for the y-axis / value." },
    seriesColumn: { type: "string", description: "For kind=dbxChart. Optional column to split into multiple series." },
    columns: {
      type: "array",
      items: { type: "string" },
      description:
        "For kind=table, optional column fields to display. For kind=dbxTable, optional column fields to display; omit for all approved columns. For kind=bridgeTable, REQUIRED: exact real columns to select — or, with groupByColumns/valueExprs, every group-by column followed by every valueExprs alias in display order.",
    },
    order: { type: "string", description: "For kind in {dbxChart, dbxTable}. e.g. 'start_date' or 'opened_dt.desc'." },
    limit: {
      type: "integer",
      minimum: 1,
      maximum: 5000,
      description: "For kind=table, maximum rows to display (typically up to 200). For kind in {dbxChart, dbxTable}, maximum rows to fetch (up to 5000).",
    },
    markdown: {
      type: "string",
      description: "For kind=note. A short Markdown blurb / headline.",
    },
    schema_name: {
      type: "string",
      description:
        "For kind in {bridgeChart, bridgeTable, bridgeCard}. Postgres schema of a Source Bridge dataset returned by list_bridge_datasets (e.g. 'po_adh').",
    },
    groupBy: {
      type: "string",
      description: "For kind=bridgeChart. Plain column to group by (the category axis).",
    },
    groupByLabel: { type: "string", description: "For kind=bridgeChart. Friendly axis label for groupBy." },
    valueExpr: {
      type: "string",
      description:
        "For kind in {bridgeChart, bridgeCard}. One validated SQL aggregate over the table's real columns, e.g. \"AVG(days_late::numeric)\" or \"MAX(event_actual_dt) FILTER (WHERE event_nm = 'material_delivered')\". Verify via query_bridge_dataset first.",
    },
    valueLabel: { type: "string", description: "For kind in {bridgeChart, bridgeCard}. Friendly label for the value." },
    pack: {
      type: "string",
      description:
        "For kind in {bridgeChart, bridgeTable, bridgeCard}. Curated adherence pack id (client-verified Days Late / On Time logic) INSTEAD of a raw binding — e.g. md_days_late_chart, md_avg_days_late_card, md_delivery_detail, md_on_time_pct_card, md_on_time_trend, md_on_time_by_plant, md_on_time_by_brand, ud_days_late_chart, ud_avg_days_late_card, ud_release_detail. ALWAYS prefer a pack over composing days-late/on-time expressions. Chart groupBy: batch_num for *_days_late_chart, bucket for md_on_time_trend, label for md_on_time_by_*.",
    },
    groupByColumns: {
      type: "array",
      items: { type: "string" },
      description: "For kind=bridgeTable (grouped shape). Plain columns to group by; pair with valueExprs.",
    },
    valueExprs: {
      type: "array",
      items: {
        type: "object",
        required: ["alias", "expr"],
        properties: {
          alias: { type: "string", description: "Output column key; also list it in `columns`." },
          expr: { type: "string", description: "Validated SQL aggregate, same rules as valueExpr." },
        },
      },
      description:
        "For kind=bridgeTable (grouped shape). Aggregated value columns. `columns` must then list every groupByColumn and every alias, in display order.",
    },
    columnLabels: {
      type: "object",
      description:
        "For kind=bridgeTable. Optional map of column/alias -> display label.",
    },
    pos: {
      type: "object",
      description:
        "Optional grid position { x, y, w, h } in cells (canvas is 12 cols wide). Omit to auto-place.",
      properties: {
        x: { type: "integer", minimum: 0, maximum: 11 },
        y: { type: "integer", minimum: 0 },
        w: { type: "integer", minimum: 2, maximum: 12 },
        h: { type: "integer", minimum: 2 },
      },
    },
  },
} as const;

// ---------------------------------------------------------------------------
// Tool definitions, keyed by name.
// ---------------------------------------------------------------------------

export type AgentTool = {
  description: string;
  parameters: Record<string, unknown>;
  handler: (args: Record<string, unknown>, ctx: AgentToolContext) => Promise<unknown> | unknown;
};

export type AgentRouter = { push: (path: string) => void };
export type AgentToolContext = { router: AgentRouter; currentPath?: string };

/**
 * Dashboard mode tools mutate a persistent, cross-page store. If the
 * agent could call them from any page, a chat on Home could silently plant
 * changes the user only discovers next time they happen to open /sandbox.
 * Dashboard mode editing is opt-in by navigation, not by asking a chatbot anywhere
 * in the app — so these tools hard-refuse off /sandbox and point the agent
 * at update_canvas/append_canvas instead.
 */
function requireSandboxRoute(ctx: AgentToolContext): { ok: false; error: string; message: string } | null {
  if (isSandboxRoute(ctx)) return null;
  return {
    ok: false,
    error: "dashboard_mode_not_active",
    message:
      "This tool edits Dashboard mode and only works while the user is already on its internal route. " +
      "The user is elsewhere right now, so do not modify Dashboard mode. Use update_canvas/append_canvas " +
      "to show this result inline in the Studio canvas instead, and if a persistent dashboard is really " +
      "what they want, tell them to open Dashboard mode themselves first.",
  };
}

export function buildAgentTools(): Record<string, AgentTool> {
  return {
    navigate: {
      description:
        "Navigate only after an explicit page-navigation request. Home is navigation-locked for agent tools: charts, plots, tables, forecasts, and dashboards requested on Home must use the inline Studio canvas and must never change pages. The saved report editor is called Spaces and uses /spaces; /dashboard is a legacy alias.",
      parameters: {
        type: "object",
        required: ["path"],
        properties: {
          path: { type: "string", enum: [...ROUTES] },
        },
      },
      handler: async ({ path }, ctx) => {
        const p = path === "/dashboard" ? "/spaces" : String(path);
        if (!ROUTES.includes(p as Route)) return { ok: false, error: `unknown path ${p}` };
        if (isHomeRoute(ctx) && p !== "/") {
          return {
            ok: false,
            error: "home_navigation_locked",
            message: "Remain on Home and use the inline Studio canvas. The user can open Dashboard mode manually.",
          };
        }
        ctx.router.push(p);
        return { ok: true, path: p };
      },
    },

    configure_dashboard_filters: {
      description:
        "Define the active dashboard's DYNAMIC filter chips — dropdowns in the filter bar whose selected value " +
        "filters the dashboard's bridge (ingested-data) widgets live. Each filter: {label, column, via?, options[], value?}. " +
        "`column` must be a REAL column on the widgets' own table (usually the join key, e.g. batch_num for " +
        "po_adh.txn_event_dtl_glbl widgets); use `via` {schema, table, key, target} for dimensions on a lookup table: " +
        "Brand => via {schema:'po_adh', table:'ref_batch_dtl_glbl', key:'batch_num', target:'glbl_brand_nm'}; " +
        "Plant => via {schema:'po_adh', table:'ref_po_dtl_glbl', key:'batch_num', target:'plant_nm'}; " +
        "Status => via {schema:'po_adh', table:'ref_batch_dtl_glbl', key:'batch_num', target:'batch_stat_desc'}. " +
        "Source `options` from lookup_po_adherence_entities — never invent values. Curated pack widgets (matrix, " +
        "detail grids) keep the source report's scope and disclose that filters don't apply to them. " +
        "Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        required: ["filters"],
        properties: {
          filters: {
            type: "array",
            items: {
              type: "object",
              required: ["label", "column", "options"],
              properties: {
                label: { type: "string" },
                column: { type: "string", description: "Real column on the target widgets' own table." },
                via: {
                  type: "object",
                  properties: {
                    schema: { type: "string" }, table: { type: "string" },
                    key: { type: "string" }, target: { type: "string" },
                  },
                },
                options: { type: "array", items: { type: "string" } },
                value: { type: "string", description: "Optionally pre-select a value." },
              },
            },
          },
          mode: { type: "string", enum: ["replace", "merge"], description: "Defaults to replace." },
        },
      },
      handler: async (args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const filters = Array.isArray(args.filters) ? (args.filters as any[]) : [];
        const cleaned = filters
          .filter((f) => f && typeof f.label === "string" && typeof f.column === "string")
          .map((f) => ({
            label: f.label as string,
            column: f.column as string,
            via: f.via && typeof f.via === "object" ? f.via : undefined,
            options: Array.isArray(f.options) ? f.options.filter((o: unknown): o is string => typeof o === "string") : [],
            value: typeof f.value === "string" && f.value ? f.value : undefined,
          }));
        if (cleaned.length === 0) return { ok: false, error: "no valid filters provided" };
        setDashboardCustomFilters(cleaned, args.mode === "merge" ? "merge" : "replace");
        return { ok: true, configured: cleaned.map((f) => f.label) };
      },
    },

    lookup_po_adherence_entities: {
      description:
        "The live PO Adherence vocabulary: real brand names (with curated aliases like BRIGATINIB↔Alunbrig), " +
        "plants (with ids), batch statuses, stages, markets, site types, and event names — straight from the " +
        "ingested warehouse data. Call this to classify an entity the user named (is 'brigatinib' a brand? a " +
        "site?) and to get the exact stored spelling before filtering. A brand name is NEVER a reason to ask " +
        "the user for a site.",
      parameters: { type: "object", properties: {} },
      handler: async () => {
        try {
          return { ok: true, ...(await getPoAdherenceEntities()) };
        } catch (error) {
          return { ok: false, error: String(error) };
        }
      },
    },

    discover_metrics: {
      description:
        "Look up which metrics actually have live data for a given site, OPU, or brand BEFORE choosing one to plot or forecast. Not every metric applies to every entity — a site might track only 3 of the 9 catalogue metrics. Call this first whenever the user asks for 'a metric' or 'the trend' for a named site/OPU/brand without naming the metric, instead of guessing a commonly-used one. Returns metric names with their latest period/actual/target so you can pick one guaranteed to have data.",
      parameters: {
        type: "object",
        properties: {
          site: { type: "string", description: "Site name substring." },
          opu: { type: "string", description: "Operating unit substring." },
          brand: { type: "string", description: "Brand substring." },
          category: { type: "string", description: "Category substring, e.g. Quality, Operations, Supply Chain, People." },
        },
      },
      handler: async (args) => {
        const site = typeof args.site === "string" ? args.site : undefined;
        const opu = typeof args.opu === "string" ? args.opu : undefined;
        const brand = typeof args.brand === "string" ? args.brand : undefined;
        const category = typeof args.category === "string" ? args.category : undefined;
        if (!site && !opu && !brand && !category) {
          return { ok: false, error: "Provide at least one of site, opu, brand, or category." };
        }
        const rows = await fetchMetrics({ site, opu, brand, category, has_actual: true, limit: 100 });
        const byMetric = new Map<string, { metric: string; sliceCount: number; latestPeriod: string | null; latestActual: number | null; latestTarget: number | null }>();
        for (const r of rows) {
          const existing = byMetric.get(r.metric);
          if (!existing) {
            byMetric.set(r.metric, {
              metric: r.metric, sliceCount: 1,
              latestPeriod: r.latest_period, latestActual: r.latest_actual, latestTarget: r.latest_target,
            });
          } else {
            existing.sliceCount += 1;
            if ((r.latest_period ?? "") > (existing.latestPeriod ?? "")) {
              existing.latestPeriod = r.latest_period;
              existing.latestActual = r.latest_actual;
              existing.latestTarget = r.latest_target;
            }
          }
        }
        const metrics = Array.from(byMetric.values()).sort((a, b) => b.sliceCount - a.sliceCount);
        return {
          ok: true,
          scope: { site, opu, brand, category },
          metricsAvailable: metrics.length,
          metrics,
          note: metrics.length === 0
            ? "No metrics have recorded actuals for this exact scope. Try a broader filter or tell the user this combination has no data."
            : undefined,
        };
      },
    },

    query_dbx_data: {
      description:
        "Answer a natural-language question against the approved, read-only Databricks tables (lab investigations, microbiology QC readings) BEFORE choosing a table/site/test type to plot. Not every test type has live readings at every site. Call this first whenever the user names a site/owning group but not a test type/table, instead of guessing a commonly-used one. Returns matching rows plus the table that was queried.",
      parameters: {
        type: "object",
        required: ["question"],
        properties: {
          question: { type: "string", description: "A natural-language question about the lab-investigation/microbiology data." },
        },
      },
      handler: async ({ question }) => {
        if (typeof question !== "string" || !question.trim()) {
          return { ok: false, error: "Provide a question to ask the Databricks connector." };
        }
        try {
          const result = await dbxQuery(question.trim());
          return {
            ok: true,
            table: result.table,
            rowCount: result.rows.length,
            rows: result.rows.slice(0, 50),
            note: result.rows.length === 0
              ? "No rows matched this question. Try a broader filter or tell the user this combination has no data."
              : undefined,
          };
        } catch (error) {
          return { ok: false, error: String(error) };
        }
      },
    },

    query_domain_dataset: {
      description:
        "READ a data domain's rows and get them back, so you can state figures and reason about them out loud. Canvas sections DISPLAY data; this RETRIEVES it. Use it for any domain that is not the metric warehouse or DBX — e.g. gsq_leadership (portfolio, value creation, risks, milestones, fiscal-year history, reporting estate). ALWAYS call this before saying a figure is unavailable or asking the user to load anything: you can fetch it yourself. Datasets for gsq_leadership: site_scorecard, projects, value_creation, value_creation_history, attainment_trend, risks_issues, milestones, reporting_estate.",
      parameters: {
        type: "object",
        required: ["domain", "dataset"],
        properties: {
          domain: { type: "string", description: "Domain id, e.g. 'gsq_leadership'." },
          dataset: { type: "string", description: "Dataset name within that domain." },
          dimensions: { type: "array", items: { type: "string" }, description: "Columns to group by or select." },
          measures: {
            type: "array",
            description: "Aggregates, e.g. [{column: 'Attainment %', agg: 'avg', label: 'avg'}].",
            items: {
              type: "object",
              properties: {
                column: { type: "string" },
                agg: { type: "string", enum: ["count", "sum", "avg", "min", "max"] },
                label: { type: "string" },
              },
              required: ["column"],
            },
          },
          filters: {
            type: "array",
            description: "Row filters, e.g. [{column: 'Site', op: 'eq', value: 'Pisa'}].",
            items: {
              type: "object",
              properties: {
                column: { type: "string" },
                op: { type: "string", enum: ["eq", "ne", "gt", "gte", "lt", "lte", "in", "like", "notnull", "isnull"] },
                value: {},
              },
              required: ["column"],
            },
          },
          order: { type: "array", items: { type: "string" }, description: "Column names; '-' prefix sorts descending." },
          limit: { type: "number", description: "Max rows (default 100)." },
        },
      },
      handler: async ({ domain, dataset, dimensions, measures, filters, order, limit }) => {
        if (typeof domain !== "string" || typeof dataset !== "string") {
          return { ok: false, error: "Provide both a domain and a dataset." };
        }
        try {
          const result = await domainQuery(domain, {
            dataset,
            dimensions: dimensions as string[] | undefined,
            measures: measures as { column: string; agg?: string; label?: string }[] | undefined,
            filters: filters as { column: string; op?: string; value?: unknown }[] | undefined,
            order: order as string[] | undefined,
            limit: typeof limit === "number" ? limit : undefined,
          });
          return {
            ok: true,
            rowCount: result.rows.length,
            columns: result.columns.map((c) => c.name),
            rows: result.rows.slice(0, 50),
            source: result.meta?.source,
            note: result.rows.length === 0
              ? "No rows matched. Say so plainly and state the filters you used — do not ask the user to load data."
              : undefined,
          };
        } catch (error) {
          return { ok: false, error: String(error) };
        }
      },
    },

    inspect_dashboard: {
      description:
        "Inspect the current Dashboard mode state when the user refers to 'this', a selected widget, layout, whitespace, chart sizing, or asks what is currently visible. Only use it while already in Dashboard mode. Returns structured dashboard/widget JSON and optional cropped screenshot metadata.",
      parameters: {
        type: "object",
        properties: {
          includeScreenshot: {
            type: "boolean",
            description: "Set true only when visual layout/pixel context matters. It captures only the Dashboard mode canvas, not the chat dock or full browser.",
          },
        },
      },
      handler: async ({ includeScreenshot }) => {
        const context = getDashboardContext();
        if (includeScreenshot === true) {
          const screenshot = await captureDashboardScreenshot();
          return { ok: true, dashboardContext: context, screenshot };
        }
        return { ok: true, dashboardContext: context };
      },
    },

    inspect_workspace: {
      description:
        "Inspect the combined workspace state: current route, open Studio canvas metadata, and — depending on route — Dashboard mode metadata (when in Dashboard mode) or the Home snapshot (on /): featured trend selection, KPI cards, leaderboards, OPU coverage, and the metric catalogue table currently on screen, or the Order Adherence snapshot (on /adherence): active view, filters, KPI cards and every chart panel with its plotted values. or the Data Office Rieti/Pisa snapshot (on /rieti-pisa): product, Data/Control charts tab, and on the charts tab the parameter, limit mode, summary tiles, insights and flagged lots exactly as shown. Use whenever the user refers to 'this'/'that' page content and you don't already have fresh context this turn.",
      parameters: {
        type: "object",
        properties: {
          includeScreenshot: {
            type: "boolean",
            description: "Set true only when visual dashboard layout/pixel context matters. Ignored on Home.",
          },
        },
      },
      handler: async ({ includeScreenshot }, ctx) => {
        const result: Record<string, unknown> = {
          ok: true,
          studioContext: getStudioContext(),
        };
        if (isSandboxRoute(ctx)) {
          result.dashboardContext = getDashboardContext();
          if (includeScreenshot === true) {
            result.screenshot = await captureDashboardScreenshot();
          }
        } else if (isHomeRoute(ctx)) {
          result.homeContext = getHomeContext();
        } else if (isAdherenceRoute(ctx)) {
          result.adherenceContext = getAdherenceContext();
        } else if (isRietiPisaRoute(ctx)) {
          result.rietiPisaContext = getRietiPisaContext();
        }
        return result;
      },
    },

    create_dashboard: {
      description:
        "Replace the Dashboard mode wholesale. Use when the user asks for a new dashboard about a topic — gather a title and 2-5 widgets that cover the topic. Does NOT navigate; tell the user the dashboard is ready in Dashboard mode.",
      parameters: {
        type: "object",
        required: ["title", "widgets"],
        properties: {
          title: { type: "string" },
          subtitle: { type: "string" },
          widgets: { type: "array", items: WIDGET_SCHEMA, minItems: 1, maxItems: 8 },
        },
      },
      handler: async (args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const next = replaceSandbox({
          title: String(args.title ?? "Untitled dashboard"),
          subtitle: typeof args.subtitle === "string" ? args.subtitle : undefined,
          widgets: (args.widgets as WidgetInput[]) ?? [],
        });
        return { ok: true, widgetCount: next.widgets.length };
      },
    },

    apply_dashboard_template: {
      description:
        "Apply a decision-oriented dashboard template to the current Dashboard mode. Use operational_review for a general KPI review, kpi_posture for an executive status view, site_comparison for variation across sites, or exception_watchlist for target misses and data availability. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        required: ["template"],
        properties: {
          template: { type: "string", enum: ["operational_review", "kpi_posture", "site_comparison", "exception_watchlist"] },
        },
      },
      handler: async ({ template }, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const config = await fetchAppConfig();
        const primaryMetric = config.defaultFeaturedMetric || config.metricNames[0] || "";
        const secondaryMetric = config.metricNames.find((metric) => metric !== primaryMetric);
        const chosen = getDashboardTemplate(String(template), {
          primaryMetric,
          secondaryMetric,
          defaultOpu: config.defaultOpu || undefined,
        });
        if (!chosen) return { ok: false, error: "unknown dashboard template" };
        const dashboard = replaceSandbox(chosen);
        return { ok: true, template: chosen.id, widgetCount: dashboard.widgets.length };
      },
    },

    add_widget: {
      description:
        "Append one widget to the current Dashboard mode. Only works when the user is already in Dashboard mode — does NOT navigate the user there.",
      parameters: WIDGET_SCHEMA,
      handler: async (args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const w = addWidget(args as WidgetInput);
        return { ok: true, id: w.id };
      },
    },

    remove_widget: {
      description: "Remove one widget by id, title, kind, or the currently selected dashboard widget. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        properties: {
          id: { type: "string" },
          title: { type: "string" },
          kind: { type: "string", enum: WIDGET_KINDS },
          selected: { type: "boolean", description: "Use true to remove the currently selected widget." },
        },
      },
      handler: async (args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const target = resolveWidgetTarget(args);
        if (!target) return { ok: false, error: "widget not found" };
        removeWidget(target.id);
        return { ok: true, id: target.id };
      },
    },

    update_widget: {
      description:
        "Patch an existing Dashboard mode widget's fields. Target by id, title substring, kind, or selected=true. Use this for Power BI-style edits such as changing metric, chart variant, filters, table columns, title, or grid position. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        required: ["patch"],
        properties: {
          id: { type: "string" },
          title: { type: "string", description: "Case-insensitive title substring." },
          kind: { type: "string", enum: WIDGET_KINDS },
          selected: { type: "boolean", description: "Use true to edit the currently selected widget." },
          patch: WIDGET_SCHEMA,
        },
      },
      handler: async (args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const target = resolveWidgetTarget(args);
        if (!target) return { ok: false, error: "widget not found" };
        updateWidget(target.id, args.patch as Partial<Widget>);
        selectWidget(target.id);
        return { ok: true, id: target.id };
      },
    },

    resize_widget: {
      description:
        "Resize or move a Dashboard mode widget by id, title, kind, or selected=true. Grid has 12 columns; use x/y/w/h cells. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        properties: {
          id: { type: "string" },
          title: { type: "string" },
          kind: { type: "string", enum: WIDGET_KINDS },
          selected: { type: "boolean" },
          x: { type: "integer", minimum: 0, maximum: 11 },
          y: { type: "integer", minimum: 0 },
          w: { type: "integer", minimum: 2, maximum: 12 },
          h: { type: "integer", minimum: 2 },
        },
      },
      handler: async (args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const target = resolveWidgetTarget(args);
        if (!target) return { ok: false, error: "widget not found" };
        updateWidget(target.id, {
          pos: {
            x: typeof args.x === "number" ? args.x : target.pos.x,
            y: typeof args.y === "number" ? args.y : target.pos.y,
            w: typeof args.w === "number" ? args.w : target.pos.w,
            h: typeof args.h === "number" ? args.h : target.pos.h,
          },
        } as Partial<Widget>);
        selectWidget(target.id);
        return { ok: true, id: target.id };
      },
    },

    set_dashboard_meta: {
      description: "Update the Dashboard mode title and/or subtitle without touching widgets. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        properties: {
          title: { type: "string" },
          subtitle: { type: "string" },
        },
      },
      handler: async ({ title, subtitle }, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        setSandboxMeta({
          title: typeof title === "string" ? title : undefined,
          subtitle: typeof subtitle === "string" ? subtitle : undefined,
        });
        return { ok: true };
      },
    },

    clear_dashboard: {
      description: "Wipe the current Dashboard mode back to empty (keeps it in the list). Only works when the user is already in Dashboard mode.",
      parameters: { type: "object", properties: {} },
      handler: async (_args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        clearSandbox();
        return { ok: true };
      },
    },

    auto_arrange_dashboard: {
      description:
        "Reflow the current Dashboard mode into a collision-free presentation grid using sensible width and height for each widget type. Use when charts overlap, clip, whitespace is poor, or the user asks to arrange/tidy the dashboard. Only works when the user is already in Dashboard mode.",
      parameters: { type: "object", properties: {} },
      handler: async (_args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        autoArrangeDashboard();
        return { ok: true };
      },
    },

    set_filters: {
      description:
        "Set global filters on the active Dashboard mode. Period, OPU, and category are inherited by every widget that doesn't specify its own; site and owning group are inherited by every widget bound to a Databricks table that carries that column. Pass null/empty string to clear an individual filter. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        properties: {
          period:      { type: "string", description: "ISO date, e.g. '2026-04-30'. Empty to clear." },
          opu:         { type: "string", description: "Operating unit value from the catalogue. Empty to clear." },
          category:    { type: "string", description: "Metric category from the catalogue. Empty to clear." },
          site:        { type: "string", description: "Site value from the entity catalogue. Empty to clear." },
          owningGroup: { type: "string", description: "Owning group value from the entity catalogue. Empty to clear." },
        },
      },
      handler: async ({ period, opu, category, site, owningGroup }, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        setFilters({
          period:      typeof period      === "string" ? (period      || undefined) : undefined,
          opu:         typeof opu         === "string" ? (opu         || undefined) : undefined,
          category:    typeof category    === "string" ? (category    || undefined) : undefined,
          site:        typeof site        === "string" ? (site        || undefined) : undefined,
          owningGroup: typeof owningGroup === "string" ? (owningGroup || undefined) : undefined,
        });
        return { ok: true };
      },
    },

    new_dashboard: {
      description: "Create a brand-new empty dashboard and switch to it. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        required: ["title"],
        properties: {
          title:    { type: "string" },
          subtitle: { type: "string" },
        },
      },
      handler: async ({ title, subtitle }, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const d = newDashboard(String(title ?? "Untitled"), typeof subtitle === "string" ? subtitle : undefined);
        return { ok: true, id: d.id };
      },
    },

    switch_dashboard: {
      description:
        "Switch the active Dashboard mode by id or by title (case-insensitive substring match). Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        properties: {
          id:    { type: "string" },
          title: { type: "string" },
        },
      },
      handler: async ({ id, title }, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const s = getSandbox();
        let targetId: string | undefined = typeof id === "string" ? id : undefined;
        if (!targetId && typeof title === "string") {
          const t = title.toLowerCase();
          targetId = s.order.find((dId) => s.dashboards[dId]?.title.toLowerCase().includes(t));
        }
        if (!targetId || !s.dashboards[targetId]) return { ok: false, error: "dashboard not found" };
        setActiveDashboard(targetId);
        return { ok: true, id: targetId };
      },
    },

    rename_dashboard: {
      description: "Rename a dashboard by id (defaults to the active one). Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        required: ["title"],
        properties: {
          id:       { type: "string" },
          title:    { type: "string" },
          subtitle: { type: "string" },
        },
      },
      handler: async ({ id, title, subtitle }, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const dashId = (typeof id === "string" && id) || getSandbox().activeId;
        renameDashboard(dashId, String(title), typeof subtitle === "string" ? subtitle : undefined);
        return { ok: true, id: dashId };
      },
    },

    duplicate_dashboard: {
      description: "Duplicate a dashboard by id (defaults to the active one) and switch to the copy. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        properties: { id: { type: "string" } },
      },
      handler: async ({ id }, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const dashId = (typeof id === "string" && id) || getSandbox().activeId;
        const copy = duplicateDashboard(dashId);
        return { ok: !!copy, id: copy?.id };
      },
    },

    delete_dashboard: {
      description: "Delete a dashboard by id (defaults to the active one). If it was the last one, a fresh empty dashboard is created. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        properties: { id: { type: "string" } },
      },
      handler: async ({ id }, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        const dashId = (typeof id === "string" && id) || getSandbox().activeId;
        deleteDashboard(dashId);
        return { ok: true };
      },
    },

    promote_canvas_to_dashboard: {
      description:
        "Promote the current Studio canvas visual sections into the active Dashboard mode as live widgets. Use only when the user says migrate, add to dashboard, move to dashboard, commit, or make this reusable. This persists semantic dashboard bindings, not rendered data. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        properties: {
          mode: {
            type: "string",
            enum: ["append", "replace"],
            description: "append adds widgets to the current dashboard; replace makes the active dashboard from the promoted canvas. Defaults to append.",
          },
          title: { type: "string", description: "Optional dashboard title when mode=replace." },
          autoArrange: { type: "boolean", description: "Defaults true. Keeps promoted widgets collision-free." },
        },
      },
      handler: async (args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        return promoteCanvasSections(args);
      },
    },

    promote_canvas_section_to_dashboard: {
      description:
        "Promote one matching Studio canvas section into the active Dashboard mode as a live widget. Target by section title, section kind, metric name, or table name. Use when the user says add this graph/table/chart to dashboard. Only works when the user is already in Dashboard mode.",
      parameters: {
        type: "object",
        properties: {
          sectionTitle: { type: "string", description: "Case-insensitive section title substring." },
          sectionKind: {
            type: "string",
            enum: ["posture", "kpi", "gauge", "trend", "forecast", "multiTrend", "sparkline", "compare", "heatmap", "metrics", "entities", "dbxChart", "dbxTable", "bridgeChart", "bridgeTable", "bridgeCard", "note"],
          },
          metricName: { type: "string", description: "Metric name to match inside the section." },
          table: { type: "string", description: "Table name to match inside the section." },
          mode: { type: "string", enum: ["append", "replace"], description: "Defaults to append." },
          title: { type: "string", description: "Optional dashboard title when mode=replace." },
          autoArrange: { type: "boolean", description: "Defaults true." },
        },
      },
      handler: async (args, ctx) => {
        const guard = requireSandboxRoute(ctx);
        if (guard) return guard;
        return promoteCanvasSections(args);
      },
    },

    summarize_dashboard: {
      description:
        "Create or append a Studio canvas narrative summary of the active Dashboard mode using dashboard metadata, widget bindings, filters, and layout. Use when the user asks the canvas to summarize or explain the dashboard.",
      parameters: {
        type: "object",
        properties: {
          title: { type: "string", description: "Optional heading for the canvas summary." },
          focus: { type: "string", description: "Optional focus, e.g. executive summary, data quality, gaps, next actions." },
        },
      },
      handler: async ({ title, focus }) => {
        const context = getDashboardContext();
        const heading = typeof title === "string" && title.trim() ? title.trim() : "Dashboard summary";
        const markdown = dashboardSummaryMarkdown(context, typeof focus === "string" ? focus : undefined);
        const rendered = await appendSectionsToCurrentCanvas(
          [{ kind: "note", title: heading, markdown }],
          context.activeDashboard?.title ? `${context.activeDashboard.title} readout` : "Dashboard readout",
        );
        return { ok: true, canvasId: rendered.id, dashboardContext: context, studioContext: getStudioContext() };
      },
    },

    summarize_widget: {
      description:
        "Create or append a Studio canvas narrative summary of one Dashboard mode widget using its metadata, binding, filters, and layout. Use when the user asks to summarize this graph/table/widget.",
      parameters: {
        type: "object",
        properties: {
          id: { type: "string" },
          title: { type: "string", description: "Case-insensitive widget title substring." },
          kind: { type: "string", enum: WIDGET_KINDS },
          selected: { type: "boolean", description: "Use true for the selected dashboard widget." },
          noteTitle: { type: "string", description: "Optional heading for the canvas note." },
        },
      },
      handler: async (args) => {
        const target = resolveWidgetTarget(args);
        if (!target) return { ok: false, error: "widget not found" };
        const heading = typeof args.noteTitle === "string" && args.noteTitle.trim()
          ? args.noteTitle.trim()
          : `${target.title ?? target.kind} summary`;
        const rendered = await appendSectionsToCurrentCanvas(
          [{ kind: "note", title: heading, markdown: widgetSummaryMarkdown(target) }],
          "Widget readout",
        );
        return { ok: true, widgetId: target.id, canvasId: rendered.id, dashboardContext: getDashboardContext(), studioContext: getStudioContext() };
      },
    },

    update_canvas: {
      description:
        "Replace the canvas pane with typed section specs and/or a backend-rendered widget tree. Text ChatKit usually supplies both `sections` and pre-rendered `widget`; Realtime voice can supply only `sections`, which this handler saves and renders through the backend. Use section kind `posture` for KPI posture summaries, `multiTrend` for a combined multi-line metric trend chart, and `dbxChart`/`dbxTable` for Databricks/EDB data (line/bar/pie over an approved table, or a raw table view).",
      parameters: {
        type: "object",
        properties: {
          title:  { type: "string", description: "Optional canvas title shown in the header." },
          target: {
            type: "string",
            enum: ["auto", "new", "current"],
            description: "Use current for follow-up edits to the open canvas, new for a separate canvas, auto to infer from title/sections.",
          },
          sections: {
            type: "array",
            description: "Typed canvas section specs: note, posture, kpi, gauge, trend, forecast, multiTrend, sparkline, compare, heatmap, metrics, entities, dbxChart, dbxTable, bridgeChart, bridgeTable, bridgeCard. Bridge kinds render ingested Source Bridge (e.g. PO adherence) data live: {kind, title?, schema_name, table, chartType?, groupBy, valueExpr} for bridgeChart, {kind, schema_name, table, columns} or {kind, schema_name, table, groupByColumns, valueExprs} for bridgeTable, {kind, schema_name, table, valueExpr, valueLabel?} for bridgeCard. Bridge kinds also accept row scoping (never put date/column comparisons inside FILTER): dateColumn + dateStart/dateEnd (ISO) for windows, and equals=[{column, value, via?: {schema, table, key, target}, op?: 'null'|'notnull'}] for dimension filters like brand. For PO-adherence lateness/on-time content, pass pack (+ optional basis, tolerance, filters using the equals shape) instead of a raw binding — client-verified logic: {kind: 'bridgeChart', pack: 'md_days_late_chart', groupBy: 'batch_num'}, {kind: 'bridgeCard', pack: 'md_avg_days_late_card'}, {kind: 'bridgeTable', pack: 'md_delivery_detail'}, on-time packs md_on_time_pct_card / md_on_time_trend (groupBy 'bucket') / md_on_time_by_plant / md_on_time_by_brand (groupBy 'label'), QA-release packs ud_days_late_chart / ud_avg_days_late_card / ud_release_detail. NEVER hand-compose days-late aggregates.",
            items: { type: "object" },
          },
          replaceNotes: {
            type: "boolean",
            description: "When editing the current canvas, replace existing narrative note sections before merging incoming sections. Use for verbosity/detail rewrites.",
          },
          widget: { type: "object", description: "Pre-rendered widget tree (typically a Card with children)." },
          thread_id: { type: "string", description: "Optional ChatKit thread id for provenance." },
        },
      },
      handler: async (args) => {
        const title = typeof args.title === "string" ? args.title : undefined;
        const sections = asSections(args.sections);
        const widget = (args.widget && typeof args.widget === "object")
          ? (args.widget as import("@/components/WidgetRenderer").WidgetNode)
          : null;
        const threadId = typeof args.thread_id === "string" ? args.thread_id : undefined;
        const current = getStudio();
        const target = resolveCanvasTarget(args, current, title, sections);
        const existingCanvasId = target === "current" ? current.canvasId : null;
        const replaceNotes = args.replaceNotes === true || args.replace_notes === true;

        if (widget && sections.length === 0) {
          updateCanvas({
            title: title ?? (target === "current" ? current.title : null),
            widget,
            canvasId: existingCanvasId,
          });
          const emptySections = findEmptySectionTitles(widget);
          return {
            ok: true,
            emptySections,
            hasEmptySections: emptySections.length > 0,
          };
        }

        if (sections.length > 0) {
          try {
            const existingSections = existingCanvasId
              ? (await renderSavedCanvas(existingCanvasId)).sections
              : [];
            const mergeBase = replaceNotes
              ? existingSections.filter((section) => section.kind !== "note")
              : existingSections;
            const saved = existingCanvasId
              ? await updateSavedCanvas(existingCanvasId, {
                  title: title ?? current.title,
                  sections: mergeCanvasSections(mergeBase, sections),
                })
              : await createSavedCanvas({ title, sections, thread_id: threadId });
            notifySavedCanvasesChanged();
            const rendered = await renderSavedCanvas(saved.id);
            updateCanvas({ title: rendered.title, widget: rendered.widget, canvasId: rendered.id, reportParams: rendered.report_params });
            const emptySections = findEmptySectionTitles(rendered.widget);
            return {
              ok: true,
              canvasId: rendered.id,
              target,
              renderedFromSavedSections: true,
              emptySections,
              hasEmptySections: emptySections.length > 0,
              warning: emptySections.length > 0
                ? `${emptySections.length} section(s) had no matching data: ${emptySections.join(", ")}. Do not tell the user this succeeded — call discover_metrics (for metric sections) or query_dbx_data (for Databricks sections) to find a scope that has data, then retry, or say plainly that this combination has no data.`
                : undefined,
            };
          } catch (error) {
            if (widget) return { ok: true, autosave: false, error: String(error) };
            return { ok: false, reason: "render_failed", error: String(error) };
          }
        }

        if (!widget) return { ok: false, reason: "missing_widget_or_sections" };
        return { ok: true };
      },
    },

    edit_canvas_widgets: {
      description: "Add, update, resize, move or remove individual widgets in the active Spaces playground. Inspect canvas first for stable widget ids. Other widgets are preserved.",
      parameters: {
        type: "object", required: ["canvas_id", "operations"], properties: {
          canvas_id: { type: "string" },
          operations: { type: "array", items: { type: "object", required: ["action"], properties: {
            action: { type: "string", enum: ["add", "update", "remove"] }, id: { type: "string" },
            section: { type: "object", description: "Query-backed section. Update merges top-level fields; include the full query when changing it." },
            layout: { type: "object", properties: { x: { type: "number" }, y: { type: "number" }, w: { type: "number" }, h: { type: "number" } }, description: "12-column grid. Width 3–12, height 3–16. Other widgets retain their positions." },
          } } },
        },
      },
      handler: async (args, ctx) => {
        const workspace = getCanvasWorkspace(appRoute(ctx.currentPath ?? ""));
        if (!workspace || workspace.canvasId !== args.canvas_id) {
          if (routePath(ctx) === "/qc/spaces" && typeof args.canvas_id === "string" && args.canvas_id) {
            throw new CanvasTargetError({
              ok: false, reason: workspace ? "canvas_changed" : "canvas_not_open", canvasId: args.canvas_id,
              activeCanvasId: workspace?.canvasId ?? null,
              openUrl: `/qc/spaces?canvas=${encodeURIComponent(args.canvas_id)}`,
              error: workspace
                ? "The active canvas changed after inspection. No widgets were changed. Use Open in Canvas to return to the requested canvas before retrying."
                : "The requested canvas is not open for editing. No widgets were changed. Use Open in Canvas before retrying.",
            });
          }
          throw new Error("Open the requested Spaces playground before editing its widgets.");
        }
        const saved = await workspace.edit(args.operations as WidgetEdit[]);
        return { ok: true, canvasId: saved.id, ...workspace.inspect() };
      },
    },

    inspect_canvas: {
      description:
        "Inspect the currently open Studio canvas. Use when the user says 'this canvas', 'add details here', or asks for follow-up edits to existing canvas content.",
      parameters: { type: "object", properties: {} },
      handler: async (_args, ctx) => {
        const workspace = getCanvasWorkspace(appRoute(ctx.currentPath ?? ""));
        if (workspace) return { ok: true, canvas: { canvasId: workspace.canvasId, domain: workspace.domain, editable: true, ...workspace.inspect() } };
        const studio = getStudio();
        return {
          ok: true,
          canvas: {
            open: studio.open,
            title: studio.title,
            canvasId: studio.canvasId,
            verbosity: studio.verbosity,
            rev: studio.rev,
            summary: summarizeWidgetNode(studio.widget),
          },
        };
      },
    },

    add_canvas_details: {
      description:
        "Append narrative text details to the current Studio canvas without replacing existing charts. Use for 'add more details/text/context to this canvas'.",
      parameters: {
        type: "object",
        properties: {
          title: { type: "string", description: "Optional heading for the added detail section." },
          markdown: { type: "string", description: "Narrative markdown to append. If omitted, a concise contextual note is generated from the current canvas title." },
        },
      },
      handler: async ({ title, markdown }) => {
        const current = getStudio();
        const heading = typeof title === "string" && title.trim() ? title.trim() : "Additional context";
        const text = typeof markdown === "string" && markdown.trim()
          ? markdown.trim()
          : defaultCanvasDetailMarkdown(current.title);
        const sections: CanvasSection[] = [
          { kind: "note", title: heading, markdown: text },
        ];
        try {
          let canvasId = current.canvasId;
          if (canvasId) {
            await updateSavedCanvas(canvasId, { append_sections: sections });
          } else {
            const saved = await createSavedCanvas({
              title: current.title ?? "Canvas details",
              sections,
            });
            canvasId = saved.id;
          }
          notifySavedCanvasesChanged();
          const rendered = await renderSavedCanvas(canvasId);
          updateCanvas({ title: rendered.title, widget: rendered.widget, canvasId: rendered.id, reportParams: rendered.report_params });
          return { ok: true, canvasId: rendered.id };
        } catch (error) {
          return { ok: false, error: String(error) };
        }
      },
    },

    append_canvas: {
      description:
        "Append more section specs and/or pre-rendered children to the existing canvas. Text ChatKit usually supplies both `sections` and `widget`; Realtime voice can supply only `sections`.",
      parameters: {
        type: "object",
        properties: {
          sections: {
            type: "array",
            description: "Typed canvas section specs to append.",
            items: { type: "object" },
          },
          widget: { type: "object", description: "Pre-rendered widget tree whose children get appended." },
        },
      },
      handler: async (args) => {
        const sections = asSections(args.sections);
        const nextWidget = (args.widget && typeof args.widget === "object")
          ? (args.widget as import("@/components/WidgetRenderer").WidgetNode)
          : null;
        const current = getStudio();

        if (nextWidget) {
          appendCanvas(nextWidget);
        }

        if (sections.length > 0) {
          try {
            let canvasId = current.canvasId;
            if (canvasId) {
              await updateSavedCanvas(canvasId, { append_sections: sections });
            } else {
              const saved = await createSavedCanvas({
                title: current.title,
                sections,
              });
              canvasId = saved.id;
            }
            notifySavedCanvasesChanged();

            if (nextWidget) {
              setCanvasId(canvasId);
              const emptySections = findEmptySectionTitles(nextWidget);
              return { ok: true, canvasId, emptySections, hasEmptySections: emptySections.length > 0 };
            }
            const rendered = await renderSavedCanvas(canvasId);
            updateCanvas({ title: rendered.title, widget: rendered.widget, canvasId: rendered.id, reportParams: rendered.report_params });
            const emptySections = findEmptySectionTitles(rendered.widget);
            return {
              ok: true,
              canvasId: rendered.id,
              emptySections,
              hasEmptySections: emptySections.length > 0,
              warning: emptySections.length > 0
                ? `${emptySections.length} section(s) had no matching data: ${emptySections.join(", ")}. Do not tell the user this succeeded — call discover_metrics (for metric sections) or query_dbx_data (for Databricks sections) to find a scope that has data, then retry, or say plainly that this combination has no data.`
                : undefined,
            };
          } catch (error) {
            if (nextWidget) return { ok: true, autosave: false, error: String(error) };
            return { ok: false, reason: "render_failed", error: String(error) };
          }
        }

        if (!nextWidget) return { ok: false, reason: "missing_widget_or_sections" };
        const emptySections = findEmptySectionTitles(nextWidget);
        return { ok: true, emptySections, hasEmptySections: emptySections.length > 0 };
      },
    },
  };
}

function asSections(value: unknown): CanvasSection[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is CanvasSection => !!item && typeof item === "object" && !Array.isArray(item));
}

function mergeCanvasSections(existing: CanvasSection[], incoming: CanvasSection[]): CanvasSection[] {
  if (existing.length === 0) return incoming;
  if (incoming.length === 0) return existing;
  const next = [...existing];
  for (const section of incoming) {
    const idx = findReplaceableSectionIndex(next, section);
    if (idx >= 0) next[idx] = section;
    else next.push(section);
  }
  return next;
}

function findReplaceableSectionIndex(existing: CanvasSection[], incoming: CanvasSection): number {
  const incomingKind = typeof incoming.kind === "string" ? incoming.kind : "";
  if (!incomingKind || incomingKind === "note") return -1;
  const incomingMetric = sectionMetricKey(incoming);
  const incomingTitle = typeof incoming.title === "string" ? normalizeKey(incoming.title) : "";

  for (let i = existing.length - 1; i >= 0; i--) {
    const current = existing[i];
    const currentKind = typeof current.kind === "string" ? current.kind : "";
    if (currentKind !== incomingKind) continue;
    const currentMetric = sectionMetricKey(current);
    if (incomingMetric && currentMetric && incomingMetric === currentMetric) return i;
    const currentTitle = typeof current.title === "string" ? normalizeKey(current.title) : "";
    if (!incomingMetric && incomingTitle && currentTitle && incomingTitle === currentTitle) return i;
    if (incomingKind === "posture") return i;
  }
  return -1;
}

function sectionMetricKey(section: CanvasSection): string {
  const kind = typeof section.kind === "string" ? section.kind : "";
  if (typeof section.metricName === "string" && section.metricName.trim()) {
    return [kind, section.metricName, section.opu, section.site, section.rangeCd]
      .map((value) => typeof value === "string" ? normalizeKey(value) : "")
      .join("|");
  }
  if (Array.isArray(section.metricNames)) {
    const names = section.metricNames
      .filter((value): value is string => typeof value === "string")
      .map(normalizeKey)
      .sort()
      .join(",");
    if (names) {
      return [kind, names, section.opu, section.site, section.rangeCd]
        .map((value) => typeof value === "string" ? normalizeKey(value) : "")
        .join("|");
    }
  }
  if (typeof section.table === "string" && section.table.trim()) {
    const parts = [kind, section.table, section.xColumn, section.yColumn, section.chartType];
    return parts.map((value) => typeof value === "string" ? normalizeKey(value) : "").join("|");
  }
  return "";
}

function normalizeKey(value: string): string {
  return value.trim().toLowerCase().replace(/\s+/g, " ");
}

function resolveCanvasTarget(
  args: Record<string, unknown>,
  current: ReturnType<typeof getStudio>,
  title: string | undefined,
  sections: CanvasSection[],
): "new" | "current" {
  const explicit = typeof args.target === "string"
    ? args.target
    : typeof args.canvas_target === "string"
    ? args.canvas_target
    : "auto";
  if (explicit === "new") return "new";
  if (explicit === "current" && current.open && current.canvasId) return "current";
  if (!current.open || !current.canvasId || !current.widget) return "new";
  return isLikelyCanvasContinuation(current.title, title, sections) ? "current" : "new";
}

function isLikelyCanvasContinuation(
  currentTitle: string | null,
  nextTitle: string | undefined,
  sections: CanvasSection[],
): boolean {
  if (!nextTitle?.trim()) return true;
  const currentTokens = contentTokens(currentTitle ?? "");
  const nextTokens = contentTokens(nextTitle);
  if (currentTokens.some((token) => nextTokens.includes(token))) return true;
  const noteText = sections
    .map((section) => typeof section.markdown === "string" ? section.markdown : "")
    .join(" ")
    .toLowerCase();
  if (/\b(this|same|current|existing|additional|more|detail|details|expanded|refined|updated)\b/.test(noteText)) {
    return true;
  }
  return false;
}

function contentTokens(value: string): string[] {
  const generic = new Set([
    "analysis", "canvas", "chart", "compare", "comparison", "dashboard", "kpi", "latest",
    "metric", "metrics", "overview", "readout", "report", "summary", "trend", "view",
  ]);
  return (value.toLowerCase().match(/[a-z0-9%]+/g) ?? [])
    .filter((token) => token.length > 2 && !generic.has(token));
}

function resolveWidgetTarget(args: Record<string, unknown>): Widget | null {
  const s = getSandbox();
  const dashboard = s.dashboards[s.activeId];
  const widgets = dashboard?.widgets ?? [];
  const id = typeof args.id === "string" ? args.id : undefined;
  if (id) return widgets.find((w) => w.id === id) ?? null;
  if (args.selected === true) {
    const selected = getSelected();
    if (selected) return widgets.find((w) => w.id === selected) ?? null;
  }
  const title = typeof args.title === "string" ? args.title.trim().toLowerCase() : "";
  if (title) {
    const byTitle = widgets.find((w) => (w.title ?? "").toLowerCase().includes(title));
    if (byTitle) return byTitle;
  }
  const kind = typeof args.kind === "string" ? args.kind : "";
  if (kind) return widgets.find((w) => w.kind === kind) ?? null;
  const selected = getSelected();
  if (selected) return widgets.find((w) => w.id === selected) ?? null;
  return widgets[0] ?? null;
}

function routePath(ctx?: AgentToolContext): string {
  return appRoute(ctx?.currentPath || (typeof window !== "undefined" ? window.location.pathname : ""));
}

function isSandboxRoute(ctx?: AgentToolContext): boolean {
  const path = routePath(ctx);
  return path === "/spaces" || path.startsWith("/spaces/") || path === "/dashboard" || path.startsWith("/dashboard/") || path === "/sandbox" || path.startsWith("/sandbox/");
}

function isHomeRoute(ctx?: AgentToolContext): boolean {
  return routePath(ctx) === "/";
}

function isAdherenceRoute(ctx?: AgentToolContext): boolean {
  const path = routePath(ctx);
  return path === "/adherence" || path.startsWith("/adherence/");
}

function isRietiPisaRoute(ctx?: AgentToolContext): boolean {
  const path = routePath(ctx);
  return path === "/rieti-pisa" || path.startsWith("/rieti-pisa/");
}

function dashboardTitle(args: Record<string, unknown>): string {
  return typeof args.title === "string" && args.title.trim() ? args.title.trim() : "Dashboard from chat";
}

function sectionsToWidgets(sections: CanvasSection[]): WidgetInput[] {
  const visualWidgets = sections
    .filter((section) => section.kind !== "note")
    .flatMap(sectionToWidget);
  if (visualWidgets.length > 0) return visualWidgets;
  return sections.flatMap(sectionToWidget);
}

function sectionToWidget(section: CanvasSection): WidgetInput[] {
  const kind = typeof section.kind === "string" ? section.kind : "";
  const title = typeof section.title === "string" ? section.title : undefined;
  const metricName = typeof section.metricName === "string" ? section.metricName : undefined;
  const opu = typeof section.opu === "string" ? section.opu : undefined;
  const site = typeof section.site === "string" ? section.site : undefined;
  const period = typeof section.period === "string" ? section.period : undefined;
  const category = typeof section.category === "string" ? section.category : undefined;
  const brand = typeof section.brand === "string" ? section.brand : undefined;
  const limit = typeof section.limit === "number" ? section.limit : undefined;
  const table = typeof section.table === "string" ? section.table : undefined;
  const dbxFilters = Array.isArray(section.filters)
    ? (section.filters as { column: string; operator: string; value: string }[])
    : undefined;
  const order = typeof section.order === "string" ? section.order : undefined;

  if (kind === "note") {
    const markdown = typeof section.markdown === "string" ? section.markdown : "";
    return markdown ? [{ kind: "note", title, markdown: compactMarkdown(markdown), pos: { x: 0, w: 12, h: 1 } }] : [];
  }
  if ((kind === "kpi" || kind === "gauge" || kind === "trend" || kind === "sparkline") && metricName) {
    if (kind === "trend") {
      const variant = section.variant === "line" ? "line" : "area";
      return [{ kind, title, metricName, opu, site, variant, pos: { w: 7, h: 3 } }];
    }
    if (kind === "sparkline") return [{ kind, title, metricName, opu, site }];
    return [{ kind, title, metricName, opu, site, period }];
  }
  if (kind === "forecast" && metricName) {
    const horizon = typeof section.horizon === "number" ? section.horizon : undefined;
    return [{ kind: "forecast", title, metricName, opu, site, horizon, pos: { w: 7, h: 3 } }];
  }
  if (kind === "compare") {
    const metricNames = Array.isArray(section.metricNames)
      ? section.metricNames.filter((v): v is string => typeof v === "string").slice(0, 4)
      : [];
    if (metricNames.length >= 2) return [{ kind: "compare", title, metricNames, opu, period }];
    return [];
  }
  if (kind === "multiTrend") {
    const metricNames = Array.isArray(section.metricNames)
      ? section.metricNames.filter((v): v is string => typeof v === "string").slice(0, 5)
      : [];
    if (metricNames.length >= 2) {
      return [{
        kind: "multiTrend",
        title,
        metricNames,
        opu,
        site,
        normalize: section.normalize !== false,
        pos: { w: 9, h: 4 },
      }];
    }
    return [];
  }
  if (kind === "heatmap") {
    const rowKind = section.rowKind === "kpi_category" || section.rowKind === "opu_desc" ? section.rowKind : "metric_nm";
    const rangeCd = typeof section.rangeCd === "string" ? section.rangeCd : undefined;
    return [{
      kind: "heatmap",
      title,
      rowKind,
      metricName,
      opu,
      site,
      brand,
      category,
      rangeCd,
      pos: { w: 8, h: 4 },
    }];
  }
  if (kind === "metrics") {
    return [{ kind: "table", title: title ?? "Metrics table", tableKind: "metrics", metricName, opu, brand, category, limit, pos: { w: 8, h: 3 } }];
  }
  if (kind === "entities") {
    const entityKind = typeof section.entityKind === "string" ? section.entityKind : "metric";
    return [{ kind: "table", title: title ?? `${entityKind} table`, tableKind: "entities", entityKind: entityKind as any, limit, pos: { w: 8, h: 3 } }];
  }
  if (kind === "dbxChart" && table && typeof section.xColumn === "string" && typeof section.yColumn === "string") {
    const chartType = section.chartType === "bar" || section.chartType === "pie" ? section.chartType : "line";
    const seriesColumn = typeof section.seriesColumn === "string" ? section.seriesColumn : undefined;
    return [{
      kind: "dbxChart", title, table, filters: dbxFilters, order, limit,
      chartType, xColumn: section.xColumn, yColumn: section.yColumn, seriesColumn,
      pos: { w: 7, h: 3 },
    }];
  }
  if (kind === "dbxTable" && table) {
    const columns = Array.isArray(section.columns)
      ? section.columns.filter((v): v is string => typeof v === "string")
      : undefined;
    return [{ kind: "dbxTable", title, table, filters: dbxFilters, columns, order, limit, pos: { w: 8, h: 3 } }];
  }
  // Source Bridge sections (ingested datasets, e.g. PO adherence) — the same
  // live binding the canvas rendered becomes a live dashboard widget. Without
  // these cases a bridge-heavy canvas "promoted" only its note, and the agent
  // announced a migration the user couldn't see (a real voice-mode bug).
  const schemaName = typeof section.schema_name === "string" ? section.schema_name : undefined;
  const valueExpr = typeof section.valueExpr === "string" ? section.valueExpr : undefined;
  // Curated pack sections carry the binding server-side; default the
  // schema/table context so they stay pinnable without a raw binding.
  const pack = typeof section.pack === "string" ? section.pack : undefined;
  const packSchema = schemaName ?? (pack ? "po_adh" : undefined);
  const packTable = table ?? (pack ? "txn_event_dtl_glbl" : undefined);
  if (kind === "bridgeChart" && packSchema && packTable && (valueExpr || pack)) {
    const chartType = typeof section.chartType === "string" ? section.chartType : "column";
    return [{
      kind: "bridgeChart", title, schema_name: packSchema, table: packTable, pack,
      chartType: chartType as Extract<WidgetInput, { kind: "bridgeChart" }>["chartType"],
      groupBy: typeof section.groupBy === "string" ? section.groupBy : undefined,
      groupByLabel: typeof section.groupByLabel === "string" ? section.groupByLabel : undefined,
      valueExpr: valueExpr ?? "",
      valueLabel: typeof section.valueLabel === "string" ? section.valueLabel : undefined,
      dateFilterColumn: typeof section.dateColumn === "string" ? section.dateColumn : undefined,
      order, limit, pos: { w: 7, h: 4 },
    }];
  }
  if (kind === "bridgeTable" && packSchema && packTable) {
    const columns = Array.isArray(section.columns)
      ? section.columns.filter((v): v is string => typeof v === "string")
      : [];
    const groupByColumns = Array.isArray(section.groupByColumns)
      ? section.groupByColumns.filter((v): v is string => typeof v === "string")
      : undefined;
    const valueExprs = Array.isArray(section.valueExprs)
      ? (section.valueExprs as { alias: string; expr: string }[]).filter(
          (v) => v && typeof v.alias === "string" && typeof v.expr === "string",
        )
      : undefined;
    const effectiveColumns = columns.length > 0
      ? columns
      : [...(groupByColumns ?? []), ...(valueExprs ?? []).map((v) => v.alias)];
    if (effectiveColumns.length === 0 && !pack) return [];
    return [{
      kind: "bridgeTable", title, schema_name: packSchema, table: packTable, pack,
      columns: effectiveColumns, groupByColumns, valueExprs,
      dateFilterColumn: typeof section.dateColumn === "string" ? section.dateColumn : undefined,
      order, limit, pos: { w: 8, h: 4 },
    }];
  }
  if (kind === "bridgeCard" && packSchema && packTable && (valueExpr || pack)) {
    return [{
      kind: "bridgeCard", title, schema_name: packSchema, table: packTable, pack,
      valueExpr,
      valueLabel: typeof section.valueLabel === "string" ? section.valueLabel : undefined,
      dateFilterColumn: typeof section.dateColumn === "string" ? section.dateColumn : undefined,
      pos: { w: 3, h: 2 },
    }];
  }
  return [];
}

function compactMarkdown(markdown: string): string {
  return markdown.replace(/\s+/g, " ").trim().slice(0, 220);
}

function firstNoteText(sections: CanvasSection[]): string | undefined {
  const note = sections.find((section) => section.kind === "note" && typeof section.markdown === "string");
  return note && typeof note.markdown === "string" ? compactMarkdown(note.markdown) : undefined;
}

function summarizeWidgetNode(node: unknown): Record<string, unknown> {
  const counts: Record<string, number> = {};
  const titles: string[] = [];
  const visit = (value: unknown) => {
    if (!value || typeof value !== "object") return;
    const item = value as { type?: unknown; value?: unknown; children?: unknown };
    if (typeof item.type === "string") counts[item.type] = (counts[item.type] ?? 0) + 1;
    if (item.type === "Title" && typeof item.value === "string") titles.push(item.value);
    if (Array.isArray(item.children)) item.children.forEach(visit);
  };
  visit(node);
  return {
    nodeTypes: counts,
    titles: titles.slice(0, 8),
  };
}

/** Matches chat_backend/canvas_builder.py's `_no_data_card` marker text. */
const NO_DATA_MARKER = "No matching data";

/**
 * Find section titles that rendered as a "no data" card instead of real
 * content. `update_canvas`/`append_canvas` return this so the agent can't
 * silently tell the user a canvas is ready when a section actually came back
 * empty — without this, the only signal was the visual card itself, which a
 * fast/low-effort turn (especially voice) has no way to notice on its own.
 */
function findEmptySectionTitles(node: unknown): string[] {
  const titles: string[] = [];
  const visit = (value: unknown) => {
    if (!value || typeof value !== "object") return;
    const item = value as { type?: unknown; value?: unknown; children?: unknown };
    if (item.type === "Card" && Array.isArray(item.children)) {
      const titleNode = item.children.find(
        (c): c is { type: string; value: unknown } => !!c && typeof c === "object" && (c as any).type === "Title",
      );
      const hasNoDataText = item.children.some(
        (c) => !!c && typeof c === "object" && (c as any).type === "Text"
          && typeof (c as any).value === "string" && (c as any).value.includes(NO_DATA_MARKER),
      );
      if (hasNoDataText) {
        titles.push(typeof titleNode?.value === "string" ? titleNode.value : "(untitled section)");
      }
    }
    if (Array.isArray(item.children)) item.children.forEach(visit);
  };
  visit(node);
  return titles;
}

function getStudioContext(): Record<string, unknown> {
  const studio = getStudio();
  return {
    open: studio.open,
    title: studio.title,
    canvasId: studio.canvasId,
    rev: studio.rev,
    summary: summarizeWidgetNode(studio.widget),
  };
}

function defaultCanvasDetailMarkdown(title: string | null): string {
  const subject = title?.trim() || "this canvas";
  return [
    `### What this view is showing`,
    `This section adds operating context for **${subject}**. Read the trend together with the latest value, target line, and any companion comparison/table sections rather than treating a single point as the full story.`,
    ``,
    `### What to watch`,
    `- Check whether spikes are isolated to one period or sustained across adjacent periods.`,
    `- Compare the latest actual against target and against the prior visible period before calling it a true shift.`,
    `- If the slice is broad, narrow by OPU, site, brand, or range code to separate portfolio mix from operational movement.`,
  ].join("\n");
}

async function appendSectionsToCurrentCanvas(
  sections: CanvasSection[],
  fallbackTitle: string,
) {
  const current = getStudio();
  let canvasId = current.canvasId;
  if (canvasId) {
    await updateSavedCanvas(canvasId, { append_sections: sections });
  } else {
    const saved = await createSavedCanvas({
      title: current.title ?? fallbackTitle,
      sections,
    });
    canvasId = saved.id;
  }
  notifySavedCanvasesChanged();
  const rendered = await renderSavedCanvas(canvasId);
  updateCanvas({ title: rendered.title, widget: rendered.widget, canvasId: rendered.id, reportParams: rendered.report_params });
  return rendered;
}

/** Canvas kinds backed by a domain's DatasetProvider. They have no live
 * dashboard-widget equivalent yet, so pinning captures the rendered tree as a
 * staticSnapshot: it shows exactly what the canvas showed, but does not
 * re-query. Replace with real live kinds when those exist. */
const DOMAIN_SECTION_KINDS = new Set(["dataChart", "dataTable", "dataCard"]);

function isDomainSection(section: CanvasSection): boolean {
  return typeof section.kind === "string" && DOMAIN_SECTION_KINDS.has(section.kind);
}

async function domainSectionToSnapshot(
  section: CanvasSection,
  index: number,
): Promise<WidgetInput[]> {
  try {
    const { widgetTree } = await renderCanvasSection(section as Record<string, unknown>);
    if (!widgetTree) return [];
    const title = typeof section.title === "string" && section.title.trim()
      ? section.title
      : `Section ${index + 1}`;
    return [{ kind: "staticSnapshot", title, widgetTree: widgetTree as WidgetNode }];
  } catch {
    // Pinning must never throw at the user; the popover reports it as skipped.
    return [];
  }
}

async function loadCurrentCanvasSections(): Promise<{ title: string; sections: CanvasSection[]; id: string } | null> {
  const studio = getStudio();
  if (!studio.canvasId) return null;
  const rendered = await renderSavedCanvas(studio.canvasId);
  return { id: rendered.id, title: rendered.title, sections: rendered.sections };
}

/** UI surface for the canvas header's "Pin to dashboard" popover — the same
 * engine as the agent's promote_canvas_section_to_dashboard tool, exposed as
 * a direct user affordance. Lists the open canvas's sections with whether
 * each converts to a live dashboard widget. */
export async function listPinnableCanvasSections(): Promise<
  { canvasId: string; canvasTitle: string; sections: Array<{ index: number; kind: string; title: string; pinnable: boolean }> } | null
> {
  const current = await loadCurrentCanvasSections();
  if (!current) return null;
  return {
    canvasId: current.id,
    canvasTitle: current.title,
    sections: current.sections.map((section, index) => ({
      index,
      kind: typeof section.kind === "string" ? section.kind : "unknown",
      title: typeof section.title === "string" && section.title.trim()
        ? section.title
        : `Section ${index + 1}`,
      pinnable: isDomainSection(section) || sectionToWidget(section).length > 0,
    })),
  };
}

/** Pin the given canvas sections (by index; "all" = every pinnable one) onto
 * the active dashboard as live widgets. Returns what was added vs skipped so
 * the popover can report honestly — never claims a section moved when it
 * couldn't convert. */
export async function pinCanvasSectionsToDashboard(
  which: number[] | "all",
): Promise<{ ok: boolean; added: number; skippedKinds: string[]; dashboardTitle: string; error?: string }> {
  const current = await loadCurrentCanvasSections();
  if (!current) {
    return {
      ok: false, added: 0, skippedKinds: [],
      dashboardTitle: getActiveDashboard()?.title ?? "dashboard",
      error: "No saved canvas is open.",
    };
  }
  // Pinning must never drop widgets into another application's dashboard —
  // that is how a leadership canvas ended up appended to an ingested PowerBI
  // adherence report. If the active one does not belong to this app, start a
  // dashboard that does.
  const activeApp = getActiveApp();
  if (!dashboardVisibleInApp(getActiveDashboard(), activeApp)) {
    newDashboard(current.title || "My dashboard", undefined, activeApp);
  }
  const dashboardTitle = getActiveDashboard()?.title ?? "dashboard";
  const picked = which === "all" ? current.sections : which.map((i) => current.sections[i]).filter(Boolean);
  const skippedKinds: string[] = [];
  let added = 0;
  for (const [index, section] of picked.entries()) {
    const widgets = isDomainSection(section)
      ? await domainSectionToSnapshot(section, index)
      : sectionToWidget(section);
    if (widgets.length === 0) {
      skippedKinds.push(typeof section.kind === "string" ? section.kind : "unknown");
      continue;
    }
    widgets.forEach((widget) => addWidget(widget));
    added += widgets.length;
  }
  if (added > 0) autoArrangeDashboard();
  return { ok: added > 0, added, skippedKinds, dashboardTitle };
}

async function promoteCanvasSections(args: Record<string, unknown>): Promise<Record<string, unknown>> {
  const current = await loadCurrentCanvasSections();
  if (!current) {
    return { ok: false, error: "No saved Studio canvas is open to promote." };
  }
  const filtered = filterCanvasSections(current.sections, args);
  const widgets = sectionsToWidgets(filtered);
  // Sections that produced no widget must be reported, not silently dropped —
  // a bridge-heavy canvas once "promoted" only its note and the agent told
  // the user the whole canvas had migrated.
  const skippedSectionKinds = filtered
    .filter((section) => sectionToWidget(section).length === 0)
    .map((section) => (typeof section.kind === "string" ? section.kind : "unknown"));
  if (widgets.length === 0) {
    return { ok: false, error: "No dashboard-compatible canvas sections matched.", skippedSectionKinds, canvasId: current.id };
  }
  const mode = args.mode === "replace" ? "replace" : "append";
  if (mode === "replace") {
    replaceSandbox({
      title: typeof args.title === "string" && args.title.trim() ? args.title.trim() : current.title,
      subtitle: "Promoted from Studio canvas. Widgets refresh from current metric data.",
      widgets,
    });
  } else {
    widgets.forEach((widget) => addWidget(widget));
  }
  if (args.autoArrange !== false) autoArrangeDashboard();
  return {
    ok: true,
    mode,
    promotedWidgetCount: widgets.length,
    ...(skippedSectionKinds.length > 0
      ? {
          skippedSectionKinds,
          warning:
            `${skippedSectionKinds.length} section(s) could not be converted to widgets (${skippedSectionKinds.join(", ")}) — ` +
            "tell the user what migrated and what did not; do not claim the whole canvas moved.",
        }
      : {}),
    canvasId: current.id,
    dashboardContext: getDashboardContext(),
    studioContext: getStudioContext(),
  };
}

function filterCanvasSections(sections: CanvasSection[], args: Record<string, unknown>): CanvasSection[] {
  const title = typeof args.sectionTitle === "string" ? normalizeKey(args.sectionTitle) : "";
  const kind = typeof args.sectionKind === "string" ? args.sectionKind : "";
  const metric = typeof args.metricName === "string" ? normalizeKey(args.metricName) : "";
  const table = typeof args.table === "string" ? normalizeKey(args.table) : "";
  if (!title && !kind && !metric && !table) return sections;
  return sections.filter((section) => {
    if (kind && section.kind !== kind) return false;
    if (title) {
      const sectionTitle = typeof section.title === "string" ? normalizeKey(section.title) : "";
      if (!sectionTitle.includes(title)) return false;
    }
    if (metric) {
      const single = typeof section.metricName === "string" ? normalizeKey(section.metricName) : "";
      const multi = Array.isArray(section.metricNames)
        ? section.metricNames.some((value) => typeof value === "string" && normalizeKey(value).includes(metric))
        : false;
      if (!single.includes(metric) && !multi) return false;
    }
    if (table) {
      const sectionTable = typeof section.table === "string" ? normalizeKey(section.table) : "";
      if (!sectionTable.includes(table)) return false;
    }
    return true;
  });
}

function dashboardSummaryMarkdown(context: ReturnType<typeof getDashboardContext>, focus?: string): string {
  const dashboard = context.activeDashboard;
  if (!dashboard) return "No active dashboard is available to summarize.";
  const TABLE_LIKE_KINDS = new Set(["table", "metrics", "entities", "dbxTable"]);
  const visualWidgets = context.widgets.filter((widget) => widget.kind !== "note" && !TABLE_LIKE_KINDS.has(widget.kind));
  const tableWidgets = context.widgets.filter((widget) => TABLE_LIKE_KINDS.has(widget.kind));
  const selected = context.selectedWidget;
  const widgetLines = context.widgets.slice(0, 10).map((widget) => {
    const binding = widget.dataBinding ? `${widget.dataBinding.type} ${formatParams(widget.dataBinding.params)}` : "no live binding";
    return `- **${widget.title ?? widget.kind}** (${widget.kind}) — ${binding}`;
  });
  return [
    `### Dashboard context`,
    `**${dashboard.title}** has ${context.widgets.length} widget${context.widgets.length === 1 ? "" : "s"}: ${visualWidgets.length} visual and ${tableWidgets.length} table/catalogue-style.`,
    dashboard.subtitle ? `Subtitle: ${dashboard.subtitle}` : "",
    `Active filters: ${formatParams(dashboard.filters) || "none"}.`,
    focus ? `Focus requested: ${focus}.` : "",
    selected ? `Selected widget: **${selected.title ?? selected.kind}** (${selected.kind}).` : "",
    ``,
    `### Live bindings`,
    widgetLines.length ? widgetLines.join("\n") : "- No dashboard widgets yet.",
    ``,
    `### What this means`,
    `This dashboard is a committed live view: each widget stores a semantic query binding and refreshes from current data (metric warehouse or Databricks) when reopened. Use the canvas for narrative readouts and promote only the visuals that should become durable monitoring widgets.`,
  ].filter(Boolean).join("\n");
}

function widgetSummaryMarkdown(widget: Widget): string {
  const lines = [
    `### Widget context`,
    `**${widget.title ?? widget.kind}** is a ${widget.kind} widget at grid position x=${widget.pos.x}, y=${widget.pos.y}, w=${widget.pos.w}, h=${widget.pos.h}.`,
  ];
  if (
    widget.kind !== "note" &&
    widget.kind !== "staticSnapshot" &&
    widget.kind !== "chart" &&
    widget.kind !== "decomp" &&
    widget.kind !== "bridgeChart" &&
    widget.kind !== "bridgeTable" &&
    widget.kind !== "bridgeCard" &&
    widget.kind !== "bridgeMatrix" &&
    widget.dataBinding
  ) {
    lines.push(`Live binding: \`${widget.dataBinding.type}\` with ${formatParams(widget.dataBinding.params) || "no explicit params"}.`);
  }
  if ("metricName" in widget && widget.metricName) lines.push(`Metric: **${widget.metricName}**.`);
  if ("metricNames" in widget && widget.metricNames?.length) lines.push(`Metrics compared: **${widget.metricNames.join("**, **")}**.`);
  if ("opu" in widget && widget.opu) lines.push(`OPU filter: **${widget.opu}**.`);
  if ("site" in widget && widget.site) lines.push(`Site filter: **${widget.site}**.`);
  if ("brand" in widget && widget.brand) lines.push(`Brand filter: **${widget.brand}**.`);
  if ("category" in widget && widget.category) lines.push(`Category filter: **${widget.category}**.`);
  if (widget.kind === "dbxChart" || widget.kind === "dbxTable") {
    lines.push(`Table: **${widget.table}**.`);
    if (widget.filters?.length) {
      lines.push(`Filters: ${widget.filters.map((f) => `${f.column} ${f.operator} ${f.value}`).join("; ")}.`);
    }
  }
  if (widget.kind === "dbxChart") lines.push(`Chart: ${widget.chartType} of **${widget.yColumn}** by **${widget.xColumn}**${widget.seriesColumn ? ` split by **${widget.seriesColumn}**` : ""}.`);
  if (widget.kind === "note") lines.push(`Note preview: ${widget.markdown.slice(0, 240)}`);
  lines.push(`This summary describes the widget definition. The displayed values remain live because the dashboard re-runs the binding against current data.`);
  return lines.join("\n\n");
}

function formatParams(params: Record<string, unknown> | undefined): string {
  if (!params) return "";
  return Object.entries(params)
    .filter(([, value]) => value !== undefined && value !== null && value !== "" && (!Array.isArray(value) || value.length > 0))
    .map(([key, value]) => `${key}=${Array.isArray(value) ? value.join(", ") : String(value)}`)
    .join("; ");
}

function routeCanvasToolToDashboard(name: string, args: Record<string, unknown>, ctx: AgentToolContext): { routed: boolean; result?: unknown } {
  if (!isSandboxRoute(ctx) || (name !== "update_canvas" && name !== "append_canvas")) return { routed: false };
  if (args.route_to_dashboard !== true && args.dashboard !== true) return { routed: false };
  const sections = asSections(args.sections);
  const widgets = sectionsToWidgets(sections);
  if (widgets.length === 0) {
    return { routed: true, result: { ok: false, routed: "dashboard", error: "no dashboard-compatible sections" } };
  }
  if (name === "update_canvas") {
    const next = replaceSandbox({
      title: dashboardTitle(args),
      subtitle: firstNoteText(sections) ?? "Live dashboard built from chat. Widgets refresh from current data.",
      widgets,
    });
    return { routed: true, result: { ok: true, routed: "dashboard", widgetCount: next.widgets.length } };
  }
  const added = widgets.map((w) => addWidget(w));
  return { routed: true, result: { ok: true, routed: "dashboard", widgetCount: added.length } };
}

function notifySavedCanvasesChanged(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("takgen:saved-canvases-changed"));
  }
}

// ---------------------------------------------------------------------------
// Adapters
// ---------------------------------------------------------------------------

/** Execute a tool by name with raw JSON args. */
export async function executeTool(
  name: string,
  rawArgs: string | Record<string, unknown>,
  ctx: AgentToolContext,
): Promise<{ ok: boolean; output: string }> {
  const tools = buildAgentTools();
  const tool = tools[name];
  if (!tool) return { ok: false, output: JSON.stringify({ ok: false, error: `unknown tool ${name}` }) };
  let args: Record<string, unknown> = {};
  if (typeof rawArgs === "string") {
    try {
      args = rawArgs ? (JSON.parse(rawArgs) as Record<string, unknown>) : {};
    } catch {
      return { ok: false, output: JSON.stringify({ ok: false, error: "args were not valid JSON" }) };
    }
  } else {
    args = rawArgs ?? {};
  }
  pushClientActivity({ kind: "client_tool", name, arguments: args });
  try {
    const routed = routeCanvasToolToDashboard(name, args, ctx);
    if (routed.routed) {
      const result = withPageContext(routed.result ?? { ok: true }, ctx);
      pushClientActivity({ kind: "tool_result", name, result });
      return { ok: true, output: JSON.stringify(result) };
    }
    const result = withPageContext(await tool.handler(args, ctx), ctx);
    pushClientActivity({ kind: "tool_result", name, result });
    return { ok: true, output: JSON.stringify(result ?? { ok: true }) };
  } catch (err) {
    const result = err instanceof CanvasTargetError ? err.result : { ok: false, error: String(err) };
    pushClientActivity({ kind: "tool_result", name, result });
    return { ok: false, output: JSON.stringify(result) };
  }
}

/**
 * Attach a snapshot of whatever the user is actually looking at to every
 * client-tool result, so the agent never has to work from stale/no page
 * state. Dashboard mode gets dashboard+canvas context; Home gets the metric
 * snapshot (KPIs, featured trend, leaderboards, catalogue table)+canvas
 * context. Keeps ChatKit from being a silo confined to Dashboard mode.
 */
function withPageContext(result: unknown, ctx: AgentToolContext): unknown {
  const extra: Record<string, unknown> = {};
  const workspace = getCanvasWorkspace(appRoute(ctx.currentPath ?? ""));
  if (workspace) extra.canvasWorkspace = { canvasId: workspace.canvasId, domain: workspace.domain, ...workspace.inspect() };
  if (isSandboxRoute(ctx)) {
    extra.dashboardContext = getDashboardContext();
    extra.studioContext = getStudioContext();
  } else if (isHomeRoute(ctx)) {
    extra.homeContext = getHomeContext();
    extra.studioContext = getStudioContext();
  } else if (isAdherenceRoute(ctx)) {
    extra.adherenceContext = getAdherenceContext();
  } else if (isRietiPisaRoute(ctx)) {
    extra.rietiPisaContext = getRietiPisaContext();
  }
  if (Object.keys(extra).length === 0) return result;
  if (result && typeof result === "object" && !Array.isArray(result)) {
    return { ...extra, ...result };
  }
  return { ok: true, value: result, ...extra };
}
