import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";
import React from "react";
import * as jsxRuntime from "react/jsx-runtime";
import { renderToStaticMarkup } from "react-dom/server";
import * as icons from "lucide-react";

function load(path, imports) {
  const module = { exports: {} };
  const { outputText } = ts.transpileModule(readFileSync(new URL(path, import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  });
  vm.runInNewContext(outputText, { module, exports: module.exports, require: (id) => {
    assert.ok(id in imports, `Unexpected import ${id}`);
    return imports[id];
  } });
  return module.exports;
}

const thread = load("../lib/chat-thread.ts", {});
const { ChatThread } = load("../components/chat/ChatThread.tsx", {
  "react/jsx-runtime": jsxRuntime,
  "react": React,
  "lucide-react": icons,
  "@/lib/chat-thread": thread,
  "./ChatMarkdown": { ChatMarkdown: ({ text }) => React.createElement("span", null, text) },
  "./ChatWidget": { ChatWidget: () => null },
});

function render(items, streaming = true) {
  return renderToStaticMarkup(React.createElement(ChatThread, {
    chat: { items, pendingText: null, streaming, progress: null, feedback: {}, actingItemId: null, notice: null, error: null, threadId: "t1" },
    greeting: "", prompts: [], onPrompt() {}, onWidgetAction() {}, onRetry() {}, onRate() {}, onDismissError() {},
  }));
}

test("a streamed reasoning workflow shows Thinking once", () => {
  const workflow = { type: "workflow", id: "w1", thread_id: "t1", created_at: "2026-10-27T00:00:00Z", workflow: {
    type: "reasoning", tasks: [{ type: "thought", title: "Inspecting QC evidence", status_indicator: "complete" }],
  } };
  const html = render([workflow]);
  assert.equal((html.match(/Thinking/g) ?? []).length, 1);
  assert.match(html, /aria-expanded="false"/);
  assert.doesNotMatch(html, /role="status"/);
});

test("turns without a visible workflow still show the waiting indicator", () => {
  const html = render([{ type: "user_message", id: "u1", thread_id: "t1", created_at: "2026-10-27T00:00:00Z", content: [{ type: "input_text", text: "hi" }] }]);
  assert.equal((html.match(/Thinking/g) ?? []).length, 1);
});
