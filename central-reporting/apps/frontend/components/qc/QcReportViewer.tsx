"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ChevronDown, Info, Search, X } from "lucide-react";
import { useTheme } from "@/lib/theme-state";
import { readOneWidgets, type OneWidget } from "@/lib/one-dashboarding-api";
import {
  dispatchReport, fetchFilterOptions, getReportDefinition,
  type CrossFilter, type FilterOptions, type FilterState, type ReportDefinition, type ReportFilter,
  type ReportPage, type ReportVisual, type RowAction, type VisualResult,
} from "@/lib/reports-api";
import { QcBreadcrumb, QcFrame, QcState } from "./QcFrame";
import { chartOptions, formatValue } from "./qc-report-charts";
import styles from "./QcReports.module.css";
import qc from "./QcWorkspace.module.css";

const GenericChart = dynamic(() => import("@/components/GenericChart").then((m) => ({ default: m.GenericChart })), { ssr: false });

const FILTER_DEBOUNCE_MS = 300;

function parse<T>(raw: string | null, fallback: T): T {
  if (!raw) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function defaults(page: ReportPage | undefined): FilterState {
  const state: FilterState = {};
  for (const item of page?.filters ?? []) if (item.default.length) state[item.id] = item.default;
  return state;
}

function pageLayout(page: ReportPage | undefined, definition: ReportDefinition | null, records: OneWidget[]) {
  const one = new Map(records.map(record => [record.widget_id, record]));
  const ordered = [...(page?.visuals ?? [])]
    .map(visual => {
      const renderer = visual.widget_kind && definition?.widget_definitions?.[visual.widget_kind]?.template_config.renderer;
      const kind = renderer === "pie" ? "PIE_CHART" : renderer === "table" ? "TABLE" : visual.kind;
      const record = visual.widget_id ? one.get(visual.widget_id) : undefined;
      return { ...visual, kind, title: record?.widget_title ?? visual.title,
        grid: record?.config_metadata.layouts[0] ?? visual.grid };
    })
    .sort((a, b) => a.grid.y - b.grid.y || a.grid.x - b.grid.x);
  const ready = ordered.filter(visual => visual.status === "READY");
  return {
    actions: ready.filter(visual => visual.kind === "NAVIGATION_BUTTON" && visual.config?.action),
    metrics: ready.filter(visual => visual.kind === "KPI_CARD"),
    visuals: ready.filter(visual => visual.kind && !["KPI_CARD", "NAVIGATION_BUTTON", "NOTE"].includes(visual.kind)),
    notes: ready.filter(visual => visual.kind === "NOTE" && visual.config?.content),
    unavailable: ordered.filter(visual => visual.status !== "READY"),
  };
}

export function QcReportViewer() {
  const params = useSearchParams();
  const router = useRouter();
  const reportId = params.get("id") ?? "";
  const [definition, setDefinition] = useState<ReportDefinition | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  const history = useRef<string[]>([]);
  const pageFilters = useRef<Record<string, FilterState>>({});
  const [drillOrigin, setDrillOrigin] = useState<string | null>(null);
  const [actionPending, setActionPending] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    if (!reportId) return;
    history.current = [];
    pageFilters.current = {};
    setDrillOrigin(null);
    let live = true;
    setLoadError(null);
    getReportDefinition(reportId).then((d) => { if (live) setDefinition(d); }, (e) => { if (live) setLoadError(e); });
    return () => { live = false; };
  }, [reportId, attempt]);

  const page = definition?.pages.find((p) => p.id === params.get("page")) ?? definition?.pages[0];
  const [oneWidgets, setOneWidgets] = useState<OneWidget[]>([]);
  useEffect(() => {
    if (!page?.dashboard_id) return;
    const controller = new AbortController();
    void readOneWidgets(page.dashboard_id, controller.signal).then(
      records => { if (!controller.signal.aborted) setOneWidgets(records); },
      () => { if (!controller.signal.aborted) setOneWidgets([]); },
    );
    return () => controller.abort();
  }, [page?.dashboard_id]);
  const filterState = useMemo(() => parse<FilterState>(params.get("f"), defaults(page)), [params, page]);
  const cross = useMemo(() => parse<CrossFilter | null>(params.get("x"), null), [params]);

  const navigate = (next: { page?: string; f?: FilterState; x?: CrossFilter | null; back?: boolean }) => {
    if (next.page && page && next.page !== page.id) {
      if (next.back) history.current.pop();
      else history.current.push(page.id);
    }
    setActionError(null);
    const pageId = next.page ?? page?.id ?? "";
    const query = new URLSearchParams({ id: reportId, page: pageId });
    if (page) pageFilters.current[page.id] = filterState;
    const f = next.f ?? (next.page && next.page !== page?.id ? undefined : filterState);
    if (f && pageId) pageFilters.current[pageId] = f;
    if (f) query.set("f", JSON.stringify(f));
    const x = next.x === undefined ? (next.page && next.page !== page?.id ? null : cross) : next.x;
    if (x) query.set("x", JSON.stringify(x));
    router.replace(`/qc/reports/view?${query.toString()}`, { scroll: false });
  };

  const drill = async (visual: ReportVisual, action: RowAction, value: string | number | boolean) => {
    if (!definition || !page || actionPending) return;
    const location = window.location.href;
    setActionPending(true);
    setActionError(null);
    try {
      const next = await dispatchReport(reportId, {
        page_id: page.id, version: definition.version, widget_id: visual.id,
        filter_state: filterState, drill: { action_id: action.id, value },
        destination_filter_state: pageFilters.current[action.page_id],
      });
      if (window.location.href === location) {
        setDrillOrigin(page.id);
        navigate({ page: next.page_id, f: next.filter_state, x: null });
      }
    } catch (error) {
      if (window.location.href === location) {
        setActionError(error instanceof Error ? error.message : "The drill-through failed.");
      }
    } finally {
      setActionPending(false);
    }
  };

  const clickButton = async (visual: ReportVisual) => {
    if (!definition || !page || actionPending) return;
    const location = window.location.href;
    setActionPending(true);
    setActionError(null);
    try {
      const next = await dispatchReport(reportId, {
        page_id: page.id, version: definition.version, widget_id: visual.id,
        filter_state: filterState, previous_page_id: history.current.at(-1),
      });
      if (window.location.href === location) {
        navigate({ page: next.page_id, f: next.filter_state, x: null, back: visual.config?.action?.type === "back" });
      }
    } catch (error) {
      if (window.location.href === location) {
        setActionError(error instanceof Error ? error.message : "The button action failed.");
      }
    } finally {
      setActionPending(false);
    }
  };

  const { data, loading, error } = usePageData(definition, page, filterState, cross);
  const dataUnavailable = definition?.data_unavailable;
  const layout = pageLayout(page, definition, page?.dashboard_id ? oneWidgets : []);

  const renderVisual = (visual: ReportVisual, wide = false) => page && <VisualCard
    key={visual.id} visual={visual} result={dataUnavailable ? undefined : data[visual.id]} page={page} wide={wide} cross={cross}
    loading={!dataUnavailable && (loading.has(visual.id) || (!data[visual.id] && !error))}
    onDrill={visual.row_actions?.length ? (action, value) => void drill(visual, action, value) : undefined}
    onSelect={visual.cross_filter_targets.length ? (value, column) => {
      const same = cross?.visual_id === visual.id && cross.value === value && cross.column === column;
      navigate({ x: same ? null : { visual_id: visual.id, value, column } });
    } : undefined}
  />;

  if (!reportId) return <QcFrame><div className={qc.empty}>No report selected. <Link className={qc.textLink} href="/qc/reports">Open My Reports</Link></div></QcFrame>;
  return <QcFrame>
    <QcBreadcrumb title={definition?.title ?? "Report"} parent={{ href: "/qc/reports", label: "My Reports" }} />
    <QcState error={loadError} loading={!definition && !loadError} message="This report could not be opened." retry={() => setAttempt((n) => n + 1)} />
    {definition && page && <>
      <section className={styles.reportHead}>
        <div>
          <h1 className={styles.reportTitle}>{definition.title}</h1>
          {definition.draft && <p className={qc.hint}>Draft preview{definition.source && ` · ${definition.source.file_name}`}</p>}
        </div>
      </section>
      <nav className={styles.tabs} aria-label="Report pages">
        {definition.pages.map((p) => <button key={p.id} type="button" aria-current={p.id === page.id ? "page" : undefined}
          onClick={() => { setDrillOrigin(null); navigate({ page: p.id, f: pageFilters.current[p.id] }); }}>{p.name}</button>)}
      </nav>
      {dataUnavailable && <div className={qc.error} role="alert">
        Live report data is unavailable. You can still browse the saved pages.
        <button type="button" className={`${qc.button} ml-3`} onClick={() => setAttempt((n) => n + 1)}>Retry</button>
      </div>}
      {drillOrigin && <button type="button" className={styles.reportAction}
        onClick={() => {
          navigate({ page: drillOrigin, f: pageFilters.current[drillOrigin], x: null, back: true });
          setDrillOrigin(null);
        }}>Back to previous page</button>}
      {layout.actions.length > 0 && <div className={styles.actionBar} role="group" aria-label="Page actions">
        {layout.actions.map(visual => <button key={visual.id} className={styles.reportAction} type="button"
          disabled={actionPending || dataUnavailable} onClick={() => void clickButton(visual)}>{visual.title}</button>)}
      </div>}
      {!dataUnavailable && <div className={styles.filterBar}>
        {page.filters.map((item) => <FilterSelect key={item.id} definition={definition} filter={item} state={filterState}
          onChange={(values) => {
            const next = { ...filterState };
            if (values.length) next[item.id] = values; else delete next[item.id];
            navigate({ f: next });
          }} />)}
        {Object.keys(filterState).length > 0 && <button type="button" className={qc.textLink} onClick={() => navigate({ f: {} })}>Clear filters</button>}
        {cross && <CrossChip page={page} cross={cross} onClear={() => navigate({ x: null })} />}
        {loading.size > 0 && <span className={qc.hint} role="status">Updating {loading.size} visual{loading.size === 1 ? "" : "s"}…</span>}
      </div>}
      {!dataUnavailable && error ? <div className={qc.error} role="alert">The page data could not be loaded. {error instanceof Error ? error.message : ""}</div> : null}
      {actionError && <div className={qc.error} role="alert">{actionError}</div>}
      {layout.metrics.length > 0 && <section className={styles.metricGrid} aria-label="Key figures">
        {layout.metrics.map(visual => renderVisual(visual))}
      </section>}
      {layout.visuals.length > 0 && <div className={styles.reportGrid}>
        {layout.visuals.map(visual => renderVisual(visual, visual.kind === "TABLE" || visual.grid.w >= 9))}
      </div>}
      {(layout.notes.length > 0 || page.notes.length > 0) && <aside className={styles.reportNotes} aria-label="Report notes">
        {layout.notes.map(visual => <div key={visual.id} className={styles.note}>
          <h3>{visual.title}</h3><p>{visual.config?.content}</p>
        </div>)}
        {page.notes.map(note => <p key={note.id}>{note.text}</p>)}
      </aside>}
      {layout.unavailable.length > 0 && <details key={page.id} className={styles.unavailable}>
        <summary>{layout.unavailable.length} unavailable {layout.unavailable.length === 1 ? "widget" : "widgets"}</summary>
        <ul>{layout.unavailable.map(visual => <li key={visual.id}>
          <strong>{visual.title}</strong><span>{visual.reason || "This widget is unavailable in the draft."}</span>
        </li>)}</ul>
      </details>}
    </>}
  </QcFrame>;
}

