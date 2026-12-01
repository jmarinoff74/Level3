import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";
import React from "react";
import * as jsxRuntime from "react/jsx-runtime";
import { renderToStaticMarkup } from "react-dom/server";
import { Layers3 } from "lucide-react";
import * as icons from "lucide-react";

function load(path, imports = {}, globals = {}) {
  const module = { exports: {} };
  const { outputText } = ts.transpileModule(readFileSync(new URL(path, import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  });
  vm.runInNewContext(outputText, { module, exports: module.exports, require: id => {
    assert.ok(id in imports, `Unexpected import ${id}`); return imports[id];
  }, ...globals });
  return module.exports;
}
const model = load("../components/qc/qc-model.ts", {}, { process: { env: {} } });
const explorations = load("../components/qc/qc-explorations.ts", { "./qc-model": model });
const qcContexts = load("../components/qc/qc-chat-context.ts", { "./qc-model": model });
const canvasResult = load("../components/qc/qc-canvas-result.ts");
test("fresh QC spaces are named atomically from a plot without overwriting chosen titles", () => {
  const { qcSpaceUpdate } = load("../components/qc/qc-spaces.ts", { "@/lib/api": {}, "./qc-model": model, "./qc-explorations": explorations });
  const sections = [{ kind: "note", markdown: "Context" }, { kind: "dataChart", title: "On-time testing by site", query: { dataset: "quality_monthly" } }];
  for (const title of ["QC · New exploration", "QC · Untitled canvas"]) {
    const update = qcSpaceUpdate(title, sections);
    assert.equal(update.title, "QC · On-time testing by site");
    assert.equal(update.sections, sections);
  }
  assert.equal("title" in qcSpaceUpdate("QC · My investigation", sections), false);
  assert.equal("title" in qcSpaceUpdate("QC · New exploration", [sections[0]]), false);
  assert.equal("title" in qcSpaceUpdate("Other workspace", sections), false);
});
test("QC preserves explicit saved chart colors in both themes", () => {
  for (const theme of ["light", "dark"]) {
    const node = { type: "Chart", options: { series: [{ type: "column", name: "Tests", color: "#2563EB", custom: { userColor: true }, data: [105] }] } };
    const rendered = model.qcCanvasPresentation(node, theme);
    assert.equal(rendered.options.series[0].color, "#2563EB");
    assert.deepEqual(rendered.options.series[0].data, [105]);
  }
});
test("QC filters and drilldown links preserve the exact case", () => {
  assert.equal(model.caseHref("decision", "case /1"), "/qc/decision?id=case%20%2F1");
  const rows = [{ Site: "Rieti", Severity: "High" }, { Site: "Pisa", Severity: "Critical" }, { Site: "Rieti", Severity: "Critical" }];
  assert.deepEqual(JSON.parse(JSON.stringify(model.scopedCases(rows, "Rieti"))), [rows[2], rows[0]]);
  assert.equal(rows[0].Severity, "High");
});
test("QC Spaces save queries and reject canvases from other apps", () => {
  const { isQcCanvas, upgradeQcSections } = load("../components/qc/qc-spaces.ts", { "@/lib/api": {}, "./qc-model": model, "./qc-explorations": explorations });
  const sections = model.qcSections("QC-001");
  assert.ok(isQcCanvas(sections));
  assert.ok(!isQcCanvas([{ domain: "gsq_quality", kind: "dataChart" }]));
  assert.ok(!isQcCanvas([{ kind: "note" }]));
  assert.ok(isQcCanvas([], "QC · Untitled canvas"));
  assert.ok(isQcCanvas([{ kind: "note", markdown: "Context" }], "QC · Notes"));
  assert.ok(!isQcCanvas([{ kind: "dataChart", domain: "gsq_quality" }], "QC · Other"));
  for (const section of sections) {
    assert.equal(section.query.filters[0].value, "QC-001");
    assert.equal(section.rows, undefined);
  }
  assert.equal(sections[0].y, "Actual");
  const older = { ...sections[0], values: undefined };
  const upgraded = upgradeQcSections([older, sections[1]]);
  assert.deepEqual([...upgraded[0].values], ["Actual", "Lower Limit", "Upper Limit"]);
  assert.equal(upgraded[0].query, older.query);
  assert.equal(upgraded[1], sections[1]);
  const other = { ...older, domain: "other" };
  assert.equal(upgradeQcSections([other])[0], other);
});

test("Space rename changes only the title and delete remains scoped to private QC entries", async () => {
  const calls = [];
  const actions = load("../components/qc/qc-spaces.ts", { "@/lib/api": {
    updateSavedCanvas: async (id, patch) => { calls.push(["rename", id, patch]); return { id, ...patch }; },
    deleteSavedCanvas: async id => { calls.push(["delete", id]); return { ok: true }; },
  }, "./qc-model": model, "./qc-explorations": explorations });
  const space = { id: "private-qc", title: "QC · Untitled canvas" };
  await actions.renameQcSpace(space, "  Investigation workspace  ");
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), ["rename", space.id, { title: "QC · Investigation workspace" }]);
  await assert.rejects(actions.renameQcSpace(space, "   "));
  await assert.rejects(actions.renameQcSpace(space, "x".repeat(196)));
  const other = { id: "other", title: "Other workspace" };
  await assert.rejects(actions.renameQcSpace(other, "Rename"));
  await assert.rejects(actions.deleteQcSpace(other));
  assert.equal(calls.length, 1);
  await actions.deleteQcSpace(space);
  assert.deepEqual(calls[1], ["delete", space.id]);
});

