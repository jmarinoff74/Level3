"use client";

import { useEffect, useRef, useState } from "react";
import { BookOpen, ChevronDown, ChevronRight, FileText, Paperclip, Send, StickyNote } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { addContextDoc, addContextNote, listContextDocs, type BridgeContextDoc } from "@/lib/bridge-api";
import { refreshActiveSession } from "@/lib/bridge-session-state";

const ACCEPTED_CONTEXT = [".xlsx", ".xls", ".docx", ".md", ".txt", ".pdf"];

/** Auto-attached domain packs (see bridge/domain_packs.py) are agent-facing
 * markdown notes stamped with a marker comment on line one. Shown raw they
 * read as a wall of unformatted text the user never wrote — so they render
 * as a compact, collapsed "auto-attached" card instead, expandable to the
 * markdown-rendered notes for anyone curious what the agent was told. */
const DOMAIN_PACK_MARKER = /^<!--\s*domain-pack:([a-z0-9_-]+):v\d+\s*-->\s*/i;

function domainPackLabel(packId: string): string {
  return packId
    .split(/[_-]+/)
    .map((word) => (word.length <= 2 ? word.toUpperCase() : word[0].toUpperCase() + word.slice(1)))
    .join(" ");
}

function DomainPackNote({ text }: Readonly<{ text: string }>) {
  const [expanded, setExpanded] = useState(false);
  const match = DOMAIN_PACK_MARKER.exec(text);
  const label = domainPackLabel(match?.[1] ?? "domain");
  const body = text.replace(DOMAIN_PACK_MARKER, "");
  return (
    <div>
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center gap-1.5 text-left text-[var(--muted)] hover:text-[var(--bone-soft)]"
      >
        {expanded ? <ChevronDown size={12} className="shrink-0" /> : <ChevronRight size={12} className="shrink-0" />}
        <BookOpen size={12} className="shrink-0" />
        <span className="text-[12px]">
          <span className="text-[var(--mint)]">{label}</span> domain notes — auto-attached for the agent
        </span>
      </button>
      {expanded && (
        <div className="prose prose-invert mt-2 max-h-72 max-w-none overflow-y-auto border-t border-[var(--line-hi)] pt-2 text-[12px] leading-relaxed [&_code]:text-[11px]">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{body}</ReactMarkdown>
        </div>
      )}
    </div>
  );
}

/**
 * A free-form, chat-style channel for the human to give the agent context it
 * has no other way to get — e.g. "Days Late is actual minus requested date"
 * for a value the PBIX itself can't explain (see ADR-0007 and
 * orchestrator.resume_after_note/resume_after_context_doc). Distinct from
 * QuestionChat/MappingChat: this isn't answering something the agent asked,
 * it's the human proactively volunteering something, at any point in an
 * active session — while the agent is still tracing, not just at upload
 * time — via typed text or an attached document. Submitting either
 * immediately triggers another real Claude Agent SDK turn (see
 * claude_runtime/claude_provider.py) so the agent can act on it right away.
 */
export function NoteComposer({ sessionId }: Readonly<{ sessionId: string }>) {
  const [items, setItems] = useState<BridgeContextDoc[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let cancelled = false;
    void listContextDocs(sessionId)
      .then((docs) => {
        if (!cancelled) setItems(docs);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  async function send() {
    const trimmed = text.trim();
    if (!trimmed) return;
    setBusy(true);
    setError(null);
    try {
      const note = await addContextNote(sessionId, trimmed);
      setItems((prev) => [...prev, note]);
      setText("");
      refreshActiveSession();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function uploadFile(file: File) {
    setUploading(true);
    setError(null);
    try {
      const doc = await addContextDoc(sessionId, file);
      setItems((prev) => [...prev, doc]);
      refreshActiveSession();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setUploading(false);
    }
  }

  return (
    <div className="surface-soft mb-4 rounded-[var(--r,12px)] border border-[var(--line-hi)] p-3.5">
      <div className="kicker mb-2 flex items-center gap-1.5 text-[var(--muted)]">
        <StickyNote size={12} /> [ Add context for the agent ]
      </div>

      {items.length > 0 && (
        <ul className="mb-2.5 flex flex-col gap-1.5">
          {items.map((item) => (
            <li
              key={item.id}
              className="rounded-[10px] bg-[var(--surface-soft)] px-3 py-1.5 text-[12.5px] text-[var(--bone-soft)]"
            >
              {item.file_kind === "note" && DOMAIN_PACK_MARKER.test(item.extracted_text ?? "") ? (
                <DomainPackNote text={item.extracted_text ?? ""} />
              ) : item.file_kind === "note" ? (
                item.extracted_text
              ) : (
                <span className="flex items-center gap-1.5">
                  <FileText size={12} className="shrink-0 text-[var(--muted)]" />
                  <span className="truncate">{item.original_filename}</span>
                  {item.extraction_error && (
                    <span className="text-[var(--coral)]"> — {item.extraction_error}</span>
                  )}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}

      {error && <p className="mb-2 text-[12px] text-[var(--coral)]">{error}</p>}

      <div className="flex gap-2">
        <button
          type="button"
          disabled={uploading}
          onClick={() => fileInputRef.current?.click()}
          title="Attach a document"
          className="flex items-center justify-center rounded-full border border-[var(--line-hi)] px-3 text-[var(--muted)] transition-colors hover:border-[var(--mint)]/60 hover:text-[var(--bone-soft)] disabled:opacity-40"
        >
          <Paperclip size={14} className={uploading ? "animate-pulse" : ""} />
        </button>
        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPTED_CONTEXT.join(",")}
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void uploadFile(file);
          }}
        />
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
          placeholder="e.g. Days Late is the actual delivery date minus the requested date…"
          className="flex-1 rounded-full border border-[var(--line-hi)] bg-transparent px-3.5 py-2 text-[13px] text-[var(--bone)] placeholder:text-[var(--muted)] focus:border-[var(--mint)]/60 focus:outline-none"
        />
        <button
          type="button"
          disabled={busy || !text.trim()}
          onClick={() => void send()}
          className="flex items-center justify-center rounded-full bg-[var(--mint)] px-3.5 text-[var(--ink)] transition-opacity hover:opacity-90 disabled:opacity-40"
        >
          <Send size={14} />
        </button>
      </div>
    </div>
  );
}
