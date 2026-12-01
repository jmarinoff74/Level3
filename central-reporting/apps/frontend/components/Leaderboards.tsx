"use client";

/**
 * Home-page leaderboard strip.
 *
 * Home-page leaderboard strip. The metric panels are driven by local config
 * or the current metric catalogue so committed code does not carry private
 * customer metric names.
 *
 * Each row shows the value plus a horizontal sparkbar normalised to the
 * panel maximum, with tone coloring vs target when available.
 */

import { useEffect } from "react";
import { Activity, Building2, Factory, LineChart } from "lucide-react";
import { setHomeGroupCoverage, setHomeLeaderboardPanel } from "@/lib/home-context";
import { useAppConfig, useLeaderboard, useMetrics } from "@/lib/use-reporting-api";
import type { LeaderboardRow } from "@/lib/api";

type Tone = "positive" | "warning" | "critical" | "neutral";

const TONE_BG: Record<Tone, string> = {
  positive: "var(--mint)",
  warning:  "var(--amber)",
  critical: "var(--coral)",
  neutral:  "var(--bone-soft)",
};

function tone(value: number | null, target: number | null, lowerBetter: boolean): Tone {
  if (value == null || target == null) return "neutral";
  if (lowerBetter) {
    if (value <= target) return "positive";
    if (value <= target * 1.05) return "warning";
    return "critical";
  }
  if (value >= target) return "positive";
  if (value >= target * 0.95) return "warning";
  return "critical";
}

function fmt(v: number | null | undefined): string {
  if (v == null) return "—";
  return Math.abs(v) >= 1000 ? v.toFixed(0) : v.toFixed(2);
}

