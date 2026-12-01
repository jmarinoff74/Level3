"use client";

/**
 * Recursive widget renderer.
 *
 * The backend ships an SDUI-style JSON tree of generic nodes; this
 * component is the only thing on the frontend that knows about node
 * shapes. New chart kinds, new tables, new layouts — all of them go
 * over the wire as one of these eleven node types. The renderer
 * itself never grows.
 */

import type Highcharts from "highcharts";
import dynamic from "next/dynamic";
import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

// Load GenericChart client-only — Highcharts v12 modules auto-register to
// window._Highcharts, which only exists in the browser.
const GenericChart = dynamic(
  () => import("./GenericChart").then((m) => ({ default: m.GenericChart })),
  { ssr: false },
);

import { GenericTable, type ColumnSpec } from "./GenericTable";

export type WidgetNode =
  | { type: "Card"; children?: WidgetNode[] }
  | { type: "Box"; children?: WidgetNode[]; padding?: "none" | "sm" | "md" }
  | { type: "Row"; children?: WidgetNode[]; gap?: "sm" | "md" | "lg" }
  | { type: "Col"; children?: WidgetNode[]; gap?: "sm" | "md" | "lg" }
  | { type: "Title"; value: string }
  | { type: "Text"; value: string; muted?: boolean; size?: "sm" | "md" | "lg" | "xl" }
  | { type: "Markdown"; value: string }
  | { type: "Badge"; value: string; tone?: "neutral" | "positive" | "warning" | "critical" }
  | { type: "Divider" }
  | { type: "Chart"; options: Highcharts.Options }
  | { type: "Table"; columns: ColumnSpec[]; rows: Record<string, unknown>[] }
  // An action the reader can take from the canvas. `prompt` hands the work
  // back to the assistant, which drafts and stops for approval — nothing is
  // ever sent from here.
  | { type: "Action"; label: string; prompt?: string; note?: string };

/** A canvas action. Clicking asks the assistant to do the work, which drafts
 * and stops for approval — this never sends anything itself. */
function ActionButton({ label, prompt, note }: Readonly<{ label: string; prompt?: string; note?: string }>) {
  const [used, setUsed] = useState(false);
  return (
    <span className="my-2 inline-flex flex-col gap-1">
      <button
        type="button"
        onClick={() => {
          setUsed(true);
          if (prompt) window.dispatchEvent(new CustomEvent("takgen:ask-ai", { detail: { prompt } }));
        }}
        className="inline-flex w-fit items-center gap-1.5 rounded-md border border-[var(--mint)]/45 bg-[var(--mint)]/10 px-3 py-1.5 text-[12px] font-medium text-[var(--mint)] transition-colors hover:bg-[var(--mint)]/20"
      >
        {label}
      </button>
      <span className="text-[10.5px] text-[var(--muted)]">
        {used ? "Drafted — nothing sent until you approve it." : note ?? "Drafts for your approval; nothing is sent automatically."}
      </span>
    </span>
  );
}

type Props = Readonly<{ node: WidgetNode | null | undefined }>;

const GAP_CLASS = { sm: "gap-2", md: "gap-3", lg: "gap-5" } as const;
const TEXT_SIZE = { sm: "text-[12.5px]", md: "text-[14px]", lg: "text-[18px]", xl: "text-[28px] font-display-stand" } as const;
const BADGE_TONE = {
  neutral:  "border-[var(--line-hi)] text-[var(--muted-hi)]",
  positive: "border-[var(--mint)]/40 text-[var(--mint)] bg-[var(--mint)]/10",
  warning:  "border-[var(--coral)]/40 text-[var(--coral)] bg-[var(--coral)]/10",
  critical: "border-[var(--coral)]/60 text-[var(--coral)] bg-[var(--coral)]/15",
} as const;

export function WidgetRenderer({ node }: Props) {
  if (!node) return null;
  switch (node.type) {
    case "Card":
      return (
        <div className="my-4 first:mt-0 last:mb-0">
          {node.children?.map((c, i) => <WidgetRenderer key={i} node={c} />)}
        </div>
      );

    case "Box":
      return (
        <div className={`${node.padding === "none" ? "" : node.padding === "sm" ? "p-2" : "p-4"}`}>
          {node.children?.map((c, i) => <WidgetRenderer key={i} node={c} />)}
        </div>
      );

    case "Row":
      return (
        <div className={`flex flex-row flex-wrap items-stretch ${GAP_CLASS[node.gap ?? "md"]}`}>
          {node.children?.map((c, i) => <WidgetRenderer key={i} node={c} />)}
        </div>
      );

    case "Col":
      return (
        <div className={`flex flex-col ${GAP_CLASS[node.gap ?? "md"]}`}>
          {node.children?.map((c, i) => <WidgetRenderer key={i} node={c} />)}
        </div>
      );

    case "Title":
      return (
        <h2 className="font-display-stand text-[22px] text-[var(--bone)] mt-5 mb-2">
          {node.value}
        </h2>
      );

    case "Text": {
      const sizeCls = TEXT_SIZE[node.size ?? "md"];
      const mutedCls = node.muted ? "text-[var(--muted-hi)]" : "text-[var(--bone-soft)]";
      return <p className={`${sizeCls} ${mutedCls} leading-[1.7] my-2`}>{node.value}</p>;
    }

    case "Markdown":
      return (
        <div className="canvas-prose text-[15px] leading-[1.7] text-[var(--bone-soft)] my-2">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{node.value}</ReactMarkdown>
        </div>
      );

    case "Badge":
      return (
        <span className={`inline-flex items-center px-2 py-0.5 rounded-full border text-[10.5px] font-mono tracking-[0.16em] uppercase ${BADGE_TONE[node.tone ?? "neutral"]}`}>
          {node.value}
        </span>
      );

    case "Action":
      return <ActionButton label={node.label} prompt={node.prompt} note={node.note} />;

    case "Divider":
      return <hr className="my-5 border-[var(--line-hi)]" />;

    case "Chart":
      return <GenericChart options={node.options} />;

    case "Table":
      return <GenericTable columns={node.columns} rows={node.rows} />;

    default: {
      // Fall-through is impossible if the type union is exhaustive, but
      // surface unknown server-shipped nodes so they don't get silently
      // dropped while we iterate on the wire format.
      const unknown: unknown = node;
      return (
        <pre className="my-3 p-3 rounded-md bg-[var(--surface-hi)]/30 border border-[var(--coral)]/30 text-[11.5px] text-[var(--coral)] overflow-x-auto">
          ▲ unknown widget node: {JSON.stringify(unknown).slice(0, 200)}
        </pre>
      );
    }
  }
}
