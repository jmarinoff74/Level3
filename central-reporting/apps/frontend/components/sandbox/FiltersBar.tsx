"use client";

/**
 * Global metric-warehouse filter slicers, sitting above the canvas. Widgets
 * that have their own value for a field win; widgets that leave it blank
 * inherit from here.
 */

import { Filter, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { clearFilters, setAccentColor, setCustomFilterValue, setDaysLateBasis, setFilters, setLateToleranceDays, syncSeededCustomFilters, useSandbox } from "@/lib/sandbox-store";
import { useBridgeFilterCandidates, useEntities } from "@/lib/use-reporting-api";
import { ColorInput } from "./ColorInput";
import { dashboardFilterContext } from "@/lib/dashboard-filter-context";
import { activeReportPage, deriveReportPages, useSelectedPage } from "@/lib/dashboard-pages";
import { presetRange } from "@/lib/dashboard-dates";

const BRIDGE_KINDS = new Set(["bridgeChart", "bridgeTable", "bridgeCard", "bridgeMatrix"]);
const NON_METRIC_KINDS = new Set([...BRIDGE_KINDS, "note", "staticSnapshot", "dbxChart", "dbxTable", "decomp"]);

const DATE_PRESETS = [
  { label: "3M", months: 3 },
  { label: "6M", months: 6 },
  { label: "12M", months: 12 },
] as const;

export function FiltersBar() {
  const dash = useSandbox();
  const f = dash.filters;
  // Dynamic filters: the warehouse slicers only render when a widget on THIS
  // dashboard actually consumes them (metric-family widgets); a bridge-only
  // dashboard (an ingested PowerBI report) shows its own custom filter chips
  // instead — dimensions from its ingested dataset, seeded at ingest or
  // configured by the agent (configure_dashboard_filters).
  const usesWarehouseDims = dash.widgets.some((w) => !NON_METRIC_KINDS.has(w.kind));
  const customFilters = dash.customFilters ?? [];

  // PowerBI-slicer parity: as soon as this dashboard holds ANY bridge widget
  // (ingested, added from the widget menu, or added by the agent), poll the
  // live filter-candidates feed for that widget's schema and reconcile the
  // seeded chips — chips appear/refresh/retire with the data and the widget
  // set, never frozen at ingest. Manually-configured chips are left alone.
  const bridgeSchema = useMemo(() => {
    for (const w of dash.widgets) {
      if (!BRIDGE_KINDS.has(w.kind)) continue;
      const b = w as { schema_name?: string; pack?: string };
      if (b.schema_name) return b.schema_name;
      if (b.pack) return "po_adh"; // curated packs are the PO-adherence family
    }
    return null;
  }, [dash.widgets]);
  const selectedPage = useSelectedPage(dash.id);
  const visibleWidgets = activeReportPage(deriveReportPages(dash.widgets), selectedPage)?.widgets ?? dash.widgets;
  const dependentFilters = bridgeSchema === "po_adh";
  const filterCandidates = useBridgeFilterCandidates(
    bridgeSchema, dependentFilters ? dashboardFilterContext(dash, visibleWidgets) : undefined,
  );
  useEffect(() => {
    if (filterCandidates.data) syncSeededCustomFilters(filterCandidates.data.filters);
    // dash.id: re-reconcile when the user switches to another dashboard that
    // shares the same (SWR-cached) candidate feed.
  }, [filterCandidates.data, dash.id]);

  // Days-Late basis dropdown — only meaningful when the dashboard carries
  // Material Delivered widgets (an MD pack or an updated-basis fallback
  // expression): requested ORIGINAL vs requested UPDATED delivery date.
  const hasBasisAwareWidgets = dash.widgets.some(
    (w) => ("pack" in w && typeof w.pack === "string" && w.pack.startsWith("md_"))
      || ("valueExprUpdated" in w && !!w.valueExprUpdated),
  );

  // Each slicer excludes its own current value but includes the other active
  // slicers. This prevents the global dashboard filters from offering a dead
  // combination before it is selected.
  const periods = useEntities("period", undefined, { opu: f.opu, category: f.category, site: f.site, brand: f.brand, hasActual: true }, usesWarehouseDims);
  const opus = useEntities("opu", undefined, { category: f.category, period: f.period, site: f.site, brand: f.brand, hasActual: true }, usesWarehouseDims);
  const categories = useEntities("category", undefined, { opu: f.opu, period: f.period, site: f.site, brand: f.brand, hasActual: true }, usesWarehouseDims);
  const sites = useEntities("site", undefined, { opu: f.opu, category: f.category, period: f.period, brand: f.brand, hasActual: true }, usesWarehouseDims);
  const brands = useEntities("brand", undefined, { opu: f.opu, category: f.category, period: f.period, site: f.site, hasActual: true }, usesWarehouseDims);

  const periodOptions = useMemo(() => (periods.data ?? []).slice(0, 24).sort((a, b) => b.value.localeCompare(a.value)), [periods.data]);
  const opuOptions = useMemo(() => opus.data ?? [], [opus.data]);
  const categoryOptions = useMemo(() => categories.data ?? [], [categories.data]);
  const siteOptions = useMemo(() => (sites.data ?? []).slice(0, 100), [sites.data]);
  const brandOptions = useMemo(() => brands.data ?? [], [brands.data]);

  // Saved dashboards can contain a combination that was valid before the
  // latest data refresh. Repair those stale global selections instead of
  // leaving the user on an empty dashboard.
  useEffect(() => {
    const patch: { period?: undefined; opu?: undefined; category?: undefined; site?: undefined; brand?: undefined } = {};
    if (f.period && periods.data && !periodOptions.some((option) => option.value === f.period)) patch.period = undefined;
    if (f.opu && opus.data && !opuOptions.some((option) => option.value === f.opu)) patch.opu = undefined;
    if (f.category && categories.data && !categoryOptions.some((option) => option.value === f.category)) patch.category = undefined;
    if (f.site && sites.data && !siteOptions.some((option) => option.value === f.site)) patch.site = undefined;
    if (f.brand && brands.data && !brandOptions.some((option) => option.value === f.brand)) patch.brand = undefined;
    if (Object.keys(patch).length > 0) setFilters(patch);
  }, [brandOptions, brands.data, categories.data, categoryOptions, f.brand, f.category, f.opu, f.period, f.site, opuOptions, opus.data, periodOptions, periods.data, siteOptions, sites.data]);

  const activeFilters = ([
    ["Period", f.period, "period"],
    ["OPU", f.opu, "opu"],
    ["Category", f.category, "category"],
    ["Site", f.site, "site"],
    ["Brand", f.brand, "brand"],
  ] as const).filter(([, value]) => !!value);

  const activePreset = DATE_PRESETS.find((p) => {
    const r = presetRange(p.months);
    return f.dateStart === r.start && f.dateEnd === r.end;
  });
  const dateRangeActive = Boolean(f.dateStart || f.dateEnd);

  return (
    <div className="surface-soft px-3 py-2 flex flex-wrap items-center gap-2">
      <div className="flex items-center gap-1.5 text-[var(--muted-hi)] px-1">
        <Filter size={12} />
        <span className="kicker">[ Filters ]</span>
      </div>

      {usesWarehouseDims && (
        <>
          <Slicer label="Period"   value={f.period ?? ""}   options={periodOptions}   onChange={(v) => setFilters({ period: v || undefined })} />
          <Slicer label="OPU"      value={f.opu ?? ""}      options={opuOptions}      onChange={(v) => setFilters({ opu: v || undefined })} />
          <Slicer label="Category" value={f.category ?? ""} options={categoryOptions} onChange={(v) => setFilters({ category: v || undefined })} />
          <Slicer label="Site"     value={f.site ?? ""}     options={siteOptions}     onChange={(v) => setFilters({ site: v || undefined })} />
          <Slicer label="Brand"    value={f.brand ?? ""}    options={brandOptions}    onChange={(v) => setFilters({ brand: v || undefined })} />
        </>
      )}

      {customFilters.map((cf) => (
        <label key={cf.id} className="flex items-center gap-1.5 text-[11px] text-[var(--bone-soft)]">
          <span className="font-mono text-[10px] tracking-wider uppercase text-[var(--muted)]">{cf.label}</span>
          {cf.freeText ? (
            <input
              type="text"
              key={`${dash.id}:${cf.id}:${cf.value ?? ""}`}
              defaultValue={cf.value ?? ""}
              placeholder="exact value…"
              onKeyDown={(e) => {
                if (e.key === "Enter") setCustomFilterValue(cf.id, (e.target as HTMLInputElement).value.trim() || undefined);
              }}
              onBlur={(e) => setCustomFilterValue(cf.id, e.target.value.trim() || undefined)}
              className="bg-transparent border border-[var(--line-hi)] rounded-md px-2 py-1 text-[11.5px] text-[var(--bone)] hover:border-[var(--bone-soft)] focus:border-[var(--mint)] outline-none w-[150px]"
            />
          ) : (
            <select
              value={cf.value ?? ""}
              disabled={dependentFilters && !filterCandidates.data}
              aria-busy={dependentFilters && filterCandidates.isValidating}
              onChange={(e) => setCustomFilterValue(cf.id, e.target.value || undefined)}
              className="bg-transparent border border-[var(--line-hi)] rounded-md px-2 py-1 text-[11.5px] text-[var(--bone)] hover:border-[var(--bone-soft)] focus:border-[var(--mint)] outline-none cursor-pointer max-w-[220px]"
            >
              <option value="" className="bg-[var(--ink-soft)]">all</option>
              {cf.value && !cf.options.includes(cf.value) && (
                <option value={cf.value}>{cf.value} — unavailable with current filters</option>
              )}
              {[...cf.options].sort((a, b) => a.localeCompare(b, "en", { sensitivity: "base" })).map((option) => (
                <option key={option} value={option} className="bg-[var(--ink-soft)]">{option}</option>
              ))}
            </select>
          )}
        </label>
      ))}

      {dependentFilters && filterCandidates.isLoading && <span role="status" className="text-xs text-[var(--muted)]">Updating filter options…</span>}
      {dependentFilters && filterCandidates.error && (
        <span role="alert" title={filterCandidates.error instanceof Error ? filterCandidates.error.message : undefined} className="text-xs text-[var(--coral)]">
          Could not update filter options. Selections were kept. <button type="button" onClick={() => void filterCandidates.mutate()}>Retry</button>
        </span>
      )}

      {hasBasisAwareWidgets && (
        <label
          className="flex items-center gap-1.5 text-[11px] text-[var(--bone-soft)]"
          title="Which requested delivery date the Material Delivered Days-Late figures measure against"
        >
          <span className="font-mono text-[10px] tracking-wider uppercase text-[var(--muted)]">Days late vs</span>
          <select
            value={dash.daysLateBasis ?? "orig"}
            onChange={(e) => setDaysLateBasis(e.target.value === "upd" ? "upd" : "orig")}
            className="bg-transparent border border-[var(--line-hi)] rounded-md px-2 py-1 text-[11.5px] text-[var(--bone)] hover:border-[var(--bone-soft)] focus:border-[var(--mint)] outline-none cursor-pointer"
          >
            <option value="orig" className="bg-[var(--ink-soft)]">Requested original date</option>
            <option value="upd" className="bg-[var(--ink-soft)]">Requested updated date</option>
          </select>
        </label>
      )}

      {hasBasisAwareWidgets && (
        <ToleranceSlider value={dash.lateToleranceDays ?? 0} onCommit={setLateToleranceDays} />
      )}

      <div className="flex items-center gap-1.5 border-l border-[var(--line)] pl-2 ml-1">
        <span className="font-mono text-[10px] tracking-wider uppercase text-[var(--muted)]">Date</span>
        <div className="inline-flex rounded-md border border-[var(--line-hi)] p-0.5">
          {DATE_PRESETS.map((p) => (
            <button
              key={p.label}
              onClick={() => {
                const r = presetRange(p.months);
                setFilters({ dateStart: r.start, dateEnd: r.end });
              }}
              title={`Last ${p.months} months — applies only to widgets that name a date column`}
              className={`rounded px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider transition-colors ${
                activePreset?.label === p.label
                  ? "bg-[var(--mint)]/15 text-[var(--mint)]"
                  : "text-[var(--muted-hi)] hover:text-[var(--bone-soft)]"
              }`}
            >
              {p.label}
            </button>
          ))}
        </div>
        <input
          type="date"
          value={f.dateStart ?? ""}
          onChange={(e) => setFilters({ dateStart: e.target.value || undefined })}
          className="bg-transparent border border-[var(--line-hi)] rounded-md px-2 py-1 text-[11.5px] text-[var(--bone)] hover:border-[var(--bone-soft)] focus:border-[var(--mint)] outline-none"
        />
        <span className="text-[var(--muted)]">→</span>
        <input
          type="date"
          value={f.dateEnd ?? ""}
          onChange={(e) => setFilters({ dateEnd: e.target.value || undefined })}
          className="bg-transparent border border-[var(--line-hi)] rounded-md px-2 py-1 text-[11.5px] text-[var(--bone)] hover:border-[var(--bone-soft)] focus:border-[var(--mint)] outline-none"
        />
      </div>

      {(activeFilters.length > 0 || dateRangeActive || customFilters.some((cf) => cf.value)) && (
        <div className="flex flex-wrap gap-1.5 border-l border-[var(--line)] pl-2 ml-1">
          {customFilters.filter((cf) => cf.value).map((cf) => (
            <button
              key={cf.id}
              onClick={() => setCustomFilterValue(cf.id, undefined)}
              title={`Clear ${cf.label}`}
              className="inline-flex items-center gap-1 rounded-full border border-[var(--mint)]/35 bg-[var(--mint)]/10 px-2 py-1 text-[10px] text-[var(--bone-soft)] hover:border-[var(--coral)] hover:text-[var(--coral)]"
            >
              <span className="font-mono uppercase tracking-wider text-[var(--muted)]">{cf.label}</span>
              <span className="max-w-[100px] truncate">{cf.value}</span>
              <X size={10} />
            </button>
          ))}
          {activeFilters.map(([label, value, key]) => (
            <button
              key={key}
              onClick={() => setFilters({ [key]: undefined })}
              title={`Clear ${label}`}
              className="inline-flex items-center gap-1 rounded-full border border-[var(--mint)]/35 bg-[var(--mint)]/10 px-2 py-1 text-[10px] text-[var(--bone-soft)] hover:border-[var(--coral)] hover:text-[var(--coral)]"
            >
              <span className="font-mono uppercase tracking-wider text-[var(--muted)]">{label}</span>
              <span className="max-w-[100px] truncate">{value}</span>
              <X size={10} />
            </button>
          ))}
          {dateRangeActive && (
            <button
              onClick={() => setFilters({ dateStart: undefined, dateEnd: undefined })}
              title="Clear date range"
              className="inline-flex items-center gap-1 rounded-full border border-[var(--mint)]/35 bg-[var(--mint)]/10 px-2 py-1 text-[10px] text-[var(--bone-soft)] hover:border-[var(--coral)] hover:text-[var(--coral)]"
            >
              <span className="font-mono uppercase tracking-wider text-[var(--muted)]">Date</span>
              <span className="max-w-[160px] truncate">{f.dateStart ?? "…"} → {f.dateEnd ?? "…"}</span>
              <X size={10} />
            </button>
          )}
        </div>
      )}

      <div className="flex-1 min-w-2" />

      <label className="flex items-center gap-1.5" title="Dashboard-wide chart color — individual widgets can override it in their properties">
        <span className="font-mono text-[10px] tracking-wider uppercase text-[var(--muted)]">Accent</span>
        <ColorInput
          value={dash.accentColor ?? "#7af3d0"}
          onCommit={setAccentColor}
          className="h-6 w-8 cursor-pointer rounded border border-[var(--line-hi)] bg-transparent p-0.5"
        />
        {dash.accentColor && (
          <button
            onClick={() => setAccentColor(undefined)}
            className="font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--muted)] hover:text-[var(--bone-soft)]"
            title="Reset to theme default"
          >
            <X size={10} />
          </button>
        )}
      </label>

      {(activeFilters.length > 0 || dateRangeActive || customFilters.some((cf) => cf.value)) && (
        <button
          onClick={() => clearFilters()}
          className="flex items-center gap-1.5 font-mono text-[10px] tracking-[0.16em] uppercase text-[var(--muted-hi)] hover:text-[var(--coral)] px-2 py-1 rounded-md hover:bg-[var(--surface-hi)]/40 transition-colors"
        >
          <X size={11} />
          Clear filters
        </button>
      )}
    </div>
  );
}

/** Late-tolerance slider: drag updates the label live, the query fires only
 * on release so a 0→15 drag costs one refetch, not fifteen. */
export function ToleranceSlider({
  value, onCommit, max = 15,
}: Readonly<{ value: number; onCommit: (days: number) => void; max?: number }>) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  const commit = () => { if (draft !== value) onCommit(draft); };
  return (
    <label
      className="flex items-center gap-1.5 text-[11px] text-[var(--bone-soft)]"
      title="Deliveries up to this many calendar days past the requested date still count as on time"
    >
      <span className="font-mono text-[10px] tracking-wider uppercase text-[var(--muted)]">Late tolerance</span>
      <input
        type="range"
        min={0}
        max={max}
        step={1}
        value={draft}
        onChange={(e) => setDraft(Number(e.target.value))}
        onPointerUp={commit}
        onKeyUp={commit}
        onBlur={commit}
        className="w-[110px] accent-[var(--mint)] cursor-pointer"
      />
      <span className={`font-mono text-[11px] w-[38px] ${draft > 0 ? "text-[var(--mint)]" : "text-[var(--muted)]"}`}>
        {draft === 0 ? "0d" : `+${draft}d`}
      </span>
    </label>
  );
}

function Slicer({
  label, value, options, onChange,
}: Readonly<{ label: string; value: string; options: { value: string; frequency: number }[]; onChange: (v: string) => void }>) {
  return (
    <label className="flex items-center gap-1.5 text-[11px] text-[var(--bone-soft)]">
      <span className="font-mono text-[10px] tracking-wider uppercase text-[var(--muted)]">{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="bg-transparent border border-[var(--line-hi)] rounded-md px-2 py-1 text-[11.5px] text-[var(--bone)] hover:border-[var(--bone-soft)] focus:border-[var(--mint)] outline-none cursor-pointer max-w-[220px]"
      >
        <option value="" className="bg-[var(--ink-soft)]">all</option>
        {options.map((option) => (
          <option key={option.value} value={option.value} className="bg-[var(--ink-soft)]">
            {option.value} ({option.frequency.toLocaleString()})
          </option>
        ))}
      </select>
    </label>
  );
}
