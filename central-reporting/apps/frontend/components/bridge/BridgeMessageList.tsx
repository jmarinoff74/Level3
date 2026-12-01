"use client";

import { useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight, Wrench } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle,
  CheckCircle2,
  FileSearch2,
  HelpCircle,
  MessageCircle,
  Paperclip,
  Search,
  Sparkles,
  StickyNote,
  UploadCloud,
  type LucideIcon,
} from "lucide-react";
import type { BridgeStreamEvent } from "@/lib/bridge-session-state";

const KIND_ICON: Record<string, LucideIcon> = {
  session_created: UploadCloud,
  extracting: FileSearch2,
  tracing: Search,
  tool_call: Search,
  mapping_proposed: HelpCircle,
  mapping_resolved: CheckCircle2,
  measure_sql_proposed: Sparkles,
  measure_sql_resolved: CheckCircle2,
  note_added: StickyNote,
  context_doc_added: Paperclip,
  question_asked: MessageCircle,
  question_answered: CheckCircle2,
  awaiting_human: HelpCircle,
  ingesting: Sparkles,
  ingested: Sparkles,
  failed: AlertTriangle,
  info: MessageCircle,
};

const KIND_LABEL: Record<string, string> = {
  session_created: "Session created",
  extracting: "Parsing the report…",
  tracing: "Tracing lineage…",
  tool_call: "Checking the database",
  mapping_proposed: "Needs your input",
  mapping_resolved: "Mapping confirmed",
  measure_sql_proposed: "Chart proposed",
  measure_sql_resolved: "Chart decision made",
  note_added: "You added a note",
  context_doc_added: "You attached a document",
  question_asked: "Asking you",
  question_answered: "Got your answer",
  awaiting_human: "Waiting on you",
  resolved: "All fields mapped",
  ingesting: "Building the dashboard…",
  ingested: "Ingested",
  failed: "Failed",
  info: "Agent",
};

function describe(event: BridgeStreamEvent): string {
  switch (event.kind) {
    case "tool_call":
      return `Ran ${String(event.tool ?? "a tool")}`;
    case "mapping_proposed":
      return event.unsupported
        ? `Couldn't automatically map ${String(event.field_id)} — its source isn't Postgres`
        : `Found ${String(event.candidate_count ?? "some")} candidate(s) for ${String(event.field_id)}`;
    case "mapping_resolved":
      return `You confirmed the mapping for ${String(event.field_id)}`;
    case "measure_sql_proposed":
      return `Proposed a chart for ${String(event.measure_name)} on ${String(event.field_id)} — needs your approval`;
    case "measure_sql_resolved":
      return `You made a call on the ${String(event.measure_name)} chart`;
    case "note_added":
      return String(event.text ?? "");
    case "context_doc_added":
      return String(event.filename ?? "");
    case "question_asked":
      return `${String(event.question ?? "A question")} (${String(event.field_id)})`;
    case "question_answered":
      return `Continuing on ${String(event.field_id)} with your answer`;
    case "awaiting_human":
      return `${String(event.unresolved ?? "Some")} field(s) still need your input`;
    case "resolved":
      return String(event.message ?? "Every field has a confirmed mapping.");
    case "ingested":
      return "Dashboard created — check the Dashboard tab.";
    case "failed":
      return String(event.error ?? "Something went wrong.");
    case "info":
      return String(event.message ?? "");
    default:
      return KIND_LABEL[event.kind] ?? event.kind;
  }
}

const PROSE_CLASSES = [
  "text-[13px] leading-[1.6] text-[var(--bone-soft)]",
  "[&>*:first-child]:mt-0 [&>*:last-child]:mb-0",
  "[&_p]:my-1.5 [&_ul]:my-1.5 [&_ol]:my-1.5",
  "[&_h1]:mt-2 [&_h1]:mb-1 [&_h1]:text-[14px] [&_h1]:font-semibold [&_h1]:text-[var(--bone)]",
  "[&_h2]:mt-2 [&_h2]:mb-1 [&_h2]:text-[13.5px] [&_h2]:font-semibold [&_h2]:text-[var(--bone)]",
  "[&_h3]:mt-2 [&_h3]:mb-1 [&_h3]:text-[13px] [&_h3]:font-semibold [&_h3]:text-[var(--bone)]",
  "[&_strong]:font-semibold [&_strong]:text-[var(--bone)]",
  "[&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5",
  "[&_li]:my-0.5",
  "[&_code]:rounded [&_code]:bg-[var(--surface-soft)] [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-[11.5px] [&_code]:text-[var(--mint)]",
  "[&_a]:text-[var(--mint)] [&_a]:underline",
].join(" ");

