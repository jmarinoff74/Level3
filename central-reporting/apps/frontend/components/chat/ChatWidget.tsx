"use client";

import { Loader2 } from "lucide-react";
import type { ReactNode } from "react";
import type { ChatWidgetNode, WidgetAction } from "@/lib/chat-protocol";
import { ChatMarkdown } from "./ChatMarkdown";

type Props = Readonly<{
  node: ChatWidgetNode;
  busy: boolean;
  onAction: (action: WidgetAction) => void;
}>;

const TEXT_TONE: Record<string, string> = {
  secondary: "text-[var(--muted-hi)]",
  tertiary: "text-[var(--muted)]",
  danger: "text-[var(--coral)]",
  success: "text-[var(--mint)]",
  warning: "text-[var(--amber)]",
};

const BADGE_TONE: Record<string, string> = {
  success: "border-[var(--mint)]/40 bg-[var(--mint)]/10 text-[var(--mint)]",
  danger: "border-[var(--coral)]/40 bg-[var(--coral)]/10 text-[var(--coral)]",
  warning: "border-[var(--amber)]/40 bg-[var(--amber)]/10 text-[var(--amber)]",
  info: "border-[var(--violet)]/40 bg-[var(--violet)]/10 text-[var(--violet)]",
  discovery: "border-[var(--violet)]/40 bg-[var(--violet)]/10 text-[var(--violet)]",
};

/** A widget card the server put in the thread (BYOP progress, mapping and approval cards). */
export function ChatWidget({ node, busy, onAction }: Props) {
  return <>{renderNode(node, { busy, onAction }, "0")}</>;
}

function renderNode(node: ChatWidgetNode, ctx: Omit<Props, "node">, key: string): ReactNode {
  const children = (node.children ?? []).map((child, index) => renderNode(child, ctx, `${key}.${index}`));
  const gap = typeof node.gap === "number" ? { gap: `${node.gap * 4}px` } : undefined;
  switch (node.type) {
    case "Card":
      return (
        <div key={key} className="flex flex-col gap-2 rounded-[var(--r)] border border-[var(--line-hi)] bg-[var(--surface)] p-3">
          {node.status?.text && <div className="kicker text-[10px]">{node.status.text}</div>}
          {children}
        </div>
      );
    case "Row":
      return (
        <div key={key} className={`flex items-center gap-2 ${node.wrap === "wrap" ? "flex-wrap" : ""}`} style={gap}>
          {children}
        </div>
      );
    case "Col":
    case "Box":
    case "ListView":
    case "ListViewItem":
      return (
        <div key={key} className="flex min-w-0 flex-col gap-2" style={gap}>
          {children}
        </div>
      );
    case "Title":
      return (
        <div key={key} className="text-[14px] font-semibold text-[var(--bone)]">
          {node.value}
        </div>
      );
    case "Text":
    case "Caption":
      return (
        <span
          key={key}
          className={`min-w-0 ${node.size === "sm" || node.type === "Caption" ? "text-[12px]" : "text-[13px]"} ${
            node.weight === "semibold" || node.weight === "bold" ? "font-semibold text-[var(--bone)]" : ""
          } ${TEXT_TONE[node.color ?? ""] ?? "text-[var(--bone-soft)]"}`}
        >
          {node.value}
        </span>
      );
    case "Markdown":
      return <ChatMarkdown key={key} text={node.value ?? ""} className="text-[12.5px]" />;
    case "Badge":
      return (
        <span
          key={key}
          className={`inline-flex items-center rounded-full border px-2 py-0.5 font-mono text-[9.5px] uppercase tracking-[0.12em] ${
            BADGE_TONE[node.color ?? ""] ?? "border-[var(--line-hi)] bg-[var(--surface-hi)] text-[var(--muted-hi)]"
          }`}
        >
          {node.label ?? node.value}
        </span>
      );
    case "Button": {
      const action = node.onClickAction;
      const primary = node.style !== "secondary";
      return (
        <button
          key={key}
          type="button"
          disabled={!action || ctx.busy}
          onClick={() => action && ctx.onAction(action)}
          className={`inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 font-mono text-[10px] uppercase tracking-[0.1em] transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
            primary
              ? "border-[var(--mint)]/45 bg-[var(--mint)]/10 text-[var(--mint)] hover:bg-[var(--mint)]/20"
              : "border-[var(--line-hi)] bg-[var(--surface-hi)] text-[var(--muted-hi)] hover:text-[var(--bone)]"
          }`}
        >
          {ctx.busy && action?.handler !== "client" && <Loader2 size={11} className="animate-spin" />}
          {node.label}
        </button>
      );
    }
    case "Divider":
      return <hr key={key} className="border-[var(--line)]" />;
    case "Spacer":
      return <div key={key} className="flex-1" />;
    default:
      // Unknown nodes still show their children or text rather than vanishing.
      if (children.length) return <div key={key} className="flex flex-col gap-2">{children}</div>;
      return node.value || node.label ? (
        <span key={key} className="text-[13px] text-[var(--bone-soft)]">{node.value ?? node.label}</span>
      ) : null;
  }
}
