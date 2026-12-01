/**
 * Pure helpers for the GPT-Live voice session: capturing the delegated
 * question, waiting for the chat agent's turn to finish, and turning its
 * markdown answer into text the Live model can speak.
 */

// Live commentary is capped at 500 tokens per append.
export const COMMENTARY_MAX_CHARS = 1600;

/** User transcript fragments, handed out as "what was said since the last delegation". */
export class InputTranscript {
  private text = "";
  private taken = 0;

  append(delta: string): void {
    this.text += delta;
  }

  /** Text not yet handed to a delegation. */
  pending(): string {
    return this.text.slice(this.taken).trim();
  }

  /** Text spoken since the previous take, then marks it as consumed. */
  take(): string {
    const fresh = this.pending();
    this.taken = this.text.length;
    return fresh;
  }
}

export type ResponseTracker = {
  start(): void;
  end(): void;
  fail(error: unknown): void;
  snapshot(): { active: number; ends: number; lastEnd: number; failures: number; lastError: unknown };
};

/** Counts in-flight chat work: ChatKit responses and client tool calls. */
export function createResponseTracker(now: () => number = () => Date.now()): ResponseTracker {
  let active = 0;
  let ends = 0;
  let lastEnd = 0;
  let failures = 0;
  let lastError: unknown = null;
  return {
    start() {
      active += 1;
    },
    end() {
      active = Math.max(0, active - 1);
      ends += 1;
      lastEnd = now();
    },
    fail(error: unknown) {
      failures += 1;
      lastError = error;
      active = 0;
      ends += 1;
      lastEnd = now();
    },
    snapshot() {
      return { active, ends, lastEnd, failures, lastError };
    },
  };
}

type SettleOptions = {
  idleMs?: number;
  timeoutMs?: number;
  pollMs?: number;
  now?: () => number;
  sleep?: (ms: number) => Promise<void>;
};

/**
 * Resolves once the chat turn started after `since` has fully finished: at
 * least one response ended, nothing is in flight, and it stayed idle for
 * `idleMs` (a client tool hands back to the agent in a fresh response).
 */
export async function waitForSettle(
  tracker: ResponseTracker,
  since: { ends: number; failures: number },
  { idleMs = 1200, timeoutMs = 180_000, pollMs = 150, now = () => Date.now(), sleep = defaultSleep }: SettleOptions = {},
): Promise<void> {
  const deadline = now() + timeoutMs;
  for (;;) {
    const snap = tracker.snapshot();
    if (snap.failures > since.failures) throw snap.lastError instanceof Error ? snap.lastError : new Error(String(snap.lastError));
    if (snap.ends > since.ends && snap.active === 0 && now() - snap.lastEnd >= idleMs) return;
    if (now() >= deadline) throw new Error("the chat agent did not finish in time");
    await sleep(pollMs);
  }
}

function defaultSleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

type ThreadItem = { type?: string; content?: unknown };

/** Assistant text written after the newest user message, from an items list in newest-first order. */
export function latestAssistantReply(itemsNewestFirst: ThreadItem[]): string {
  const parts: string[] = [];
  for (const item of itemsNewestFirst) {
    if (item?.type === "user_message") break;
    if (item?.type !== "assistant_message" || !Array.isArray(item.content)) continue;
    const text = item.content
      .map((part) => (part && typeof part === "object" && typeof (part as { text?: unknown }).text === "string" ? (part as { text: string }).text : ""))
      .join("")
      .trim();
    if (text) parts.unshift(text);
  }
  return parts.join("\n\n");
}

/** Markdown answer → plain sentences, without tables or code, capped for one commentary append. */
export function speakableAnswer(markdown: string, maxChars = COMMENTARY_MAX_CHARS): string {
  let hadTable = false;
  const sentences: string[] = [];
  for (const raw of markdown.replace(/```[\s\S]*?```/g, "\n").split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    if (line.startsWith("|")) {
      hadTable = true;
      continue;
    }
    const text = line
      .replace(/^#{1,6}\s+/, "")
      .replace(/^(?:[-*+]|\d+[.)])\s+/, "")
      .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/\*\*|__|[*`~]/g, "")
      .replace(/\s+/g, " ")
      .trim();
    if (text) sentences.push(/[.!?:;]$/.test(text) ? text : `${text}.`);
  }
  let spoken = sentences.join(" ");
  let cut = false;
  if (spoken.length > maxChars) {
    const head = spoken.slice(0, maxChars);
    const stop = Math.max(head.lastIndexOf(". "), head.lastIndexOf("? "), head.lastIndexOf("! "));
    spoken = stop > maxChars / 3 ? head.slice(0, stop + 1) : head.slice(0, head.lastIndexOf(" ")).trimEnd() + "…";
    cut = true;
  }
  if (!spoken) return hadTable ? "The answer is a table, shown in the chat." : "";
  if (cut) return `${spoken} More detail is in the chat.`;
  return hadTable ? `${spoken} The full table is in the chat.` : spoken;
}
