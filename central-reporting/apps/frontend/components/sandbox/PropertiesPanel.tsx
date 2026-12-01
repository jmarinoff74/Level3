"use client";

/**
 * Right rail with per-kind form controls bound to the selected widget.
 * Read-write — every change calls updateWidget(), which persists to
 * localStorage and re-renders the canvas.
 */

import { Sparkles, X } from "lucide-react";
import { useEffect, useState } from "react";
import {
  autoArrangeDashboard,
  removeWidget,
  replaceWidgetConfig,
  resizeWidget,
  updateWidget,
  useSandbox,
  type GlobalFilters,
  type PowerChartType,
  type Widget,
} from "@/lib/sandbox-store";
import { dockReservesSpace, useDockState } from "@/lib/dock-state";
import { selectWidget, useSelected } from "@/lib/selection-state";
import { useBridgeDatasets, useBridgeDescribe, useDbxTables, useEntities } from "@/lib/use-reporting-api";
import { useActiveApp } from "@/lib/app-state";
import type { EntityFilters } from "@/lib/api";
import { ColorInput } from "./ColorInput";

export function PropertiesPanel() {
  const [dock] = useDockState();
  const dash = useSandbox();
  const selectedId = useSelected();
  const w = dash.widgets.find((x) => x.id === selectedId);

  if (!w) return null;

  return (
    <aside
      className="fixed z-[70] flex flex-col w-[340px] max-w-[calc(100vw-32px)] rounded-lg border border-[var(--line)] bg-[var(--ink)]/95 shadow-[0_24px_80px_-36px_rgba(0,0,0,0.75)] backdrop-blur-md"
      style={{
        top: 132,
        right: dockReservesSpace(dock) ? dock.width + 16 : 16,
        maxHeight: "calc(100vh - 156px)",
      }}
    >
      <div className="flex items-center justify-between px-4 py-3 border-b border-[var(--line)] shrink-0">
        <div className="min-w-0">
          <div className="kicker">[ Properties · {w.kind.toUpperCase()} ]</div>
          <div className="font-display-stand text-[18px] truncate" title={w.id}>
            {w.title ?? humanKind(w.kind)}
          </div>
        </div>
        <button
          onClick={() => selectWidget(null)}
          className="p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)]"
          title="Close"
        >
          <X size={13} />
        </button>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto p-4 space-y-4">
        <AskAiField widget={w} />

        <Field label="Title" hint="Falls back to the metric name">
          <input
            value={w.title ?? ""}
            onChange={(e) => updateWidget(w.id, { title: e.target.value || undefined } as Partial<Widget>)}
            placeholder={humanKind(w.kind)}
            className="ctl"
          />
        </Field>

        <KindFields widget={w} globalFilters={dash.filters} />

        <Field label="Layout presets" hint="Collision-safe">
          <div className="grid grid-cols-2 gap-1.5">
            <PresetButton label="Wide" onClick={() => updateWidget(w.id, { pos: { ...w.pos, w: 8, h: Math.max(3, w.pos.h) } } as Partial<Widget>)} />
            <PresetButton label="Full width" onClick={() => updateWidget(w.id, { pos: { ...w.pos, x: 0, w: 12, h: Math.max(3, w.pos.h) } } as Partial<Widget>)} />
            <PresetButton label="Compact" title="3 columns by 2 rows" onClick={() => resizeWidget(w.id, { ...w.pos, w: 3, h: 2 })} />
            <PresetButton label="Tall" onClick={() => updateWidget(w.id, { pos: { ...w.pos, h: Math.max(5, w.pos.h) } } as Partial<Widget>)} />
          </div>
          <button
            onClick={() => autoArrangeDashboard()}
            className="mt-2 w-full font-mono text-[10px] tracking-[0.16em] uppercase text-[var(--mint)] border border-[var(--mint)]/35 hover:bg-[var(--mint)]/10 rounded-md py-2 transition-colors"
          >
            Auto arrange space
          </button>
        </Field>

        <Field label="Position" hint="Drag on the canvas, or set here">
          <div className="grid grid-cols-4 gap-1.5">
            {(["x", "y", "w", "h"] as const).map((k) => (
              <NumberInput
                key={k}
                label={k}
                value={w.pos[k]}
                onChange={(v) => {
                  const next = { ...w.pos, [k]: v };
                  if (k === "w" || k === "h") resizeWidget(w.id, next);
                  else updateWidget(w.id, { pos: next } as Partial<Widget>);
                }}
              />
            ))}
          </div>
        </Field>
      </div>

      <div className="px-4 py-3 border-t border-[var(--line)] shrink-0">
        <button
          onClick={() => { if (confirm("Remove this widget?")) { removeWidget(w.id); selectWidget(null); } }}
          className="w-full flex items-center justify-center gap-2 font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--coral)] border border-[var(--coral)]/40 hover:bg-[var(--coral)]/10 rounded-md py-2 transition-colors"
        >
          Delete widget
        </button>
      </div>

      <style>{`
        .ctl {
          width: 100%;
          background: transparent;
          border: 1px solid var(--line-hi);
          border-radius: 6px;
          padding: 6px 10px;
          font-size: 12.5px;
          color: var(--bone);
          outline: none;
          transition: border-color 160ms ease;
        }
        .ctl:focus { border-color: var(--mint); }
        .ctl-num { text-align: center; font-family: var(--font-mono); }
      `}</style>
    </aside>
  );
}

