"use client";

/**
 * Live observation feed on the login screen.
 *
 * Subscribes to the backend SSE endpoint `/api/feed/stream` which emits a
 * looping window of recent rows from `txn_metric_dtl`, one every ~1.4s.
 * Renders the last few rows as a stacked terminal log with a colour band
 * vs target where available.
 *
 * Gracefully degrades to a static placeholder when the backend isn't up.
 */

import { apiUrl } from "@/lib/auth";
import { useEffect, useMemo, useRef, useState } from "react";
import { useAppConfig } from "@/lib/use-reporting-api";

type FeedRow = {
  metric: string;
  opu: string | null;
  site: string | null;
  brand: string | null;
  category: string | null;
  period: string;
  actual: number | null;
  target: number | null;
};

const MAX_ROWS = 7;

export function LiveFeed() {
  const [rows, setRows] = useState<FeedRow[]>([]);
  const [connected, setConnected] = useState(false);
  const fallbackTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const appConfig = useAppConfig();
  const fallback = useMemo(
    () => (appConfig.data?.loginFallbackRows ?? []).filter(isFeedRow),
    [appConfig.data],
  );

  useEffect(() => {
    let cancelled = false;
    let es: EventSource | null = null;

    try {
      // EventSource cannot go through authFetch, so resolve the prefix here.
      es = new EventSource(apiUrl("/api/feed/stream") as string);
      es.addEventListener("open", () => { if (!cancelled) setConnected(true); });
      es.addEventListener("message", (e) => {
        if (cancelled) return;
        try {
          const row = JSON.parse(e.data) as FeedRow;
          setRows((prev) => [row, ...prev].slice(0, MAX_ROWS));
        } catch { /* ignore */ }
      });
      es.addEventListener("error", () => {
        // SSE will retry automatically — flag the UI so the user knows.
        if (!cancelled) setConnected(false);
      });
    } catch {
      /* EventSource unavailable — fall back below */
    }

    // If nothing has arrived in 3s, paint the fallback rows so the panel
    // isn't visibly empty.
    fallbackTimer.current = setTimeout(() => {
      setRows((prev) => (prev.length === 0 ? fallback : prev));
    }, 3000);

    return () => {
      cancelled = true;
      es?.close();
      if (fallbackTimer.current) clearTimeout(fallbackTimer.current);
    };
  }, [fallback]);

  return (
    <div className="reveal" style={{ animationDelay: "540ms" }}>
      <div className="kicker mb-3 flex items-center gap-2">
        <span
          className="inline-block h-1.5 w-1.5 rounded-full"
          style={{
            background: connected ? "var(--mint)" : "var(--muted)",
            boxShadow: connected ? "0 0 8px var(--mint)" : "none",
            transition: "background 200ms ease",
          }}
        />
        [ LIVE FEED · {appConfig.data?.dataSourceLabel ?? "Metric Warehouse"} ]
        <span className="mx-2 text-[var(--line-hi)]">/</span>
        {connected ? "streaming" : "warming up"}
      </div>

      {rows.length === 0 ? (
        <div className="surface-soft p-5 font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted)]">
          waiting for live observations
        </div>
      ) : (
        <ol className="surface-soft divide-y divide-[var(--line)]">
          {rows.slice(0, MAX_ROWS).map((r, i) => (
            <FeedRowItem key={`${r.metric}-${r.period}-${r.site ?? r.opu ?? "?"}-${i}`} row={r} />
          ))}
        </ol>
      )}
    </div>
  );
}

function isFeedRow(value: Record<string, unknown>): value is FeedRow {
  return typeof value.metric === "string" && typeof value.period === "string";
}

function FeedRowItem({ row }: Readonly<{ row: FeedRow }>) {
  const display = row.actual == null
    ? "—"
    : Math.abs(row.actual) >= 1000 ? row.actual.toFixed(0) : row.actual.toFixed(2);
  const t = toneFor(row);
  return (
    <li className="px-4 py-2 flex items-center gap-3 feed-row-in">
      <span
        className="inline-block h-1.5 w-1.5 rounded-full shrink-0"
        style={{ background: TONE[t], boxShadow: t === "neutral" ? "none" : `0 0 6px ${TONE[t]}` }}
      />
      <span className="font-mono text-[10.5px] tabular text-[var(--muted)] w-[78px] shrink-0">
        {row.period}
      </span>
      <div className="flex-1 min-w-0">
        <div className="text-[12.5px] text-[var(--bone)] truncate" title={row.metric}>
          {row.metric}
        </div>
        <div className="text-[10.5px] font-mono uppercase tracking-wider text-[var(--muted-hi)] truncate">
          {[row.opu, row.site, row.brand].filter(Boolean).join(" · ") || row.category || "—"}
        </div>
      </div>
      <span className="font-mono tabular text-[13px] text-[var(--bone)] tabular w-[88px] text-right">
        {display}
        {row.target != null && (
          <span className="block text-[10px] text-[var(--muted)]">
            tgt {row.target.toFixed(2)}
          </span>
        )}
      </span>
      <style jsx>{`
        .feed-row-in {
          animation: feed-in 380ms cubic-bezier(0.16, 1, 0.3, 1);
        }
        @keyframes feed-in {
          from { opacity: 0; transform: translateY(-6px); background: rgba(122,243,208,0.06); }
          to   { opacity: 1; transform: translateY(0); background: transparent; }
        }
      `}</style>
    </li>
  );
}

const TONE = {
  positive: "var(--mint)",
  warning:  "var(--amber)",
  critical: "var(--coral)",
  neutral:  "var(--muted-hi)",
};

function toneFor(r: FeedRow): keyof typeof TONE {
  if (r.actual == null || r.target == null) return "neutral";
  if (r.actual >= r.target) return "positive";
  if (r.actual >= r.target * 0.95) return "warning";
  return "critical";
}