/** Dedup leaderboard rows by value (some sites repeat with/without OPU). */
function dedup(rows: LeaderboardRow[]): LeaderboardRow[] {
  const out: LeaderboardRow[] = [];
  const seen = new Set<string>();
  for (const r of rows) {
    const key = `${r.value ?? "n"}|${(r.name ?? "").replace(/^mfg\s+/i, "").toLowerCase()}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(r);
  }
  return out;
}

export function Leaderboards() {
  const config = useAppConfig();
  const metrics = useMetrics({ hasActual: true, limit: 200 });
  const discovered = Array.from(
    new Set(
      (metrics.data ?? [])
        .filter((metric) => metric.latest_actual != null && metric.site)
        .map((metric) => metric.metric),
    ),
  );
  const discoveredSet = new Set(discovered);
  const configured = (config.data?.leaderboardMetrics ?? []).filter((metric) =>
    discoveredSet.has(metric),
  );
  const panelMetrics = Array.from(new Set([...configured, ...discovered])).slice(0, 3);
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-4 reveal" style={{ animationDelay: "260ms" }}>
      {panelMetrics.map((metric, index) => (
        <MetricLeaderboardPanel key={metric} metric={metric} index={index} />
      ))}
      <OpuCoveragePanel />
    </div>
  );
}

// ---------------------------------------------------------------------------

function MetricLeaderboardPanel({ metric, index }: Readonly<{ metric: string; index: number }>) {
  const config = useAppConfig();
  const lb = useLeaderboard({ metric, dimension: "site", direction: "best", limit: 8 });
  const rows = dedup(lb.data?.rows ?? []);
  const max = Math.max(...rows.map((r) => r.value ?? 0), 1);
  const lowerBetter = (config.data?.lowerIsBetterMetrics ?? []).some((m) =>
    metric.toLowerCase().includes(m.toLowerCase()),
  );
  const Icon = index % 3 === 0 ? Factory : index % 3 === 1 ? LineChart : Activity;

  useEffect(() => {
    if (rows.length === 0) return;
    setHomeLeaderboardPanel({
      metric,
      dimension: "site",
      direction: "best",
      period: lb.data?.period ?? null,
      lowerIsBetter: lowerBetter,
      rows: rows.map((r, i) => ({ rank: i + 1, name: r.name.replace(/^MFG\s+/i, ""), value: r.value, target: r.target })),
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [metric, lb.data?.period, rows.map((r) => `${r.name}:${r.value}`).join(",")]);

  return (
    <Panel
      icon={<Icon size={13} />}
      label={`Top ${metric}`}
      tagline={lb.data?.period ?? "—"}
      subtitle={`${lowerBetter ? "Lowest" : "Highest"} site values for ${metric}`}
    >
      {lb.error ? (
        <DataError error={lb.error} onRetry={() => void lb.mutate()} />
      ) : lb.isLoading ? (
        <Loading />
      ) : rows.length === 0 ? <Empty /> : (
        <ul className="divide-y divide-[var(--line)]">
          {rows.map((r, i) => {
            const t = tone(r.value, r.target, lowerBetter);
            return (
              <Row key={`${r.name}-${i}`}
                   rank={i + 1}
                   label={r.name.replace(/^MFG\s+/i, "")}
                   sublabel={r.target != null ? `target ${fmt(r.target)}` : ""}
                   value={r.value}
                   width={(r.value ?? 0) / max}
                   targetRatio={r.target != null ? r.target / max : null}
                   color={TONE_BG[t]}
              />
            );
          })}
        </ul>
      )}
    </Panel>
  );
}

function OpuCoveragePanel() {
  // OPU-level coverage = number of metric slices catalogued under each
  // operating unit. Brand coverage used to live here, but brand is only set
  // on ~230 thin catalogue-only rows (4 slices each, no actuals) that don't
  // fall inside the top-500-by-recency window `useMetrics` pulls, so the
  // panel was always empty. OPU has real, sharply differentiated coverage
  // (1700+ slices for the deepest OPU vs a handful for the thinnest), so it
  // tells the "which parts of the business do we track deepest" story the
  // brand panel was meant to tell.
  const m = useMetrics({ hasActual: true, limit: 500 });
  const rows = m.data ?? [];
  const groups = new Map<string, { metrics: Set<string>; slices: number }>();
  for (const r of rows) {
    if (!r.opu) continue;
    const g = groups.get(r.opu) ?? { metrics: new Set<string>(), slices: 0 };
    g.metrics.add(r.metric);
    g.slices += 1;
    groups.set(r.opu, g);
  }
  const items = Array.from(groups.entries())
    .map(([opu, g]) => ({ opu, metrics: g.metrics.size, slices: g.slices }))
    .sort((a, b) => b.slices - a.slices)
    .slice(0, 8);
  const max = Math.max(...items.map((it) => it.slices), 1);

  useEffect(() => {
    if (items.length === 0) return;
    setHomeGroupCoverage(items.map((it) => ({ group: it.opu, metricCount: it.metrics, sliceCount: it.slices })));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items.map((it) => `${it.opu}:${it.slices}`).join(",")]);

  return (
    <Panel
      icon={<Building2 size={13} />}
      label="OPUs tracked"
      tagline="catalogue"
      subtitle="Operating units with the deepest metric coverage"
    >
      {m.error ? (
        <DataError error={m.error} onRetry={() => void m.mutate()} />
      ) : m.isLoading ? (
        <Loading />
      ) : items.length === 0 ? <Empty /> : (
        <ul className="divide-y divide-[var(--line)]">
          {items.map((it, i) => (
            <Row key={it.opu}
                 rank={i + 1}
                 label={it.opu}
                 sublabel={`${it.metrics} metric${it.metrics === 1 ? "" : "s"}`}
                 value={it.slices}
                 width={it.slices / max}
                 color={TONE_BG.neutral}
                 unit=" slices"
                 valueDecimals={0}
            />
          ))}
        </ul>
      )}
    </Panel>
  );
}

// ---------------------------------------------------------------------------

function Panel({
  icon, label, tagline, subtitle, children,
}: Readonly<{
  icon: React.ReactNode;
  label: string;
  tagline: string;
  subtitle: string;
  children: React.ReactNode;
}>) {
  return (
    <div className="surface-soft flex flex-col">
      <div className="px-4 pt-3.5 pb-2.5 border-b border-[var(--line)]">
        <div className="kicker flex items-center gap-1.5">
          <span className="text-[var(--mint)]">{icon}</span>
          [ {label.toUpperCase()} · {tagline.toUpperCase()} ]
        </div>
        <div className="font-display-stand text-[18px] mt-0.5">{subtitle}</div>
      </div>
      <div className="flex-1 min-h-0 overflow-auto">{children}</div>
    </div>
  );
}

function Row({
  rank, label, sublabel, value, width, color, unit, targetRatio, valueDecimals,
}: Readonly<{
  rank: number;
  label: string;
  sublabel?: string;
  value: number | null;
  width: number;
  color: string;
  unit?: string;
  targetRatio?: number | null;
  valueDecimals?: number;
}>) {
  const w = Math.max(0, Math.min(100, width * 100));
  const v = value == null
    ? "—"
    : valueDecimals != null
      ? value.toFixed(valueDecimals)
      : Math.abs(value) >= 1000 ? value.toFixed(0) : value.toFixed(2);
  return (
    <li className="px-4 py-2.5 group">
      <div className="flex items-baseline gap-3">
        <span className="font-mono text-[10.5px] tabular text-[var(--muted)] w-5">
          {String(rank).padStart(2, "0")}
        </span>
        <div className="flex-1 min-w-0">
          <div className="text-[13.5px] text-[var(--bone)] truncate" title={label}>{label}</div>
          {sublabel && (
            <div className="text-[10.5px] font-mono uppercase tracking-wider text-[var(--muted)] truncate">
              {sublabel}
            </div>
          )}
        </div>
        <span className="font-mono tabular text-[13px] text-[var(--bone)]">
          {v}{unit && <span className="text-[var(--muted)] text-[10px] ml-0.5">{unit}</span>}
        </span>
      </div>
      <div className="relative h-1 mt-1.5 rounded-full bg-[var(--surface-hi)]/60 overflow-hidden">
        <div className="absolute inset-y-0 left-0 rounded-full"
             style={{ width: `${w}%`, background: color, transition: "width 700ms cubic-bezier(.16,1,.3,1)" }} />
        {targetRatio != null && (
          <div className="absolute inset-y-[-2px] w-[1px] bg-[var(--bone)]/60"
               style={{ left: `${Math.max(0, Math.min(100, targetRatio * 100))}%` }} />
        )}
      </div>
    </li>
  );
}

function Empty() {
  return (
    <div className="p-5 font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted)]">
      no data
    </div>
  );
}

function Loading() {
  return (
    <div className="p-5 font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted)]">
      loading…
    </div>
  );
}

function DataError({ error, onRetry }: Readonly<{ error: unknown; onRetry: () => void }>) {
  const message = error instanceof Error ? error.message : "Leaderboard request failed";
  return (
    <div className="p-5" role="alert">
      <div className="font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--coral)]">
        data unavailable
      </div>
      <p className="mt-2 text-[11.5px] text-[var(--muted-hi)]">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="mt-3 rounded-md border border-[var(--coral)]/50 px-2.5 py-1 font-mono text-[10px] tracking-[0.14em] uppercase text-[var(--coral)] hover:bg-[var(--coral)]/10"
      >
        Retry
      </button>
    </div>
  );
}