test("QC chart presentation improves contrast without mutating its data or saved tree", () => {
  const chart = { type: "Card", children: [{ type: "Chart", options: { series: [{ type: "line", color: "#7af3d0", data: [100.2, 96.1] }] } }] };
  const result = model.qcCanvasPresentation(chart);
  assert.equal(chart.children[0].options.series[0].color, "#7af3d0");
  assert.equal(result.children[0].options.series[0].color, "#497d9c");
  assert.deepEqual(result.children[0].options.series[0].data, chart.children[0].options.series[0].data);
});

test("QC charts keep data and status meaning while providing readable light and dark palettes", () => {
  const original = { type: "Card", children: [{ type: "Chart", options: { series: [
    { type: "line", name: "Actual", data: [96.1, 99] },
    { type: "line", name: "Lower Limit", data: [98, 98] },
    { type: "column", name: "Completed", data: [20] },
    { type: "column", name: "On hold", data: [4] },
  ] } }] };
  const luminance = hex => {
    const rgb = hex.match(/[a-f0-9]{2}/gi).map(n => parseInt(n, 16) / 255).map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
    return rgb[0] * .2126 + rgb[1] * .7152 + rgb[2] * .0722;
  };
  for (const [theme, surface] of [["light", "#ffffff"], ["dark", "#000000"]]) {
    const series = model.qcCanvasPresentation(original, theme).children[0].options.series;
    for (let i = 0; i < series.length; i++) {
      assert.deepEqual(series[i].data, original.children[0].options.series[i].data);
      const a = luminance(series[i].color), b = luminance(surface);
      assert.ok((Math.max(a, b) + .05) / (Math.min(a, b) + .05) >= 3, `${theme}: ${series[i].color}`);
    }
    assert.equal(series[1].dashStyle, "Dash");
    assert.equal(series[1].marker.enabled, false);
    assert.equal(series[2].color, theme === "dark" ? "#acddac" : "#29836c");
    assert.equal(series[3].color, theme === "dark" ? "#f78c85" : "#ba3148");
  }
  assert.equal(original.children[0].options.series[0].color, undefined);
});

test("QC's header control switches the shared theme in both directions with an accessible action", () => {
  for (const theme of ["light", "dark"]) {
    const changes = [];
    const { QcThemeToggle } = load("../components/qc/QcThemeToggle.tsx", {
      "react/jsx-runtime": jsxRuntime,
      "lucide-react": icons,
      "@/lib/theme-state": { useTheme: () => [theme, value => changes.push(value)] },
      "./qc-model": model, "./QcWorkspace.module.css": { default: {} },
    });
    const button = QcThemeToggle();
    const next = theme === "dark" ? "light" : "dark";
    assert.equal(button.props["aria-label"], `Switch to ${next} mode`);
    button.props.onClick();
    assert.deepEqual(changes, [next]);
    const markup = renderToStaticMarkup(button);
    if (theme === "dark") assert.match(markup, /sun.svg.*width="24" height="24"/);
  }
});

