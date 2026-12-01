"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Activity,
  AreaChart,
  BarChart3,
  BarChartHorizontal,
  Boxes,
  ChevronDown,
  CircleDot,
  Columns3,
  Gauge as GaugeIcon,
  GitBranch,
  Grid3x3,
  Hexagon,
  Layers,
  LineChart,
  ListTree,
  PieChart,
  Plus,
  ScatterChart,
  Sparkles,
  StickyNote,
  Table2,
  TrendingDown,
  TrendingUp,
  Triangle,
} from "lucide-react";
import { addWidget, replaceSandbox, type PowerChartType, type WidgetInput } from "@/lib/sandbox-store";
import { useActiveApp } from "@/lib/app-state";
import { dashboardTemplates } from "@/lib/dashboard-templates";
import { useAdherenceQuickInserts, useAppConfig, useBridgeDatasets } from "@/lib/use-reporting-api";
import type { AdherenceQuickInsertBinding } from "@/lib/bridge-api";
import { describeBridgeTable } from "@/lib/bridge-api";

type DropdownSection = { heading?: string; options: { label: string; make: () => void }[] };

/** Chart types a Source Bridge dataset can render (everything except the
 * warehouse-semantic types: combo needs targets, ribbon needs rank-over-time). */
type BridgeInsertType =
  | "column" | "bar" | "line" | "area" | "scatter" | "waterfall"
  | "pie" | "donut" | "treemap" | "funnel" | "bubble" | "tilemap";
const BRIDGE_INSERT_TYPES: ReadonlySet<string> = new Set([
  "column", "bar", "line", "area", "scatter", "waterfall",
  "pie", "donut", "treemap", "funnel", "bubble", "tilemap",
]);
/** The curated PO-adherence packs only make sense on axis charts (200
 * batches as a pie is noise, not insight). */
const ADHERENCE_INSERT_TYPES: ReadonlySet<string> = new Set(["column", "bar", "line", "area", "scatter"]);

/** A plain insert button, or a source picker (dropdown) when `sections` is set. */
type ToolbarItem = { icon: ReactNode; label: string } & (
  | { make: () => void; sections?: never }
  | { sections: DropdownSection[]; make?: never }
);

// The Order Adherence quick-insert bindings (column names, packs, captions)
// are NOT declared here — they come from useAdherenceQuickInserts(), backed
// by the same crosswalk the curated Pred Overview replica uses. This menu
// never re-declares a column name independently of that source of truth.

/** A toolbar button that opens a source picker instead of inserting a
 * hardcoded binding — the metric list is whatever the backend app-config
 * serves, plus any curated non-warehouse sources (Order Adherence). */
