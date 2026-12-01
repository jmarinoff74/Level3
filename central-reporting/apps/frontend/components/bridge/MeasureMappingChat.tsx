"use client";

import { useState } from "react";
import { Check, ChevronDown, ChevronRight, Sparkles, X } from "lucide-react";
import { type BridgeCandidate, rejectMeasure, resolveMeasure } from "@/lib/bridge-api";
import { refreshActiveSession } from "@/lib/bridge-session-state";

function parseSqlExpression(evidenceJson: string): string | null {
  try {
    const evidence = JSON.parse(evidenceJson) as { sql_expression?: unknown };
    return typeof evidence.sql_expression === "string" ? evidence.sql_expression : null;
  } catch {
    return null;
  }
}

const AGG_WORDS: Record<string, string> = { SUM: "total", AVG: "average", MAX: "highest", MIN: "lowest" };

function stripQuotes(ident: string): string {
  return ident.trim().replace(/^"(.*)"$/, "$1");
}

// Friendly names for the columns/events these proposals actually reference —
// a business user reads "the requested delivery date", never
// "po_req_orig_dlvr_dt". Unknown identifiers fall back to their raw name in
// quotes, so this never hides which column is meant.
const COLUMN_LABELS: Record<string, string> = {
  po_req_orig_dlvr_dt: "the requested delivery date",
  po_req_upd_dlvr_dt: "the updated requested delivery date",
  event_actual_dt: "the date it actually happened",
  event_theor_dt: "the expected date",
  batch_num: "batch number",
  po_num: "PO number",
  glbl_brand_nm: "brand",
  mat_desc: "material description",
  mat_id: "material number",
  plant_nm: "plant name",
  plant_id: "plant ID",
  days_late_power_bi: "days late",
};

const EVENT_LABELS: Record<string, string> = {
  material_delivered: "material delivered",
  material_shipped: "material shipped",
  qa_usage_decision: "QA usage decision (batch release)",
  qa_inspection_start: "QA inspection start",
  po_issued: "PO issued",
  po_confirmation: "PO confirmation",
};

function columnLabel(raw: string): string {
  const col = stripQuotes(raw).toLowerCase();
  return COLUMN_LABELS[col] ?? `"${stripQuotes(raw)}"`;
}

/**
 * A business user can't read SQL — this recognizes the small, fixed set of
 * shapes propose_measure_sql actually produces (a plain aggregate, or the
 * workdays_between/lookup_value macros — see query_validator.py, each
 * optionally carrying one FILTER (WHERE ...) clause) and turns each into one
 * plain-English sentence. Returns null for anything it doesn't recognize —
 * the raw SQL still shows in the "Technical details" section below either
 * way, so an unrecognized shape never hides information, it just skips the
 * summary.
 */
function humanizeSqlExpression(sql: string): string | null {
  let trimmed = sql.trim();

  // Peel a trailing FILTER (WHERE ...) off first — every real proposal in
  // this report family carries one (e.g. event_nm = 'material_delivered'),
  // and the previous version's shape patterns required the aggregate to END
  // the string, so the summary silently never rendered for exactly the
  // proposals humans see most.
  let filterText = "";
  const filterMatch = /\s+FILTER\s*\(\s*WHERE\s+(.+)\)\s*$/i.exec(trimmed);
  if (filterMatch) {
    const body = filterMatch[1].trim();
    const eventEq = /^event_nm\s*=\s*'([^']+)'$/i.exec(body);
    filterText = eventEq
      ? `, looking only at "${EVENT_LABELS[eventEq[1]] ?? eventEq[1]}" milestone rows`
      : `, counting only rows where ${body}`;
    trimmed = trimmed.slice(0, filterMatch.index).trim();
  }

  const workdays = trimmed.match(/^(SUM|AVG|MAX|MIN)\(\s*WORKDAYS_BETWEEN\(\s*(.+?)\s*,\s*(.+?)\s*\)\s*\)$/i);
  if (workdays) {
    const [, agg, a, b] = workdays;
    const word = AGG_WORDS[agg.toUpperCase()] ?? agg.toLowerCase();
    return (
      `The ${word} number of workdays between ${columnLabel(a)} and ${columnLabel(b)}${filterText}. ` +
      "Positive means late, negative means early; weekends don't count."
    );
  }

  const lookup = trimmed.match(
    /^(SUM|AVG|MAX|MIN|COUNT)\(\s*LOOKUP_VALUE\(\s*(.+?),\s*'([^']+)'\s*,\s*'([^']+)'\s*,\s*'([^']+)'\s*,\s*'([^']+)'\s*\)\s*\)$/i,
  );
  if (lookup) {
    const [, , localCol, , table, , targetCol] = lookup;
    return `The ${columnLabel(targetCol)} for this row's ${columnLabel(localCol)}, looked up from the "${table}" reference table${filterText}.`;
  }

  const plain = trimmed.match(/^(SUM|AVG|MAX|MIN|COUNT)\(\s*(DISTINCT\s+)?"?([\w.]+)"?(?:::\w+)?\s*\)$/i);
  if (plain) {
    const [, agg, distinct, col] = plain;
    const upperAgg = agg.toUpperCase();
    const word =
      upperAgg === "COUNT"
        ? distinct
          ? "number of distinct values of"
          : "number of rows with"
        : AGG_WORDS[upperAgg] ?? agg.toLowerCase();
    return `The ${word} ${columnLabel(col)}${filterText}.`;
  }

  return null;
}

