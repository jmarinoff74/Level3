"use client";

/**
 * Home-page Databricks (EDB) investigation breakdown strip — counts by
 * Owning Group and by Result Classification, grouped client-side from
 * /api/dbx/investigations (PostgREST-style fetches don't do GROUP BY, so
 * aggregation happens here, same as chat_backend/dbx_connector/analytics.py
 * does server-side).
 */

import { useEffect } from "react";
import { AlertTriangle, Building2 } from "lucide-react";
import { setEdbInvestigationsTable } from "@/lib/home-context";
import { useDbxInvestigations } from "@/lib/use-reporting-api";

const TONE_BG = {
  positive: "var(--mint)",
  warning: "var(--amber)",
  critical: "var(--coral)",
  neutral: "var(--bone-soft)",
} as const;

export function EdbLeaderboards() {
  const investigations = useDbxInvestigations({ limit: 200 });
  const rows = investigations.data ?? [];

  useEffect(() => {
    if (rows.length === 0) return;
    setEdbInvestigationsTable(
      rows.map((r) => ({
        prId: r.pr_id,
        title: r.Title,
        status: r.Status_Name,
        owningGroup: r["Owning Group"] as string | null,
        resultClassification: r["Result Classification"] as string | null,
        openedDate: r.opened_dt as string | null,
      })),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows.map((r) => r.pr_id).join(",")]);

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-4 reveal" style={{ animationDelay: "260ms" }}>
      <ByOwningGroupPanel rows={rows} />
      <ByResultClassificationPanel rows={rows} />
    </div>
  );
}

function ByOwningGroupPanel({ rows }: Readonly<{ rows: ReturnType<typeof useDbxInvestigations>["data"] }>) {
  const groups = new Map<string, number>();
  for (const r of rows ?? []) {
    const key = (r["Owning Group"] as string | null) || "Unassigned";
    groups.set(key, (groups.get(key) ?? 0) + 1);
  }
  const items = Array.from(groups.entries())
    .map(([group, count]) => ({ group, count }))
    .sort((a, b) => b.count - a.count)
    .slice(0, 8);
  const max = Math.max(...items.map((it) => it.count), 1);

  return (
    <Panel icon={<Building2 size={13} />} label="Investigations" tagline="by owning group" subtitle="Open + closed investigation counts by site">
      {items.length === 0 ? <Empty /> : (
        <ul className="divide-y divide-[var(--line)]">
          {items.map((it, i) => (
            <Row key={it.group} rank={i + 1} label={it.group} value={it.count} width={it.count / max} color={TONE_BG.neutral} unit=" cases" valueDecimals={0} />
          ))}
        </ul>
      )}
    </Panel>
  );
}

function ByResultClassificationPanel({ rows }: Readonly<{ rows: ReturnType<typeof useDbxInvestigations>["data"] }>) {
  const groups = new Map<string, number>();
  for (const r of rows ?? []) {
    const key = (r["Result Classification"] as string | null) || "Unclassified";
    groups.set(key, (groups.get(key) ?? 0) + 1);
  }
  const items = Array.from(groups.entries())
    .map(([classification, count]) => ({ classification, count }))
    .sort((a, b) => b.count - a.count)
    .slice(0, 8);
  const max = Math.max(...items.map((it) => it.count), 1);

  return (
    <Panel icon={<AlertTriangle size={13} />} label="Investigations" tagline="by classification" subtitle="Result classification breakdown">
      {items.length === 0 ? <Empty /> : (
        <ul className="divide-y divide-[var(--line)]">
          {items.map((it, i) => (
            <Row
              key={it.classification}
              rank={i + 1}
              label={it.classification}
              value={it.count}
              width={it.count / max}
              color={/confirmed/i.test(it.classification) ? TONE_BG.critical : TONE_BG.neutral}
              unit=" cases"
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
  rank, label, value, width, color, unit, valueDecimals,
}: Readonly<{
  rank: number;
  label: string;
  value: number | null;
  width: number;
  color: string;
  unit?: string;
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
        </div>
        <span className="font-mono tabular text-[13px] text-[var(--bone)]">
          {v}{unit && <span className="text-[var(--muted)] text-[10px] ml-0.5">{unit}</span>}
        </span>
      </div>
      <div className="relative h-1 mt-1.5 rounded-full bg-[var(--surface-hi)]/60 overflow-hidden">
        <div className="absolute inset-y-0 left-0 rounded-full"
             style={{ width: `${w}%`, background: color, transition: "width 700ms cubic-bezier(.16,1,.3,1)" }} />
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
