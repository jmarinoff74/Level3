"use client";

/**
 * Data Office Rieti/Pisa — Process Automation Monitoring. A port of the takOS do-ripi page:
 * product selector, a Data tab with the paged and searchable process data sheet, and a
 * Control charts tab. It runs under the takOS-style QC palette so it looks like the takOS
 * page; all data is the rieti_pisa domain's generated sample, served through the same
 * QuerySpec path the chat agent reads.
 */

import { useEffect, useMemo, useState } from "react";
import { ChatAwareContainer } from "@/components/ChatAwareContainer";
import { QcThemeToggle } from "@/components/qc/QcThemeToggle";
import { QC_DARK_CHART_PALETTE } from "@/components/qc/qc-model";
import palette from "@/components/qc/QcPalette.module.css";
import { ChartPaletteContext } from "@/lib/chart-palette";
import { useTheme } from "@/lib/theme-state";
import { useDomainQuery } from "@/lib/use-reporting-api";
import type { RietiPisaProduct } from "@/lib/rieti-pisa/control-chart";
import {
  LOT_ID_KEY,
  PAGE_SIZE,
  SEARCH_DEBOUNCE_MS,
  buildSearchIndex,
  columnHeader,
  filterRows,
  formatCell,
  pageCount,
  rangeLabel,
  type ProcessColumn,
  type ProcessRow,
} from "@/lib/rieti-pisa/process-table";
import { setRietiPisaData, setRietiPisaView } from "@/lib/rieti-pisa-context";
import { ControlChartsPanel, DOMAIN } from "./ControlChartsPanel";

type View = "data" | "charts";

const PRODUCTS: ReadonlyArray<{ id: RietiPisaProduct; label: string }> = [
  { id: "pptg", label: "Precipitate G (PptG)" },
  { id: "fracv", label: "Fraction V (FracV)" },
  { id: "atd", label: "Automatic Tear Down (ATD)" },
];
const DESCRIPTION = "Process data sheet, one row per manufacturing lot.";
const card = "rounded-lg border border-[var(--line)] bg-[var(--surface)]";

