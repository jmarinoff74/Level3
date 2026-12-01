import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";

const module = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../lib/canvas-workspace.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, { module, exports: module.exports });
const { canvasWidgets, editCanvasWidgets, canvasWriter } = module.exports;
const chart = (title, workspace) => ({ kind: "dataChart", domain: "qc_showcase", title,
  query: { dataset: "observations", filters: [{ column: "Exception ID", op: "eq", value: "QC-001" }] },
  ...(workspace ? { workspace } : {}) });
const plain = value => JSON.parse(JSON.stringify(value));

test("initial population packs charts side by side and puts a full-width note directly below", () => {
  const widgets = canvasWidgets("one", [chart("Line"), chart("Bar"), { kind: "note", markdown: "Context" }]);
  assert.deepEqual(plain(widgets.map(w => w.workspace)), [
    { id: "one:0", x: 0, y: 0, w: 6, h: 6 },
    { id: "one:1", x: 6, y: 0, w: 6, h: 6 },
    { id: "one:2", x: 0, y: 6, w: 12, h: 3 },
  ]);
});

test("auto-arrange closes vertical and horizontal gaps while preserving sizes, IDs and data", () => {
  const original = [chart("Line", { id: "line", x: 1, y: 4, w: 5, h: 6 }),
    chart("Bar", { id: "bar", x: 6, y: 4, w: 6, h: 6 }),
    { kind: "note", markdown: "Keep my note", workspace: { id: "note", x: 0, y: 25, w: 12, h: 3 } }];
  const arranged = editCanvasWidgets("one", original, [{ action: "arrange" }], "qc_showcase", () => "unused");
  assert.deepEqual(plain(arranged.map(w => w.workspace)), [
    { id: "line", x: 0, y: 0, w: 5, h: 6 },
    { id: "bar", x: 5, y: 0, w: 6, h: 6 },
    { id: "note", x: 0, y: 6, w: 12, h: 3 },
  ]);
  for (let i = 0; i < original.length; i++) {
    assert.equal(arranged[i].query, original[i].query);
    assert.equal(arranged[i].markdown, original[i].markdown);
    assert.equal(arranged[i].title, original[i].title);
  }
  assert.equal(original[2].workspace.y, 25);
  assert.deepEqual(plain(canvasWidgets("one", arranged)), plain(arranged));
  assert.deepEqual(plain(editCanvasWidgets("one", arranged, [{ action: "arrange" }], "qc_showcase", () => "unused")), plain(arranged));
});

test("adding without a position fills the first available slot without moving existing widgets", () => {
  const existing = chart("Manually positioned", { id: "manual", x: 6, y: 0, w: 6, h: 6 });
  const added = editCanvasWidgets("one", [existing], [{ action: "add", section: chart("New") }], "qc_showcase", () => "new");
  assert.deepEqual(plain(added[0]), plain(existing));
  assert.deepEqual(plain(added[1].workspace), { id: "new", x: 0, y: 0, w: 6, h: 6 });
  const left = chart("Left", { id: "left", x: 0, y: 0, w: 6, h: 6 });
  const right = editCanvasWidgets("one", [left], [{ action: "add", section: chart("Right") }], "qc_showcase", () => "right");
  assert.deepEqual(plain(right[1].workspace), { id: "right", x: 6, y: 0, w: 6, h: 6 });
});

test("manual saved positions and explicit new positions remain authoritative until auto-arrange", () => {
  const existing = chart("Manual", { id: "manual", x: 6, y: 20, w: 6, h: 6 });
  assert.deepEqual(plain(canvasWidgets("one", [existing])[0]), plain(existing));
  const added = editCanvasWidgets("one", [existing], [{ action: "add", section: chart("New"), layout: { x: 2, y: 8 } }], "qc_showcase", () => "new");
  assert.equal(added[1].workspace.x, 2);
  assert.equal(added[1].workspace.y, 8);
});

test("auto-arrange uses the serialized writer and saves all widgets together in one request", async () => {
  let current = { id: "one", sections: [chart("Line", { id: "line", x: 6, y: 20, w: 6, h: 6 })] };
  let saves = 0;
  const write = canvasWriter({ canvasId: "one", domain: "qc_showcase", active: () => true,
    read: async () => current, save: async sections => { saves++; current = { ...current, sections }; return current; }, applied() {} });
  await write([{ action: "arrange" }]);
  assert.equal(saves, 1);
  assert.equal(current.sections[0].workspace.x, 0);
  assert.equal(current.sections[0].workspace.y, 0);
});

test("mixed-size canvases compact deterministically without overlap or dropping widgets", () => {
  for (let seed = 0; seed < 40; seed++) {
    const original = Array.from({ length: 36 }, (_, i) => chart(`Chart ${i}`, {
      id: `widget-${i}`, x: 0, y: i * 20, w: 3 + (i * 7 + seed) % 10, h: 3 + (i * 3 + seed) % 14,
    }));
    const arranged = editCanvasWidgets("one", original, [{ action: "arrange" }], "qc_showcase", () => "unused");
    assert.equal(arranged.length, original.length);
    assert.deepEqual(plain(editCanvasWidgets("one", arranged, [{ action: "arrange" }], "qc_showcase", () => "unused")), plain(arranged));
    for (let i = 0; i < arranged.length; i++) for (let j = i + 1; j < arranged.length; j++) {
      const a = arranged[i].workspace, b = arranged[j].workspace;
      assert.ok(!(a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y));
    }
  }
});
