"use client";

import {
  Activity, AlertTriangle, BookOpen, Boxes, Building2, Check, ChevronDown, ChevronRight, ClipboardPaste, Clock,
  Copy, FileInput, Gauge, GitBranch, GitPullRequest, HelpCircle, LineChart, List, Loader2, PackageCheck, Paperclip,
  RotateCcw, ShieldCheck, Sparkles, ThumbsDown, ThumbsUp, TrendingUp, UserCheck, UserPlus, Users, Wrench, X,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { AppPrompt } from "@/lib/api";
import type { AssistantMessageItem, ThreadItem, WidgetAction, WorkflowItem, WorkflowTask } from "@/lib/chat-protocol";
import type { ChatSnapshot, FeedbackKind } from "@/lib/chat-session";
import { messageText, userText } from "@/lib/chat-thread";
import { ChatMarkdown } from "./ChatMarkdown";
import { ChatWidget } from "./ChatWidget";

const PROMPT_ICONS: Record<string, LucideIcon> = {
  activity: Activity,
  "book-open": BookOpen,
  boxes: Boxes,
  "building-2": Building2,
  "clipboard-paste": ClipboardPaste,
  "clock-alert": Clock,
  "file-input": FileInput,
  gauge: Gauge,
  "git-branch": GitBranch,
  "git-pull-request": GitPullRequest,
  "help-circle": HelpCircle,
  "line-chart": LineChart,
  list: List,
  "package-check": PackageCheck,
  "shield-check": ShieldCheck,
  "trending-up": TrendingUp,
  "user-check": UserCheck,
  "user-plus": UserPlus,
  users: Users,
};

type Props = Readonly<{
  chat: ChatSnapshot;
  greeting: string;
  prompts: AppPrompt[];
  onPrompt: (prompt: string) => void;
  onWidgetAction: (itemId: string, action: WidgetAction) => void;
  onRetry: () => void;
  onRate: (itemId: string, kind: FeedbackKind) => void;
  onDismissError: () => void;
}>;

export function ChatThread({ chat, greeting, prompts, onPrompt, onWidgetAction, onRetry, onRate, onDismissError }: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickRef = useRef(true);
  const visible = chat.items.filter(isShown);
  const empty = visible.length === 0 && chat.pendingText === null && !chat.streaming;
  const lastAssistantId = [...visible].reverse().find((item) => item.type === "assistant_message")?.id;
  const last = visible.at(-1);
  // A visible reasoning workflow already serves as the turn's Thinking indicator.
  const reasoningVisible = last?.type === "workflow" && last.workflow.type === "reasoning" && last.workflow.tasks.length > 0;
  const waiting = chat.streaming && !reasoningVisible && !(last?.type === "assistant_message" && messageText(last).length > 0);

  // Follow the stream while the reader is at the bottom; leave them be once they scroll up.
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  }, [chat.items, chat.pendingText, chat.streaming, chat.error]);

  useEffect(() => {
    stickRef.current = true;
  }, [chat.threadId]);

  if (empty) {
    return (
      <div className="flex h-full flex-col justify-center overflow-y-auto px-5 py-6">
        <div className="mb-5">
          <div className="kicker kicker-mint mb-2">[ Ops Assistant ]</div>
          <p className="font-display-stand text-[22px] leading-[1.25] text-[var(--bone)]">{greeting}</p>
        </div>
        <div className="flex flex-col gap-1.5">
          {prompts.map((prompt) => {
            const Icon = PROMPT_ICONS[(prompt.icon ?? "").replace(/^lucide:/, "")] ?? Sparkles;
            return (
              <button
                key={prompt.label}
                type="button"
                onClick={() => onPrompt(prompt.prompt)}
                title={prompt.prompt}
                className="group flex items-center gap-3 rounded-[var(--r)] border border-[var(--line)] bg-[var(--surface)]/60 px-3 py-2.5 text-left transition-colors hover:border-[var(--mint)]/40 hover:bg-[var(--surface-hi)]"
              >
                <span className="grid h-7 w-7 shrink-0 place-items-center rounded-md bg-[var(--surface-hi)] text-[var(--muted-hi)] group-hover:text-[var(--mint)]">
                  <Icon size={14} />
                </span>
                <span className="text-[13px] text-[var(--bone-soft)] group-hover:text-[var(--bone)]">{prompt.label}</span>
              </button>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div
      ref={scrollRef}
      onScroll={(e) => {
        const el = e.currentTarget;
        stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
      }}
      className="h-full overflow-y-auto px-4 py-4"
      aria-live="polite"
    >
      <div className="flex flex-col gap-4">
        {visible.map((item) => {
          switch (item.type) {
            case "user_message":
              return <UserBubble key={item.id} text={userText(item)} context={item.quoted_text?.split("\n")[0]} attachments={item.attachments?.map((a) => a.name) ?? []} />;
            case "assistant_message":
              return (
                <AssistantMessage
                  key={item.id}
                  item={item}
                  streaming={chat.streaming && item.id === last?.id}
                  isLast={item.id === lastAssistantId && !chat.streaming}
                  feedback={chat.feedback[item.id]}
                  onRate={onRate}
                  onRetry={onRetry}
                />
              );
            case "workflow":
              return <Workflow key={item.id} item={item} active={chat.streaming && item.id === last?.id && item.workflow.type === "reasoning"} />;
            case "task":
              return <TaskLine key={item.id} task={item.task} />;
            case "widget":
              return (
                <ChatWidget
                  key={item.id}
                  node={item.widget}
                  busy={chat.actingItemId === item.id}
                  onAction={(action) => onWidgetAction(item.id, action)}
                />
              );
            default:
              return null;
          }
        })}
        {chat.pendingText !== null && <UserBubble text={chat.pendingText} attachments={[]} pending />}
        {waiting && <Waiting text={chat.progress} />}
        {chat.notice && (
          <Banner tone="amber" icon={AlertTriangle} text={chat.notice} onDismiss={onDismissError} />
        )}
        {chat.error && (
          <Banner
            tone="coral"
            icon={AlertTriangle}
            text={chat.error.message}
            onDismiss={onDismissError}
            action={chat.error.canRetry ? { label: "Try again", run: onRetry } : undefined}
          />
        )}
      </div>
    </div>
  );
}

function isShown(item: ThreadItem): boolean {
  if (item.type === "assistant_message") return messageText(item).length > 0;
  return item.type === "user_message" || item.type === "workflow" || item.type === "task" || item.type === "widget";
}

function UserBubble({ text, attachments, context, pending = false }: Readonly<{ text: string; attachments: string[]; context?: string; pending?: boolean }>) {
  return (
    <div className={`flex flex-col items-end gap-1 ${pending ? "opacity-60" : ""}`}>
      {context && <div aria-label="Message context" className="max-w-[85%] rounded-md border border-[var(--line)] px-2 py-1 text-[11px] text-[var(--muted-hi)]">{context}</div>}
      {attachments.length > 0 && (
        <div className="flex max-w-[85%] flex-wrap justify-end gap-1">
          {attachments.map((name) => (
            <span
              key={name}
              className="inline-flex max-w-full items-center gap-1 rounded-md border border-[var(--line)] bg-[var(--surface)] px-2 py-1 text-[11.5px] text-[var(--muted-hi)]"
            >
              <Paperclip size={11} className="shrink-0" />
              <span className="truncate">{name}</span>
            </span>
          ))}
        </div>
      )}
      {text && (
        <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-[14px] rounded-br-[4px] border border-[var(--line)] bg-[var(--surface-hi)] px-3.5 py-2 text-[13.5px] leading-[1.55] text-[var(--bone)]">
          {text}
        </div>
      )}
    </div>
  );
}

function AssistantMessage({
  item, streaming, isLast, feedback, onRate, onRetry,
}: Readonly<{
  item: AssistantMessageItem;
  streaming: boolean;
  isLast: boolean;
  feedback: FeedbackKind | undefined;
  onRate: (itemId: string, kind: FeedbackKind) => void;
  onRetry: () => void;
}>) {
  const [copied, setCopied] = useState(false);
  const text = messageText(item);
  const iconBtn = "p-1 rounded-md text-[var(--muted)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)] transition-colors";
  return (
    <div className="group">
      <ChatMarkdown text={text} />
      {!streaming && (
        <div className={`mt-1.5 flex items-center gap-0.5 ${isLast ? "" : "opacity-0 group-hover:opacity-100 focus-within:opacity-100"} transition-opacity`}>
          <button
            type="button"
            title={copied ? "Copied" : "Copy"}
            aria-label="Copy answer"
            className={iconBtn}
            onClick={() => {
              void navigator.clipboard?.writeText(text).then(() => {
                setCopied(true);
                setTimeout(() => setCopied(false), 1200);
              });
            }}
          >
            {copied ? <Check size={13} className="text-[var(--mint)]" /> : <Copy size={13} />}
          </button>
          <button
            type="button"
            title="Good answer"
            aria-label="Good answer"
            aria-pressed={feedback === "positive"}
            className={`${iconBtn} ${feedback === "positive" ? "text-[var(--mint)]" : ""}`}
            onClick={() => onRate(item.id, "positive")}
          >
            <ThumbsUp size={13} />
          </button>
          <button
            type="button"
            title="Bad answer"
            aria-label="Bad answer"
            aria-pressed={feedback === "negative"}
            className={`${iconBtn} ${feedback === "negative" ? "text-[var(--coral)]" : ""}`}
            onClick={() => onRate(item.id, "negative")}
          >
            <ThumbsDown size={13} />
          </button>
          {isLast && (
            <button type="button" title="Retry" aria-label="Retry" className={iconBtn} onClick={onRetry}>
              <RotateCcw size={13} />
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function Workflow({ item, active = false }: Readonly<{ item: WorkflowItem; active?: boolean }>) {
  const { workflow } = item;
  const running = active || workflow.tasks.some((task) => task.status_indicator === "loading");
  const [open, setOpen] = useState(false);
  const label =
    workflow.summary?.title ??
    (typeof workflow.summary?.duration === "number"
      ? `Thought for ${Math.max(1, Math.round(workflow.summary.duration))}s`
      : workflow.type === "reasoning"
        ? "Thinking"
        : `${workflow.tasks.length} step${workflow.tasks.length === 1 ? "" : "s"}`);
  if (workflow.tasks.length === 0 && !running) return null;
  return (
    <div className="text-[13px]">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--muted)] transition-colors hover:text-[var(--bone-soft)]"
      >
        {open ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
        {running ? <Loader2 size={11} className="animate-spin text-[var(--mint)]" /> : <Wrench size={11} />}
        {label}
      </button>
      {open && (
        <div className="mt-2 flex flex-col gap-1.5 border-l border-[var(--line-hi)] pl-3">
          {workflow.tasks.map((task, index) => (
            <TaskLine key={index} task={task} />
          ))}
        </div>
      )}
    </div>
  );
}

function TaskLine({ task }: Readonly<{ task: WorkflowTask }>) {
  const icon =
    task.status_indicator === "loading" ? (
      <Loader2 size={11} className="mt-[3px] shrink-0 animate-spin text-[var(--mint)]" />
    ) : task.status_indicator === "complete" ? (
      <Check size={11} className="mt-[3px] shrink-0 text-[var(--mint)]" />
    ) : (
      <span className="mt-[7px] h-1 w-1 shrink-0 rounded-full bg-[var(--line-hi)]" />
    );
  return (
    <div className="flex items-start gap-2">
      {icon}
      <div className="min-w-0 flex-1">
        {task.title && <div className="font-mono text-[11px] text-[var(--bone-soft)]">{task.title}</div>}
        {task.content && <ChatMarkdown text={task.content} className="text-[12px] text-[var(--muted-hi)]" />}
      </div>
    </div>
  );
}

function Waiting({ text }: Readonly<{ text: string | null }>) {
  return (
    <div className="flex items-center gap-2 text-[var(--muted-hi)]" role="status">
      <span className="flex gap-1" aria-hidden>
        {[0, 1, 2].map((i) => (
          <span
            key={i}
            className="h-1.5 w-1.5 rounded-full bg-[var(--mint)] dot-breathe"
            style={{ animationDelay: `${i * 160}ms` }}
          />
        ))}
      </span>
      <span className="font-mono text-[10.5px] uppercase tracking-[0.14em]">{text || "Thinking"}</span>
    </div>
  );
}

function Banner({
  tone, icon: Icon, text, onDismiss, action,
}: Readonly<{
  tone: "coral" | "amber";
  icon: LucideIcon;
  text: string;
  onDismiss: () => void;
  action?: { label: string; run: () => void };
}>) {
  const color = tone === "coral" ? "var(--coral)" : "var(--amber)";
  return (
    <div
      role="alert"
      className="flex items-start gap-2 rounded-[var(--r)] border px-3 py-2 text-[12.5px]"
      style={{ borderColor: `color-mix(in srgb, ${color} 40%, transparent)`, background: `color-mix(in srgb, ${color} 10%, transparent)`, color }}
    >
      <Icon size={13} className="mt-[2px] shrink-0" />
      <span className="min-w-0 flex-1">{text}</span>
      {action && (
        <button type="button" onClick={action.run} className="shrink-0 font-mono text-[10px] uppercase tracking-[0.12em] underline underline-offset-2">
          {action.label}
        </button>
      )}
      <button type="button" onClick={onDismiss} aria-label="Dismiss" className="shrink-0 opacity-70 hover:opacity-100">
        <X size={12} />
      </button>
    </div>
  );
}
