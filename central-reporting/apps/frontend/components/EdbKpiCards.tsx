"use client";

/**
 * Headline KPI cards for the Home page's Databricks (EDB) section — open/
 * closed Lab Investigation counts and TAMC/TYMC out-of-limit counts, sourced
 * from /api/dbx/summary.
 */

import { useEffect } from "react";
import type { DbxSummary } from "@/lib/api";
import { setEdbKpiCards } from "@/lib/home-context";

type Tone = "positive" | "warning" | "critical" | "neutral";

type Card = {
  key: string;
  code: string;
  label: string;
  value: number;
  tone: Tone;
};

function buildCards(s: DbxSummary): Card[] {
  return [
    { key: "open", code: "LI", label: "Open investigations", value: s.open_investigations, tone: s.open_investigations > 0 ? "warning" : "positive" },
    { key: "closed", code: "LI", label: "Closed investigations", value: s.closed_investigations, tone: "neutral" },
    { key: "tamc", code: "QC", label: "TAMC out of limit", value: s.tamc_out_of_limit, tone: s.tamc_out_of_limit > 0 ? "critical" : "positive" },
    { key: "tymc", code: "QC", label: "TYMC out of limit", value: s.tymc_out_of_limit, tone: s.tymc_out_of_limit > 0 ? "critical" : "positive" },
  ];
}

export function EdbKpiCards({ summary }: { summary: DbxSummary | undefined }) {
  const cards = summary ? buildCards(summary) : [];

  useEffect(() => {
    setEdbKpiCards(cards.map((c) => ({ key: c.key, label: c.label, value: c.value, tone: c.tone })));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cards.map((c) => `${c.key}:${c.value}`).join(",")]);

  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,180px),1fr))] gap-3">
      {cards.map((c, i) => (
        <div
          key={c.key}
          className="surface-soft min-w-0 overflow-hidden p-5 reveal scanlines"
          style={{ animationDelay: `${120 + i * 70}ms` }}
        >
          <div className="flex min-w-0 items-center justify-between gap-2">
            <span className="min-w-0 truncate font-mono text-[10.5px] tracking-[0.2em] text-[var(--muted-hi)]">
              {c.code}
            </span>
            <span
              className="inline-block h-1.5 w-1.5 rounded-full"
              style={{
                background:
                  c.tone === "positive" ? "var(--mint)" :
                  c.tone === "warning"  ? "var(--amber)" :
                  c.tone === "critical" ? "var(--coral)" : "var(--muted)",
                boxShadow:
                  c.tone === "positive" ? "0 0 10px var(--mint)" :
                  c.tone === "warning"  ? "0 0 10px var(--amber)" :
                  c.tone === "critical" ? "0 0 10px var(--coral)" : "none",
              }}
            />
          </div>

          <div className="mt-2 text-[13px] text-[var(--bone-soft)] leading-snug truncate" title={c.label}>
            {c.label}
          </div>

          <div className="mt-3 flex min-w-0 items-baseline gap-2">
            <span className={`hero-num block max-w-full overflow-hidden text-ellipsis whitespace-nowrap tone-${c.tone}`}>
              {c.value.toLocaleString()}
            </span>
          </div>
        </div>
      ))}
    </div>
  );
}
