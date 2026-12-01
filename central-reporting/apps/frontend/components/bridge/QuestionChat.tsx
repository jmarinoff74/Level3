"use client";

import { useState } from "react";
import { Check, MessageCircleQuestion, Send } from "lucide-react";
import { answerQuestion, type BridgeQuestion } from "@/lib/bridge-api";
import { refreshActiveSession } from "@/lib/bridge-session-state";

/**
 * A free-text question the agent asked when it had no candidate tables to
 * propose yet — most commonly "which schema should I look in?" Distinct from
 * MappingChat: there's no schema/table to confirm here, just an answer that
 * feeds the agent's next investigation turn.
 */
export function QuestionChat({
  sessionId,
  question,
}: Readonly<{ sessionId: string; question: BridgeQuestion }>) {
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (question.status === "answered") {
    return (
      <div className="rounded-[var(--r,12px)] border border-[var(--line-hi)] bg-[var(--surface-hi)] px-3.5 py-3 text-[13px]">
        <div className="kicker mb-1 flex items-center gap-1.5 text-[var(--mint)]">
          <Check size={12} /> Answered
        </div>
        <p className="text-[var(--bone-soft)]">
          {question.field_id}: {question.question} → {question.answer}
        </p>
      </div>
    );
  }

  async function submit() {
    const text = input.trim();
    if (!text || busy) return;
    setBusy(true);
    setError(null);
    try {
      await answerQuestion(sessionId, question.id, text);
      refreshActiveSession();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-[var(--r,12px)] border border-dashed border-[var(--line-hi)] bg-[var(--surface-hi)] px-3.5 py-3">
      <div className="kicker mb-2 flex items-center gap-1.5 text-[var(--amber)]">
        <MessageCircleQuestion size={12} />
        {question.field_id}
      </div>
      <div className="mb-3 rounded-[10px] bg-[var(--surface-soft)] px-3 py-2 text-[13px] leading-snug text-[var(--bone-soft)]">
        {question.question}
      </div>
      {error && <p className="mb-2 text-[12.5px] text-[var(--coral)]">{error}</p>}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
        className="flex gap-2"
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Your answer…"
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
