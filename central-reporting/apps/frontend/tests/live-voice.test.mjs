import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const module = { exports: {} };
const source = readFileSync(new URL("../lib/live-voice.ts", import.meta.url), "utf8");
vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, {
  module, exports: module.exports, setTimeout,
});
const { InputTranscript, createResponseTracker, waitForSettle, latestAssistantReply, speakableAnswer, COMMENTARY_MAX_CHARS } = module.exports;

test("each delegation gets only the words spoken since the previous one", () => {
  const transcript = new InputTranscript();
  for (const delta of ["What markets", " and brands", " make up the urgent filter?"]) transcript.append(delta);
  assert.equal(transcript.take(), "What markets and brands make up the urgent filter?");
  assert.equal(transcript.take(), "");
  transcript.append(" Which have no SDN?");
  assert.equal(transcript.pending(), "Which have no SDN?");
  assert.equal(transcript.take(), "Which have no SDN?");
});

function fakeClock() {
  let t = 0;
  return { now: () => t, sleep: async (ms) => { t += ms; } };
}

test("settling waits for client tools and follow-up responses to finish", async () => {
  const clock = fakeClock();
  const tracker = createResponseTracker(clock.now);
  const since = tracker.snapshot();
  tracker.start();
  tracker.end(); // stream stops at a client tool
  tracker.start(); // the client tool runs
  let settled = false;
  const wait = waitForSettle(tracker, since, { idleMs: 1000, pollMs: 100, now: clock.now, sleep: async (ms) => {
    await clock.sleep(ms);
    if (clock.now() === 500) { tracker.end(); tracker.start(); } // tool done, agent resumes
    if (clock.now() === 2000) tracker.end(); // final answer streamed
  } }).then(() => { settled = true; });
  await wait;
  assert.equal(settled, true);
  assert.ok(clock.now() >= 3000, `settled at ${clock.now()} before the final response went idle`);
});

test("settling rejects on a chat error and on timeout", async () => {
  const clock = fakeClock();
  const tracker = createResponseTracker(clock.now);
  const since = tracker.snapshot();
  tracker.start();
  tracker.fail(new Error("stream failed"));
  await assert.rejects(waitForSettle(tracker, since, { now: clock.now, sleep: clock.sleep }), /stream failed/);

  const idle = createResponseTracker(clock.now);
  await assert.rejects(
    waitForSettle(idle, idle.snapshot(), { timeoutMs: 1000, now: clock.now, sleep: clock.sleep }),
    /did not finish in time/,
  );
});

test("the reply is every assistant message after the newest user message", () => {
  const items = [
    { type: "assistant_message", content: [{ type: "output_text", text: "16 brands across 35 markets." }] },
    { type: "workflow" },
    { type: "assistant_message", content: [{ type: "output_text", text: "Checking the urgent breakdown." }] },
    { type: "user_message", content: [{ type: "input_text", text: "what makes up the urgent filter" }] },
    { type: "assistant_message", content: [{ type: "output_text", text: "Older answer." }] },
  ];
  assert.equal(latestAssistantReply(items), "Checking the urgent breakdown.\n\n16 brands across 35 markets.");
  assert.equal(latestAssistantReply([{ type: "user_message", content: [] }]), "");
});

test("speakable answers drop markdown and tables but keep the figures", () => {
  const answer = [
    "The urgent filter covers **164 urgent batches** across 35 markets.",
    "",
    "| Market | Batches |",
    "|---|---:|",
    "| KAZ | 27 |",
    "",
    "- **Lisdexamfetamine** — 53",
    "- See [the chart](https://example.test)",
  ].join("\n");
  assert.equal(
    speakableAnswer(answer),
    "The urgent filter covers 164 urgent batches across 35 markets. Lisdexamfetamine — 53. See the chart. The full table is in the chat.",
  );
  assert.equal(speakableAnswer("| a |\n|---|"), "The answer is a table, shown in the chat.");
  assert.equal(speakableAnswer("```sql\nselect 1\n```"), "");
});

test("long answers are cut at a sentence and stay within one commentary append", () => {
  const long = Array.from({ length: 80 }, (_, i) => `Market ${i} has ${i} urgent batches.`).join(" ");
  const spoken = speakableAnswer(long);
  assert.ok(spoken.length <= COMMENTARY_MAX_CHARS + 40, `length ${spoken.length}`);
  assert.match(spoken, /urgent batches\. More detail is in the chat\.$/);
});

test("voice mode delegates to the chat agent on GPT-Live, not a separate realtime agent", () => {
  const button = readFileSync(new URL("../components/VoiceButton.tsx", import.meta.url), "utf8");
  assert.match(button, /\/api\/voice\/live-session/);
  assert.match(button, /session\.delegation\.created/);
  assert.match(button, /session\.commentary\.append/);
  assert.match(button, /chatAsk\(job\.question\)/);
  assert.doesNotMatch(button, /realtime|toolsForRealtime|append-turn/i);
  const dock = readFileSync(new URL("../components/ChatDock.tsx", import.meta.url), "utf8");
  assert.match(dock, /onTurnStart: chatWorkStarted/);
  assert.match(dock, /onTurnEnd: chatWorkEnded/);
  assert.match(dock, /ask: async[\s\S]*?session\.send\(text, \{ model: assistantId \}\)/);
});