test("the chat offers the saved QC result and never another domain's canvas", () => {
  const helpers = load("../components/qc/qc-spaces.ts", { "@/lib/api": {}, "./qc-model": model, "./qc-explorations": explorations });
  for (const [sections, visible] of [[model.qcSections("QC-001"), true], [[{ kind: "dataChart", domain: "gsq_quality" }], false]]) {
    const { QcChatResult } = load("../components/qc/QcChatResult.tsx", {
      "react/jsx-runtime": jsxRuntime,
      "next/link": { default: props => React.createElement("a", props) },
      "lucide-react": { Layers3 },
      "swr": { default: () => ({ data: { id: "qc/saved", title: "QC · Assay", thread_id: "qc-thread", sections } }) },
      "@/lib/api": {},
      "@/lib/studio-state": { useStudio: () => ({ canvasId: "qc/saved", rev: 1 }) },
      "@/lib/use-canvas-workspace": { useCanvasWorkspace: () => null },
      "./qc-spaces": helpers,
      "./qc-model": model, "./qc-canvas-result": canvasResult,
    });
    const html = renderToStaticMarkup(React.createElement(QcChatResult, { streaming: true, threadId: "qc-thread" }));
    assert.equal(html.includes("Open in Canvas"), visible);
    if (visible) assert.match(html, /href="\/qc\/spaces\?canvas=qc%2Fsaved"/);
    assert.equal(renderToStaticMarkup(React.createElement(QcChatResult, { streaming: false, threadId: "other-thread" })), "");
  }
});

test("a QC canvas opened from Spaces offers an Open in Canvas link without thread provenance", () => {
  const { QcChatResult } = load("../components/qc/QcChatResult.tsx", {
    "react/jsx-runtime": jsxRuntime,
    "next/link": { default: props => React.createElement("a", props) },
    "lucide-react": { Layers3 },
    "swr": { default: () => ({ data: { id: "existing-qc", title: "QC · Assay evidence", thread_id: null, sections: model.qcSections("QC-001") } }) },
    "@/lib/api": {},
    "@/lib/studio-state": { useStudio: () => ({ canvasId: "existing-qc", rev: 1 }) },
    "@/lib/use-canvas-workspace": { useCanvasWorkspace: () => ({ canvasId: "existing-qc", domain: "qc_showcase" }) },
    "./qc-spaces": { isQcCanvas: () => true },
    "./qc-model": model, "./qc-canvas-result": canvasResult,
  });
  const html = renderToStaticMarkup(React.createElement(QcChatResult, { streaming: false, threadId: "current-conversation" }));
  assert.match(html, /Open in Canvas/);
  assert.match(html, /href="\/qc\/spaces\?canvas=existing-qc"/);
});

test("failed edits link to the inspected target instead of the canvas opened later", () => {
  const edit = { type: "client_tool_call", thread_id: "t", name: "edit_canvas_widgets", status: "completed",
    arguments: { canvas_id: "original" }, output: { ok: false, reason: "canvas_changed", canvasId: "original", activeCanvasId: "other" } };
  assert.deepEqual(JSON.parse(JSON.stringify(canvasResult.qcCanvasAction([edit], "t"))), { canvasId: "original", needsOpen: true });
  assert.equal(canvasResult.qcCanvasAction([edit], "another-thread"), null);
  assert.equal(canvasResult.qcCanvasAction([{ ...edit, status: "pending" }], "t"), null);
  const legacy = { ...edit, output: { ok: false, error: "Open the requested Spaces playground before editing its widgets." } };
  assert.equal(canvasResult.qcCanvasAction([legacy], "t").canvasId, "original");
  const saved = { ...edit, name: "update_canvas", output: JSON.stringify({ ok: true, canvasId: "new" }) };
  assert.equal(canvasResult.qcCanvasAction([edit, saved], "t").canvasId, "new");
  const { QcChatResult } = load("../components/qc/QcChatResult.tsx", {
    "react/jsx-runtime": jsxRuntime, "next/link": { default: props => React.createElement("a", props) }, "lucide-react": { Layers3 },
    "swr": { default: () => ({ data: { id: "original", title: "QC · Original", thread_id: null, sections: [] } }) },
    "@/lib/api": {}, "@/lib/studio-state": { useStudio: () => ({ canvasId: "other", rev: 1 }) },
    "@/lib/use-canvas-workspace": { useCanvasWorkspace: () => ({ canvasId: "other", domain: "qc_showcase" }) },
    "./qc-spaces": { isQcCanvas: () => true }, "./qc-model": model, "./qc-canvas-result": canvasResult,
  });
  const html = renderToStaticMarkup(React.createElement(QcChatResult, { streaming: false, threadId: "t", items: [edit] }));
  assert.match(html, /href="\/qc\/spaces\?canvas=original"/);
  assert.match(html, /requested change was not applied/);
});

