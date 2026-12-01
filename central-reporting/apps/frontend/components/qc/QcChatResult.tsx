"use client";

import Link from "next/link";
import { Layers3 } from "lucide-react";
import useSWR from "swr";
import { renderSavedCanvas } from "@/lib/api";
import { useStudio } from "@/lib/studio-state";
import { useCanvasWorkspace } from "@/lib/use-canvas-workspace";
import type { ThreadItem } from "@/lib/chat-protocol";
import { isQcCanvas } from "./qc-spaces";
import { QC_DOMAIN } from "./qc-model";
import { qcCanvasAction } from "./qc-canvas-result";

/** Only mounted in the QC assistant. Never links another app's open canvas. */
export function QcChatResult({ streaming, threadId, items = [] }: Readonly<{ streaming: boolean; threadId: string | null; items?: readonly ThreadItem[] }>) {
  const studio = useStudio();
  const workspace = useCanvasWorkspace();
  const currentId = workspace?.domain === QC_DOMAIN ? workspace.canvasId : null;
  const action = qcCanvasAction(items, threadId);
  const canvasId = action?.canvasId ?? currentId ?? studio.canvasId;
  const result = useSWR(canvasId ? ["qc-chat-canvas", canvasId, studio.rev] : null,
    () => renderSavedCanvas(canvasId!), { shouldRetryOnError: false });
  if (!threadId || !result.data || result.data.id !== canvasId || !isQcCanvas(result.data.sections, result.data.title)) return null;
  if (!action && currentId !== canvasId && result.data.thread_id !== threadId) return null;
  return <div className="mx-4 mb-4 rounded-lg border border-[var(--line-hi)] bg-[var(--surface)] p-3" aria-label={action?.needsOpen ? "QC canvas recovery" : "QC exploration ready"}>
    <div className="text-[12px] font-semibold">{result.data.title}</div>
    <p className="mt-1 text-[11px] leading-5 text-[var(--muted)]">{action?.needsOpen
      ? "The requested change was not applied. Open this canvas and retry your request."
      : "Your editable canvas in Spaces."}{streaming ? " The assistant is finishing its explanation." : ""}</p>
    <Link className="mt-3 inline-flex items-center gap-2 rounded-md border border-[var(--qc-accent)]/30 px-3 py-2 text-[12px] text-[var(--qc-accent)]" href={`/qc/spaces?canvas=${encodeURIComponent(result.data.id)}`}><Layers3 size={14} />Open in Canvas</Link>
  </div>;
}
