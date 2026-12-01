"use client";

import { Check, Loader2, Pencil, Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { ThreadMetadata } from "@/lib/chat-protocol";

type Props = Readonly<{
  threads: ThreadMetadata[];
  loading: boolean;
  currentId: string | null;
  onOpen: (thread: ThreadMetadata) => void;
  onRename: (threadId: string, title: string) => Promise<void>;
  onDelete: (threadId: string) => Promise<void>;
  onClose: () => void;
}>;

/** Past conversations, over the chat column. */
export function ChatHistory({ threads, loading, currentId, onOpen, onRename, onDelete, onClose }: Props) {
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !editing) onClose();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [editing, onClose]);

  const run = async (threadId: string, work: () => Promise<void>) => {
    setBusyId(threadId);
    setError(null);
    try {
      await work();
    } catch {
      setError("That change didn't save. Try again.");
    } finally {
      setBusyId(null);
    }
  };

  const saveRename = (threadId: string) =>
    run(threadId, async () => {
      await onRename(threadId, draft);
      setEditing(null);
    });

  return (
    <div className="absolute inset-0 z-30 flex flex-col bg-[var(--ink-soft)] dock-pop">
      <div className="flex items-center justify-between border-b border-[var(--line)] px-4 py-2.5">
        <span className="kicker">[ Chat history ]</span>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close chat history"
          className="rounded-md p-1.5 text-[var(--muted-hi)] hover:bg-[var(--surface-hi)] hover:text-[var(--bone)]"
        >
          <X size={14} />
        </button>
      </div>
      {error && <div className="border-b border-[var(--line)] px-4 py-2 text-[11.5px] text-[var(--coral)]">{error}</div>}
      <div className="flex-1 overflow-y-auto p-2">
        {loading && threads.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-8 text-[12px] text-[var(--muted-hi)]">
            <Loader2 size={13} className="animate-spin" /> Loading conversations
          </div>
        ) : threads.length === 0 ? (
          <p className="py-8 text-center text-[12.5px] text-[var(--muted-hi)]">No conversations yet.</p>
        ) : (
          threads.map((thread) => {
            const active = thread.id === currentId;
            const busy = busyId === thread.id;
            if (editing === thread.id) {
              return (
                <form
                  key={thread.id}
                  className="my-1 flex items-center gap-1 rounded-md border border-[var(--mint)]/45 bg-[var(--surface)] px-2 py-1.5"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void saveRename(thread.id);
                  }}
                >
                  <input
                    autoFocus
                    value={draft}
                    maxLength={120}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => e.key === "Escape" && setEditing(null)}
                    aria-label="Conversation title"
                    className="min-w-0 flex-1 bg-transparent text-[13px] text-[var(--bone)] focus:outline-none"
                  />
                  <button type="submit" disabled={busy || !draft.trim()} aria-label="Save title" className="p-1 text-[var(--mint)] disabled:opacity-40">
                    {busy ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />}
                  </button>
                  <button type="button" onClick={() => setEditing(null)} aria-label="Cancel" className="p-1 text-[var(--muted-hi)]">
                    <X size={12} />
                  </button>
                </form>
              );
            }
            return (
              <div
                key={thread.id}
                className={`group my-1 flex items-center gap-1 rounded-md border px-1 ${
                  active ? "border-[var(--mint)]/45 bg-[var(--mint)]/10" : "border-transparent hover:border-[var(--line)] hover:bg-[var(--surface-hi)]/50"
                }`}
              >
                <button type="button" onClick={() => onOpen(thread)} className="min-w-0 flex-1 px-2 py-2 text-left">
                  <span className="block truncate text-[13px] text-[var(--bone)]">{thread.title || "Untitled conversation"}</span>
                  <span className="block font-mono text-[10px] uppercase tracking-[0.12em] text-[var(--muted-hi)]">
                    {formatWhen(thread.created_at)}
                  </span>
                </button>
                <div className="flex shrink-0 items-center opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
                  <button
                    type="button"
                    title="Rename"
                    aria-label="Rename conversation"
                    disabled={busy}
                    onClick={() => {
                      setDraft(thread.title ?? "");
                      setEditing(thread.id);
                    }}
                    className="rounded-md p-1.5 text-[var(--muted-hi)] hover:bg-[var(--surface-hi)] hover:text-[var(--bone)]"
                  >
                    <Pencil size={12} />
                  </button>
                  <button
                    type="button"
                    title="Delete"
                    aria-label="Delete conversation"
                    disabled={busy}
                    onClick={() => {
                      if (window.confirm(`Delete "${thread.title || "Untitled conversation"}"?`)) void run(thread.id, () => onDelete(thread.id));
                    }}
                    className="rounded-md p-1.5 text-[var(--muted-hi)] hover:bg-[var(--surface-hi)] hover:text-[var(--coral)]"
                  >
                    {busy ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />}
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

function formatWhen(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