// ---------------------------------------------------------------------------

/** Free-text edits routed through the chat agent — not limited to the form
 * fields below, and not limited to warehouse metrics: the agent can rebind
 * the widget to the ingested PO-adherence dataset (bridge kinds), change its
 * type, filters, or replace it entirely. */
function AskAiField({ widget }: Readonly<{ widget: Widget }>) {
  const [text, setText] = useState("");
  const submit = () => {
    const instruction = text.trim();
    if (!instruction) return;
    const label = widget.title ? `"${widget.title}" (${widget.kind})` : `this ${widget.kind}`;
    const prompt =
      `Modify the currently selected dashboard widget — ${label} — as follows: ${instruction}. ` +
      `Target it with selected=true. If the change needs a different widget kind or data source ` +
      `(e.g. the ingested PO Adherence dataset instead of a warehouse metric), replace it in place.`;
    window.dispatchEvent(new CustomEvent("takgen:ask-ai", { detail: { prompt } }));
    setText("");
  };
  return (
    <Field label="Ask AI" hint="free-text edit — any change">
      <div className="flex items-start gap-1.5">
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
          }}
          placeholder='e.g. "make this a donut and sort by the biggest values"'
          rows={2}
          className="ctl flex-1 resize-none"
        />
        <button
          type="button"
          onClick={submit}
          disabled={!text.trim()}
          title="Send to the assistant"
          className="p-2 rounded-md border border-[var(--mint)]/40 text-[var(--mint)] hover:bg-[var(--mint)]/10 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
        >
          <Sparkles size={13} />
        </button>
      </div>
    </Field>
  );
}

function Field({ label, hint, children }: Readonly<{ label: string; hint?: string; children: React.ReactNode }>) {
  return (
    <div>
      <div className="flex items-baseline justify-between mb-1">
        <label className="font-mono text-[10px] tracking-[0.18em] uppercase text-[var(--muted)]">{label}</label>
        {hint && <span className="font-mono text-[9.5px] text-[var(--muted)] italic">{hint}</span>}
      </div>
      {children}
    </div>
  );
}

function NumberInput({ label, value, onChange }: Readonly<{ label: string; value: number; onChange: (v: number) => void }>) {
  const min = label === "w" ? 2 : label === "h" ? 1 : 0;
  const max = label === "x" || label === "w" ? 12 : undefined;
  return (
    <div>
      <div className="text-[9.5px] font-mono text-[var(--muted)] uppercase text-center">{label}</div>
      <input
        type="number"
        min={min}
        max={max}
        value={value}
        onChange={(e) => {
          const n = parseInt(e.target.value, 10);
          if (Number.isFinite(n)) onChange(n);
        }}
        className="ctl ctl-num"
      />
    </div>
  );
}

function PresetButton({ label, title, onClick }: Readonly<{ label: string; title?: string; onClick: () => void }>) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      className="font-mono text-[10px] tracking-[0.14em] uppercase text-[var(--bone-soft)] border border-[var(--line-hi)] hover:border-[var(--mint)] hover:text-[var(--mint)] rounded-md py-2 transition-colors"
    >
      {label}
    </button>
  );
}

const ROW_KINDS  = ["metric_nm", "kpi_category", "opu_desc"];
const ENTITY_KINDS = ["brand", "site", "opu", "category", "entity_type", "metric"];
const TABLE_KINDS = ["metrics", "entities"];
const METRIC_TABLE_COLUMNS = ["metric", "range_cd", "opu", "site", "brand", "category", "latest_period", "latest_actual", "latest_target", "latest_delta"];
const ENTITY_TABLE_COLUMNS = ["value", "frequency"];
const CHART_TYPES = ["line", "bar", "pie"];
const POWER_CHART_TYPES = [
  "column", "bar", "line", "area", "combo", "waterfall", "ribbon", "scatter",
  "pie", "donut", "treemap", "funnel", "bubble", "tilemap",
];
const CHART_DIMENSIONS = ["site", "brand", "opu"];
const BRIDGE_CHART_TYPES = [
  "column", "bar", "line", "area", "pie", "donut", "scatter", "waterfall", "funnel", "treemap", "bubble", "tilemap", "gauge",
];
type BridgeChartType = Extract<Widget, { kind: "bridgeChart" }>["chartType"];
const METRIC_WAREHOUSE_SOURCE = "Metric Warehouse";

function toBridgeChartType(t: PowerChartType | BridgeChartType): BridgeChartType {
  return (BRIDGE_CHART_TYPES as string[]).includes(t) ? (t as BridgeChartType) : "column";
}
function toPowerChartType(t: PowerChartType | BridgeChartType): PowerChartType {
  return (POWER_CHART_TYPES as string[]).includes(t) ? (t as PowerChartType) : "column";
}