export function ProcessAutomationHome() {
  const [theme] = useTheme();
  const [product, setProduct] = useState<RietiPisaProduct>("pptg");
  const [view, setView] = useState<View>("data");
  const productLabel = PRODUCTS.find((item) => item.id === product)?.label ?? product;
  // Same spec as ProcessDataCard, so SWR shares the request; meta says whether the sheet is live.
  const sheet = useDomainQuery(DOMAIN, { dataset: `process_lots_${product}`, limit: 5000 }).data;
  const sheetMeta = sheet?.meta;
  const liveSource = sheetMeta?.demo === false ? String(sheetMeta.source ?? "") : null;
  const notice = liveSource
    ? `Live data from ${liveSource}.`
    : sheet?.rows.length
      ? `Sample data. Live ${productLabel} process data is not connected yet.`
      : `Live ${productLabel} process data is not connected yet.`;

  useEffect(() => setRietiPisaView(view, productLabel), [view, productLabel]);

  return (
    <ChartPaletteContext.Provider value={theme === "dark" ? QC_DARK_CHART_PALETTE : null}>
      <main
        className={`${palette.palette} min-h-screen bg-[var(--ink-soft)] text-[var(--bone)]`}
        style={{ fontFamily: 'var(--font-qc), "Open Sans", sans-serif' }}
      >
        <ChatAwareContainer>
          <header className="flex h-16 items-center justify-between gap-4 border-b border-[var(--line)] bg-[var(--surface)] px-6">
            <div className="flex items-baseline gap-4">
              <h1 className="text-lg font-semibold">Process Automation Monitoring</h1>
              <span className="border-l border-[var(--line)] pl-4 text-sm text-[var(--bone-soft)]">
                Data Office Rieti/Pisa · process data sheets
              </span>
            </div>
            <QcThemeToggle />
          </header>

          <section className="p-6" data-testid="process-automation-monitoring-content">
            <div className="flex flex-wrap items-end gap-4">
              <label className="flex flex-col gap-1">
                <span className="text-xs font-semibold text-[var(--muted)]">Product</span>
                <select
                  className="h-8 w-64 rounded-md border border-[var(--line-hi)] bg-[var(--surface)] px-2 text-sm"
                  value={product}
                  onChange={(event) => setProduct(event.target.value as RietiPisaProduct)}
                >
                  {PRODUCTS.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {/* The charts tab carries its own sample notice, as in takOS. */}
            {view === "data" && sheetMeta && (
              <p className="mt-4 text-sm text-[var(--muted)]" data-testid="process-automation-sample-notice">
                {notice}
              </p>
            )}

            <div role="tablist" aria-label="Process data views" className="mt-4 flex gap-6 border-b border-[var(--line)]">
              {(
                [
                  ["data", "Data"],
                  ["charts", "Control charts"],
                ] as const
              ).map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  role="tab"
                  aria-selected={view === value}
                  data-testid={`process-automation-tab-${value}`}
                  onClick={() => setView(value)}
                  className={`-mb-px border-b-2 px-1 pb-2 text-sm transition-colors ${
                    view === value
                      ? "border-[var(--qc-accent)] font-semibold text-[var(--bone)]"
                      : "border-transparent text-[var(--muted)] hover:text-[var(--bone)]"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            {/* Keyed by product so parameter, highlight and paging start fresh, as in takOS. */}
            <div className="mt-4">
              {view === "charts" ? (
                <ControlChartsPanel key={product} product={product} />
              ) : (
                <ProcessDataCard key={product} product={product} label={productLabel} />
              )}
            </div>
          </section>
        </ChatAwareContainer>
      </main>
    </ChartPaletteContext.Provider>
  );
}

function ProcessDataCard({ product, label }: Readonly<{ product: RietiPisaProduct; label: string }>) {
  const columnsQuery = useDomainQuery(DOMAIN, {
    dataset: "process_columns",
    filters: [{ column: "Product", op: "eq", value: product }],
    limit: 5000,
  });
  const rowsQuery = useDomainQuery(DOMAIN, { dataset: `process_lots_${product}`, limit: 5000 });
  const error = (columnsQuery.error ?? rowsQuery.error) as Error | undefined;
  const loading = !columnsQuery.data || !rowsQuery.data;

  const columns = useMemo<ProcessColumn[]>(
    () =>
      (columnsQuery.data?.rows ?? []).map((row) => ({
        key: String(row["Column"]),
        kind: String(row["Kind"]) as ProcessColumn["kind"],
        unit: row["Unit"] ? String(row["Unit"]) : null,
      })),
    [columnsQuery.data],
  );
  const rows = useMemo(() => (rowsQuery.data?.rows ?? []) as ProcessRow[], [rowsQuery.data]);
  const searchIndex = useMemo(() => buildSearchIndex(columns, rows), [columns, rows]);

  const [searchDraft, setSearchDraft] = useState("");
  const [search, setSearch] = useState("");
  const [pageIndex, setPageIndex] = useState(0);
  useEffect(() => {
    const timer = setTimeout(() => {
      setSearch(searchDraft.trim());
      setPageIndex(0);
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [searchDraft]);

  const filtered = useMemo(() => filterRows(rows, searchIndex, search), [rows, searchIndex, search]);
  const totalPages = pageCount(filtered.length, PAGE_SIZE);
  const pageRows = filtered.slice(pageIndex * PAGE_SIZE, pageIndex * PAGE_SIZE + PAGE_SIZE);

  useEffect(() => {
    if (!loading) {
      const live = rowsQuery.data?.meta?.demo === false;
      setRietiPisaData({ search, matchingLots: filtered.length, columns: columns.length, live });
    }
  }, [loading, search, filtered.length, columns.length, rowsQuery.data]);

  return (
    <div className="flex flex-col gap-4">
      <label className="flex w-96 max-w-full flex-col gap-1">
        <span className="text-xs font-semibold text-[var(--muted)]">Search</span>
        <input
          type="search"
          autoComplete="off"
          placeholder="Search all columns"
          value={searchDraft}
          onChange={(event) => setSearchDraft(event.target.value)}
          className="h-8 rounded-md border border-[var(--line-hi)] bg-[var(--surface)] px-2 text-sm placeholder:text-[var(--muted)]"
        />
      </label>

      <div className={`${card} p-4`}>
        <div className="mb-3">
          <h2 className="text-base font-semibold">{label}</h2>
          <p className="text-sm text-[var(--muted)]">
            {DESCRIPTION} {!loading && <span data-testid="process-automation-columns">{columns.length} columns.</span>}{" "}
            Times are shown in Europe/Rome time.
          </p>
        </div>

        {error ? (
          <div className="flex items-center gap-3" role="alert" data-testid="process-automation-error">
            <p className="text-sm text-[var(--coral)]">The process data could not be loaded.</p>
            <button
              type="button"
              className="rounded-md px-2 py-1 text-sm text-[var(--qc-link)] hover:underline"
              onClick={() => {
                void columnsQuery.mutate();
                void rowsQuery.mutate();
              }}
            >
              Retry
            </button>
          </div>
        ) : (
          <>
            <div className="max-h-[560px] overflow-auto rounded-md border border-[var(--line)]">
              <table className="min-w-full border-collapse text-sm">
                <caption className="sr-only">{label} process data</caption>
                <thead className="sticky top-0 z-10 bg-[var(--surface-hi)] text-xs text-[var(--muted)]">
                  <tr>
                    {columns.map((column, index) => (
                      <th
                        key={column.key}
                        scope="col"
                        className={`whitespace-nowrap border-b border-r border-[var(--line)] px-3 py-2 font-semibold ${
                          column.kind === "number" ? "text-right" : "text-left"
                        } ${index === 0 ? "sticky left-0 z-20 bg-[var(--surface-hi)]" : ""}`}
                      >
                        {columnHeader(column)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {pageRows.map((row) => (
                    <tr key={String(row[LOT_ID_KEY])} className="hover:bg-[var(--surface-hi)]">
                      {columns.map((column, index) => (
                        <td
                          key={column.key}
                          className={`whitespace-nowrap border-b border-r border-[var(--line)] px-3 py-1.5 ${
                            column.kind === "number" ? "text-right tabular-nums" : ""
                          } ${index === 0 ? "sticky left-0 bg-[var(--surface)] font-semibold" : ""}`}
                        >
                          {formatCell(row[column.key], column.kind)}
                        </td>
                      ))}
                    </tr>
                  ))}
                  {!loading && pageRows.length === 0 && (
                    <tr>
                      <td colSpan={Math.max(columns.length, 1)} className="px-3 py-6 text-center text-[var(--muted)]">
                        {search ? "No lots match the search." : "No lots available."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
              {loading && <p className="p-4 text-sm text-[var(--muted)]">Loading process data…</p>}
            </div>

            {!loading && (
              <div className="mt-3 flex items-center justify-between gap-2 text-sm">
                <span aria-live="polite" data-testid="process-automation-range">
                  {rangeLabel(pageIndex, filtered.length)}
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    aria-label="Previous page"
                    disabled={pageIndex === 0}
                    onClick={() => setPageIndex((index) => Math.max(0, index - 1))}
                    className="rounded-md px-2 py-1 text-[var(--qc-link)] hover:underline disabled:text-[var(--muted)] disabled:no-underline"
                  >
                    Previous
                  </button>
                  <span>
                    Page {pageIndex + 1} of {totalPages}
                  </span>
                  <button
                    type="button"
                    aria-label="Next page"
                    disabled={pageIndex >= totalPages - 1}
                    onClick={() => setPageIndex((index) => Math.min(totalPages - 1, index + 1))}
                    className="rounded-md px-2 py-1 text-[var(--qc-link)] hover:underline disabled:text-[var(--muted)] disabled:no-underline"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
