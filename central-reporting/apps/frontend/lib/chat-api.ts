import { authFetch } from "./auth";
import type { ChatAttachment, JsonRequest, StreamingRequest, ThreadStreamEvent } from "./chat-protocol";
import { ChatRequestError, type ChatTransport } from "./chat-session";
import { readSseJson } from "./chat-sse";

/** The agent-orchestrator's ChatKit endpoint, over authFetch (Entra token, API base prefix). */
export const chatTransport: ChatTransport = {
  async *stream(request: StreamingRequest, signal: AbortSignal): AsyncGenerator<ThreadStreamEvent> {
    const response = await post(request, "text/event-stream", signal);
    if (!response.body) throw new ChatRequestError(response.status, "The chat service sent no stream.");
    for await (const frame of readSseJson(response.body)) {
      if (typeof frame.type === "string") yield frame as ThreadStreamEvent;
    }
  },
  async send<T>(request: JsonRequest): Promise<T> {
    const response = await post(request, "application/json");
    return (await response.json()) as T;
  },
};

/** Stores a composer file on the server ("direct" upload) and returns its attachment record. */
export async function uploadChatAttachment(file: File, signal?: AbortSignal): Promise<ChatAttachment> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await authFetch("/chatkit/attachments", { method: "POST", body: form, signal });
  if (!response.ok) {
    // A 400 carries our own rejection reason (type or size), safe to show.
    const detail = response.status === 400 ? await response.json().then((body) => body?.detail, () => null) : null;
    throw new ChatRequestError(response.status, typeof detail === "string" ? detail : `Upload failed (${response.status}).`);
  }
  return (await response.json()) as ChatAttachment;
}

async function post(body: unknown, accept: string, signal?: AbortSignal): Promise<Response> {
  const response = await authFetch("/chatkit", {
    method: "POST",
    headers: { Accept: accept, "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    // Drain the body so the connection is released; its text is not shown.
    await response.text().catch(() => "");
    throw new ChatRequestError(response.status, "");
  }
  return response;
}
