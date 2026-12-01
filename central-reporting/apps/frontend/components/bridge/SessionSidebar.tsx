"use client";

import { useState } from "react";
import { Trash2 } from "lucide-react";
import type { BridgeSession } from "@/lib/bridge-api";

const STATUS_LABEL: Record<string, string> = {
  uploaded: "Uploaded",
  extracting: "Parsing…",
  tracing: "Tracing…",
  awaiting_human: "Needs input",
  resolved: "Ready to ingest",
  ingesting: "Ingesting…",
  ingested: "Ingested",
  failed: "Failed",
  cancelled: "Cancelled",
};

const STATUS_TONE: Record<string, string> = {
  awaiting_human: "text-[var(--amber)]",
  failed: "text-[var(--coral)]",
  ingested: "text-[var(--mint)]",
  resolved: "text-[var(--mint)]",
};

const STATUS_DOT: Record<string, string> = {
  extracting: "bg-[var(--muted)]",
  tracing: "bg-[var(--muted)]",
  awaiting_human: "bg-[var(--amber)]",
  failed: "bg-[var(--coral)]",
  ingested: "bg-[var(--mint)]",
  resolved: "bg-[var(--mint)]",
};

const LIVE_STATUSES = new Set(["extracting", "tracing", "ingesting"]);

export function SessionSidebar({
  sessions,
  activeSessionId,
  onSelect,
  onDelete,
}: Readonly<{
  sessions: BridgeSession[];
  activeSessionId: string | null;
  onSelect: (sessionId: string) => void;
  onDelete: (sessionId: string) => void;
}>) {
  const [confirmingId, setConfirmingId] = useState<string | null>(null);

  if (sessions.length === 0) {
    return <p className="text-[12.5px] text-[var(--muted)]">No sessions yet.</p>;
  }
  return (
    <div className="flex flex-col gap-1.5">
      {sessions.map((session) => {
        const title = (session.state?.report_title as string | undefined) ?? session.upload_id;
        const confirming = confirmingId === session.id;
        return (
          <div
            key={session.id}
            className={`group relative overflow-hidden rounded-[var(--r-sm,8px)] border transition-colors ${
              session.id === activeSessionId
                ? "border-[var(--mint)] bg-[var(--mint)]/5"
                : "border-transparent hover:bg-[var(--surface-soft)]"
            }`}
          >
            {session.id === activeSessionId && (
              <span className="absolute inset-y-0 left-0 w-[2.5px] bg-[var(--mint)]" aria-hidden />
            )}
            <button
              type="button"
              onClick={() => onSelect(session.id)}
              className="w-full px-2.5 py-2 pr-8 text-left text-[13px]"
            >
              <div className="truncate text-[var(--bone-soft)]">{title}</div>
              <div
                className={`flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-[0.12em] ${STATUS_TONE[session.status] ?? "text-[var(--muted)]"}`}
              >
                <span
                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${STATUS_DOT[session.status] ?? "bg-[var(--muted)]"} ${
                    LIVE_STATUSES.has(session.status) ? "animate-pulse" : ""
                  }`}
                />
                {STATUS_LABEL[session.status] ?? session.status}
              </div>
            </button>

            {confirming ? (
              <div className="absolute inset-y-0 right-1 flex items-center gap-1">
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setConfirmingId(null);
                    onDelete(session.id);
                  }}
                  className="rounded-full bg-[var(--coral)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--ink)]"
                >
                  Delete
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setConfirmingId(null);
                  }}
                  className="rounded-full border border-[var(--line-hi)] px-2 py-0.5 text-[10.5px] text-[var(--muted-hi)]"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setConfirmingId(session.id);
                }}
                title="Delete session"
                className="absolute top-2 right-1.5 rounded p-1 text-[var(--muted)] opacity-0 transition-opacity hover:bg-[var(--coral)]/15 hover:text-[var(--coral)] group-hover:opacity-100"
              >
                <Trash2 size={12} />
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}
