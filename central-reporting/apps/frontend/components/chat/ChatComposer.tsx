"use client";

import { ArrowUp, Check, ChevronDown, Loader2, Paperclip, Square, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import type { AppAssistant } from "@/lib/api";

export const ATTACHMENT_ACCEPT = [".pbix", ".dax", ".md", ".txt", ".pdf", ".xlsx", ".xls", ".docx"];
export const ATTACHMENT_MAX_COUNT = 6;
// Mirrors the bridge's BRIDGE_MAX_UPLOAD_BYTES.
export const ATTACHMENT_MAX_BYTES = 200 * 1024 * 1024;

export type ComposerAttachment = {
  key: string;
  name: string;
  status: "uploading" | "ready" | "error";
  error?: string;
};

type Props = Readonly<{
  text: string;
  onText: (text: string) => void;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  placeholder: string;
  attachments: ComposerAttachment[];
  onAttach: (files: File[]) => void;
  onRemoveAttachment: (key: string) => void;
  streaming: boolean;
  onSend: () => void;
  onStop: () => void;
  assistants: AppAssistant[];
  assistantId: string | undefined;
  onPickAssistant: (id: string) => void;
  voice: ReactNode;
  disclaimer: string;
  context?: ReactNode;
}>;

const MAX_TEXTAREA_PX = 180;

export function ChatComposer({
  text, onText, textareaRef, placeholder, attachments, onAttach, onRemoveAttachment, streaming, onSend, onStop,
  assistants, assistantId, onPickAssistant, voice, disclaimer, context,
}: Props) {
  const fileRef = useRef<HTMLInputElement>(null);
  const uploading = attachments.some((a) => a.status === "uploading");
  const canSend = !streaming && !uploading && (text.trim().length > 0 || attachments.some((a) => a.status === "ready"));

  const fit = useCallback(() => {
    const el = textareaRef.current;
    // A hidden dock measures 0; size it once it is on screen instead.
    if (!el || el.getClientRects().length === 0) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_TEXTAREA_PX)}px`;
  }, [textareaRef]);

  useLayoutEffect(fit, [fit, text]);

  // The dock mounts hidden when it starts closed or collapsed; refit when it is shown or resized.
  useEffect(() => {
    const box = textareaRef.current?.parentElement;
    if (!box) return;
    const observer = new ResizeObserver(fit);
    observer.observe(box);
    return () => observer.disconnect();
  }, [fit, textareaRef]);

  return (
    <div className="shrink-0 border-t border-[var(--line)] bg-[var(--ink-soft)] px-3 pb-2 pt-3">
      <div
        data-chat-composer
        className="rounded-[14px] border border-[var(--line-hi)] bg-[var(--surface)] transition-shadow focus-within:border-[var(--mint)]/50 focus-within:shadow-[0_0_0_3px_color-mix(in_srgb,var(--mint)_14%,transparent)]"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          if (e.dataTransfer.files.length) onAttach(Array.from(e.dataTransfer.files));
        }}
      >
        {context}
        {attachments.length > 0 && (
          <div className="flex flex-wrap gap-1.5 px-3 pt-2.5">
            {attachments.map((a) => (
              <span
                key={a.key}
                title={a.error ?? a.name}
                className={`inline-flex max-w-[220px] items-center gap-1.5 rounded-md border px-2 py-1 text-[11.5px] ${
                  a.status === "error"
                    ? "border-[var(--coral)]/40 text-[var(--coral)]"
                    : "border-[var(--line)] bg-[var(--surface-hi)] text-[var(--bone-soft)]"
                }`}
              >
                {a.status === "uploading" ? (
                  <Loader2 size={11} className="shrink-0 animate-spin text-[var(--mint)]" />
                ) : (
                  <Paperclip size={11} className="shrink-0" />
                )}
                <span className="truncate">{a.status === "error" ? `${a.name}: ${a.error}` : a.name}</span>
                <button
                  type="button"
                  onClick={() => onRemoveAttachment(a.key)}
                  aria-label={`Remove ${a.name}`}
                  className="shrink-0 text-[var(--muted)] hover:text-[var(--bone)]"
                >
                  <X size={11} />
                </button>
              </span>
            ))}
          </div>
        )}
        <textarea
          ref={textareaRef}
          value={text}
          rows={1}
          placeholder={placeholder}
          aria-label="Message the assistant"
          onChange={(e) => onText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (canSend) onSend();
            }
          }}
          className="block w-full resize-none bg-transparent px-3.5 pb-1 pt-3 text-[13.5px] leading-[1.5] text-[var(--bone)] placeholder:text-[var(--muted)] focus:outline-none"
        />
        <div className="flex items-center gap-1 px-2 pb-2">
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            disabled={attachments.length >= ATTACHMENT_MAX_COUNT}
            title="Attach a file (.pbix, .pdf, .xlsx, .docx, .md, .txt)"
            aria-label="Attach a file"
            className="grid h-8 w-8 place-items-center rounded-full text-[var(--muted-hi)] transition-colors hover:bg-[var(--surface-hi)] hover:text-[var(--bone)] disabled:opacity-40"
          >
            <Paperclip size={15} />
          </button>
          <input
            ref={fileRef}
            type="file"
            multiple
            hidden
            accept={ATTACHMENT_ACCEPT.join(",")}
            onChange={(e) => {
              if (e.target.files?.length) onAttach(Array.from(e.target.files));
              e.target.value = "";
            }}
          />
          {assistants.length > 1 && (
            <AssistantPicker assistants={assistants} assistantId={assistantId} onPick={onPickAssistant} />
          )}
          <div className="ml-auto flex items-center gap-1.5">
            {voice}
            {streaming ? (
              <button
                type="button"
                onClick={onStop}
                title="Stop"
                aria-label="Stop the answer"
                className="grid h-8 w-8 place-items-center rounded-full bg-[var(--bone)] text-[var(--ink)] transition-opacity hover:opacity-85"
              >
                <Square size={11} fill="currentColor" />
              </button>
            ) : (
              <button
                type="button"
                onClick={onSend}
                disabled={!canSend}
                title="Send (Enter)"
                aria-label="Send message"
                data-chat-send
                className="grid h-8 w-8 place-items-center rounded-full bg-[var(--bone)] text-[var(--ink)] transition-opacity hover:opacity-85 disabled:opacity-30"
              >
                <ArrowUp size={15} />
              </button>
            )}
          </div>
        </div>
      </div>
      {disclaimer && <p className="mt-1.5 truncate text-center font-mono text-[9.5px] tracking-[0.08em] text-[var(--muted)]">{disclaimer}</p>}
    </div>
  );
}

function AssistantPicker({
  assistants, assistantId, onPick,
}: Readonly<{ assistants: AppAssistant[]; assistantId: string | undefined; onPick: (id: string) => void }>) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const active = assistants.find((a) => a.id === assistantId) ?? assistants[0];

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div ref={ref} className="relative min-w-0">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="listbox"
        aria-expanded={open}
        title="Choose assistant"
        className="flex h-8 min-w-0 items-center gap-1.5 rounded-full border border-[var(--line)] px-2.5 text-[12px] text-[var(--bone-soft)] transition-colors hover:border-[var(--line-hi)] hover:bg-[var(--surface-hi)]"
      >
        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--mint)]" />
        <span className="truncate">{active?.shortLabel && active.label.length > 18 ? active.shortLabel : active?.label}</span>
        <ChevronDown size={12} className="shrink-0 text-[var(--muted)]" />
      </button>
      {open && (
        <div
          role="listbox"
          aria-label="Assistants"
          className="absolute bottom-[calc(100%+6px)] left-0 z-30 w-[240px] rounded-[var(--r)] border border-[var(--line-hi)] bg-[var(--surface)] p-1 shadow-[0_20px_60px_-18px_rgba(0,0,0,0.45)] dock-pop"
        >
          {assistants.map((assistant) => {
            const selected = assistant.id === active?.id;
            const description = (assistant as { description?: string }).description;
            return (
              <button
                key={assistant.id}
                type="button"
                role="option"
                aria-selected={selected}
                onClick={() => {
                  onPick(assistant.id);
                  setOpen(false);
                }}
                className="flex w-full items-start gap-2 rounded-md px-2.5 py-2 text-left transition-colors hover:bg-[var(--surface-hi)]"
              >
                <span className="mt-[3px] w-3 shrink-0">{selected && <Check size={12} className="text-[var(--mint)]" />}</span>
                <span className="min-w-0">
                  <span className="block text-[13px] text-[var(--bone)]">{assistant.label}</span>
                  {description && <span className="block text-[11.5px] text-[var(--muted-hi)]">{description}</span>}
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