function DropdownMenuItem({
  icon, label, sections,
}: Readonly<{ icon: ReactNode; label: string; sections: DropdownSection[] }>) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);
  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1.5 font-mono text-[10.5px] tracking-[0.18em] uppercase px-3 py-1.5 border border-[var(--line-hi)] rounded-md text-[var(--bone-soft)] hover:text-[var(--bone)] hover:border-[var(--bone-soft)] transition-colors"
      >
        {icon}
        {label}
        <ChevronDown size={11} className={`transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div className="absolute left-0 top-full mt-1 z-40 w-72 max-h-80 overflow-y-auto rounded-md border border-[var(--line-hi)] bg-[var(--ink)]/95 backdrop-blur-md shadow-[0_18px_60px_-24px_rgba(0,0,0,0.7)] p-1">
          {sections.map((section, i) => (
            <div key={section.heading ?? i}>
              {section.heading && (
                <div className="px-2 pt-2 pb-1 font-mono text-[9px] tracking-[0.2em] uppercase text-[var(--muted)]">
                  {section.heading}
                </div>
              )}
              {section.options.map((option) => (
                <button
                  key={option.label}
                  onClick={() => { option.make(); setOpen(false); }}
                  className="w-full text-left px-2 py-1.5 rounded text-[11.5px] text-[var(--bone-soft)] hover:bg-[var(--surface-hi)] hover:text-[var(--bone)] truncate"
                  title={option.label}
                >
                  {option.label}
                </button>
              ))}
              {section.options.length === 0 && (
                <div className="px-2 py-1.5 text-[11px] text-[var(--muted)] italic">No sources available</div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function NewWidgetMenu() {
  const appConfig = useAppConfig();
  const activeApp = useActiveApp();
  const bridgeDatasets = useBridgeDatasets();
  const quickInserts = useAdherenceQuickInserts();
  const metrics = appConfig.data?.metricNames ?? [];
  const primaryMetric = appConfig.data?.defaultFeaturedMetric || metrics[0] || "";
  const secondaryMetric = metrics.find((m) => m !== primaryMetric) || "";
  const defaultOpu = appConfig.data?.defaultOpu || undefined;

  // The Metrics section of every dropdown — the list comes from backend
  // app-config, never hardcoded in the UI.
  const metricSection = (make: (metric: string) => WidgetInput): DropdownSection => ({
    heading: "Metrics",
    options: metrics.map((m) => ({ label: m, make: () => addWidget(make(m)) })),
  });

  const adherenceDaysLateChart = (
    chartType: BridgeInsertType,
    binding: AdherenceQuickInsertBinding,
  ): WidgetInput => ({
    kind: "bridgeChart",
    title: binding.chartTitle,
    schema_name: binding.schemaName,
    table: binding.table,
    chartType,
    groupBy: binding.groupBy,
    groupByLabel: binding.groupByLabel,
    pack: binding.chartPack,
    caption: binding.chartCaption,
    valueExpr: binding.chartValueExpr,
    valueLabel: "Days Late",
    order: "value desc",
  });
  // Empty until the backend crosswalk (useAdherenceQuickInserts) answers —
  // no column name is ever hardcoded here as a placeholder in the meantime.
  const adherenceChartSection = (
    chartType: BridgeInsertType,
  ): DropdownSection[] => {
    const bindings = quickInserts.data;
    if (!bindings) return [];
    return [{
      heading: "Order adherence",
      options: [
        { label: "Days Late · Release", make: () => addWidget(adherenceDaysLateChart(chartType, bindings.release)) },
        { label: "Days Late · Delivery", make: () => addWidget(adherenceDaysLateChart(chartType, bindings.delivery)) },
      ],
    }];
  };
  // Every ingested Source Bridge dataset, whatever the domain — inserts a
  // live COUNT(*) chart; Group by / Value are then set in Properties (or via
  // the Ask AI box). Keeps the picker honest as new PBIX domains land.
  const ingestedSections = (
    chartType: BridgeInsertType,
  ): DropdownSection[] => {
    const list = bridgeDatasets.data ?? [];
    if (list.length === 0) return [];
    return [{
      heading: "Ingested data",
      options: list.map((d) => ({
        label: `${d.schema_name}.${d.table}`,
        make: () =>
          addWidget({
            kind: "bridgeChart",
            title: d.table,
            schema_name: d.schema_name,
            table: d.table,
            chartType,
            valueExpr: "COUNT(*)",
            valueLabel: "Row count",
            limit: 20,
            caption: "Set Group by / Value expression in Properties",
          }),
      })),
    }];
  };
  const adherenceAvgCard = (binding: AdherenceQuickInsertBinding, gauge: boolean): WidgetInput =>
    gauge
      ? {
          kind: "bridgeChart",
          title: binding.cardTitle,
          schema_name: binding.schemaName,
          table: binding.table,
          chartType: "gauge",
          pack: binding.cardPack,
          caption: binding.cardCaption,
          valueExpr: binding.cardValueExpr,
          valueLabel: binding.cardTitle,
        }
      : {
          kind: "bridgeCard",
          title: binding.cardTitle,
          schema_name: binding.schemaName,
          table: binding.table,
          pack: binding.cardPack,
          caption: binding.cardCaption,
          valueLabel: binding.cardTitle,
        };
  const adherenceCardSection = (gauge: boolean): DropdownSection[] => {
    const bindings = quickInserts.data;
    if (!bindings) return [];
    return [{
      heading: "Order adherence",
      options: [
        { label: "Avg Days Late · Release", make: () => addWidget(adherenceAvgCard(bindings.release, gauge)) },
        { label: "Avg Days Late · Delivery", make: () => addWidget(adherenceAvgCard(bindings.delivery, gauge)) },
      ],
    }];
  };

  const chartInput = (chartType: PowerChartType, metric: string, dimension?: "site" | "brand" | "opu"): WidgetInput =>
    ({ kind: "chart", chartType, metricName: metric, dimension, opu: defaultOpu });

  // ONE source rule for every visual: warehouse metrics always; curated
  // Order-adherence packs and every ingested dataset wherever the chart type
  // can render them. Adding a new domain (or a new dataset) changes NOTHING
  // here — the sections grow from the registries.
  // STRICT app separation: MetriqHub dropdowns offer only warehouse metrics;
  // Order Adherence dropdowns offer only its own domain sources. A chart type
  // whose sections come out empty for the active app is hidden entirely.
  const chartSections = (chartType: PowerChartType, dimension?: "site" | "brand" | "opu"): DropdownSection[] => {
    if (activeApp === "po_adherence") {
      return [
        ...(ADHERENCE_INSERT_TYPES.has(chartType) ? adherenceChartSection(chartType as BridgeInsertType) : []),
        ...(BRIDGE_INSERT_TYPES.has(chartType) ? ingestedSections(chartType as BridgeInsertType) : []),
      ];
    }
    return [metricSection((m) => chartInput(chartType, m, dimension))];
  };

  // Comparison & trending — column/bar default to the category axis (value
  // per site); line/area/combo/waterfall default to the time axis; ribbon is
  // rank-over-time across OPUs. Combo/ribbon stay warehouse-only (they need
  // target/rank semantics a raw dataset doesn't carry).
  const comparisonItems: ToolbarItem[] = [
    { icon: <BarChart3 size={13} />, label: "Column", sections: chartSections("column", "site") },
    { icon: <BarChartHorizontal size={13} />, label: "Bar", sections: chartSections("bar", "site") },
    { icon: <LineChart size={13} />, label: "Line", sections: chartSections("line") },
    { icon: <AreaChart size={13} />, label: "Area", sections: chartSections("area") },
    { icon: <Columns3 size={13} />, label: "Combo", sections: chartSections("combo") },
    { icon: <Layers size={13} />, label: "Ribbon", sections: chartSections("ribbon") },
    { icon: <TrendingDown size={13} />, label: "Waterfall", sections: chartSections("waterfall") },
  ];

  // Part-to-whole.
  const partToWholeItems: ToolbarItem[] = [
    { icon: <PieChart size={13} />, label: "Pie", sections: chartSections("pie", "site") },
    { icon: <CircleDot size={13} />, label: "Donut", sections: chartSections("donut", "site") },
    { icon: <Grid3x3 size={13} />, label: "Treemap", sections: chartSections("treemap", "site") },
    { icon: <Triangle size={13} />, label: "Funnel", sections: chartSections("funnel", "site") },
  ];

  // Distribution & correlation.
  const distributionItems: ToolbarItem[] = [
    { icon: <ScatterChart size={13} />, label: "Scatter", sections: chartSections("scatter", "site") },
    { icon: <CircleDot size={13} />, label: "Bubble", sections: chartSections("bubble", "site") },
  ];

  const adherenceDetailTable = (binding: AdherenceQuickInsertBinding): WidgetInput => ({
    kind: "bridgeTable",
    title: binding.detailTitle,
    schema_name: binding.schemaName, table: binding.table,
    pack: binding.detailPack,
    caption: binding.detailCaption,
    columns: Object.keys(binding.detailColumnLabels),
    columnLabels: binding.detailColumnLabels,
    colorRules: { ...binding.detailColorRules },
  });
  const adherenceTableSections = (): DropdownSection[] => [
    ...(() => {
      const bindings = quickInserts.data;
      if (!bindings) return [];
      return [{
        heading: "Order adherence",
        options: [
          { label: "Detail · Release", make: () => addWidget(adherenceDetailTable(bindings.release)) },
          { label: "Detail · Delivery", make: () => addWidget(adherenceDetailTable(bindings.delivery)) },
        ],
      }];
    })(),
    ...((bridgeDatasets.data ?? []).length > 0 ? [{
      heading: "Ingested data",
      options: (bridgeDatasets.data ?? []).map((d) => ({
        label: `${d.schema_name}.${d.table}`,
        make: () => {
          // Starter row preview: first real columns, refined in Properties.
          void describeBridgeTable(d.schema_name, d.table).then(({ columns }) =>
            addWidget({
              kind: "bridgeTable", title: d.table, schema_name: d.schema_name, table: d.table,
              columns: columns.slice(0, 8).map((c) => c.name), limit: 50,
              caption: "First 8 columns — adjust in Properties",
            }),
          );
        },
      })),
    }] : []),
  ];
  const adherenceMatrixSections = (): DropdownSection[] => [{
    heading: "Order adherence",
    options: [
      {
        label: "Released On Time",
        make: () => addWidget({
          kind: "bridgeMatrix", title: "Released On Time", pack: "ud_release_matrix", rowLabel: "Plant Name",
          caption: "Top 8 plants by volume · last 18 months · completed batches (source report's default)",
          measures: [
            { key: "batches_to_be_released", label: "Batches to be Released" },
            { key: "late_released", label: "Late Released Batches" },
            { key: "on_time_released", label: "On Time Released Batches" },
            { key: "pct_on_time", label: "% Released On Time", percentOf: ["on_time_released", "late_released"] },
          ],
        }),
      },
      {
        label: "Delivered On Time",
        make: () => addWidget({
          kind: "bridgeMatrix", title: "Delivered On Time", pack: "md_delivery_matrix", rowLabel: "Plant",
          caption: "Top 8 plants by volume · last 18 months · completed batches (source report's default)",
          measures: [
            { key: "total_batches", label: "Total Batches" },
            { key: "late_batches", label: "Late Batches" },
            { key: "on_time_batches", label: "On Time Batches" },
            { key: "pct_on_time", label: "% Batches Delivered On Time", percentOf: ["on_time_batches", "late_batches"] },
          ],
        }),
      },
    ],
  }];

  // KPIs, gauges and time series — every button is a source picker: any
  // backend-configured metric, or the Order Adherence dataset.
  const kpiInput = (kind: "kpi" | "gauge" | "sparkline" | "trend" | "forecast", metric: string): WidgetInput =>
    ({ kind, metricName: metric, opu: defaultOpu });
  const kpiItems: ToolbarItem[] = activeApp === "po_adherence" ? [
    { icon: <GaugeIcon size={13} />, label: "KPI", sections: adherenceCardSection(false) },
    { icon: <Activity size={13} />, label: "Gauge", sections: adherenceCardSection(true) },
  ] : [
    { icon: <GaugeIcon size={13} />, label: "KPI", sections: [metricSection((m) => kpiInput("kpi", m))] },
    { icon: <Activity size={13} />, label: "Gauge", sections: [metricSection((m) => kpiInput("gauge", m))] },
    { icon: <Sparkles size={13} />, label: "Sparkline", sections: [metricSection((m) => kpiInput("sparkline", m))] },
    { icon: <TrendingUp size={13} />, label: "Trend", sections: [metricSection((m) => kpiInput("trend", m))] },
    { icon: <LineChart size={13} />, label: "Forecast", sections: [metricSection((m) => kpiInput("forecast", m))] },
    {
      icon: <TrendingUp size={13} />, label: "Multi trend",
      sections: [
        metricSection((m) => ({
          kind: "multiTrend",
          metricNames: [m, metrics.find((x) => x !== m) ?? m],
          normalize: true,
          opu: defaultOpu,
        })),
      ],
    },
  ];

  // Tables & matrices.
  const tableItems: ToolbarItem[] = [
    { icon: <Table2 size={13} />, label: "Table", make: () => addWidget({ kind: "table", tableKind: "metrics", limit: 100 }) },
    { icon: <Grid3x3 size={13} />, label: "Matrix", make: () => addWidget({ kind: "heatmap" }) },
    {
      icon: <Columns3 size={13} />, label: "Compare",
      make: () =>
        addWidget(
          primaryMetric && secondaryMetric
            ? { kind: "compare", metricNames: [primaryMetric, secondaryMetric] }
            : { kind: "entities", entityKind: "metric" },
        ),
    },
    { icon: <Boxes size={13} />, label: "Metrics", make: () => addWidget({ kind: "metrics" }) },
    { icon: <ListTree size={13} />, label: "Entities", make: () => addWidget({ kind: "entities", entityKind: "opu" }) },
  ];

  // AI & maps — the decomposition tree drills Category → OPU → Metric; the
  // tile map is the geography-free shape-map analog (one hexagon per site).
  const aiMapItems: ToolbarItem[] = [
    { icon: <GitBranch size={13} />, label: "Decomp tree", make: () => addWidget({ kind: "decomp", opu: defaultOpu }) },
    {
      icon: <Hexagon size={13} />, label: "Tile map",
      sections: chartSections("tilemap", "site"),
    },
  ];

  const noteItem: ToolbarItem = {
    icon: <StickyNote size={13} />, label: "Note",
    make: () => addWidget({ kind: "note", markdown: "Add a headline or context for this dashboard." }),
  };

  const templateItems: ToolbarItem[] = dashboardTemplates({
    primaryMetric,
    secondaryMetric,
    defaultOpu,
  }).map((template) => ({
    icon: <TrendingUp size={13} />,
    label: template.label,
    make: () => replaceSandbox(template),
  }));

  const withoutEmptyDropdowns = (items: ToolbarItem[]) =>
    items.filter((it) => !it.sections || it.sections.length > 0);
  const groups: { label: string; items: ToolbarItem[] }[] = (
    activeApp === "po_adherence"
      ? [
          { label: "Charts", items: withoutEmptyDropdowns(comparisonItems) },
          { label: "Part-to-whole", items: withoutEmptyDropdowns(partToWholeItems) },
          { label: "Distribution", items: withoutEmptyDropdowns(distributionItems) },
          { label: "KPIs", items: kpiItems },
          {
            label: "Tables",
            items: [
              { icon: <Table2 size={13} />, label: "Table", sections: adherenceTableSections() },
              { icon: <Grid3x3 size={13} />, label: "Matrix", sections: adherenceMatrixSections() },
            ],
          },
          {
            label: "Maps",
            items: withoutEmptyDropdowns([
              { icon: <Hexagon size={13} />, label: "Tile map", sections: chartSections("tilemap") },
            ]),
          },
          { label: "Other", items: [noteItem] },
        ]
      : [
          { label: "Charts", items: comparisonItems },
          { label: "Part-to-whole", items: partToWholeItems },
          { label: "Distribution", items: distributionItems },
          { label: "KPIs", items: kpiItems },
          { label: "Tables", items: tableItems },
          { label: "AI & maps", items: aiMapItems },
          { label: "Templates", items: templateItems },
          { label: "Other", items: [noteItem] },
        ]
  ).filter((g) => g.items.length > 0);

  return (
    <div className="flex items-start gap-4 flex-wrap">
      {groups.map((group, index) => (
        <div key={group.label} className="flex items-center gap-2 flex-wrap">
          <span className="font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted)] mr-1">
            {index === 0 && <Plus size={11} className="inline mr-1 align-[-1px]" />}
            {group.label}
          </span>
          {group.items.map((it) =>
            it.sections ? (
              <DropdownMenuItem key={it.label} icon={it.icon} label={it.label} sections={it.sections} />
            ) : (
              <button
                key={it.label}
                onClick={() => it.make()}
                className="flex items-center gap-1.5 font-mono text-[10.5px] tracking-[0.18em] uppercase px-3 py-1.5 border border-[var(--line-hi)] rounded-md text-[var(--bone-soft)] hover:text-[var(--bone)] hover:border-[var(--bone-soft)] transition-colors"
              >
                {it.icon}
                {it.label}
              </button>
            ),
          )}
        </div>
      ))}
    </div>
  );
}
