"use client";

/**
 * Counter panel on the login screen. Reads /api/summary so the numbers
 * line up with reality (and quietly degrades to dashes if the backend
 * isn't up yet).
 */

import { useAppConfig, useSummary } from "@/lib/use-reporting-api";

export function LoginStats() {
  const s = useSummary();
  const cfg = useAppConfig();
  const d = s.data;
  const cards = [
    { label: "Metric definitions", value: d?.distinct_metrics?.toLocaleString() ?? "—" },
    { label: "Sliced",              value: d?.metric_slices?.toLocaleString() ?? "—" },
    { label: "Sites",               value: d?.sites?.toLocaleString() ?? "—" },
    { label: "Brands",              value: d?.brands?.toLocaleString() ?? "—" },
    { label: "Observations",        value: d?.observations?.toLocaleString() ?? "—" },
    { label: "Latest period",       value: d?.latest_period ?? "—" },
  ];
  return (
    <div className="reveal" style={{ animationDelay: "480ms" }}>
      <div className="kicker mb-3">
        [ METRIC WAREHOUSE · LIVE ]
        <span className="mx-2 text-[var(--line-hi)]">/</span>
        Sourced from {cfg.data?.warehouseLabel ?? "configured warehouse"}
        {cfg.data?.sourceFilterLabel ? ` · ${cfg.data.sourceFilterLabel}` : ""}
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 gap-x-8 gap-y-5">
        {cards.map((c) => (
          <div key={c.label}>
            <div className="kicker">{c.label}</div>
            <div className="mt-1 font-display text-[44px] tabular leading-none text-[var(--bone)] truncate">
              {c.value}
            </div>
          </div>
        ))}
      </div>

      <div className="mt-6 max-w-[520px] text-[12.5px] text-[var(--muted-hi)] leading-snug">
        Metrics are grouped by the categories and dimensions available in the
        current warehouse. Slices can include brand, operating unit, site,
        entity type, range code, actuals, targets, and period.
      </div>
    </div>
  );
}
