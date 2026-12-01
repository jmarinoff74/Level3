"use client";

/**
 * Featured trend chart on the home page. Renders the time-series for one
 * metric slice fetched via /api/metric-trend. The home page passes the
 * metric name + an optional OPU; this component fetches and renders.
 */

import dynamic from "next/dynamic";
import { useEffect } from "react";
import { dashboardTrendOptions } from "@/lib/chart-options";
import { setHomeFeaturedTrend } from "@/lib/home-context";
import { useMetricTrend } from "@/lib/use-reporting-api";

// Load client-only — Highcharts v12 modules auto-register to
// window._Highcharts, which only exists in the browser.
const GenericChart = dynamic(
  () => import("./GenericChart").then((m) => ({ default: m.GenericChart })),
  { ssr: false },
);

export type TrendVariant = "area" | "line";

type Props = {
  metricName: string;
  opu?: string;
  options?: string[];
  onMetricChange?: (name: string) => void;
  variant?: TrendVariant;
};

export function TrendChart({ metricName, opu, options, onMetricChange, variant = "area" }: Props) {
  const t = useMetricTrend({ metricName, opu });
  const trendLine = t.data?.trend ?? [];
  const rows = (t.data?.rows ?? [])
    .map((r, i) => ({ ...r, trend: trendLine[i] ?? null }))
    .filter((r) => r.actual != null);
  const data = rows.map((r) => ({ period: r.period, value: r.actual as number, target: r.target ?? null }));

  useEffect(() => {
    if (!data.length) return;
    const firstPt = data[0];
    const lastPt = data[data.length - 1];
    const deltaPct = firstPt.value !== 0
      ? Math.round(((lastPt.value - firstPt.value) / Math.abs(firstPt.value)) * 1000) / 10
      : null;
    setHomeFeaturedTrend({
      metricName,
      opu: opu ?? null,
      variant,
      pointCount: data.length,
      firstPeriod: firstPt.period,
      lastPeriod: lastPt.period,
      lastValue: lastPt.value,
      deltaPct,
      metricOptions: options ?? [],
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [metricName, opu, variant, data.length, data[data.length - 1]?.value]);

  if (t.error) {
    const message = t.error instanceof Error ? t.error.message : "Trend request failed";
    return (
      <div className="surface-soft h-[260px] p-5 flex flex-col items-center justify-center text-center" role="alert">
        <div className="font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--coral)]">
          Trend unavailable
        </div>
        <p className="mt-2 max-w-xl text-[12px] text-[var(--muted-hi)]">{message}</p>
        <button
          type="button"
          onClick={() => void t.mutate()}
          className="mt-3 rounded-md border border-[var(--coral)]/50 px-3 py-1.5 font-mono text-[10.5px] tracking-[0.14em] uppercase text-[var(--coral)] hover:bg-[var(--coral)]/10"
        >
          Retry trend
        </button>
      </div>
    );
  }

  if (t.isLoading) {
    return (
      <div className="surface-soft p-5 h-[260px] flex items-center justify-center font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted)]">
        loading {metricName}…
      </div>
    );
  }

  if (!data.length) {
    return (
      <div className="surface-soft p-5 h-[260px] flex items-center justify-center font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted)]">
        no trend data for {metricName || "the selected metric"}
      </div>
    );
  }
  const last = data[data.length - 1];
  const first = data[0];
  const delta = first?.value != null && last?.value != null && first.value !== 0
    ? Math.round(((last.value - first.value) / Math.abs(first.value)) * 1000) / 10
    : null;

  return (
    <div className="surface-soft p-5 h-[320px] reveal" style={{ animationDelay: "260ms" }}>
      <div className="flex items-start justify-between mb-3">
        <div>
          <div className="kicker">[ Trend · {data.length} pts{opu ? ` · ${opu}` : ""} ]</div>
          <div className="font-display-stand text-[22px] mt-1">{metricName}</div>
        </div>
        <div className="flex items-center gap-3">
          {delta != null && (
            <span className={`font-mono text-[11px] tabular tracking-wider uppercase ${
              delta >= 0 ? "tone-positive" : "tone-critical"
            }`}>
              {delta >= 0 ? "▲" : "▼"} {Math.abs(delta)}%
            </span>
          )}
          {options && onMetricChange && (
            <select
              value={metricName}
              onChange={(e) => onMetricChange(e.target.value)}
              className="bg-transparent border border-[var(--line-hi)] rounded-md px-2.5 py-1.5 text-xs text-[var(--bone-soft)] hover:border-[var(--bone-soft)] cursor-pointer"
            >
              {options.map((n) => (
                <option key={n} value={n} className="bg-[var(--ink-soft)]">{n}</option>
              ))}
            </select>
          )}
        </div>
      </div>

      <div className="h-[78%]">
        <GenericChart
          options={dashboardTrendOptions({ rows, title: metricName, variant })}
        />
      </div>
    </div>
  );
}
