import type {
  ChatAttachment,
  ClientToolCallItem,
  JsonRequest,
  Page,
  StreamingRequest,
  ThreadItem,
  ThreadMetadata,
  ThreadStreamEvent,
  UserMessageItem,
  WidgetAction,
} from "./chat-protocol";
import { applyThreadEvent, mergeItems } from "./chat-thread";

export type ChatTransport = {
  stream(request: StreamingRequest, signal: AbortSignal): AsyncIterable<ThreadStreamEvent>;
  send<T>(request: JsonRequest): Promise<T>;
};

export type ChatSessionHooks = {
  /** Opt-in, metadata-only round-trip measurements for a selected assistant. */
  measureTurn?(model?: string | null): boolean;
  onTiming?(timing: ChatTiming): void;
  now?(): number;
  /** Capture a visible selection at send time, including delegated voice sends. */
  quotedContext?(model?: string | null): string | null;
  /** Runs a tool the agent asked the browser for; the result resumes the turn. */
  runClientTool(name: string, args: Record<string, unknown>): Promise<unknown>;
  onTurnStart?(): void;
  onTurnEnd?(): void;
  onTurnError?(error: unknown): void;
  onThreadChange?(threadId: string | null): void;
  onClientEffect?(name: string, data: Record<string, unknown>): void;
};

export type ChatTiming = {
  phase: "turn" | "server_request" | "browser_tool";
  duration_ms: number;
  run_id: string;
  thread_id: string | null;
  request?: string;
  tool?: string;
  first_event_ms?: number | null;
  first_text_ms?: number | null;
  queue_ms?: number;
  server_requests?: number;
  browser_tools?: number;
  status?: "ok" | "error" | "cancelled";
};

export type ChatError = { message: string; canRetry: boolean };
export type FeedbackKind = "positive" | "negative";

export type ChatSnapshot = {
  threadId: string | null;
  title: string | null;
  items: ThreadItem[];
  /** What the user sent before the server echoed it back. */
  pendingText: string | null;
  streaming: boolean;
  progress: string | null;
  error: ChatError | null;
  notice: string | null;
  threads: ThreadMetadata[];
  historyLoading: boolean;
  feedback: Record<string, FeedbackKind>;
  /** The widget whose server action is running, for its button spinner. */
  actingItemId: string | null;
};

/** Why a chat request failed, without the response body (it may echo user input). */
export class ChatRequestError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
    this.name = "ChatRequestError";
  }
}

const HISTORY_PAGE_SIZE = 30;
const THREAD_PAGE_SIZE = 100;
const REFRESH_PAGE_SIZE = 30;

const EMPTY: ChatSnapshot = {
  threadId: null,
  title: null,
  items: [],
  pendingText: null,
  streaming: false,
  progress: null,
  error: null,
  notice: null,
  threads: [],
  historyLoading: false,
  feedback: {},
  actingItemId: null,
};

/**
 * One chat conversation plus the user's thread history, over the ChatKit
 * protocol. The server owns the transcript: every item shown came from a
 * stream or from `items.list`. Turns run one at a time, in the order asked.
 */
export class ChatSession {
  private state: ChatSnapshot = EMPTY;
  private readonly listeners = new Set<() => void>();
  private chain: Promise<void> = Promise.resolve();
  private abort: AbortController | null = null;
  /** Bumped by every thread switch, so a slow response can't land on another thread. */
  private generation = 0;
  private stopped = false;
  private timing: { run_id: string; server_requests: number; browser_tools: number } | null = null;
  private now = () => this.hooks.now?.() ?? (typeof performance === "undefined" ? Date.now() : performance.now());
  private timed(phase: ChatTiming["phase"], started: number, extra: Partial<ChatTiming> = {}): void {
    if (!this.timing) return;
    try { this.hooks.onTiming?.({ phase, duration_ms: Math.max(0, Math.round(this.now() - started)),
      run_id: this.timing.run_id, thread_id: this.state.threadId, ...extra }); } catch { /* Telemetry cannot fail chat. */ }
  }