function usePageData(definition: ReportDefinition | null, page: ReportPage | undefined, filterState: FilterState, cross: CrossFilter | null) {
  const [data, setData] = useState<Record<string, VisualResult>>({});
  const [loading, setLoading] = useState<Set<string>>(new Set());
  const [error, setError] = useState<unknown>(null);
  const last = useRef<{ base: string; page: string; cross: CrossFilter | null } | null>(null);
  const filterKey = JSON.stringify(filterState);
  const crossKey = JSON.stringify(cross);

  useEffect(() => {
    if (!definition || !page) return;
    if (definition.data_unavailable) {
      last.current = null;
      return;
    }
    const base = `${definition.report_id}:${definition.version}:${page.id}:${filterKey}`;
    const previous = last.current;
    // Only the cross filter moved: ask again for the visuals that react to it, and keep the rest.
    let visualIds: string[] | undefined;
    if (previous && previous.base === base) {
      const sourceIds = [previous.cross?.visual_id, cross?.visual_id];
      visualIds = [...new Set(page.visuals
        .filter((visual) => sourceIds.includes(visual.id))
        .flatMap((visual) => visual.cross_filter_targets))];
      if (!visualIds.length) {
        setLoading(new Set());
        setError(null);
        return;
      }
    }
    const ids = new Set(visualIds ?? page.visuals.filter((v) => v.kind !== "NAVIGATION_BUTTON" && v.kind !== "NOTE").map((v) => v.id));
    const controller = new AbortController();
    // A filter change on the same page waits for more clicks; opening a page does not.
    const delay = previous && previous.base !== base && previous.page === page.id ? FILTER_DEBOUNCE_MS : 0;
    const timer = setTimeout(() => {
      setLoading(ids);
      setError(null);
      dispatchReport(definition.report_id, {
        page_id: page.id, version: definition.version, filter_state: filterState, cross_filter: cross, visual_ids: visualIds,
      }, controller.signal).then((result) => {
        if (controller.signal.aborted) return;
        last.current = { base, page: page.id, cross };
        setData((prev) => (visualIds ? { ...prev, ...result.visuals } : result.visuals));
        setLoading(new Set());
      }, (e) => {
        if (controller.signal.aborted) return;
        setError(e);
        setLoading(new Set());
      });
    }, delay);
    return () => { clearTimeout(timer); controller.abort(); };
    // filterKey/crossKey stand for filterState/cross by value.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [definition, page?.id, filterKey, crossKey]);

  return { data, loading, error };
}

function CrossChip({ page, cross, onClear }: Readonly<{ page: ReportPage; cross: CrossFilter; onClear: () => void }>) {
  const source = page.visuals.find((v) => v.id === cross.visual_id);
  return <span className={styles.chip}>
    {source?.category ?? "Selection"} = {String(cross.value ?? "(blank)")}
    <span className={qc.hint}>from “{source?.title}”</span>
    <button type="button" aria-label="Clear the chart selection" onClick={onClear}><X size={13} /></button>
  </span>;
}

function FilterSelect({ definition, filter, state, onChange }: Readonly<{
  definition: ReportDefinition; filter: ReportFilter; state: FilterState; onChange: (values: unknown[]) => void;
}>) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [options, setOptions] = useState<FilterOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const selected = state[filter.id] ?? [];
  const others = JSON.stringify(Object.fromEntries(Object.entries(state).filter(([k]) => k !== filter.id)));

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      fetchFilterOptions(definition.report_id, filter.id, {
        version: definition.version, filter_state: JSON.parse(others) as FilterState, search,
      }, controller.signal).then(setOptions, (e) => { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Options unavailable"); });
    }, search ? 250 : 0);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [open, search, others, definition.report_id, definition.version, filter.id]);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => { if (!ref.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  if (filter.status !== "READY") {
    return <span className={`${styles.filterButton} ${styles.filterDisabled}`} title={filter.reason ?? undefined}>{filter.label}: not mapped</span>;
  }
  const summary = selected.length === 0 ? "All" : selected.length === 1 ? String(selected[0]) : `${String(selected[0])} +${selected.length - 1}`;
  return <div className={styles.filterWrap} ref={ref}>
    <button type="button" className={styles.filterButton} aria-expanded={open} data-active={selected.length > 0 || undefined}
      onClick={() => setOpen((o) => !o)}>
      <span className={styles.filterLabel}>{filter.label}</span><span className={styles.filterValue}>{summary}</span><ChevronDown size={14} />
    </button>
    {open && <div className={styles.filterPopover} role="dialog" aria-label={`${filter.label} filter`}>
      <label className={styles.filterSearch}><Search size={14} /><input autoFocus value={search} onChange={(e) => setSearch(e.target.value)} placeholder={`Search ${filter.label.toLowerCase()}`} /></label>
      {error && <p className={qc.hint}>{error}</p>}
      {!options && !error && <p className={qc.hint}>Loading values…</p>}
      {options && <ul className={styles.filterList}>
        {options.values.length === 0 && <li className={qc.hint}>No values with data for the other filters.</li>}
        {options.values.map(({ value, count }) => {
          const checked = selected.some((s) => s === value);
          return <li key={String(value)}><label>
            <input type="checkbox" checked={checked} onChange={() => onChange(checked ? selected.filter((s) => s !== value) : [...selected, value])} />
            <span>{String(value)}</span><span className={qc.hint}>{count.toLocaleString("en-GB")}</span>
          </label></li>;
        })}
      </ul>}
      <div className={styles.filterFooter}>
        <span className={qc.hint}>{options?.narrowed_by?.length ? "Narrowed by your other filters" : options?.truncated ? "First 500 values" : ""}</span>
        <button type="button" className={qc.textLink} onClick={() => onChange([])} disabled={!selected.length}>Clear</button>
      </div>
    </div>}
  </div>;
}

function VisualCard({ visual, page, result, loading, wide, cross, onSelect, onDrill }: Readonly<{
  visual: ReportVisual; page: ReportPage; result: VisualResult | undefined; loading: boolean;
  wide: boolean; cross: CrossFilter | null; onSelect?: (value: unknown, column?: string) => void;
  onDrill?: (action: RowAction, value: string | number | boolean) => void;
}>) {
  const [theme] = useTheme();
  const selected = cross?.visual_id === visual.id ? cross.value : undefined;
  const filterLabel = (id: string) => page.filters.find((f) => f.id === id)?.label ?? id;
  return <article className={styles.visual} data-kind={visual.kind ?? "NONE"} data-wide={wide || undefined} aria-busy={loading || undefined}>
    <header className={styles.visualHead}>
      <h3 title={visual.title}>{visual.title}</h3>
      <div className={styles.badges}>
        {visual.fit === "NEAREST" && <span className={qc.tag} title={`Power BI ${visual.source_type} drawn as the nearest chart`}>Nearest chart</span>}
        {visual.approximate && <span className={qc.tag}>Approximate</span>}
        {!visual.approximate && <span className={qc.tag}>Not verified</span>}
        {result?.truncated && <span className={`${qc.tag} ${qc.high}`}>First {result.row_count} shown</span>}
        {visual.top_n && <span className={qc.tag}>Top {visual.top_n}</span>}
        {result?.cross_filtered && <span className={`${qc.tag} ${qc.supported}`}>Cross-filtered</span>}
        {(visual.notes.length > 0 || visual.approximate) && <span className={styles.infoIcon} title={visual.notes.join("\n") || "Approximates the Power BI visual"}><Info size={14} /></span>}
      </div>
    </header>
    {visual.approximate && <details className={styles.visualCaveats}>
      <summary>Why is this approximate?</summary>
      {visual.notes.length > 0 ? <ul>{visual.notes.map((note, index) => <li key={`${index}-${note}`}>{note}</li>)}</ul>
        : <p>This visual has not been confirmed to match Power BI.</p>}
    </details>}
    {result && result.skipped_filters.length > 0 && <p className={styles.skipped}>
      <span title={result.skipped_filters.map((filter) => filter.reason).join("\n")}><AlertTriangle size={12} />Doesn’t use {result.skipped_filters.map((filter) => filter.label).join(", ")}</span>
    </p>}
    <div className={styles.visualBody}>
      {!result ? loading ? <div className={styles.skeleton} aria-label="Loading" /> : null
        : result.status === "error" ? <p className={styles.visualMessage} role="alert">{result.message}</p>
          : result.status === "empty" ? <p className={styles.visualMessage}>No data for the selected filters.</p>
            : <VisualContent visual={visual} result={result} dark={theme === "dark"} selected={selected} onSelect={onSelect} onDrill={onDrill} />}
    </div>
    {result && result.applied_filters.length > 0 && visual.kind !== "KPI_CARD" && <footer className={styles.visualFoot}>
      Filtered by {result.applied_filters.map(filterLabel).join(", ")}
    </footer>}
  </article>;
}

function isRowValue(value: unknown): value is string | number | boolean {
  return (typeof value === "string" && value.length > 0) || typeof value === "number" || typeof value === "boolean";
}

export function VisualContent({ visual, result, dark, selected, onSelect, onDrill }: Readonly<{
  visual: ReportVisual; result: VisualResult; dark: boolean; selected: unknown;
  onSelect?: (value: unknown, column?: string) => void;
  onDrill?: (action: RowAction, value: string | number | boolean) => void;
}>) {
  if (visual.kind === "KPI_CARD") {
    const values = result.columns.filter(column => column.role === "value");
    return <div className={styles.kpiValues} data-multiple={values.length > 1 || undefined}>
      {values.map(column => {
        const value = result.rows[0]?.[column.key];
        const target = column.target ?? null;
        const met = typeof value === "number" && target !== null
          ? (column.higher_is_better === false ? value <= target : value >= target) : null;
        return <div className={styles.kpi} key={column.key}>
          {values.length > 1 && <span className={styles.kpiLabel}>{column.label}</span>}
          <span className={styles.kpiValue} data-format={column.format} data-met={met === null ? undefined : String(met)}>{formatValue(value, column.format)}</span>
          {target !== null && <span className={qc.hint}>Target {formatValue(target, column.format)}{met === false ? " · missed" : ""}</span>}
        </div>;
      })}
    </div>;
  }
  if (visual.kind === "TABLE") {
    const actions = visual.row_actions ?? [];
    const selectionColumn = actions[0]?.source_column;
    return <div className={styles.tableScroll}><table className={qc.table}>
      <thead><tr>{result.columns.map((c) => <th key={c.key}>{c.label}</th>)}{actions.length > 0 && <th>Row actions</th>}</tr></thead>
      <tbody>{result.rows.map((row, i) => <tr key={i}>{result.columns.map((c) => <td key={c.key} className={typeof row[c.key] === "number" ? qc.numeric : undefined}>
        {typeof row[c.key] === "number" ? formatValue(row[c.key], c.format) : String(row[c.key] ?? "—")}</td>)}
        {actions.length > 0 && <td>
          {selectionColumn && isRowValue(row[selectionColumn]) && onSelect && <button type="button" className={qc.textLink}
            aria-pressed={row[selectionColumn] === selected} onClick={() => onSelect(row[selectionColumn], selectionColumn)}>Select row</button>}
          {actions.map((action) => {
            const value = row[action.source_column];
            return isRowValue(value) && <button key={action.id} className={styles.reportAction} type="button"
              onClick={() => onDrill?.(action, value)}>{action.label}</button>;
          })}
        </td>}
      </tr>)}</tbody>
    </table></div>;
  }
  return <div className={styles.chartHost}><GenericChart options={chartOptions(visual, result, { dark, selected, onSelect })} /></div>;
}
