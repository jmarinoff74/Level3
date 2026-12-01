import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { webcrypto } from "node:crypto";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";

const module = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../lib/canvas-workspace.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, { module, exports: module.exports, crypto: webcrypto });
const { canvasWidgets, editCanvasWidgets, canvasWriter, registerCanvasWorkspace, getCanvasWorkspace } = module.exports;
const chart = { kind: "dataChart", domain: "qc_showcase", title: "Assay", query: { dataset: "observations", filters: [{ column: "Exception ID", value: "QC-001" }] }, x: "Period", y: "Actual", values: ["Actual", "Lower Limit", "Upper Limit"] };
const json = v => JSON.parse(JSON.stringify(v));

test("agent markdown note alias does not reject a batch of query-backed plots", async () => {
  let saved;
  const original = [];
  const writer = canvasWriter({ canvasId: "one", domain: "qc_showcase", active: () => true, applied() {},
    read: async () => ({ id: "one", sections: original }), save: async sections => { saved = sections; return { id: "one", sections }; } });
  const result = await writer([
    { action: "add", section: { kind: "markdown", text: "October is partial. Investigate the signals." } },
    { action: "add", section: { ...chart, chartType: "heatmap" } },
    { action: "add", section: chart },
  ]);
  assert.equal(result.sections.length, 3);
  assert.equal(saved[0].kind, "note");
  assert.equal(saved[0].markdown, "October is partial. Investigate the signals.");
  assert.equal("text" in saved[0], false);
  assert.deepEqual(json(saved[2].query), chart.query);
  assert.deepEqual(original, []);
  assert.throws(() => editCanvasWidgets("other", [], [{ action: "add", section: { kind: "markdown", text: "Note" } }], "po_adherence", () => "id"), /query-backed/);
});

test("targeted widget changes retain identities, query bindings, neighbours and saved layout", () => {
  const original = canvasWidgets("one", [chart, { ...chart, title: "Other evidence", workspace: { x: 0, y: 12, w: 6, h: 6 } }]);
  const first = original[0].workspace.id;
  const edited = editCanvasWidgets("one", original, [{ action: "update", id: first, section: { title: "Renamed", chartType: "column" }, layout: { w: 4, h: 5, x: 8, y: 2 } }], "qc_showcase", () => "new");
  assert.deepEqual(json(edited[1]), json(original[1]));
  assert.deepEqual(json(edited[0].query), json(chart.query));
  assert.deepEqual(json(edited[0].values), chart.values);
  assert.equal(edited[0].workspace.id, first);
  assert.deepEqual(json(canvasWidgets("one", json(edited))), json(edited));
  const added = editCanvasWidgets("one", edited, [{ action: "add", section: { ...chart, workspace: { id: first } } }], "qc_showcase", () => "new");
  assert.equal(added[2].workspace.id, "new");
  const removed = editCanvasWidgets("one", added, [{ action: "remove", id: first }], "qc_showcase", () => "unused");
  assert.deepEqual(json(removed), json(added.slice(1)));
  assert.equal(original[0].title, "Assay");
});

test("invalid edits fail atomically and cross-domain/static bindings are rejected", () => {
  const original = canvasWidgets("one", [chart]);
  for (const operation of [
    { action: "remove", id: "stale" },
    { action: "add", section: { ...chart, domain: "po_adherence" } },
    { action: "add", section: { kind: "staticSnapshot", rows: [] } },
    { action: "add", section: { ...chart, rows: [] } },
    { action: "add", section: { kind: "note" } },
    { action: "add", section: { kind: "markdown", text: 42 } },
    { action: "add", section: { kind: "markdown", text: "Note", rows: [] } },
  ]) assert.throws(() => editCanvasWidgets("one", original, [{ action: "remove", id: original[0].workspace.id }, operation], "qc_showcase", () => "new"));
  assert.equal(original.length, 1);
  const last = editCanvasWidgets("one", original, [{ action: "remove", id: original[0].workspace.id }], "qc_showcase", () => "new");
  assert.equal(last.length, 0);
});

