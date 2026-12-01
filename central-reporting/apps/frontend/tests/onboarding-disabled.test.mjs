import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../lib/chat-assistant-config.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
});
const module = { exports: {} };
vm.runInNewContext(outputText, { module, exports: module.exports });
const { getChatAssistantConfig } = module.exports;

const metriqPrompt = { label: "List metrics", prompt: "List available metrics" };
const poPrompt = { label: "Delivery", prompt: "Show delivery performance" };
const configured = [
  { id: "onboarding", label: "Get Started", prompts: [{ label: "Interview", prompt: "Set up my persona" }] },
  { id: "metriqhub", label: "MetriqHub", prompts: [metriqPrompt] },
  { id: "po_adherence", label: "Order Adherence", prompts: [poPrompt] },
  { id: "byop", label: "Report migration" },
];

test("onboarding is absent from the picker without changing other assistants or source config", () => {
  const result = getChatAssistantConfig(configured, "metriqhub", []);
  assert.equal(JSON.stringify(result.assistants.map((a) => a.id)), JSON.stringify(["metriqhub", "po_adherence", "byop"]));
  assert.equal(configured[0].id, "onboarding");
});

test("an old onboarding selection resolves to an available assistant, not the interview", () => {
  const result = getChatAssistantConfig(configured, "onboarding", []);
  assert.equal(result.activeAssistant.id, "metriqhub");
  assert.equal(result.startPrompts.length, 1);
  assert.equal(result.startPrompts[0], metriqPrompt);
});

test("starter prompts stay scoped to the selected app", () => {
  const result = getChatAssistantConfig(configured, "po_adherence", [metriqPrompt]);
  assert.equal(result.activeAssistant.id, "po_adherence");
  assert.equal(result.startPrompts.length, 1);
  assert.equal(result.startPrompts[0], poPrompt);
});

test("missing config and promptless assistants retain fallback prompts", () => {
  for (const assistants of [[], configured]) {
    const result = getChatAssistantConfig(assistants, "byop", [metriqPrompt]);
    assert.equal(result.startPrompts[0], metriqPrompt);
  }
});

test("the start screen retains the six-prompt limit", () => {
  const result = getChatAssistantConfig([], null, Array(8).fill(metriqPrompt));
  assert.equal(result.startPrompts.length, 6);
});

test("homepage and chat surfaces cannot fetch or inject saved persona suggestions", () => {
  for (const file of ["DashboardClient.tsx", "adherence/AdherenceHome.tsx", "ChatDock.tsx"]) {
    const content = readFileSync(new URL(`../components/${file}`, import.meta.url), "utf8");
    assert.doesNotMatch(content, /usePersona|PersonaOnboardingNudge|suggestedPrompts/, file);
  }
  const dashboard = readFileSync(new URL("../components/DashboardClient.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(dashboard, /For you|watchlist/);
  const chat = readFileSync(new URL("../components/ChatDock.tsx", import.meta.url), "utf8");
  assert.match(chat, /getChatAssistantConfig\(/);
  assert.match(chat, /if \(detail\?\.assistantId === "onboarding"\) return;/);
});
