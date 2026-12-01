/**
 * The part of the ChatKit wire protocol the chat dock speaks to `/chatkit`.
 *
 * The agent-orchestrator serves it with the ChatKit Python server, so these
 * shapes follow `chatkit.types` there, field names included (snake_case).
 * Only fields the dock reads are typed; anything else is ignored.
 */

export type UserMessageContent =
  | { type: "input_text"; text: string }
  | { type: "input_tag"; id: string; text: string; data?: Record<string, unknown>; group?: string | null };

export type ChatAttachment = {
  id: string;
  name: string;
  mime_type: string;
  type: "file" | "image";
  preview_url?: string;
};

export type InferenceOptions = { model?: string | null; tool_choice?: { id: string } | null };

export type UserMessageItem = {
  type: "user_message";
  id: string;
  thread_id: string;
  created_at: string;
  content: UserMessageContent[];
  attachments?: ChatAttachment[];
  quoted_text?: string | null;
  inference_options?: InferenceOptions;
};

export type AssistantMessageContent = { type: "output_text"; text: string };

export type AssistantMessageItem = {
  type: "assistant_message";
  id: string;
  thread_id: string;
  created_at: string;
  content: AssistantMessageContent[];
};

export type WorkflowTask = {
  type: "custom" | "thought" | string;
  title?: string | null;
  content?: string | null;
  icon?: string | null;
  status_indicator?: "none" | "loading" | "complete";
};

export type WorkflowItem = {
  type: "workflow";
  id: string;
  thread_id: string;
  created_at: string;
  workflow: {
    type: "custom" | "reasoning";
    tasks: WorkflowTask[];
    expanded?: boolean;
    summary?: { title?: string; duration?: number } | null;
  };
};

export type TaskItem = {
  type: "task";
  id: string;
  thread_id: string;
  created_at: string;
  task: WorkflowTask;
};

export type WidgetAction = {
  type: string;
  payload?: Record<string, unknown>;
  handler?: "server" | "client";
  loadingBehavior?: string;
};

/** A ChatKit widget tree node. The renderer handles the vocabulary the backend builds. */
export type ChatWidgetNode = {
  type: string;
  children?: ChatWidgetNode[];
  value?: string;
  label?: string;
  color?: string;
  size?: string;
  weight?: string;
  style?: string;
  status?: { text?: string } | null;
  onClickAction?: WidgetAction | null;
  [key: string]: unknown;
};

export type WidgetItem = {
  type: "widget";
  id: string;
  thread_id: string;
  created_at: string;
  widget: ChatWidgetNode;
  copy_text?: string | null;
};

export type ClientToolCallItem = {
  type: "client_tool_call";
  id: string;
  thread_id: string;
  created_at: string;
  status: "pending" | "completed";
  call_id: string;
  name: string;
  arguments: Record<string, unknown>;
  output?: unknown;
};

export type OtherItem = { type: "end_of_turn" | "generated_image" | "structured_input"; id: string; thread_id: string; created_at: string };

export type ThreadItem =
  | UserMessageItem
  | AssistantMessageItem
  | WorkflowItem
  | TaskItem
  | WidgetItem
  | ClientToolCallItem
  | OtherItem;

export type ThreadMetadata = { id: string; title?: string | null; created_at: string };

export type Page<T> = { data: T[]; has_more: boolean; after?: string | null };

export type ThreadItemUpdate =
  | { type: "assistant_message.content_part.added"; content_index: number; content: AssistantMessageContent }
  | { type: "assistant_message.content_part.text_delta"; content_index: number; delta: string }
  | { type: "assistant_message.content_part.done"; content_index: number; content: AssistantMessageContent }
  | { type: "workflow.task.added"; task_index: number; task: WorkflowTask }
  | { type: "workflow.task.updated"; task_index: number; task: WorkflowTask }
  | { type: string; [key: string]: unknown };

/** One `data:` frame of a streamed response. */
export type ThreadStreamEvent =
  | { type: "thread.created"; thread: ThreadMetadata }
  | { type: "thread.updated"; thread: ThreadMetadata }
  | { type: "thread.item.added"; item: ThreadItem }
  | { type: "thread.item.done"; item: ThreadItem }
  | { type: "thread.item.replaced"; item: ThreadItem }
  | { type: "thread.item.removed"; item_id: string }
  | { type: "thread.item.updated"; item_id: string; update: ThreadItemUpdate }
  | { type: "client_effect"; name: string; data: Record<string, unknown> }
  | { type: "progress_update"; text: string; icon?: string | null }
  | { type: "error"; code?: string; message?: string | null; allow_retry?: boolean }
  | { type: "notice"; level: "info" | "warning" | "danger"; message: string; title?: string | null }
  | { type: "stream_options"; stream_options?: Record<string, unknown> };

export type UserMessageInput = {
  content: UserMessageContent[];
  attachments: string[];
  quoted_text: string | null;
  inference_options: InferenceOptions;
};

/** Requests the server answers with an SSE stream. */
export type StreamingRequest =
  | { type: "threads.create"; params: { input: UserMessageInput } }
  | { type: "threads.add_user_message"; params: { thread_id: string; input: UserMessageInput } }
  | { type: "threads.retry_after_item"; params: { thread_id: string; item_id: string } }
  | { type: "threads.custom_action"; params: { thread_id: string; item_id: string | null; action: WidgetAction } }
  | { type: "threads.add_client_tool_output"; params: { thread_id: string; result: unknown } };

/** Requests the server answers with one JSON body. */
export type JsonRequest =
  | { type: "threads.list"; params: { limit?: number; order?: "asc" | "desc"; after?: string | null } }
  | { type: "threads.update"; params: { thread_id: string; title: string } }
  | { type: "threads.delete"; params: { thread_id: string } }
  | { type: "items.list"; params: { thread_id: string; limit?: number; order?: "asc" | "desc"; after?: string | null } }
  | { type: "items.feedback"; params: { thread_id: string; item_ids: string[]; kind: "positive" | "negative" } }
  | { type: "attachments.delete"; params: { attachment_id: string } };
