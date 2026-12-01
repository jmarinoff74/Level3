"use client";

/**
 * Report-page selector for a dashboard ingested from a multi-page report —
 * shows one source page's widgets at a time instead of every page stacked.
 * Rendered only when the dashboard actually has more than one page.
 */

import { Layers } from "lucide-react";

export function ReportPageSelect({
  pages, value, onChange,
}: Readonly<{ pages: string[]; value: string; onChange: (v: string) => void }>) {
  const index = Math.max(0, pages.indexOf(value));
  return (
    <label className="flex items-center gap-2 rounded-md border border-[var(--line)] bg-[var(--surface)]/45 px-3 py-2 font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--muted-hi)]">
      <Layers size={11} className="text-[var(--mint)]" />
      <span className="text-[var(--muted)]">Report page</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="max-w-[240px] cursor-pointer rounded-md border border-[var(--line-hi)] bg-transparent px-1.5 py-0.5 text-[10.5px] normal-case tracking-normal text-[var(--bone)] outline-none hover:border-[var(--bone-soft)] focus:border-[var(--mint)]"
      >
        {pages.map((page) => (
          <option key={page} value={page} className="bg-[var(--ink-soft)]">{page}</option>
        ))}
      </select>
      <span className="text-[var(--muted)]">{index + 1}/{pages.length}</span>
    </label>
  );
}
