"use client";

import { useState } from "react";
import { Check, HelpCircle, ListFilter, Send } from "lucide-react";
import {
  type BridgeCandidate,
  type BridgeSearchMatch,
  resolveMapping,
  searchMapping,
} from "@/lib/bridge-api";
import { refreshActiveSession } from "@/lib/bridge-session-state";

type Turn =
  | { role: "agent"; text: string; suggestions?: BridgeSearchMatch[] }
  | { role: "user"; text: string };

function suggestionLabel(s: BridgeSearchMatch): string {
  const path = s.column_name ? `${s.schema_name}.${s.table_name}.${s.column_name}` : `${s.schema_name}.${s.table_name}`;
  return `${path} · ${Math.round(s.score * 100)}%`;
}

/**
 * A per-field mapping conversation — replaces a rigid schema/table/column
 * form with a real back-and-forth: the user describes the table in plain
 * language (typos included), the backend fuzzy-matches it against the
 * actual allow-listed schema (central_reporting_agent.bridge.fuzzy_search), and
 * suggestions come back as clickable chips instead of requiring an exact
 * identifier up front.
 */
export function MappingChat({
  sessionId,
  fieldId,
  candidates,
}: Readonly<{ sessionId: string; fieldId: string; candidates: BridgeCandidate[] }>) {
  const isUnsupported = candidates.some((c) => c.source_kind === "unsupported_source");
  const agentSuggestions: BridgeSearchMatch[] = candidates
    .filter((c) => c.schema_name && c.table_name)
    .map((c) => ({
      schema_name: c.schema_name!,
      table_name: c.table_name!,
      column_name: c.column_name,
      score: c.confidence ?? 0.5,
    }));

  const [turns, setTurns] = useState<Turn[]>([
    {
      role: "agent",
      text: isUnsupported
        ? `I couldn't automatically map ${fieldId} — its source doesn't look like Postgres. Tell me where it actually lives (a rough description is fine, I'll handle typos) and I'll find it.`
        : agentSuggestions.length > 0
          ? `I'm not fully confident about ${fieldId}. Here's what I found so far — pick one below, or tell me where it actually lives.`
          : `I couldn't find a confident match for ${fieldId}. Tell me where it actually lives (a rough description is fine, I'll handle typos) and I'll find it.`,
      suggestions: agentSuggestions.length > 0 ? agentSuggestions : undefined,
    },
  ]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [resolved, setResolved] = useState<{ schema: string; table: string } | null>(null);

  async function confirm(match: BridgeSearchMatch) {
    setBusy(true);
    try {
      const mapping = await resolveMapping(sessionId, fieldId, {
        resolved_schema: match.schema_name,
        resolved_table: match.table_name,
        resolved_column: match.column_name ?? undefined,
      });
      setResolved({ schema: mapping.resolved_schema, table: mapping.resolved_table });
      refreshActiveSession();
    } catch (error) {
      setTurns((prev) => [
        ...prev,
        { role: "agent", text: `Couldn't save that: ${error instanceof Error ? error.message : String(error)}` },
      ]);
    } finally {
      setBusy(false);
    }
  }

  async function send() {
    const text = input.trim();
    if (!text || busy) return;
    setInput("");
    setTurns((prev) => [...prev, { role: "user", text }]);
    setBusy(true);
    try {
      const matches = await searchMapping(sessionId, fieldId, text);
      setTurns((prev) => [
        ...prev,
        matches.length === 0
          ? {
              role: "agent",
              text: "I couldn't find anything close to that — try describing it differently, or give me the exact schema.table.",
            }
          : { role: "agent", text: "Here's what I found:", suggestions: matches },
      ]);
    } catch (error) {
      setTurns((prev) => [
        ...prev,
        { role: "agent", text: `Search failed: ${error instanceof Error ? error.message : String(error)}` },
      ]);
    } finally {
      setBusy(false);
    }
  }

  if (resolved) {
    return (
      <div className="rounded-[var(--r,12px)] border border-[var(--line-hi)] bg-[var(--surface-hi)] px-3.5 py-3 text-[13px]">
        <div className="kicker mb-1 flex items-center gap-1.5 text-[var(--mint)]">
          <Check size={12} /> Confirmed
        </div>
        <p className="text-[var(--bone-soft)]">
          {fieldId} → {resolved.schema}.{resolved.table}
        </p>
      </div>
    );
  }

  return (
    <div className="rounded-[var(--r,12px)] border border-dashed border-[var(--line-hi)] bg-[var(--surface-hi)] px-3.5 py-3">
      <div className="kicker mb-2 flex items-center gap-1.5 text-[var(--amber)]">
        {agentSuggestions.length > 0 ? <ListFilter size={12} /> : <HelpCircle size={12} />}
        {fieldId}
      </div>

      <div className="mb-3 flex flex-col gap-2.5">
        {turns.map((turn, i) => (
          <div key={i} className={turn.role === "user" ? "ml-8" : ""}>
            <div
              className={`rounded-[10px] px-3 py-2 text-[13px] leading-snug ${
                turn.role === "user"
                  ? "bg-[var(--mint)]/10 text-[var(--bone)]"
                  : "bg-[var(--surface-soft)] text-[var(--bone-soft)]"
              }`}
            >
              {turn.text}
            </div>
            {turn.role === "agent" && turn.suggestions && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {turn.suggestions.map((match, si) => (
                  <button
                    key={si}
                    type="button"
                    disabled={busy}
                    onClick={() => void confirm(match)}
                    className="rounded-full border border-[var(--line-hi)] px-2.5 py-1 text-[12px] text-[var(--bone-soft)] transition-colors hover:border-[var(--mint)] hover:text-[var(--mint)] disabled:opacity-40"
                  >
                    {suggestionLabel(match)}
                  </button>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
        className="flex gap-2"
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Describe where this lives — typos are fine…"
          disabled={busy}
          className="flex-1 rounded-full border border-[var(--line-hi)] bg-[var(--surface-soft)] px-3 py-1.5 text-[13px] text-[var(--bone)] placeholder:text-[var(--muted)]"
        />
        <button
          type="submit"
          disabled={busy || !input.trim()}
          className="rounded-full bg-[var(--mint)] p-2 text-[var(--ink)] transition-opacity hover:opacity-90 disabled:opacity-40"
        >
          <Send size={14} />
        </button>
      </form>
    </div>
  );
}
