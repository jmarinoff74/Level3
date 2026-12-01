import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

function harness() {
  let mounting = false, onChange = () => {}, cleanups = [];
  const react = {
    useReducer: () => {
      const notify = onChange;
      return [0, () => { if (!mounting) notify(); }];
    },
    useEffect: effect => { const cleanup = effect(); if (cleanup) cleanups.push(cleanup); },
    useSyncExternalStore: (subscribe, getSnapshot) => {
      const notify = onChange;
      let snapshot = getSnapshot();
      cleanups.push(subscribe(() => {
        const next = getSnapshot();
        if (!Object.is(snapshot, next)) { snapshot = next; notify(); }
      }));
      return snapshot;
    },
  };
  const module = { exports: {} };
  vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../lib/voice-state.ts", import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText, { module, exports: module.exports, require: id => { assert.equal(id, "react"); return react; } });
  return { store: module.exports, mount(hook, notify) {
    mounting = true; onChange = notify; cleanups = [];
    const value = hook();
    const current = cleanups; mounting = false;
    return { value, unmount: () => current.forEach(fn => fn()) };
  } };
}

test("a voice consumer resubscribing during notification cannot cause an update-depth loop", () => {
  const h = harness();
  let count = 0, current;
  const render = () => {
    if (++count > 50) throw new Error("Maximum update depth exceeded");
    current.unmount();
    current = h.mount(h.store.useVoiceState, render);
  };
  current = h.mount(h.store.useVoiceState, render);
  h.store.setVoiceState({ status: "listening", level: 0.4 });
  assert.equal(count, 1);
  current.unmount();
});

test("unchanged mic/state patches preserve the snapshot and do not notify", () => {
  const h = harness();
  let notifications = 0;
  const current = h.mount(h.store.useVoiceState, () => notifications++);
  const before = h.store.getVoiceState();
  for (let i = 0; i < 120; i++) h.store.setVoiceState({ level: 0, status: "idle" });
  assert.equal(h.store.getVoiceState(), before);
  assert.equal(notifications, 0);
  h.store.setVoiceState({ level: 0.25 });
  assert.equal(notifications, 1);
  current.unmount();
});

test("status-only page subscribers ignore mic animation and partial transcript updates", () => {
  const h = harness();
  let updates = 0;
  const current = h.mount(h.store.useVoiceStatus, () => updates++);
  assert.equal(current.value, "idle");
  h.store.setVoiceState({ status: "listening" });
  for (let i = 0; i < 120; i++) h.store.setVoiceState({ level: i / 120 });
  h.store.setVoiceState({ assistantPartial: "Still working" });
  assert.equal(updates, 1);
  h.store.setVoiceState({ status: "responding" });
  assert.equal(updates, 2);
  current.unmount();
});

test("transcripts, completed turns and reset retain the active chat thread", () => {
  const { store } = harness();
  store.setThreadId("chat-thread");
  store.appendUserPartial("Compare ");
  store.appendUserPartial("the sites");
  store.appendAssistantPartial("Here is ");
  store.appendAssistantPartial("the chart.");
  const turn = store.finalizeTurn();
  assert.equal(turn.user, "Compare the sites");
  assert.equal(turn.assistant, "Here is the chart.");
  assert.equal(store.getVoiceState().status, "listening");
  assert.equal(store.getVoiceState().turns.length, 1);
  store.resetVoice();
  assert.equal(store.getVoiceState().threadId, "chat-thread");
  assert.equal(store.getVoiceState().status, "idle");
  assert.equal(store.getVoiceState().turns.length, 0);
});
