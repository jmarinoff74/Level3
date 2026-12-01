"use client";

import { Layers3, X } from "lucide-react";
import { setChatContext, useChatContext } from "@/lib/chat-context";
import { QC_DOMAIN } from "./qc-model";

export function QcChatContext() {
  const context = useChatContext();
  if (context?.domain !== QC_DOMAIN) return null;
  return <div aria-label="Attached widget context" className="mx-3 mt-3 flex items-start gap-2 rounded-lg border border-[var(--line-hi)] bg-[var(--surface-hi)] p-3">
    <Layers3 size={16} className="mt-0.5 shrink-0 text-[var(--coral)]" />
    <div className="min-w-0 flex-1"><div className="text-[11px] text-[var(--muted)]">Context attached</div><strong className="block truncate text-[12px]" title={context.title}>{context.title}</strong><span className="block truncate text-[11px] text-[var(--muted)]" title={context.subtitle}>{context.subtitle}</span></div>
    <button type="button" onClick={() => setChatContext(null)} aria-label="Remove widget context" className="p-1 text-[var(--muted)] hover:text-[var(--bone)]"><X size={14} /></button>
  </div>;
}
