import type { ThreadItem } from "@/lib/chat-protocol";

/** Follow the actual tool result in this conversation, even after navigation. */
export function qcCanvasAction(items: readonly ThreadItem[], threadId: string | null): { canvasId: string; needsOpen: boolean } | null {
  if (!threadId) return null;
  for (const item of [...items].reverse()) {
    if (item.type !== "client_tool_call" || item.thread_id !== threadId || item.status !== "completed") continue;
    if (!["update_canvas", "append_canvas", "edit_canvas_widgets"].includes(item.name)) continue;
    let output = item.output;
    if (typeof output === "string") { try { output = JSON.parse(output); } catch { continue; } }
    if (!output || typeof output !== "object") continue;
    const result = output as Record<string, unknown>;
    // Older failed edits have only an error string; their explicit requested id
    // still provides a recovery link. The component verifies owner/domain via API.
    const id = result.canvasId ?? (item.name === "edit_canvas_widgets" ? item.arguments.canvas_id : null);
    if (typeof id === "string" && id) return { canvasId: id, needsOpen:
      result.reason === "canvas_changed" || result.reason === "canvas_not_open" ||
      typeof result.error === "string" && result.error.includes("Open the requested Spaces playground before editing its widgets"),
    };
  }
  return null;
}
