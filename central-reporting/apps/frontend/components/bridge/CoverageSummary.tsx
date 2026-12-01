"use client";

import { useEffect, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { getCoverage, type BridgeCoverage, type BridgeFieldStatus } from "@/lib/bridge-api";

const STATUS_LABEL: Record<BridgeFieldStatus, string> = {
  confirmed: "Confirmed",
  needs_input: "Needs your input",
  not_reached: "Never traced",
};

const STATUS_TONE: Record<BridgeFieldStatus, string> = {
  confirmed: "text-[var(--mint)] border-[var(--mint)]/30",
  needs_input: "text-[var(--amber)] border-[var(--amber)]/30",
  not_reached: "text-[var(--coral)] border-[var(--coral)]/30",
};

const STATUSES: BridgeFieldStatus[] = ["confirmed", "needs_input", "not_reached"];

/** Field-level congruency for one session — how much of the original report
 * got confirmed vs. still needs input vs. was never reached by a trace turn
 * at all (see central_reporting_agent.bridge.coverage for why that last
 * bucket matters and isn't visible anywhere else in this UI). */
export function CoverageSummary({ sessionId }: Readonly<{ sessionId: string }>) {
  const [coverage, setCoverage] = useState<BridgeCoverage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setCoverage(null);
    setError(null);
    getCoverage(sessionId)
      .then((data) => {
        if (!cancelled) setCoverage(data);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  if (error) return <p className="text-[12.5px] text-[var(--coral)]">{error}</p>;
  if (!coverage) return <p className="text-[12.5px] text-[var(--muted)]">Loading coverage…</p>;

  const notReachedFields = coverage.fields.filter((f) => f.status === "not_reached");

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center gap-4">
        <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full border-2 border-[var(--mint)]/40 font-mono text-[15px] font-semibold text-[var(--mint)]">
          {coverage.congruency_pct}%
        </div>
        <div className="min-w-0">
          <div className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--muted)]">
            Congruency with the original report
          </div>
          <p className="text-[12.5px] text-[var(--bone-soft)]">
            {coverage.confirmed} of {coverage.total} traceable field{coverage.total === 1 ? "" : "s"} confirmed
            and ready to ingest.
          </p>
        </div>
      </div>

      <div className="flex flex-wrap gap-2">
        {STATUSES.map((status) => (
          <div
            key={status}
            className={`rounded-full border px-3 py-1 text-[12px] ${STATUS_TONE[status]}`}
          >
            {STATUS_LABEL[status]}: {coverage[status]}
          </div>
        ))}
        {coverage.unsupported_count > 0 && (
          <div className="rounded-full border border-[var(--line-hi)] px-3 py-1 text-[12px] text-[var(--muted)]">
            Non-Postgres source: {coverage.unsupported_count}
          </div>
        )}
      </div>

      {notReachedFields.length > 0 && (
        <div className="rounded-[10px] border border-[var(--coral)]/30 bg-[var(--coral)]/8 p-3">
          <div className="mb-1.5 flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--coral)]">
            <AlertTriangle size={12} />
            Never traced ({notReachedFields.length})
          </div>
          <p className="mb-2 text-[12.5px] text-[var(--bone-soft)]">
            The agent never looked at these fields this run — they&apos;ll be silently missing from the
            ingested dashboard unless you retry tracing.
          </p>
          <ul className="flex flex-wrap gap-1.5">
            {notReachedFields.map((f) => (
              <li
                key={f.field_id}
                className="rounded-full bg-[var(--surface-hi)] px-2.5 py-1 text-[12px] text-[var(--bone-soft)]"
              >
                {f.field_id}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