test("network starters save replayable queries for heatmaps and grouped charts", () => {
  assert.equal(explorations.QC_EXPLORATIONS.length, 5);
  assert.ok(explorations.QC_EXPLORATIONS.every(e => e.sections[0].markdown?.includes("Synthetic")));
  const charts = explorations.QC_EXPLORATIONS.flatMap(e => e.sections).filter(s => s.kind === "dataChart");
  assert.ok(charts.some(c => c.chartType === "heatmap" && c.value));
  assert.ok(charts.some(c => c.stacking === "normal" && c.series));
  for (const chart of charts) {
    assert.equal(chart.domain, "qc_showcase");
    assert.ok(chart.query.dataset);
    assert.equal(chart.rows, undefined);
  }
  const heatmap = { type: "Chart", options: { series: [{ type: "heatmap", data: [[0, 0, 0]] }], colorAxis: { min: 0, max: 100 } } };
  const themed = model.qcCanvasPresentation(heatmap);
  assert.equal(themed.options.series[0].color, undefined);
  assert.deepEqual(themed.options.colorAxis, heatmap.options.colorAxis);
  const statuses = model.qcCanvasPresentation({ type: "Chart", options: { series: [
    { type: "column", name: "Completed", data: [4] }, { type: "column", name: "On hold", data: [2] },
  ] } });
  assert.equal(statuses.options.series[0].color, "#29836c");
  assert.equal(statuses.options.series[1].color, "#ba3148");
});

test("Spaces separates charts, supporting tables and notes without dropping source values", () => {
  const chart = { type: "Card", children: [{ type: "Title", value: "Lab workload" }, { type: "Chart", options: { series: [{ data: [0, 4, null] }] } }] };
  const table = { type: "Card", children: [{ type: "Table", columns: [], rows: [{ n: 4 }] }] };
  const note = { type: "Markdown", value: "Synthetic data. October is partial." };
  const tiles = model.qcCanvasTiles({ type: "Card", children: [note, { type: "Row", children: [chart, table] }] });
  assert.equal(tiles.length, 3);
  assert.equal(model.qcTileTitle(tiles[1]), "Lab workload");
  assert.equal(model.qcHasNode(tiles[1], "Chart"), true);
  assert.equal(model.qcHasNode(tiles[2], "Table"), true);
  assert.equal(model.qcHasNode(tiles[0], "Markdown"), true);
  assert.deepEqual(tiles[1].children[1].options.series[0].data, [0, 4, null]);
  assert.equal(model.signalValue({ Element: "Assay result", "Current Value": 96.1 }), "96.1 %");
});

test("exception drilldown shows source-backed investigation tabs and keeps charts in Spaces", () => {
  const requests = [];
  const row = { "Exception ID": "QC-001", Site: "Rieti", "Lot Number": "RIE-26-0417", Title: "Assay below specification", Kind: "Exception", Severity: "Critical", Actual: 96.1, "Lower Limit": 98, "Upper Limit": 102, Unit: "%", "Shortfall Days": 7, "Days of Cover": 12, "Days to Release": 19, Owner: "Elena Rossi" };
  const frame = {
    QcFrame: ({ children }) => React.createElement("main", null, children),
    QcBreadcrumb: () => null, QcState: () => null, QcIcon: () => null,
    AskQc: ({ label = "Ask AI" }) => React.createElement("button", null, label),
    QcTag: ({ value }) => React.createElement("span", null, value),
  };
  const { QcDetail } = load("../components/qc/QcDetail.tsx", {
    "react/jsx-runtime": jsxRuntime, react: React, "lucide-react": icons,
    "next/link": { default: ({ children, ...props }) => React.createElement("a", props, children) },
    "next/navigation": { useRouter: () => ({ push() {} }), useSearchParams: () => new URLSearchParams("id=QC-001") },
    "@/lib/use-reporting-api": { useDomainQuery: (domain, query) => {
      requests.push({ domain, query });
      return { data: { rows: query.dataset === "exceptions" ? [row] : query.dataset === "signals" ? [{ "Element": "Assay result", "Current Value": 96.1, "Source Record": "OOS-2026-0417" }] : [] } };
    } },
    "./qc-spaces": {}, "./QcFrame": frame, "./qc-model": model, "./qc-chat-context": qcContexts, "./QcWorkspace.module.css": { default: {} },
    "./QcReleaseDetail": { QcReleaseDetail: () => React.createElement("p", null, "live batch") },
  });
  const html = renderToStaticMarkup(React.createElement(QcDetail));
  assert.match(html, /role="tablist"/);
  assert.match(html, /Source evidence/);
  assert.match(html, /Decision context/);
  assert.match(html, /Inspect source record OOS-2026-0417/);
  assert.match(html, /Open in Spaces/);
  assert.doesNotMatch(html, /highcharts|How the signal developed/);
  assert.ok(requests.every(r => r.domain === "qc_showcase" && r.query.filters[0].value === "QC-001"));
  assert.ok(requests.every(r => r.query.dataset !== "observations"));
});