/** The generic chart's data source — the metric warehouse is just one option;
 * every ingested Source Bridge dataset (PO adherence, any future PBIX domain)
 * is another. Switching converts the widget in place (same id/position). */
function ChartSourceField({
  widget, defaultMetric,
}: Readonly<{ widget: Extract<Widget, { kind: "chart" | "bridgeChart" }>; defaultMetric: string }>) {
  const datasets = useBridgeDatasets();
  const activeApp = useActiveApp();
  const datasetIds = (datasets.data ?? []).map((d) => `${d.schema_name}.${d.table}`);
  const current =
    widget.kind === "chart" ? METRIC_WAREHOUSE_SOURCE : `${widget.schema_name}.${widget.table}`;
  // STRICT app separation: each application only offers its own sources
  // (plus whatever the widget already is, so nothing renders as unselected).
  const appSources = activeApp === "po_adherence" ? datasetIds : [METRIC_WAREHOUSE_SOURCE];
  const options = Array.from(new Set([...appSources, current]));
  return (
    <Field label="Source" hint="warehouse or any ingested dataset">
      <Select
        value={current}
        options={options}
        onChange={(v) => {
          if (v === current) return;
          if (v === METRIC_WAREHOUSE_SOURCE) {
            replaceWidgetConfig(widget.id, {
              kind: "chart",
              chartType: toPowerChartType(widget.chartType),
              metricName: defaultMetric,
            });
            return;
          }
          const dot = v.indexOf(".");
          replaceWidgetConfig(widget.id, {
            kind: "bridgeChart",
            schema_name: v.slice(0, dot),
            table: v.slice(dot + 1),
            chartType: toBridgeChartType(widget.chartType),
            valueExpr: "COUNT(*)",
            valueLabel: "Row count",
            limit: 20,
          });
        }}
      />
    </Field>
  );
}

/** Real binding editor for a bridgeChart — group-by from the table's actual
 * columns, free-form validated aggregate. Editing any binding field clears a
 * curated `pack` so the generic binding takes effect. */
function BridgeChartBindingFields({
  widget,
}: Readonly<{ widget: Extract<Widget, { kind: "bridgeChart" }> }>) {
  const describe = useBridgeDescribe(widget.schema_name, widget.table);
  const columns = (describe.data?.columns ?? []).map((c) => c.name);
  return (
    <>
      <Field label="Group by" hint="category axis · blank = single value">
        <Select
          value={widget.groupBy ?? ""}
          options={columns}
          allowEmpty
          emptyLabel="(none — single value)"
          onChange={(v) =>
            updateWidget(widget.id, {
              groupBy: v || undefined,
              groupByLabel: v || undefined,
              pack: undefined,
            } as Partial<Widget>)
          }
        />
      </Field>
      <Field label="Value expression" hint="validated aggregate, e.g. COUNT(*)">
        <input
          value={widget.valueExpr ?? ""}
          onChange={(e) => updateWidget(widget.id, { valueExpr: e.target.value, pack: undefined } as Partial<Widget>)}
          className="ctl"
        />
      </Field>
      <Field label="Value label">
        <input
          value={widget.valueLabel ?? ""}
          onChange={(e) => updateWidget(widget.id, { valueLabel: e.target.value || undefined } as Partial<Widget>)}
          className="ctl"
        />
      </Field>
      <Field label="Order" hint="e.g. value desc">
        <input
          value={widget.order ?? ""}
          onChange={(e) => updateWidget(widget.id, { order: e.target.value || undefined, pack: undefined } as Partial<Widget>)}
          className="ctl"
        />
      </Field>
      <Field label="Limit">
        <NumberInput
          label="rows"
          value={widget.limit ?? 200}
          onChange={(v) => updateWidget(widget.id, { limit: Math.max(1, Math.min(2000, v)), pack: undefined } as Partial<Widget>)}
        />
      </Field>
    </>
  );
}

/** Serialize/parse a DbxFilter[] as one `column|operator|value` per line —
 * simple enough for manual editing without a full filter-builder UI. */
function filtersToText(filters?: { column: string; operator: string; value: string }[]): string {
  return (filters ?? []).map((f) => `${f.column}|${f.operator}|${f.value}`).join("\n");
}
function textToFilters(text: string): { column: string; operator: string; value: string }[] {
  return text
    .split(/\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const [column, operator, ...rest] = line.split("|").map((s) => s.trim());
      return { column: column ?? "", operator: operator ?? "eq", value: rest.join("|") };
    })
    .filter((f) => f.column);
}

type EntityFilterField = keyof Omit<EntityFilters, "hasActual">;

