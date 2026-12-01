"use client";

/**
 * Headline KPI cards for the home page snapshot.
 *
 * Picks the most data-rich metric slices from /api/metrics (those with both
 * a non-null latest_actual and a target) and renders four cards.
 */

import { useEffect } from "react";
import type { MetricSlice } from "@/lib/api";
import { setHomeKpiCards } from "@/lib/home-context";

const CATEGORY_CODE: Record<string, string> = {
  "Supply Chain": "SUP",
  "Operations":   "OPS",
  "Quality":      "QAL",
  "People":       "PPL",
};

const RANGE_LABEL: Record<string, string> = {
  LM: "Last month",
  PM: "Prior month",
  RM: "Rolling month",
  RYTD: "Rolling YTD",
};

function tone(value: number | null, target: number | null): "positive" | "warning" | "critical" | "neutral" {
  if (value == null || target == null) return "neutral";
  if (value >= target) return "positive";
  if (value >= target * 0.95) return "warning";
  return "critical";
}

/** Whatever actually distinguishes this slice — some catalogue rows have no
 *  OPU/site/brand at all and only differ by range code (or, for a handful of
 *  near-duplicate rows, nothing we can label at all). */
function sliceLabel(m: MetricSlice): string {
  if (m.opu) return m.opu;
  if (m.site) return m.site;
  if (m.brand) return m.brand;
  if (m.range_cd) return RANGE_LABEL[m.range_cd] ?? m.range_cd;
  return "Aggregate";
}

export function KpiCards({ metrics }: { metrics: MetricSlice[] }) {
  // Prefer rows where we have both actual + target — those tell the most useful
  // tone story. Fall back to whatever has an actual.
  const withTarget = metrics.filter((m) => m.latest_actual != null && m.latest_target != null);
  const withActual = metrics.filter((m) => m.latest_actual != null);
  const pool = withTarget.length >= 4 ? withTarget : withActual;

  // Dedupe by metric name so the strip shows 4 different KPIs, not 4
  // indistinguishable slices of the same metric — the catalogue has dozens
  // of near-duplicate rows for some metrics (same metric/period/range code,
  // no OPU/site/brand to tell them apart) that would otherwise all sort to
  // the top together.
  const seenMetrics = new Set<string>();
  const featured: MetricSlice[] = [];
  for (const m of pool) {
    if (seenMetrics.has(m.metric)) continue;
    seenMetrics.add(m.metric);
    featured.push(m);
    if (featured.length === 4) break;
  }

  useEffect(() => {
    setHomeKpiCards(
      featured.map((m) => ({
        metricId: String(m.metric_id),
        metricName: m.metric,
        opu: m.opu,
        category: m.category,
        period: m.latest_period,
        value: m.latest_actual,
        target: m.latest_target,
        delta: m.latest_target != null && m.latest_actual != null
          ? Math.round((m.latest_actual - m.latest_target) * 100) / 100
          : null,
        tone: tone(m.latest_actual, m.latest_target),
      })),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [featured.map((m) => m.metric_id).join(",")]);

  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,180px),1fr))] gap-3">
      {featured.map((m, i) => {
        const t = tone(m.latest_actual, m.latest_target);
        const code = m.category ? CATEGORY_CODE[m.category] ?? m.category.slice(0, 3).toUpperCase() : "—";
        const delta = m.latest_target != null && m.latest_actual != null
          ? Math.round((m.latest_actual - m.latest_target) * 100) / 100
          : null;
        const value = m.latest_actual;
        const display = value == null ? "—" : (Math.abs(value) >= 1000 ? value.toFixed(0) : value.toFixed(2));
        return (
          <div
            key={m.metric_id}
            className="surface-soft min-w-0 overflow-hidden p-5 reveal scanlines"
            style={{ animationDelay: `${120 + i * 70}ms` }}
          >
            <div className="flex min-w-0 items-center justify-between gap-2">
              <span className="min-w-0 truncate font-mono text-[10.5px] tracking-[0.2em] text-[var(--muted-hi)]">
                {code} · {m.latest_period ?? "—"}
              </span>
              <span
                className="inline-block h-1.5 w-1.5 rounded-full"
                style={{
                  background:
                    t === "positive" ? "var(--mint)" :
                    t === "warning"  ? "var(--amber)" :
                    t === "critical" ? "var(--coral)" : "var(--muted)",
                  boxShadow:
                    t === "positive" ? "0 0 10px var(--mint)" :
                    t === "warning"  ? "0 0 10px var(--amber)" :
                    t === "critical" ? "0 0 10px var(--coral)" : "none",
                }}
              />
            </div>

            <div className="mt-2 text-[13px] text-[var(--bone-soft)] leading-snug truncate" title={m.metric}>
              {m.metric}
            </div>
            <div className="text-[11px] text-[var(--muted)] truncate" title={sliceLabel(m)}>
              {sliceLabel(m)}
            </div>

            <div className="mt-3 flex items-baseline gap-2">
              <span className={`hero-num kpi-value whitespace-nowrap tone-${t}`}>{display}</span>
            </div>

            {m.latest_target != null && (
              <div className="mt-3 flex min-w-0 items-center justify-between gap-2 font-mono text-[10.5px] tracking-wider text-[var(--muted)]">
                <span className="min-w-0 truncate">TARGET <span className="text-[var(--bone-soft)] tabular ml-1">{m.latest_target.toFixed(2)}</span></span>
                {delta != null && (
                  <span className={`shrink-0 tone-${t} tabular`}>
                    {delta > 0 ? "+" : ""}{delta}
                  </span>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