function toneFor(kind: string): string {
  return kind === "failed"
    ? "text-[var(--coral)] border-[var(--coral)]/40 bg-[var(--coral)]/10"
    : kind === "ingested"
    ? "text-[var(--mint)] border-[var(--mint)]/40 bg-[var(--mint)]/10"
    : "text-[var(--muted)] border-[var(--line-hi)] bg-[var(--surface-hi)]";
}

function EventBadge({ kind, children }: Readonly<{ kind: string; children: ReactNode }>) {
  return (
    <span
      className={`z-10 flex h-[21px] w-[21px] shrink-0 items-center justify-center rounded-full border ${toneFor(kind)}`}
    >
      {children}
    </span>
  );
}

function EventRow({ event }: Readonly<{ event: BridgeStreamEvent }>) {
  const Icon = KIND_ICON[event.kind] ?? MessageCircle;
  return (
    <div className="relative flex items-start gap-2.5 text-[13px]">
      <EventBadge kind={event.kind}>
        <Icon size={11} />
      </EventBadge>
      <div className="min-w-0 flex-1 pt-0.5">
        <div className="mb-0.5 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--muted)]">
          {KIND_LABEL[event.kind] ?? event.kind}
        </div>
        <div className={PROSE_CLASSES}>
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{describe(event)}</ReactMarkdown>
        </div>
      </div>
    </div>
  );
}

/** A run of consecutive tool_call events collapses into one line — the raw
 * per-call wall was the least useful part of the history for a human
 * skimming what happened, while still being available on demand. */
function ToolCallGroup({ events }: Readonly<{ events: BridgeStreamEvent[] }>) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="relative flex items-start gap-2.5 text-[13px]">
      <EventBadge kind="tool_call">
        <Search size={11} />
      </EventBadge>
      <div className="min-w-0 flex-1 pt-0.5">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--muted)] transition-colors hover:text-[var(--bone-soft)]"
        >
          {expanded ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
          <Wrench size={11} />
          Checked the database ({events.length} {events.length === 1 ? "step" : "steps"})
        </button>
        {expanded && (
          <div className="mt-1.5 flex flex-col gap-1 border-l border-[var(--line-hi)] pl-2.5">
            {events.map((event) => (
              <div key={event.id} className={PROSE_CLASSES}>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{describe(event)}</ReactMarkdown>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

type Row = { type: "single"; event: BridgeStreamEvent } | { type: "group"; events: BridgeStreamEvent[] };

function groupEvents(events: BridgeStreamEvent[]): Row[] {
  const rows: Row[] = [];
  for (const event of events) {
    const last = rows.at(-1);
    if (event.kind === "tool_call" && last?.type === "group") {
      last.events.push(event);
    } else if (event.kind === "tool_call") {
      rows.push({ type: "group", events: [event] });
    } else {
      rows.push({ type: "single", event });
    }
  }
  return rows;
}

export function BridgeMessageList({ events }: Readonly<{ events: BridgeStreamEvent[] }>) {
  if (events.length === 0) {
    return (
      <p className="text-[13px] text-[var(--muted)]">
        Nothing yet — upload a report to start tracing its lineage.
      </p>
    );
  }
  return (
    <div className="relative flex flex-col gap-3">
      <div className="absolute top-3 bottom-3 left-[10.5px] w-px bg-[var(--line-hi)]" aria-hidden />
      {groupEvents(events).map((row) =>
        row.type === "single" ? (
          <EventRow key={row.event.id} event={row.event} />
        ) : (
          <ToolCallGroup key={row.events[0].id} events={row.events} />
        ),
      )}
    </div>
  );
}