function validEntityFilters(
  widget: Widget,
  globalFilters: GlobalFilters,
  omit: EntityFilterField,
): EntityFilters {
  const source = widget as Partial<EntityFilters>;
  const filters: EntityFilters = {
    metricName: source.metricName,
    opu: source.opu ?? globalFilters.opu,
    site: source.site ?? globalFilters.site,
    brand: source.brand,
    category: source.category ?? globalFilters.category,
    rangeCd: source.rangeCd,
    period: source.period ?? globalFilters.period,
    hasActual: true,
  };
  delete filters[omit];
  return filters;
}

function KindFields({
  widget,
  globalFilters,
}: Readonly<{ widget: Widget; globalFilters: GlobalFilters }>) {
  // The selected field itself is deliberately omitted from each query. Every
  // other active widget/global field is retained, so an option is only shown
  // if it has an actual observation for the resulting combination.
  const metricEntities = useEntities("metric", undefined, validEntityFilters(widget, globalFilters, "metricName"));
  const opuEntities = useEntities("opu", undefined, validEntityFilters(widget, globalFilters, "opu"));
  const siteEntities = useEntities("site", undefined, validEntityFilters(widget, globalFilters, "site"));
  const brandEntities = useEntities("brand", undefined, validEntityFilters(widget, globalFilters, "brand"));
  const categoryEntities = useEntities("category", undefined, validEntityFilters(widget, globalFilters, "category"));
  const rangeEntities = useEntities("range_cd", undefined, validEntityFilters(widget, globalFilters, "rangeCd"));
  const periodEntities = useEntities("period", undefined, validEntityFilters(widget, globalFilters, "period"));
  const metricNames = (metricEntities.data ?? []).map((r) => r.value);
  const opus        = (opuEntities.data ?? []).map((r) => r.value);
  const sites       = (siteEntities.data ?? []).map((r) => r.value).slice(0, 80);
  const brands      = (brandEntities.data ?? []).map((r) => r.value);
  const categories  = (categoryEntities.data ?? []).map((r) => r.value);
  const ranges      = (rangeEntities.data ?? []).map((r) => r.value);
  const periods     = (periodEntities.data ?? []).map((r) => r.value).sort().reverse().slice(0, 24);
  const tables      = (useDbxTables().data ?? []).map((t) => t.table);

  const w = widget;

  // A stored widget may refer to a stale combination after an ETL refresh.
  // Clear only its invalid optional dimensions; required metric selection is
  // left intact for the user to revise deliberately.
  useEffect(() => {
    const source = widget as Partial<EntityFilters>;
    const patch: Partial<EntityFilters> = {};
    if (source.opu && opuEntities.data && !opus.includes(source.opu)) patch.opu = undefined;
    if (source.site && siteEntities.data && !sites.includes(source.site)) patch.site = undefined;
    if (source.brand && brandEntities.data && !brands.includes(source.brand)) patch.brand = undefined;
    if (source.category && categoryEntities.data && !categories.includes(source.category)) patch.category = undefined;
    if (source.rangeCd && rangeEntities.data && !ranges.includes(source.rangeCd)) patch.rangeCd = undefined;
    if (source.period && periodEntities.data && !periods.includes(source.period)) patch.period = undefined;
    if (Object.keys(patch).length > 0) updateWidget(widget.id, patch as Partial<Widget>);
  }, [brandEntities.data, brands, categories, categoryEntities.data, opuEntities.data, opus, periodEntities.data, periods, rangeEntities.data, ranges, siteEntities.data, sites, widget]);

  switch (w.kind) {
    case "kpi":
    case "gauge":
      return (
        <>
          <Field label="Metric">
            <Select value={w.metricName} options={metricNames} onChange={(v) => updateWidget(w.id, { metricName: v } as any)} />
          </Field>
          <Field label="OPU" hint="Blank = global filter">
            <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Site" hint="Blank = any">
            <Select value={w.site ?? ""} options={sites} onChange={(v) => updateWidget(w.id, { site: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Period" hint="Blank = latest available">
            <Select value={w.period ?? ""} options={periods} onChange={(v) => updateWidget(w.id, { period: v || undefined } as any)} allowEmpty />
          </Field>
        </>
      );
    case "sparkline":
    case "trend":
      return (
        <>
          <Field label="Metric">
            <Select value={w.metricName} options={metricNames} onChange={(v) => updateWidget(w.id, { metricName: v } as any)} />
          </Field>
          <Field label="OPU" hint="Blank = global filter">
            <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
          </Field>
          {w.kind === "trend" && (
            <Field label="Variant">
              <Select value={w.variant ?? "area"} options={["area", "line"]} onChange={(v) => updateWidget(w.id, { variant: v as "area" | "line" } as any)} />
            </Field>
          )}
        </>
      );
    case "forecast":
      return (
        <>
          <Field label="Metric">
            <Select value={w.metricName} options={metricNames} onChange={(v) => updateWidget(w.id, { metricName: v } as any)} />
          </Field>
          <Field label="OPU" hint="Blank = global filter">
            <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Site" hint="Blank = any">
            <Select value={w.site ?? ""} options={sites} onChange={(v) => updateWidget(w.id, { site: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Horizon" hint="Future periods to project (months)">
            <NumberInput label="periods" value={w.horizon ?? 6} onChange={(v) => updateWidget(w.id, { horizon: Math.max(1, Math.min(24, v)) } as any)} />
          </Field>
        </>
      );
    case "multiTrend":
      return (
        <>
          <Field label="Metrics (2-5, one per line)">
            <textarea
              value={w.metricNames.join("\n")}
              onChange={(e) => updateWidget(w.id, { metricNames: e.target.value.split(/\n/).map((s) => s.trim()).filter(Boolean).slice(0, 5) } as any)}
              rows={5}
              className="ctl"
            />
          </Field>
          <Field label="OPU" hint="Blank = global filter">
            <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Site" hint="Blank = any">
            <Select value={w.site ?? ""} options={sites} onChange={(v) => updateWidget(w.id, { site: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Scale">
            <Select
              value={w.normalize === false ? "raw" : "indexed"}
              options={["indexed", "raw"]}
              onChange={(v) => updateWidget(w.id, { normalize: v !== "raw" } as any)}
            />
          </Field>
        </>
      );
    case "compare":
      return (
        <>
          <Field label="Metrics (2-4, one per line)">
            <textarea
              value={w.metricNames.join("\n")}
              onChange={(e) => updateWidget(w.id, { metricNames: e.target.value.split(/\n/).map((s) => s.trim()).filter(Boolean) } as any)}
              rows={4}
              className="ctl"
            />
          </Field>
          <Field label="OPU" hint="Blank = global filter">
            <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Period" hint="Blank = latest">
            <Select value={w.period ?? ""} options={periods} onChange={(v) => updateWidget(w.id, { period: v || undefined } as any)} allowEmpty />
          </Field>
        </>
      );
    case "heatmap":
      return (
        <>
          <Field label="Row axis">
            <Select value={w.rowKind ?? "metric_nm"} options={ROW_KINDS} onChange={(v) => updateWidget(w.id, { rowKind: v as any } as any)} />
          </Field>
          <Field label="Metric" hint="Blank = all">
            <Select value={w.metricName ?? ""} options={metricNames} onChange={(v) => updateWidget(w.id, { metricName: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="OPU" hint="Blank = global filter">
            <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Site" hint="Blank = all">
            <Select value={w.site ?? ""} options={sites} onChange={(v) => updateWidget(w.id, { site: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Brand" hint="Blank = all">
            <Select value={w.brand ?? ""} options={brands} onChange={(v) => updateWidget(w.id, { brand: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Category" hint="Blank = all">
            <Select value={w.category ?? ""} options={categories} onChange={(v) => updateWidget(w.id, { category: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Range" hint="Blank = RM (rolling month)">
            <Select value={w.rangeCd ?? ""} options={ranges} onChange={(v) => updateWidget(w.id, { rangeCd: v || undefined } as any)} allowEmpty />
          </Field>
        </>
      );
    case "metrics":
      return (
        <>
          <Field label="Metric name (substring)">
            <input value={w.metricName ?? ""} onChange={(e) => updateWidget(w.id, { metricName: e.target.value || undefined } as any)} className="ctl" />
          </Field>
          <Field label="OPU" hint="Blank = all">
            <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Brand" hint="Blank = all">
            <Select value={w.brand ?? ""} options={brands} onChange={(v) => updateWidget(w.id, { brand: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Category" hint="Blank = all">
            <Select value={w.category ?? ""} options={categories} onChange={(v) => updateWidget(w.id, { category: v || undefined } as any)} allowEmpty />
          </Field>
        </>
      );
    case "entities":
      return (
        <Field label="Entity kind">
          <Select value={w.entityKind} options={ENTITY_KINDS} onChange={(v) => updateWidget(w.id, { entityKind: v as any } as any)} />
        </Field>
      );
    case "table": {
      const tableKind = w.tableKind ?? "metrics";
      const columns = w.columns ?? (tableKind === "entities" ? ENTITY_TABLE_COLUMNS : METRIC_TABLE_COLUMNS.slice(0, 7));
      return (
        <>
          <Field label="Table source">
            <Select value={tableKind} options={TABLE_KINDS} onChange={(v) => updateWidget(w.id, { tableKind: v as any, columns: v === "entities" ? ENTITY_TABLE_COLUMNS : METRIC_TABLE_COLUMNS.slice(0, 7) } as any)} />
          </Field>
          {tableKind === "entities" ? (
            <Field label="Entity kind">
              <Select value={w.entityKind ?? "metric"} options={ENTITY_KINDS} onChange={(v) => updateWidget(w.id, { entityKind: v as any } as any)} />
            </Field>
          ) : (
            <>
              <Field label="Metric name (substring)">
                <input value={w.metricName ?? ""} onChange={(e) => updateWidget(w.id, { metricName: e.target.value || undefined } as any)} className="ctl" />
              </Field>
              <Field label="OPU" hint="Blank = global filter">
                <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
              </Field>
              <Field label="Brand" hint="Blank = all">
                <Select value={w.brand ?? ""} options={brands} onChange={(v) => updateWidget(w.id, { brand: v || undefined } as any)} allowEmpty />
              </Field>
              <Field label="Category" hint="Blank = global filter">
                <Select value={w.category ?? ""} options={categories} onChange={(v) => updateWidget(w.id, { category: v || undefined } as any)} allowEmpty />
              </Field>
            </>
          )}
          <Field label="Columns" hint="One field per line">
            <textarea
              value={columns.join("\n")}
              onChange={(e) => updateWidget(w.id, { columns: e.target.value.split(/\n/).map((s) => s.trim()).filter(Boolean) } as any)}
              rows={5}
              className="ctl"
            />
          </Field>
          <Field label="Limit">
            <input
              type="number"
              min={1}
              max={200}
              value={w.limit ?? 100}
              onChange={(e) => updateWidget(w.id, { limit: Math.max(1, Math.min(200, parseInt(e.target.value, 10) || 100)) } as any)}
              className="ctl ctl-num"
            />
          </Field>
          <Field label="Sort field" hint="Optional">
            <input
              value={w.sort?.field ?? ""}
              onChange={(e) => updateWidget(w.id, { sort: e.target.value ? { field: e.target.value, direction: w.sort?.direction ?? "asc" } : undefined } as any)}
              className="ctl"
            />
          </Field>
          <Field label="Sort direction">
            <Select value={w.sort?.direction ?? "asc"} options={["asc", "desc"]} onChange={(v) => updateWidget(w.id, { sort: { field: w.sort?.field || columns[0] || "metric", direction: v as "asc" | "desc" } } as any)} />
          </Field>
        </>
      );
    }
    case "chart":
      return (
        <>
          <ChartSourceField widget={w} defaultMetric={w.metricName || metricNames[0] || ""} />
          <Field label="Chart type">
            <Select value={w.chartType} options={POWER_CHART_TYPES} onChange={(v) => updateWidget(w.id, { chartType: v as any } as any)} />
          </Field>
          <Field label="Metric">
            <Select value={w.metricName} options={metricNames} onChange={(v) => updateWidget(w.id, { metricName: v } as any)} />
          </Field>
          <Field label="Dimension" hint="Set = value per entity · blank = over time">
            <Select
              value={w.dimension ?? ""}
              options={CHART_DIMENSIONS}
              allowEmpty
              emptyLabel="(over time)"
              onChange={(v) => updateWidget(w.id, { dimension: (v || undefined) as any } as any)}
            />
          </Field>
          <Field label="OPU" hint="Blank = global filter">
            <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Site" hint="Blank = any">
            <Select value={w.site ?? ""} options={sites} onChange={(v) => updateWidget(w.id, { site: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Range" hint="Blank = all">
            <Select value={w.rangeCd ?? ""} options={ranges} onChange={(v) => updateWidget(w.id, { rangeCd: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="Top N" hint="Category charts only">
            <NumberInput label="rows" value={w.limit ?? 10} onChange={(v) => updateWidget(w.id, { limit: Math.max(2, Math.min(40, v)) } as any)} />
          </Field>
          <Field label="Chart color" hint="overrides the dashboard accent">
            <div className="flex items-center gap-2">
              <ColorInput
                value={w.color ?? "#7fd6b8"}
                onCommit={(v) => updateWidget(w.id, { color: v } as any)}
                className="h-7 w-10 cursor-pointer rounded border border-[var(--line-hi)] bg-transparent p-0.5"
              />
              {w.color && (
                <button
                  type="button"
                  onClick={() => updateWidget(w.id, { color: undefined } as any)}
                  className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--muted)] hover:text-[var(--bone-soft)]"
                >
                  Reset
                </button>
              )}
            </div>
          </Field>
        </>
      );
    case "decomp":
      return (
        <>
          <Field label="Metric" hint="Blank = all metrics">
            <Select value={w.metricName ?? ""} options={metricNames} onChange={(v) => updateWidget(w.id, { metricName: v || undefined } as any)} allowEmpty />
          </Field>
          <Field label="OPU" hint="Blank = global filter">
            <Select value={w.opu ?? ""} options={opus} onChange={(v) => updateWidget(w.id, { opu: v || undefined } as any)} allowEmpty />
          </Field>
        </>
      );
    case "dbxChart":
      return (
        <>
          <Field label="Table">
            <Select value={w.table} options={tables} onChange={(v) => updateWidget(w.id, { table: v } as Partial<Widget>)} />
          </Field>
          <Field label="Chart type">
            <Select value={w.chartType} options={CHART_TYPES} onChange={(v) => updateWidget(w.id, { chartType: v as "line" | "bar" | "pie" } as Partial<Widget>)} />
          </Field>
          <Field label="X column">
            <input value={w.xColumn} onChange={(e) => updateWidget(w.id, { xColumn: e.target.value } as Partial<Widget>)} className="ctl" />
          </Field>
          <Field label="Y column">
            <input value={w.yColumn} onChange={(e) => updateWidget(w.id, { yColumn: e.target.value } as Partial<Widget>)} className="ctl" />
          </Field>
          <Field label="Series column" hint="Optional — splits into multiple lines/bars">
            <input value={w.seriesColumn ?? ""} onChange={(e) => updateWidget(w.id, { seriesColumn: e.target.value || undefined } as Partial<Widget>)} className="ctl" />
          </Field>
          <Field label="Order" hint="e.g. start_date or start_date.desc">
            <input value={w.order ?? ""} onChange={(e) => updateWidget(w.id, { order: e.target.value || undefined } as Partial<Widget>)} className="ctl" />
          </Field>
          <Field label="Filters" hint="One per line: column|operator|value">
            <textarea
              value={filtersToText(w.filters)}
              onChange={(e) => updateWidget(w.id, { filters: textToFilters(e.target.value) } as Partial<Widget>)}
              rows={4}
              className="ctl"
            />
          </Field>
          <Field label="Limit">
            <NumberInput label="rows" value={w.limit ?? 200} onChange={(v) => updateWidget(w.id, { limit: Math.max(1, Math.min(5000, v)) } as Partial<Widget>)} />
          </Field>
        </>
      );
    case "dbxTable":
      return (
        <>
          <Field label="Table">
            <Select value={w.table} options={tables} onChange={(v) => updateWidget(w.id, { table: v } as Partial<Widget>)} />
          </Field>
          <Field label="Columns" hint="One field per line; blank = all approved columns">
            <textarea
              value={(w.columns ?? []).join("\n")}
              onChange={(e) => updateWidget(w.id, { columns: e.target.value.split(/\n/).map((s) => s.trim()).filter(Boolean) } as Partial<Widget>)}
              rows={5}
              className="ctl"
            />
          </Field>
          <Field label="Order" hint="e.g. opened_dt.desc">
            <input value={w.order ?? ""} onChange={(e) => updateWidget(w.id, { order: e.target.value || undefined } as Partial<Widget>)} className="ctl" />
          </Field>
          <Field label="Filters" hint="One per line: column|operator|value">
            <textarea
              value={filtersToText(w.filters)}
              onChange={(e) => updateWidget(w.id, { filters: textToFilters(e.target.value) } as Partial<Widget>)}
              rows={4}
              className="ctl"
            />
          </Field>
          <Field label="Limit">
            <input
              type="number"
              min={1}
              max={5000}
              value={w.limit ?? 100}
              onChange={(e) => updateWidget(w.id, { limit: Math.max(1, Math.min(5000, parseInt(e.target.value, 10) || 100)) } as Partial<Widget>)}
              className="ctl ctl-num"
            />
          </Field>
        </>
      );
    case "note":
      return (
        <Field label="Markdown">
          <textarea
            value={w.markdown}
            onChange={(e) => updateWidget(w.id, { markdown: e.target.value } as any)}
            rows={6}
            className="ctl"
          />
        </Field>
      );
    case "staticSnapshot":
      return (
        <p className="text-[12.5px] text-[var(--muted-hi)]">
          Ingested as-is from a source report. This widget is a static snapshot, not a live query — it isn&apos;t editable here.
        </p>
      );
    case "bridgeChart":
    case "bridgeTable":
    case "bridgeCard":
      return (
        <>
          {w.kind === "bridgeChart" ? (
            <ChartSourceField widget={w} defaultMetric={metricNames[0] || ""} />
          ) : (
            <p className="text-[12.5px] text-[var(--muted-hi)]">
              Ingested from a Source Bridge report — a live query against the human-confirmed source table.
            </p>
          )}
          {w.kind === "bridgeChart" && (
            <Field label="Chart type" hint="re-renders the same live query">
              <Select value={w.chartType} options={BRIDGE_CHART_TYPES} onChange={(v) => updateWidget(w.id, { chartType: v as any } as Partial<Widget>)} />
            </Field>
          )}
          {w.kind === "bridgeChart" && <BridgeChartBindingFields widget={w} />}
          {w.kind === "bridgeTable" && <BridgeColumnsEditor widget={w} />}
          {w.kind === "bridgeChart" && (
            <Field label="Chart color" hint="overrides the dashboard accent">
              <div className="flex items-center gap-2">
                <ColorInput
                  value={w.color ?? "#7fd6b8"}
                  onCommit={(v) => updateWidget(w.id, { color: v } as Partial<Widget>)}
                  className="h-7 w-10 cursor-pointer rounded border border-[var(--line-hi)] bg-transparent p-0.5"
                />
                {w.color && (
                  <button
                    type="button"
                    onClick={() => updateWidget(w.id, { color: undefined } as Partial<Widget>)}
                    className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--muted)] hover:text-[var(--bone-soft)]"
                  >
                    Reset
                  </button>
                )}
              </div>
            </Field>
          )}
          <BridgeDateFilterField widget={w} />
        </>
      );
  }
  return null;
}

const COLUMN_TRANSFORMS = [
  { value: "", label: "raw value" },
  { value: "minmax", label: "normalize 0–100" },
  { value: "pctTotal", label: "% of total" },
  { value: "zscore", label: "z-score" },
] as const;

/** Per-column display controls for an ingested table widget: visibility,
 * header rename, and a numeric transform (normalization) applied live on the
 * dashboard — the "adjust columns without rebuilding through the canvas"
 * request. Transforms are presentational (client-side over the fetched rows)
 * and disclosed in the column header by the renderer. */
function BridgeColumnsEditor({ widget }: Readonly<{ widget: Extract<Widget, { kind: "bridgeTable" }> }>) {
  const hidden = new Set(widget.hiddenColumns ?? []);
  const labels = widget.columnLabels ?? {};
  const transforms = widget.columnTransforms ?? {};

  const setHidden = (column: string, hide: boolean) => {
    const next = new Set(widget.hiddenColumns ?? []);
    if (hide) next.add(column);
    else next.delete(column);
    updateWidget(widget.id, { hiddenColumns: next.size > 0 ? Array.from(next) : undefined } as Partial<Widget>);
  };
  const setLabel = (column: string, label: string) => {
    const next = { ...labels };
    if (label.trim() && label.trim() !== column) next[column] = label.trim();
    else delete next[column];
    updateWidget(widget.id, { columnLabels: Object.keys(next).length > 0 ? next : undefined } as Partial<Widget>);
  };
  const setTransform = (column: string, transform: string) => {
    const next = { ...transforms };
    if (transform === "minmax" || transform === "pctTotal" || transform === "zscore") next[column] = transform;
    else delete next[column];
    updateWidget(widget.id, { columnTransforms: Object.keys(next).length > 0 ? next : undefined } as Partial<Widget>);
  };

  return (
    <Field label="Columns" hint="show/hide, rename, or normalize — applies live, headers disclose any transform">
      <div className="flex flex-col gap-1 max-h-[300px] overflow-auto rounded border border-[var(--line)] p-1.5">
        {widget.columns.map((column) => (
          <div key={column} className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={!hidden.has(column)}
              onChange={(e) => setHidden(column, !e.target.checked)}
              title={hidden.has(column) ? "Show column" : "Hide column"}
              className="accent-[var(--mint)] shrink-0"
            />
            <input
              type="text"
              defaultValue={labels[column] ?? column}
              title={`Source column: ${column}`}
              onBlur={(e) => setLabel(column, e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") setLabel(column, (e.target as HTMLInputElement).value);
              }}
              className="min-w-0 flex-1 bg-transparent border border-[var(--line)] rounded px-1.5 py-0.5 text-[11.5px] text-[var(--bone)] focus:border-[var(--mint)] outline-none"
            />
            <select
              value={transforms[column] ?? ""}
              onChange={(e) => setTransform(column, e.target.value)}
              title="Numeric display transform"
              className="w-[118px] shrink-0 bg-transparent border border-[var(--line)] rounded px-1 py-0.5 text-[10.5px] text-[var(--bone-soft)] focus:border-[var(--mint)] outline-none cursor-pointer"
            >
              {COLUMN_TRANSFORMS.map((t) => (
                <option key={t.value} value={t.value} className="bg-[var(--ink-soft)]">{t.label}</option>
              ))}
            </select>
          </div>
        ))}
      </div>
    </Field>
  );
}

function BridgeDateFilterField({
  widget,
}: Readonly<{ widget: Extract<Widget, { kind: "bridgeChart" | "bridgeTable" | "bridgeCard" }> }>) {
  const describe = useBridgeDescribe(widget.schema_name, widget.table);
  const columns = describe.data?.columns ?? [];
  // Date/timestamp-typed columns first (the common case), but fall back to
  // every real column — Postgres's DATE_TRUNC-friendly types aren't the only
  // way a "date" ends up stored, and a wrong guess here just means the fetch
  // route rejects it with a clear reason, never silently mis-filters.
  const dateColumns = columns.filter((c) => /date|timestamp/i.test(c.data_type)).map((c) => c.name);
  const options = dateColumns.length > 0 ? dateColumns : columns.map((c) => c.name);
  return (
    <Field
      label="Date filter column"
      hint="applies the dashboard's date range"
    >
      <Select
        value={widget.dateFilterColumn ?? ""}
        options={options}
        allowEmpty
        emptyLabel="(none — ignores date range)"
        onChange={(v) => updateWidget(widget.id, { dateFilterColumn: v || undefined } as Partial<Widget>)}
      />
    </Field>
  );
}

function Select({
  value, options, onChange, allowEmpty, emptyLabel = "(global)",
}: Readonly<{ value: string; options: string[]; onChange: (v: string) => void; allowEmpty?: boolean; emptyLabel?: string }>) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="ctl cursor-pointer"
    >
      {allowEmpty && <option value="" className="bg-[var(--ink-soft)]">{emptyLabel}</option>}
      {options.map((o) => (
        <option key={o} value={o} className="bg-[var(--ink-soft)]">{o}</option>
      ))}
    </select>
  );
}

function humanKind(k: string): string { return k.charAt(0).toUpperCase() + k.slice(1); }
