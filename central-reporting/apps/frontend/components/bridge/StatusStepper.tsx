"use client";

import { AlertTriangle, Check, Loader2 } from "lucide-react";
import type { BridgeSessionStatus } from "@/lib/bridge-api";

// "extracting"/"tracing" are both in-flight sub-states of the same "working" step visually,
// and "resolved"/"ingesting" both sit at the "ready" step until ingestion actually completes.
const DISPLAY_INDEX: Record<string, number> = {
  uploaded: 0,
  extracting: 1,
  tracing: 1,
  awaiting_human: 2,
  resolved: 3,
  ingesting: 3,
  ingested: 4,
};
const DISPLAY_STEPS = ["Uploaded", "Tracing", "Your input", "Resolved", "Ingested"];

/**
 * A horizontal progress stepper for one bridge session's lifecycle. "failed"
 * and "cancelled" are terminal branches off this line, not points on it — an
 * error can happen mid-trace at any step, so it renders as a distinct banner
 * (see FailedBanner) rather than warping the stepper itself.
 */
export function StatusStepper({ status }: Readonly<{ status: BridgeSessionStatus }>) {
  if (status === "failed" || status === "cancelled") return null;

  const currentIndex = DISPLAY_INDEX[status] ?? 0;
  const isWorking = status === "extracting" || status === "tracing" || status === "ingesting";

  return (
    <div className="flex items-center gap-1.5">
      {DISPLAY_STEPS.map((label, i) => {
        const done = i < currentIndex;
        const active = i === currentIndex;
        return (
          <div key={label} className="flex items-center gap-1.5">
            <div
              className={`flex items-center gap-1.5 rounded-full px-2.5 py-1 font-mono text-[10.5px] uppercase tracking-[0.12em] transition-colors ${
                done
                  ? "bg-[var(--mint)]/10 text-[var(--mint)]"
                  : active
                    ? "bg-[var(--amber)]/10 text-[var(--amber)]"
                    : "text-[var(--muted)]"
              }`}
            >
              {done && <Check size={11} />}
              {active && isWorking && <Loader2 size={11} className="animate-spin" />}
              {label}
            </div>
            {i < DISPLAY_STEPS.length - 1 && (
              <div className={`h-px w-4 ${done ? "bg-[var(--mint)]/40" : "bg-[var(--line-hi)]"}`} />
            )}
          </div>
        );
      })}
    </div>
  );
}

/** Shown in place of the stepper when a turn errored — surfaces the reason
 * and offers a one-click retry instead of leaving the session looking stuck. */
export function FailedBanner({
  errorText,
  busy,
  onRetry,
}: Readonly<{ errorText: string | null; busy: boolean; onRetry: () => void }>) {
  return (
    <div className="flex items-center gap-3 rounded-[10px] border border-[var(--coral)]/30 bg-[var(--coral)]/8 px-3 py-2">
      <AlertTriangle size={14} className="shrink-0 text-[var(--coral)]" />
      <div className="min-w-0 flex-1">
        <div className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--coral)]">
          Turn ended in an error
        </div>
        <p className="truncate text-[12.5px] text-[var(--bone-soft)]" title={errorText ?? undefined}>
          {errorText ?? "The agent stopped before it could finish this turn."}
        </p>
      </div>
      <button
        type="button"
        disabled={busy}
        onClick={onRetry}
        className="shrink-0 rounded-full border border-[var(--coral)]/40 px-3 py-1.5 text-[12px] font-medium text-[var(--coral)] transition-colors hover:bg-[var(--coral)]/10 disabled:opacity-40"
      >
        {busy ? "Retrying…" : "Retry"}
      </button>
    </div>
  );
}
