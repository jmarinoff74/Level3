"use client";

/**
 * Renamed from "ProductsTable" in the prior pharma demo. Now renders the
 * metric catalogue (one row per ref_metric slice) joined with its latest
 * observation. Filename kept stable to avoid touching every import.
 */

import { useEffect } from "react";
import type { MetricSlice } from "@/lib/api";
import { setHomeProductsTable } from "@/lib/home-context";

const CATEGORY_DOT: Record<string, string> = {
  "Supply Chain": "var(--mint)",
  "Operations":   "var(--bone-soft)",
  "Quality":      "var(--amber)",
  "People":       "var(--violet)",
};

export function ProductsTable({ metrics }: { metrics: MetricSlice[] }) {
  // Slim the table to one row per (metric, opu) — the catalogue raw has
  // many sites under each metric × OPU pair; that's the wrong density
  // for a home-page table. Group by (metric_nm, opu) and keep the row
  // with the most recent latest_period.
  const groups = new Map<string, MetricSlice>();
  for (const m of metrics) {
    const key = `${m.metric}|${m.opu ?? ""}`;
    const existing = groups.get(key);
    if (!existing || (m.latest_period ?? "") > (existing.latest_period ?? "")) {
      groups.set(key, m);
    }
  }
  const rows = Array.from(groups.values())
    .sort((a, b) => (a.metric.localeCompare(b.metric) || (a.opu ?? "").localeCompare(b.opu ?? "")))
    .slice(0, 32);

  useEffect(() => {
    setHomeProductsTable(
      rows.map((m) => ({
        metricId: String(m.metric_id),
        metricName: m.metric,
        opu: m.opu,
        category: m.category,
        period: m.latest_period,
        actual: m.latest_actual,
      })),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows.map((m) => m.metric_id).join(",")]);

  return (
    <div className="surface-soft p-0 overflow-hidden reveal" style={{ animationDelay: "320ms" }}>
      <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--line)]">
        <div>
          <span className="kicker">[ Catalogue · {rows.length.toString().padStart(2, "0")} slices ]</span>
          <div className="font-display-stand text-[22px] mt-1">Metric snapshot</div>
        </div>
        <div className="font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted)]">
          Latest · per OPU
        </div>
      </div>

      <table className="w-full text-sm">
        <thead>
          <tr className="text-left font-mono text-[10.5px] tracking-[0.16em] uppercase text-[var(--muted)]">
            <th className="px-5 py-3 font-normal w-10">#</th>
            <th className="py-3 pr-3 font-normal">Metric</th>
            <th className="py-3 pr-3 font-normal">OPU</th>
            <th className="py-3 pr-3 font-normal">Category</th>
            <th className="py-3 pr-3 font-normal">Period</th>
            <th className="py-3 pr-5 font-normal text-right">Actual</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((m, i) => (
            <tr
              key={`${m.metric_id}-${m.opu ?? ""}`}
              className="border-t border-[var(--line)] hover:bg-[var(--surface-hi)]/40 transition-colors group"
            >
              <td className="px-5 py-3 font-mono text-[11px] tabular text-[var(--muted)]">
                {String(i + 1).padStart(2, "0")}
              </td>
              <td className="py-3 pr-3">
                <div className="font-display-stand text-[17px] text-[var(--bone)]">{m.metric}</div>
              </td>
              <td className="py-3 pr-3 text-[var(--bone-soft)] text-[13px]">{m.opu ?? "—"}</td>
              <td className="py-3 pr-3">
                {m.category && (
                  <span className="inline-flex items-center gap-2 font-mono text-[11px] tracking-wider uppercase text-[var(--muted-hi)]">
                    <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: CATEGORY_DOT[m.category] ?? "var(--muted)" }} />
                    {m.category}
                  </span>
                )}
              </td>
              <td className="py-3 pr-3 font-mono text-[11px] tabular text-[var(--bone-soft)]">{m.latest_period ?? "—"}</td>
              <td className="py-3 pr-5 text-right font-mono tabular text-[13px] text-[var(--bone)]">
                {m.latest_actual != null ? m.latest_actual.toFixed(2) : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
