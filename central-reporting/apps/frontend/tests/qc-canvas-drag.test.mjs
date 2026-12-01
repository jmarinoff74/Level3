import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";

function load(file, imports) {
  const module = { exports: {} };
  const source = ts.transpileModule(readFileSync(new URL(file, import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  vm.runInNewContext(source, { module, exports: module.exports, require: id => {
    assert.ok(id in imports, `Unexpected import ${id}`); return imports[id];
  } });
  return module.exports;
}
const workspace = load("../lib/canvas-workspace.ts", {});
const chart = (id, pos) => ({ kind: "dataChart", domain: "qc_showcase", title: id,
  query: { dataset: "lab_tests" }, workspace: { id, ...pos } });
const children = node => !node || typeof node !== "object" ? []
  : [node, ...[node.props?.children].flat(Infinity).flatMap(children)];

test("dragging upward while the page scrolls reaches the row beside the line chart", () => {
  let top = -200, refs = 0;
  const edits = [];
  const grid = { clientWidth: 1188, getBoundingClientRect: () => ({ left: 0, top }) };
  const jsx = (type, props) => ({ type, props });
  const { QcCanvas } = load("../components/qc/QcCanvas.tsx", {
    react: { useRef: value => ({ current: refs++ === 0 ? grid : value }), useState: value => [value, () => {}], useEffect: () => {} },
    "react/jsx-runtime": { jsx, jsxs: jsx }, swr: {}, "lucide-react": {},
    "@/components/WidgetRenderer": {}, "@/lib/api": {},
    "@/lib/canvas-workspace": workspace, "@/lib/chat-bridge": {}, "@/lib/chat-context": {}, "@/lib/theme-state": {},
    "./qc-model": {}, "./qc-explorations": {}, "./qc-timings": {}, "./QcWorkspace.module.css": { default: {} },
  });
  const bar = chart("Bar", { x: 6, y: 12, w: 6, h: 6 });
  const tree = QcCanvas({ canvasId: "one", widgets: [bar], reportParams: {}, selectedId: null,
    onSelect() {}, onEdit: batch => edits.push(...batch), saving: false });
  const handle = children(tree).find(n => n.props?.["aria-label"] === "Move Bar");
  const header = children(tree).find(n => n.type === "header");
  const arrange = children(tree).find(n => n.type === "button" && [n.props.children].flat().includes("Auto-arrange"));
  assert.ok(arrange);
  assert.equal(arrange.props.disabled, false);
  const target = { setPointerCapture() {}, releasePointerCapture() {}, hasPointerCapture: () => true };
  handle.props.onPointerDown({ button: 0, clientX: 600, clientY: 600, pointerId: 1, currentTarget: target, preventDefault() {} });
  // Pointer moved 400px; scrolling upward moved the grid another 284px down.
  top += 284;
  header.props.onPointerUp({ clientX: 600, clientY: 200, pointerId: 1, currentTarget: target });
  assert.equal(edits[0].layout.y, 3);
  assert.equal(edits[0].layout.x, 6);
  arrange.props.onClick();
  assert.deepEqual(JSON.parse(JSON.stringify(edits[1])), { action: "arrange" });
});

test("dropping next to a chart keeps the requested slot and moves an intersecting note below", () => {
  const line = chart("Line", { x: 0, y: 3, w: 6, h: 6 });
  const note = { kind: "note", markdown: "Context", workspace: { id: "note", x: 0, y: 9, w: 12, h: 3 } };
  const bar = chart("Bar", { x: 6, y: 12, w: 6, h: 6 });
  const sections = workspace.editCanvasWidgets("one", [line, note, bar], [
    { action: "update", id: "Bar", layout: { x: 6, y: 4 } },
  ], "qc_showcase", () => "unused");
  assert.equal(sections.find(w => w.workspace.id === "Bar").workspace.y, 4);
  assert.equal(sections.find(w => w.workspace.id === "Line").workspace.y, 3);
  assert.equal(sections.find(w => w.workspace.id === "note").workspace.y, 10);
  assert.deepEqual(JSON.parse(JSON.stringify(workspace.canvasWidgets("one", sections))), JSON.parse(JSON.stringify(sections)));
});

test("a drop into the empty right column leaves every other widget unchanged", () => {
  const line = chart("Line", { x: 0, y: 3, w: 5, h: 6 });
  const note = { kind: "note", markdown: "Context", workspace: { id: "note", x: 0, y: 9, w: 12, h: 3 } };
  const bar = chart("Bar", { x: 6, y: 12, w: 6, h: 6 });
  const original = [line, note, bar];
  const preview = workspace.placeCanvasWidget(original, "Bar", { x: 6, y: 3 });
  const saved = workspace.editCanvasWidgets("one", original, [{ action: "update", id: "Bar", layout: { x: 6, y: 3 } }], "qc_showcase", () => "unused");
  const plain = value => JSON.parse(JSON.stringify(value));
  assert.deepEqual(plain(saved), plain(preview));
  assert.deepEqual(plain(saved.slice(0, 2)), plain(original.slice(0, 2)));
  assert.equal(original[2].workspace.y, 12);
});

test("resizing pushes only blockers past anchored widgets without changing queries", () => {
  const original = [chart("Top", { x: 0, y: 0, w: 6, h: 6 }),
    chart("Right", { x: 6, y: 0, w: 6, h: 6 }), chart("Lower", { x: 6, y: 6, w: 6, h: 6 })];
  const result = workspace.placeCanvasWidget(original, "Top", { w: 12 });
  assert.equal(result[0].workspace.y, 0);
  assert.equal(result[1].workspace.y, 12);
  assert.equal(result[2].workspace.y, 6);
  for (let i = 0; i < result.length; i++) assert.equal(result[i].query, original[i].query);
});

test("moving a note out of a drop slot never shoves the adjacent line chart", () => {
  const original = [
    { kind: "note", markdown: "Context", workspace: { id: "note", x: 0, y: 0, w: 12, h: 3 } },
    chart("Line", { x: 0, y: 3, w: 5, h: 6 }), chart("Bar", { x: 6, y: 12, w: 6, h: 6 }),
  ];
  const result = workspace.placeCanvasWidget(original, "Bar", { y: 2 });
  assert.equal(result[1].workspace.y, 3);
  assert.equal(result[0].workspace.y, 9);
  assert.equal(result[2].workspace.y, 2);
});
