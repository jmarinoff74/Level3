import type {
  AssistantMessageContent,
  AssistantMessageItem,
  ThreadItem,
  ThreadItemUpdate,
  ThreadStreamEvent,
  WorkflowItem,
  WorkflowTask,
} from "./chat-protocol";

/**
 * Applies one streamed event to the transcript and returns the new list.
 *
 * Pure and never mutates `items`. The server streams an item as `added`, then
 * `updated` deltas, then `done` with the whole item; `done` and `replaced`
 * win over what the deltas built, so a dropped delta can't leave it wrong.
 */
export function applyThreadEvent(items: ThreadItem[], event: ThreadStreamEvent): ThreadItem[] {
  switch (event.type) {
    case "thread.item.added":
    case "thread.item.done":
    case "thread.item.replaced":
      return upsert(items, event.item);
    case "thread.item.removed":
      return items.some((item) => item.id === event.item_id) ? items.filter((item) => item.id !== event.item_id) : items;
    case "thread.item.updated": {
      const index = items.findIndex((item) => item.id === event.item_id);
      if (index === -1) return items;
      const updated = applyUpdate(items[index], event.update);
      return updated === items[index] ? items : replaceAt(items, index, updated);
    }
    default:
      return items;
  }
}

/** Folds a page of stored items into the transcript: known ids are replaced, new ones appended. */
export function mergeItems(items: ThreadItem[], incoming: ThreadItem[]): ThreadItem[] {
  let next = items;
  for (const item of incoming) {
    const index = next.findIndex((candidate) => candidate.id === item.id);
    if (index === -1) next = [...next, item];
    else if (JSON.stringify(next[index]) !== JSON.stringify(item)) next = replaceAt(next, index, item);
  }
  return next;
}

/** The text of an assistant message, all parts joined. */
export function messageText(item: AssistantMessageItem): string {
  return item.content.map((part) => part?.text ?? "").join("");
}

/** The plain text of a user message, tags shown as `#tag`. */
export function userText(item: ThreadItem): string {
  if (item.type !== "user_message") return "";
  return item.content
    .map((part) => (part.type === "input_text" ? part.text : `#${part.text}`))
    .join(" ")
    .trim();
}

function upsert(items: ThreadItem[], item: ThreadItem): ThreadItem[] {
  const index = items.findIndex((candidate) => candidate.id === item.id);
  return index === -1 ? [...items, item] : replaceAt(items, index, item);
}

function replaceAt(items: ThreadItem[], index: number, item: ThreadItem): ThreadItem[] {
  const next = items.slice();
  next[index] = item;
  return next;
}

function applyUpdate(item: ThreadItem, update: ThreadItemUpdate): ThreadItem {
  switch (update.type) {
    case "assistant_message.content_part.added":
    case "assistant_message.content_part.done": {
      const { content_index, content } = update as { content_index: number; content: AssistantMessageContent };
      return item.type === "assistant_message" ? withContent(item, content_index, () => content) : item;
    }
    case "assistant_message.content_part.text_delta": {
      const { content_index, delta } = update as { content_index: number; delta: string };
      return item.type === "assistant_message"
        ? withContent(item, content_index, (part) => ({ type: "output_text", text: (part?.text ?? "") + delta }))
        : item;
    }
    case "workflow.task.added":
    case "workflow.task.updated": {
      const { task_index, task } = update as { task_index: number; task: WorkflowTask };
      return item.type === "workflow" ? withTask(item, task_index, task) : item;
    }
    default:
      return item;
  }
}

function withContent(
  item: AssistantMessageItem,
  index: number,
  next: (part: AssistantMessageContent | undefined) => AssistantMessageContent,
): AssistantMessageItem {
  const content = item.content.slice();
  content[index] = next(content[index]);
  return { ...item, content };
}

function withTask(item: WorkflowItem, index: number, task: WorkflowTask): WorkflowItem {
  const tasks = item.workflow.tasks.slice();
  tasks[index] = task;
  return { ...item, workflow: { ...item.workflow, tasks } };
}
