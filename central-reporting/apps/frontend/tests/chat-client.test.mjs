import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

function load(path, modules = {}, globals = {}) {
  const module = { exports: {} };
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  vm.runInNewContext(output, {
    module,
    exports: module.exports,
    require: (name) => {
      assert.ok(name in modules, `unexpected import ${name}`);
      return modules[name];
    },
    AbortController,
    TextDecoder,
    JSON,
    Promise,
    setTimeout,
    ...globals,
  });
  return module.exports;
}

const sse = load("../lib/chat-sse.ts");
const thread = load("../lib/chat-thread.ts");
const { ChatSession, ChatRequestError } = load("../lib/chat-session.ts", { "./chat-thread": thread });

// Values built inside the vm context have its own prototypes; compare plain copies.
const plain = (value) => JSON.parse(JSON.stringify(value));
const same = (actual, expected) => assert.deepEqual(plain(actual), expected);

const encoder = new TextEncoder();
function body(chunks) {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

async function collect(iterable) {
  const out = [];
  for await (const value of iterable) out.push(value);
  return out;
}

const at = "2026-10-20T10:00:00Z";
const user = (id, text) => ({ type: "user_message", id, thread_id: "t1", created_at: at, content: [{ type: "input_text", text }] });
const assistant = (id, text) => ({ type: "assistant_message", id, thread_id: "t1", created_at: at, content: [{ type: "output_text", text }] });

test("SSE frames split across chunks are reassembled; heartbeats and bad frames are skipped", async () => {
  const frames = await collect(
    sse.readSseJson(body([': ping\n\ndata: {"type":"a"', '}\n\ndata: not json\n\nevent: x\ndata: [1]\n\n', 'data: {"type":"b"}\n\n'])),
  );
  same(frames.map((f) => f.type), ["a", "b"]);
});

test("an item streams as added, text deltas, then done, and done wins", () => {
  let items = thread.applyThreadEvent([], { type: "thread.item.added", item: assistant("m1", "") });
  for (const delta of ["Hel", "lo"]) {
    items = thread.applyThreadEvent(items, {
      type: "thread.item.updated",
      item_id: "m1",
      update: { type: "assistant_message.content_part.text_delta", content_index: 0, delta },
    });
  }
  assert.equal(thread.messageText(items[0]), "Hello");
  items = thread.applyThreadEvent(items, { type: "thread.item.done", item: assistant("m1", "Hello there") });
  assert.equal(items.length, 1);
  assert.equal(thread.messageText(items[0]), "Hello there");
  same(thread.applyThreadEvent(items, { type: "thread.item.removed", item_id: "m1" }), []);
});

test("workflow tasks are added and updated in place; unknown events leave the list as is", () => {
  const workflow = { type: "workflow", id: "w1", thread_id: "t1", created_at: at, workflow: { type: "custom", tasks: [] } };
  let items = thread.applyThreadEvent([], { type: "thread.item.added", item: workflow });
  items = thread.applyThreadEvent(items, {
    type: "thread.item.updated",
    item_id: "w1",
    update: { type: "workflow.task.added", task_index: 0, task: { type: "custom", title: "query", status_indicator: "loading" } },
  });
  items = thread.applyThreadEvent(items, {
    type: "thread.item.updated",
    item_id: "w1",
    update: { type: "workflow.task.updated", task_index: 0, task: { type: "custom", title: "query", status_indicator: "complete" } },
  });
  assert.equal(items[0].workflow.tasks.length, 1);
  assert.equal(items[0].workflow.tasks[0].status_indicator, "complete");
  assert.equal(thread.applyThreadEvent(items, { type: "progress_update", text: "x" }), items);
});

test("mergeItems replaces known ids, appends new ones, and keeps identity when nothing changed", () => {
  const items = [user("u1", "hi"), assistant("m1", "a")];
  assert.equal(thread.mergeItems(items, [assistant("m1", "a")]), items);
  const merged = thread.mergeItems(items, [assistant("m1", "b"), assistant("m2", "c")]);
  same(merged.map((i) => i.id), ["u1", "m1", "m2"]);
  assert.equal(thread.messageText(merged[1]), "b");
});

/** A server that answers each streaming request with the next scripted list of events. */
function fakeServer(scripts, json = {}) {
  const requests = [];
  return {
    requests,
    transport: {
      async *stream(request, signal) {
        requests.push(request);
        const script = scripts.shift() ?? [];
        for (const event of script) {
          if (signal.aborted) return;
          if (event === "fail") throw new ChatRequestError(401, "");
          if (event === "pause") {
            await new Promise((resolve) => setTimeout(resolve, 20));
            continue;
          }
          yield event;
        }
      },
      async send(request) {
        requests.push(request);
        return json[request.type] ?? { data: [], has_more: false };
      },
    },
  };
}

function hooks(overrides = {}) {
  const log = [];
  return {
    log,
    hooks: {
      runClientTool: async (name, args) => {
        log.push(["tool", name, args]);
        return { ok: true, rendered: name };
      },
      onTurnStart: () => log.push(["start"]),
      onTurnEnd: () => log.push(["end"]),
      onTurnError: () => log.push(["error"]),
      onThreadChange: (id) => log.push(["thread", id]),
      ...overrides,
    },
  };
}

test("QC timing separates server round trips, browser tools and the whole turn without logging the question", async () => {
  let now = 0;
  const timings = [];
  const transport = {
    async *stream(request) {
      if (request.type === "threads.create") {
        now += 10;
        yield { type: "thread.created", thread: { id: "t1", created_at: at } };
        now += 20;
        yield { type: "thread.item.done", item: { type: "client_tool_call", id: "c1", thread_id: "t1", created_at: at,
          status: "pending", call_id: "call", name: "inspect_canvas", arguments: {} } };
      } else {
        now += 50;
        yield { type: "thread.item.done", item: assistant("a1", "Done") };
      }
    },
    async send() { return {}; },
  };
  const session = new ChatSession(transport, hooks({
    now: () => now, measureTurn: model => model === "qc_showcase", onTiming: event => timings.push(event),
    runClientTool: async () => { now += 40; return { ok: true }; },
  }).hooks);
  await session.send("PRIVATE QUESTION", { model: "qc_showcase" });
  same(timings.map(t => [t.phase, t.duration_ms]), [["server_request", 30], ["browser_tool", 40], ["server_request", 50], ["turn", 120]]);
  assert.equal(timings[0].first_event_ms, 10);
  assert.equal(timings[2].first_text_ms, 50);
  assert.equal(timings[3].server_requests, 2);
  assert.equal(timings[3].browser_tools, 1);
  assert.equal(new Set(timings.map(t => t.run_id)).size, 1);
  assert.equal(timings[3].status, "ok");
  assert.ok(!JSON.stringify(timings).includes("PRIVATE QUESTION"));
  timings.length = 0;
  await session.send("Other assistant", { model: "po_adherence" });
  assert.equal(timings.length, 0);
});

test("QC timing captures failures while unavailable monitoring never breaks chat", async () => {
  const events = [];
  const server = fakeServer([["fail"]]);
  const session = new ChatSession(server.transport, hooks({ measureTurn: () => true, onTiming: e => events.push(e) }).hooks);
  await session.send("Test", { model: "qc_showcase" });
  assert.equal(events.at(-1).status, "error");
  const healthy = fakeServer([[{ type: "thread.item.done", item: assistant("a", "Done") }]]);
  const second = new ChatSession(healthy.transport, hooks({ measureTurn: () => true, onTiming: () => { throw new Error("offline"); } }).hooks);
  await second.send("Test", { model: "qc_showcase" });
  assert.equal(second.getSnapshot().error, null);
});

test("the first message creates a thread and later ones are added to it, with the assistant as model", async () => {
  const server = fakeServer([
    [
      { type: "thread.created", thread: { id: "t1", created_at: at } },
      { type: "thread.item.done", item: user("u1", "hi") },
      { type: "thread.item.done", item: assistant("m1", "hello") },
    ],
    [{ type: "thread.item.done", item: user("u2", "more") }],
  ]);
  const { hooks: h, log } = hooks();
  const session = new ChatSession(server.transport, h);
  await session.send("  hi  ", { model: "po_adherence" });
  await session.send("more");
  assert.equal(server.requests[0].type, "threads.create");
  assert.equal(server.requests[0].params.input.content[0].text, "hi");
  assert.equal(server.requests[0].params.input.inference_options.model, "po_adherence");
  assert.equal(server.requests[1].type, "threads.add_user_message");
  assert.equal(server.requests[1].params.thread_id, "t1");
  const snap = session.getSnapshot();
  assert.equal(snap.threadId, "t1");
  assert.equal(snap.streaming, false);
  assert.equal(snap.pendingText, null);
  same(snap.items.map((i) => i.id), ["u1", "m1", "u2"]);
  same(log.filter(([k]) => k !== "thread"), [["start"], ["end"], ["start"], ["end"]]);
  same(log.find(([k]) => k === "thread"), ["thread", "t1"]);
});

test("selected reference context waits for a user send and is captured separately from their question", async () => {
  const selected = load("../lib/chat-context.ts", { react: {}, "./canvas-workspace": {}, "./route-path": {} });
  const server = fakeServer([["pause"], [], [], []]);
  const { hooks: h } = hooks({ quotedContext: selected.quotedChatContext });
  const session = new ChatSession(server.transport, h);
  const reference = { id: "QC-001", domain: "qc_showcase", title: "Assay below specification", subtitle: "QC-001 · Rieti", source: { dataset: "exceptions", filters: [{ column: "Exception ID", value: "QC-001" }] }, data: { Actual: 96.1 } };
  selected.setChatContext(reference);
  assert.equal(server.requests.length, 0);
  const first = session.send("Why is this urgent?", { model: "qc_showcase" });
  const followup = session.send("What remains uncertain?", { model: "qc_showcase" });
  selected.setChatContext({ ...reference, id: "QC-002", title: "EM excursion", subtitle: "QC-002 · Pisa" });
  await Promise.all([first, followup]);
  for (const request of server.requests) assert.match(request.params.input.quoted_text, /QC-001/);
  assert.equal(server.requests[0].params.input.content[0].text, "Why is this urgent?");
  assert.equal(server.requests[1].params.input.content[0].text, "What remains uncertain?");
  await session.send("Other application question", { model: "po_adherence" });
  assert.equal(server.requests[2].params.input.quoted_text, null);
  selected.setChatContext(null);
  await session.send("Unscoped question", { model: "qc_showcase" });
  assert.equal(server.requests[3].params.input.quoted_text, null);
});

test("text and delegated voice sends include the live canvas even with an older case reference attached", async () => {
  let active = { canvasId: "first", domain: "qc_showcase", inspect: () => ({ title: "First", selectedId: "widget-1" }) };
  const selected = load("../lib/chat-context.ts", { react: {},
    "./canvas-workspace": { getCanvasWorkspace: path => path === "/qc/spaces" ? active : null },
    "./route-path": { appRoute: path => path.replace(/\/$/, "") },
  }, { window: { location: { pathname: "/qc/spaces/" } } });
  selected.setChatContext({ id: "QC-001", domain: "qc_showcase", title: "Assay", subtitle: "Exception card", source: { dataset: "exceptions" } });
  const server = fakeServer([[], [], []]);
  const session = new ChatSession(server.transport, hooks({ quotedContext: selected.quotedChatContext }).hooks);
  await session.send("Plot this canvas", { model: "qc_showcase" });
  assert.match(server.requests[0].params.input.quoted_text, /"canvasId":"first"/);
  assert.match(server.requests[0].params.input.quoted_text, /QC-001|Assay/);
  active = { ...active, canvasId: "second" };
  await session.send("Add a bar chart", { model: "qc_showcase" });
  assert.match(server.requests[1].params.input.quoted_text, /"canvasId":"second"/);
  assert.doesNotMatch(server.requests[1].params.input.quoted_text, /"canvasId":"first"/);
  await session.send("Other domain", { model: "po_adherence" });
  assert.equal(server.requests[2].params.input.quoted_text, null);
});

test("a turn that ends on a pending client tool runs it and posts the result back", async () => {
  const tool = { type: "client_tool_call", id: "c1", thread_id: "t1", created_at: at, status: "pending", call_id: "x", name: "update_canvas", arguments: { title: "T" } };
  const server = fakeServer([
    [{ type: "thread.created", thread: { id: "t1", created_at: at } }, { type: "thread.item.done", item: tool }],
    [{ type: "thread.item.done", item: assistant("m1", "Canvas is open.") }],
  ]);
  const { hooks: h, log } = hooks();
  const session = new ChatSession(server.transport, h);
  await session.send("plot it");
  same(log.find(([k]) => k === "tool"), ["tool", "update_canvas", { title: "T" }]);
  assert.equal(server.requests[1].type, "threads.add_client_tool_output");
  same(server.requests[1].params, { thread_id: "t1", result: { ok: true, rendered: "update_canvas" } });
  // One turn, bracketed once, so voice waits for the whole chain.
  same(log.filter(([k]) => k === "start" || k === "end"), [["start"], ["end"]]);
  assert.equal(session.getSnapshot().streaming, false);
});

test("retry drops what followed the last user message and asks the server to rerun it", async () => {
  const server = fakeServer([
    [
      { type: "thread.created", thread: { id: "t1", created_at: at } },
      { type: "thread.item.done", item: user("u1", "q") },
      { type: "thread.item.done", item: assistant("m1", "old") },
    ],
    [{ type: "thread.item.done", item: assistant("m2", "new") }],
  ]);
  const session = new ChatSession(server.transport, hooks().hooks);
  await session.send("q");
  await session.retry();
  same(server.requests[1], { type: "threads.retry_after_item", params: { thread_id: "t1", item_id: "u1" } });
  same(session.getSnapshot().items.map((i) => i.id), ["u1", "m2"]);
});

test("stop ends the turn, sends queued messages in order, and skips the tool follow-up", async () => {
  const tool = { type: "client_tool_call", id: "c1", thread_id: "t1", created_at: at, status: "pending", call_id: "x", name: "slow", arguments: {} };
  const server = fakeServer([
    [{ type: "thread.created", thread: { id: "t1", created_at: at } }, "pause", "pause", { type: "thread.item.done", item: tool }],
    [{ type: "thread.item.done", item: user("u2", "second") }],
  ]);
  const { hooks: h, log } = hooks();
  const session = new ChatSession(server.transport, h);
  const first = session.send("first");
  const second = session.send("second");
  await new Promise((resolve) => setTimeout(resolve, 5));
  session.stop();
  await first;
  await second;
  assert.equal(log.some(([k]) => k === "tool"), false);
  same(server.requests.map((r) => r.type), ["threads.create", "threads.add_user_message"]);
  assert.equal(session.getSnapshot().streaming, false);
});

test("an error frame shows its message; a failed request reports an expired session", async () => {
  const server = fakeServer([
    [
      { type: "thread.created", thread: { id: "t1", created_at: at } },
      { type: "thread.item.done", item: user("u1", "q") },
      { type: "error", message: "Upstream timed out", allow_retry: true },
    ],
    ["fail"],
  ]);
  const { hooks: h, log } = hooks();
  const session = new ChatSession(server.transport, h);
  await session.send("q");
  same(session.getSnapshot().error, { message: "Upstream timed out", canRetry: true });
  await session.send("again");
  assert.match(session.getSnapshot().error.message, /session has expired/);
  assert.ok(log.some(([k]) => k === "error"));
});

test("opening a thread shows its items oldest first, and a stale stream can't land on it", async () => {
  const server = fakeServer(
    [[{ type: "thread.created", thread: { id: "t1", created_at: at } }, "pause", { type: "thread.item.done", item: assistant("late", "stale") }]],
    { "items.list": { data: [assistant("b2", "second"), user("b1", "first")], has_more: false } },
  );
  const session = new ChatSession(server.transport, hooks().hooks);
  const running = session.send("q");
  await new Promise((resolve) => setTimeout(resolve, 5));
  await session.openThread("t2", "Other");
  await running;
  const snap = session.getSnapshot();
  assert.equal(snap.threadId, "t2");
  assert.equal(snap.title, "Other");
  same(snap.items.map((i) => i.id), ["b1", "b2"]);
});

test("history rename and delete update the list; deleting the open thread starts a new one", async () => {
  const server = fakeServer([], {
    "threads.list": { data: [{ id: "t1", title: "A", created_at: at }, { id: "t2", title: "B", created_at: at }], has_more: false },
    "items.list": { data: [], has_more: false },
  });
  const session = new ChatSession(server.transport, hooks().hooks);
  await session.loadHistory();
  await session.openThread("t1");
  await session.renameThread("t1", " Renamed ");
  assert.equal(session.getSnapshot().title, "Renamed");
  await session.deleteThread("t1");
  const snap = session.getSnapshot();
  same(snap.threads.map((t) => t.id), ["t2"]);
  assert.equal(snap.threadId, null);
  same(
    server.requests.filter((r) => r.type.startsWith("threads.")).map((r) => r.type),
    ["threads.list", "threads.update", "threads.delete"],
  );
});

test("feedback is shown at once and rolled back when the server refuses it", async () => {
  const server = fakeServer([[{ type: "thread.created", thread: { id: "t1", created_at: at } }]]);
  server.transport.send = async (request) => {
    server.requests.push(request);
    throw new Error("refused");
  };
  const session = new ChatSession(server.transport, hooks().hooks);
  await session.send("q");
  await session.rate("m1", "positive");
  assert.equal(session.getSnapshot().feedback.m1, undefined);
});