test("manual and agent writes are serialized, failures recover, and leaving prevents queued writes", async () => {
  let current = { id: "one", sections: [] }, active = true, inFlight = 0, maxInFlight = 0;
  const applied = [];
  const write = canvasWriter({ canvasId: "one", domain: "qc_showcase", active: () => active,
    read: async () => { inFlight++; maxInFlight = Math.max(maxInFlight, inFlight); return json(current); },
    save: async sections => { current = { ...current, sections: json(sections) }; inFlight--; return current; },
    applied: saved => applied.push(saved.sections.length),
  });
  await Promise.all([write([{ action: "add", section: chart }]), write([{ action: "add", section: chart }])]);
  assert.equal(maxInFlight, 1); assert.deepEqual(applied, [1, 2]);
  assert.equal(new Set(current.sections.map(s => s.workspace.id)).size, 2);
  await assert.rejects(write([{ action: "remove", id: "stale" }]));
  await write([{ action: "update", id: current.sections[0].workspace.id, section: { title: "Recovered" } }]);
  assert.equal(current.sections[0].title, "Recovered");
  active = false;
  await assert.rejects(write([{ action: "add", section: chart }]), /no longer active/);
  assert.equal(current.sections.length, 2);
});

test("playground context is route scoped and unregistering an old page preserves the new one", () => {
  const one = { route: "/qc/spaces", canvasId: "one" }, two = { ...one, canvasId: "two" };
  const leaveOne = registerCanvasWorkspace(one), leaveTwo = registerCanvasWorkspace(two);
  leaveOne();
  assert.equal(getCanvasWorkspace("/qc/spaces/"), two);
  for (const route of ["/", "/spaces", "/adherence", "/qc/exception"]) assert.equal(getCanvasWorkspace(route), null);
  leaveTwo(); assert.equal(getCanvasWorkspace("/qc/spaces"), null);
});

test("the browser agent tool inspects and deletes only a widget in its explicitly active playground", async () => {
  const toolModule = { exports: {} };
  const source = ts.transpileModule(readFileSync(new URL("../lib/agent-tools.ts", import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  vm.runInNewContext(source, { module: toolModule, exports: toolModule.exports, require: id => {
    if (id === "./canvas-workspace") return module.exports;
    if (id === "./chat-context") return { getChatContext: () => null };
    if (id === "./activity-store") return { pushClientActivity() {} };
    if (id === "@/lib/route-path") return { appRoute: path => path.replace(/\/$/, "") };
    return {};
  } });
  const { executeTool } = toolModule.exports;
  let sections = canvasWidgets("one", [chart, { ...chart, title: "Keep this" }]);
  const first = sections[0].workspace.id;
  const leave = registerCanvasWorkspace({ route: "/qc/spaces", domain: "qc_showcase", canvasId: "one",
    inspect: () => ({ title: "Test canvas", widgets: sections, selectedId: first }),
    edit: async edits => { sections = editCanvasWidgets("one", sections, edits, "qc_showcase", () => "new"); return { id: "one", sections }; },
  });
  const context = { currentPath: "/qc/spaces", router: {} };
  const inspected = JSON.parse((await executeTool("inspect_canvas", {}, context)).output);
  assert.equal(inspected.canvas.editable, true);
  assert.equal(inspected.canvas.selectedId, first);
  const deleted = await executeTool("edit_canvas_widgets", { canvas_id: "one", operations: [{ action: "remove", id: first }] }, context);
  assert.equal(deleted.ok, true); assert.equal(sections.length, 1); assert.equal(sections[0].title, "Keep this");
  for (const [path, id] of [["/qc/spaces", "other"], ["/spaces", "one"], ["/adherence", "one"], ["/", "one"]]) {
    const result = await executeTool("edit_canvas_widgets", { canvas_id: id, operations: [{ action: "remove", id: sections[0].workspace.id }] }, { ...context, currentPath: path });
    assert.equal(result.ok, false); assert.equal(sections.length, 1);
  }
  // A user navigates to another canvas while the model prepares its edit.
  const leaveOther = registerCanvasWorkspace({ route: "/qc/spaces", domain: "qc_showcase", canvasId: "other",
    inspect: () => ({ title: "Another canvas", widgets: [], selectedId: null }),
    edit: async () => { throw new Error("Must never write to the replacement canvas"); },
  });
  const stale = await executeTool("edit_canvas_widgets", { canvas_id: "one", operations: [{ action: "add", section: chart }] }, context);
  assert.equal(stale.ok, false);
  const failure = JSON.parse(stale.output);
  assert.equal(failure.reason, "canvas_changed");
  assert.equal(failure.canvasId, "one");
  assert.equal(failure.activeCanvasId, "other");
  assert.equal(failure.openUrl, "/qc/spaces?canvas=one");
  assert.equal(sections.length, 1);
  leaveOther();
  leave();
});