/**
 * Human approval for one agent-proposed DAX-measure column + SQL aggregate
 * translation (see propose_measure_sql / mappings.resolve_measure). Distinct
 * from MappingChat: this isn't picking a table — the table is already
 * confirmed — it's judging whether a specific SQL fragment faithfully
 * reproduces a DAX formula, so the original DAX and the proposed SQL are
 * both shown and the human can only approve or keep it as a plain table,
 * never edit the SQL themselves (approving something they didn't write
 * isn't the same bar as writing/trusting it blind).
 */
export function MeasureMappingChat({
  sessionId,
  fieldId,
  candidate,
}: Readonly<{ sessionId: string; fieldId: string; candidate: BridgeCandidate }>) {
  const measureName = candidate.measure_name ?? "";
  const sqlExpression = parseSqlExpression(candidate.evidence_json);
  const [busy, setBusy] = useState(false);
  const [resolved, setResolved] = useState<"approved" | "rejected" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);

  async function approve() {
    if (!sqlExpression || !candidate.column_name) return;
    setBusy(true);
    setError(null);
    try {
      await resolveMeasure(sessionId, fieldId, measureName, {
        resolved_column: candidate.column_name,
        sql_expression: sqlExpression,
        candidate_id: candidate.id,
      });
      setResolved("approved");
      refreshActiveSession();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function reject() {
    setBusy(true);
    setError(null);
    try {
      await rejectMeasure(sessionId, fieldId, measureName);
      setResolved("rejected");
      refreshActiveSession();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const summary = sqlExpression ? humanizeSqlExpression(sqlExpression) : null;

  if (resolved === "approved") {
    return (
      <div className="rounded-[var(--r,12px)] border border-[var(--line-hi)] bg-[var(--surface-hi)] px-3.5 py-3 text-[13px]">
        <div className="kicker mb-1 flex items-center gap-1.5 text-[var(--mint)]">
          <Check size={12} /> Chart approved
        </div>
        <p className="text-[var(--bone-soft)]">{summary ?? measureName}</p>
      </div>
    );
  }
  if (resolved === "rejected") {
    return (
      <div className="rounded-[var(--r,12px)] border border-[var(--line-hi)] bg-[var(--surface-hi)] px-3.5 py-3 text-[13px]">
        <div className="kicker mb-1 flex items-center gap-1.5 text-[var(--muted)]">
          <X size={12} /> Kept as table
        </div>
        <p className="text-[var(--bone-soft)]">{measureName} will render as a table, not a chart.</p>
      </div>
    );
  }

  return (
    <div className="rounded-[var(--r,12px)] border border-dashed border-[var(--line-hi)] bg-[var(--surface-hi)] px-3.5 py-3">
      <div className="kicker mb-2 flex items-center gap-1.5 text-[var(--amber)]">
        <Sparkles size={12} />
        {measureName} — proposed as a chart
      </div>

      <div className="mb-2 rounded-[10px] bg-[var(--surface-soft)] px-3 py-2">
        <p className="text-[13px] leading-snug text-[var(--bone-soft)]">
          {summary ?? "This will be computed using the technical query below — expand for details."}
        </p>
      </div>

      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="mb-2 flex items-center gap-1 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--muted)] transition-colors hover:text-[var(--bone-soft)]"
      >
        {expanded ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
        Technical details
      </button>
      {expanded && (
        <div className="mb-2 flex flex-col gap-2">
          <div className="rounded-[10px] bg-[var(--surface-soft)] px-3 py-2">
            <div className="mb-1 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--muted)]">
              Proposed SQL
            </div>
            <code className="text-[12.5px] text-[var(--mint)]">{sqlExpression ?? "(missing)"}</code>
          </div>
          {candidate.dax_expression && (
            <div className="rounded-[10px] bg-[var(--surface-soft)] px-3 py-2">
              <div className="mb-1 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--muted)]">
                Original DAX
              </div>
              <pre className="whitespace-pre-wrap text-[11.5px] leading-snug text-[var(--bone-soft)]">
                {candidate.dax_expression}
              </pre>
            </div>
          )}
        </div>
      )}

      {error && <p className="mb-2 text-[12.5px] text-[var(--coral)]">{error}</p>}

      <div className="flex gap-2">
        <button
          type="button"
          disabled={busy || !sqlExpression || !candidate.column_name}
          onClick={() => void approve()}
          className="rounded-full bg-[var(--mint)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--ink)] transition-opacity hover:opacity-90 disabled:opacity-40"
        >
          Approve
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => void reject()}
          className="rounded-full border border-[var(--line-hi)] px-3 py-1.5 text-[12.5px] text-[var(--bone-soft)] transition-colors hover:border-[var(--coral)] hover:text-[var(--coral)] disabled:opacity-40"
        >
          Keep as table
        </button>
      </div>
    </div>
  );
}