  constructor(
    private readonly transport: ChatTransport,
    private readonly hooks: ChatSessionHooks,
  ) {}

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): ChatSnapshot => this.state;

  /** Sends a message in the open thread, or starts one. Waits for any running turn first. */
  send(text: string, options: { model?: string | null; attachments?: ChatAttachment[] } = {}): Promise<void> {
    const trimmed = text.trim();
    const attachments = options.attachments ?? [];
    if (!trimmed && attachments.length === 0) return Promise.resolve();
    const quotedText = this.hooks.quotedContext?.(options.model) ?? null;
    return this.turn(async (generation) => {
      const input = {
        content: trimmed ? [{ type: "input_text" as const, text: trimmed }] : [],
        attachments: attachments.map((attachment) => attachment.id),
        quoted_text: quotedText,
        inference_options: { model: options.model ?? null },
      };
      const threadId = this.state.threadId;
      this.set({ pendingText: trimmed || attachments.map((a) => a.name).join(", ") });
      await this.run(
        threadId
          ? { type: "threads.add_user_message", params: { thread_id: threadId, input } }
          : { type: "threads.create", params: { input } },
        generation,
      );
    }, options.model);
  }

  /** Re-runs the agent from the last user message, dropping what followed it. */
  retry(): Promise<void> {
    return this.turn(async (generation) => {
      const threadId = this.state.threadId;
      const last = this.lastUserMessage();
      if (!threadId || !last) return;
      // The server deletes what followed the message but streams no removal.
      this.set({ items: this.state.items.slice(0, this.state.items.indexOf(last) + 1) });
      await this.run({ type: "threads.retry_after_item", params: { thread_id: threadId, item_id: last.id } }, generation);
    }, this.lastUserMessage()?.inference_options?.model);
  }

  /** A server-handled button on a widget, such as Approve or Ingest. */
  act(itemId: string, action: WidgetAction): Promise<void> {
    return this.turn(async (generation) => {
      const threadId = this.state.threadId;
      if (!threadId) return;
      this.set({ actingItemId: itemId });
      await this.run({ type: "threads.custom_action", params: { thread_id: threadId, item_id: itemId, action } }, generation);
    });
  }

  /** Stops reading the turn. The server cancels the run when the stream closes. */
  stop(): void {
    this.stopped = true;
    this.abort?.abort();
  }

  newThread(): void {
    this.stop();
    this.generation += 1;
    const changed = this.state.threadId !== null;
    this.set({ ...EMPTY, threads: this.state.threads });
    if (changed) this.hooks.onThreadChange?.(null);
  }

  async openThread(threadId: string, title?: string | null): Promise<void> {
    this.newThread();
    const generation = this.generation;
    this.set({ threadId, title: title ?? this.state.threads.find((t) => t.id === threadId)?.title ?? null });
    this.hooks.onThreadChange?.(threadId);
    try {
      // The newest items, so a long thread shows how it ended and Retry finds the last message.
      const page = await this.transport.send<Page<ThreadItem>>({
        type: "items.list",
        params: { thread_id: threadId, limit: THREAD_PAGE_SIZE, order: "desc" },
      });
      if (generation === this.generation) this.set({ items: [...page.data].reverse() });
    } catch (error) {
      if (generation === this.generation) this.fail(error, false);
    }
  }

  /** Picks up items the server wrote outside a turn (BYOP progress cards). */
  async refresh(): Promise<void> {
    const threadId = this.state.threadId;
    if (!threadId || this.state.streaming) return;
    const generation = this.generation;
    try {
      const page = await this.transport.send<Page<ThreadItem>>({
        type: "items.list",
        params: { thread_id: threadId, limit: REFRESH_PAGE_SIZE, order: "desc" },
      });
      if (generation !== this.generation || this.state.streaming) return;
      const items = mergeItems(this.state.items, [...page.data].reverse());
      if (items !== this.state.items) this.set({ items });
    } catch {
      // A missed refresh is caught up by the next one.
    }
  }

  async loadHistory(): Promise<void> {
    this.set({ historyLoading: true });
    try {
      const page = await this.transport.send<Page<ThreadMetadata>>({
        type: "threads.list",
        params: { limit: HISTORY_PAGE_SIZE, order: "desc" },
      });
      this.set({ threads: page.data });
    } catch (error) {
      this.fail(error, false);
    } finally {
      this.set({ historyLoading: false });
    }
  }

  async renameThread(threadId: string, title: string): Promise<void> {
    const trimmed = title.trim();
    if (!trimmed) return;
    await this.transport.send({ type: "threads.update", params: { thread_id: threadId, title: trimmed } });
    this.set({
      threads: this.state.threads.map((t) => (t.id === threadId ? { ...t, title: trimmed } : t)),
      title: this.state.threadId === threadId ? trimmed : this.state.title,
    });
  }

  async deleteThread(threadId: string): Promise<void> {
    await this.transport.send({ type: "threads.delete", params: { thread_id: threadId } });
    this.set({ threads: this.state.threads.filter((t) => t.id !== threadId) });
    if (this.state.threadId === threadId) this.newThread();
  }

  async rate(itemId: string, kind: FeedbackKind): Promise<void> {
    const threadId = this.state.threadId;
    if (!threadId) return;
    const previous = this.state.feedback[itemId];
    this.set({ feedback: { ...this.state.feedback, [itemId]: kind } });
    try {
      await this.transport.send({ type: "items.feedback", params: { thread_id: threadId, item_ids: [itemId], kind } });
    } catch {
      const { [itemId]: _refused, ...rest } = this.state.feedback;
      this.set({ feedback: previous === undefined ? rest : { ...rest, [itemId]: previous } });
    }
  }

  /** Drops an uploaded attachment the user removed before sending. */
  discardAttachment(attachmentId: string): void {
    void this.transport.send({ type: "attachments.delete", params: { attachment_id: attachmentId } }).catch(() => undefined);
  }

  dismissError(): void {
    this.set({ error: null, notice: null });
  }

  private turn(work: (generation: number) => Promise<void>, model?: string | null): Promise<void> {
    const queued = this.now();
    const next = this.chain.then(async () => {
      const started = this.now(), generation = this.generation;
      this.timing = this.hooks.measureTurn?.(model)
        ? { run_id: `qc_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`, server_requests: 0, browser_tools: 0 } : null;
      this.stopped = false;
      this.hooks.onTurnStart?.();
      try {
        await work(this.generation);
      } finally {
        this.timed("turn", started, { queue_ms: Math.max(0, Math.round(started - queued)),
          server_requests: this.timing?.server_requests, browser_tools: this.timing?.browser_tools,
          status: this.stopped || generation !== this.generation ? "cancelled" : this.state.error ? "error" : "ok" });
        this.timing = null;
        this.hooks.onTurnEnd?.();
      }
    });
    this.chain = next.catch(() => undefined);
    return next;
  }

  private async run(request: StreamingRequest, generation: number): Promise<void> {
    const started = this.now();
    let firstEvent: number | null = null, firstText: number | null = null;
    if (this.timing) this.timing.server_requests++;
    const abort = new AbortController();
    this.abort = abort;
    this.set({ streaming: true, error: null, notice: null, progress: null });
    let pendingTool: ClientToolCallItem | null = null;
    let finished = false;
    try {
      for await (const event of this.transport.stream(request, abort.signal)) {
        if (firstEvent === null) firstEvent = this.now() - started;
        if (firstText === null && (event.type === "thread.item.updated" && event.update.type === "assistant_message.content_part.text_delta" ||
          event.type === "thread.item.done" && event.item.type === "assistant_message")) firstText = this.now() - started;
        // Frames already read still arrive after Stop or a thread switch.
        if (abort.signal.aborted || generation !== this.generation) break;
        pendingTool = this.apply(event) ?? pendingTool;
      }
      finished = !abort.signal.aborted && generation === this.generation;
    } catch (error) {
      if (!abort.signal.aborted && generation === this.generation) {
        this.fail(error, true);
        this.hooks.onTurnError?.(error);
      }
    } finally {
      this.timed("server_request", started, { request: request.type, first_event_ms: firstEvent === null ? null : Math.round(firstEvent),
        first_text_ms: firstText === null ? null : Math.round(firstText),
        status: abort.signal.aborted || generation !== this.generation ? "cancelled" : finished && !this.state.error ? "ok" : "error" });
      if (this.abort === abort) this.abort = null;
      if (generation === this.generation) {
        this.set({ streaming: false, progress: null, pendingText: null, actingItemId: null });
      }
    }
    if (finished && pendingTool) await this.answerTool(pendingTool, generation);
  }

  /**
   * The turn ended on a client tool call: run it in the app and post the
   * result, which resumes the turn. Only after the stream closes, because the
   * server saves the pending call then.
   */
  private async answerTool(tool: ClientToolCallItem, generation: number): Promise<void> {
    const threadId = this.state.threadId;
    if (!threadId) return;
    this.set({ streaming: true, progress: "Working in the app" });
    let result: unknown;
    const started = this.now();
    let status: "ok" | "error" = "ok";
    if (this.timing) this.timing.browser_tools++;
    try {
      result = await this.hooks.runClientTool(tool.name, tool.arguments ?? {});
      if (result && typeof result === "object" && "ok" in result && result.ok === false) status = "error";
    } catch (error) {
      status = "error";
      result = { ok: false, error: String(error) };
    } finally {
      this.timed("browser_tool", started, { tool: tool.name, status });
    }
    if (this.stopped || generation !== this.generation || this.state.threadId !== threadId) {
      if (generation === this.generation) this.set({ streaming: false, progress: null });
      return;
    }
    await this.run({ type: "threads.add_client_tool_output", params: { thread_id: threadId, result } }, generation);
  }

  /** Applies one frame; returns a pending client tool call if this frame finished one. */
  private apply(event: ThreadStreamEvent): ClientToolCallItem | null {
    switch (event.type) {
      case "thread.created":
      case "thread.updated": {
        const changed = event.thread.id !== this.state.threadId;
        this.set({ threadId: event.thread.id, title: event.thread.title ?? this.state.title });
        if (changed) this.hooks.onThreadChange?.(event.thread.id);
        return null;
      }
      case "client_effect":
        this.hooks.onClientEffect?.(event.name, event.data ?? {});
        return null;
      case "progress_update":
        this.set({ progress: event.text });
        return null;
      case "error":
        this.set({
          error: {
            message: event.message || "The assistant ran into a problem with that request.",
            canRetry: Boolean(event.allow_retry) && this.lastUserMessage() !== undefined,
          },
        });
        return null;
      case "notice":
        this.set({ notice: event.message });
        return null;
      case "thread.item.added":
      case "thread.item.updated":
      case "thread.item.done":
      case "thread.item.replaced":
      case "thread.item.removed": {
        const patch: Partial<ChatSnapshot> = { progress: null, items: applyThreadEvent(this.state.items, event) };
        if (event.type === "thread.item.done" && event.item.type === "user_message") patch.pendingText = null;
        this.set(patch);
        if (event.type === "thread.item.done" && event.item.type === "client_tool_call" && event.item.status === "pending") {
          return event.item;
        }
        return null;
      }
      default:
        return null;
    }
  }

  private lastUserMessage(): UserMessageItem | undefined {
    for (let index = this.state.items.length - 1; index >= 0; index -= 1) {
      const item = this.state.items[index];
      if (item.type === "user_message") return item;
    }
    return undefined;
  }

  private fail(error: unknown, canRetry: boolean): void {
    const status = error instanceof ChatRequestError ? error.status : 0;
    const message =
      status === 401 || status === 403
        ? "Your session has expired. Sign in again to keep chatting."
        : error instanceof ChatRequestError && error.message
          ? error.message
          : "The assistant could not be reached. Try again in a moment.";
    this.set({ error: { message, canRetry: canRetry && this.lastUserMessage() !== undefined } });
  }

  private set(patch: Partial<ChatSnapshot>): void {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener();
  }
}
