"use client";

/**
 * Home-page Databricks (EDB) section — one row per Lab Investigation,
 * sourced from /api/dbx/investigations.
 */

import { useEffect } from "react";
import type { Investigation } from "@/lib/api";
import { setEdbInvestigationsTable } from "@/lib/home-context";

const CLASSIFICATION_DOT: Record<string, string> = {
  Atypical: "var(--amber)",
  "Confirmed OOL": "var(--coral)",
  "Confirmed OOS": "var(--coral)",
  "No Impact": "var(--mint)",
};

export function InvestigationsTable({ investigations }: { investigations: Investigation[] }) {
  const rows = [...investigations]
    .sort((a, b) => (b.opened_dt ?? "").localeCompare(a.opened_dt ?? ""))
    .slice(0, 32);

  useEffect(() => {
    setEdbInvestigationsTable(
      rows.map((r) => ({
        prId: r.pr_id,
        title: r.Title,
        status: r.Status_Name,
        owningGroup: r["Owning Group"] as string | null,
        resultClassification: r["Result Classification"] as string | null,
        openedDate: r.opened_dt,
      })),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows.map((r) => r.pr_id).join(",")]);

  return (
    <div className="surface-soft p-0 overflow-hidden reveal" style={{ animationDelay: "320ms" }}>
      <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--line)]">
        <div>
          <span className="kicker">[ Investigations · {rows.length.toString().padStart(2, "0")} shown ]</span>
          <div className="font-display-stand text-[22px] mt-1">Lab Investigations</div>
        </div>
        <div className="font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted)]">
          Most recent first
        </div>
      </div>

      <table className="w-full text-sm">
        <thead>
          <tr className="text-left font-mono text-[10.5px] tracking-[0.16em] uppercase text-[var(--muted)]">
            <th className="px-5 py-3 font-normal w-10">#</th>
            <th className="py-3 pr-3 font-normal">Title</th>
            <th className="py-3 pr-3 font-normal">Owning Group</th>
            <th className="py-3 pr-3 font-normal">Classification</th>
            <th className="py-3 pr-3 font-normal">Opened</th>
            <th className="py-3 pr-5 font-normal text-right">Status</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr
              key={r.pr_id}
              className="border-t border-[var(--line)] hover:bg-[var(--surface-hi)]/40 transition-colors group"
            >
              <td className="px-5 py-3 font-mono text-[11px] tabular text-[var(--muted)]">
                {String(i + 1).padStart(2, "0")}
              </td>
              <td className="py-3 pr-3">
                <div className="font-display-stand text-[17px] text-[var(--bone)]">{r.Title}</div>
              </td>
              <td className="py-3 pr-3 text-[var(--bone-soft)] text-[13px]">{(r["Owning Group"] as string) ?? "—"}</td>
              <td className="py-3 pr-3">
                {r["Result Classification"] ? (
                  <span className="inline-flex items-center gap-2 font-mono text-[11px] tracking-wider uppercase text-[var(--muted-hi)]">
                    <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: CLASSIFICATION_DOT[r["Result Classification"] as string] ?? "var(--muted)" }} />
                    {r["Result Classification"] as string}
                  </span>
                ) : "—"}
              </td>
              <td className="py-3 pr-3 font-mono text-[11px] tabular text-[var(--bone-soft)]">{r.opened_dt?.slice(0, 10) ?? "—"}</td>
              <td className="py-3 pr-5 text-right font-mono tabular text-[13px] text-[var(--bone)]">
                {r.Status_Name}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
