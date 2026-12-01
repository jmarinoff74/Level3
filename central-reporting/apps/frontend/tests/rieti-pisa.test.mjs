import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

function load(path, modules = {}) {
  const module = { exports: {} };
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  vm.runInNewContext(output, { module, exports: module.exports, require: (name) => modules[name] ?? {}, Intl, Date });
  return module.exports;
}

const spc = load("../lib/rieti-pisa/control-chart.ts");
const config = load("../lib/rieti-pisa/control-chart-config.ts", { "./control-chart": spc });
const table = load("../lib/rieti-pisa/process-table.ts");
const plain = (value) => JSON.parse(JSON.stringify(value));

const PARAMETER = { key: "x", label: "Weight", unit: "kg", decimals: 2 };
const steady = (length, base = 10) => Array.from({ length }, (_, index) => base + (index % 2 === 0 ? 0 : 1));

function dataset(values, stageStarts = [0], label = PARAMETER.label) {
  return {
    product: "pptg",
    parameters: [{ ...PARAMETER, label }],
    stages: stageStarts.map((startIndex, index) => ({ label: `S${index + 1}`, startIndex })),
    lots: values.map((value, index) => ({ lotId: `L-${index + 1}`, values: { x: value } })),
    isSample: true,
  };
}

test("limits come from the average moving range, as in takOS", () => {
  const [stats] = spc.stageStatistics(steady(10), [{ label: "A", start: 0, end: 10 }]);
  assert.equal(stats.mean, 10.5);
  assert.ok(Math.abs(stats.ucl - (10.5 + 3 / spc.D2)) < 1e-9);
  assert.ok(Math.abs(stats.movingRangeUcl - spc.D4) < 1e-9);
});

test("Tests 1-3 flag the same lots as the takOS util", () => {
  const beyond = [...steady(20), 30];
  assert.ok(spc.detectTests(beyond, spc.stageStatistics(beyond, [{ label: "A", start: 0, end: 21 }])).at(-1).includes(1));

  const run = [...steady(10, 0), 1.2, 1.4, 1.2, 1.4, 1.2, 1.4, 1.2, 1.4, 1.2];
  const runFlags = spc.detectTests(run, spc.stageStatistics(run, [{ label: "A", start: 0, end: run.length }]));
  assert.equal(runFlags.findIndex((tests) => tests.includes(2)), 17);

  const trend = [...steady(10), 9, 9.2, 9.4, 9.6, 9.8, 10];
  const trendFlags = spc.detectTests(trend, spc.stageStatistics(trend, [{ label: "A", start: 0, end: trend.length }]));
  assert.ok(trendFlags[15].includes(3));
});

test("a stage without consecutive lots gets no limits, so nothing is flagged", () => {
  const gapped = [4, null, 6];
  const stats = spc.stageStatistics(gapped, [{ label: "A", start: 0, end: 3 }]);
  assert.ok(Number.isNaN(stats[0].ucl));
  assert.deepEqual(plain(spc.detectTests(gapped, stats)), [[], [], []]);
});

test("insights name the latest measured lot and the lots not assessed", () => {
  const texts = spc.buildInsights(spc.analyzeParameter(dataset([...steady(12), null]), PARAMETER, false)).map((i) => i.text);
  assert.deepEqual(plain(texts), [
    "The latest measured lot, L-12 (11.00 kg), is in control.",
    "Every assessed lot is within the control limits and no run rule is broken. 1 lot has no value and was not assessed.",
  ]);
});

test("the I chart marks flagged lots, draws stage dividers and escapes source strings", () => {
  const values = [...steady(10), ...steady(9, 20), 40];
  const analysis = spc.analyzeParameter(dataset(values, [0, 10], "<img src=x>"), { ...PARAMETER, label: "<img src=x>" }, true);
  const options = config.buildIndividualsChartConfig(analysis);
  const [points] = options.series;
  assert.equal(points.data.at(-1).marker.symbol, "square");
  assert.equal(points.data[0].marker.symbol, "circle");
  assert.equal(points.name, "&lt;img src=x&gt;");
  assert.deepEqual(plain(options.xAxis.plotLines.map((line) => line.label?.text)).slice(0, 2), ["1", "2"]);
  assert.equal(options.xAxis.plotBands, undefined);
  assert.deepEqual(plain(config.highlightBand(3)), {
    id: config.HIGHLIGHT_BAND_ID,
    from: 2.5,
    to: 3.5,
    color: "color-mix(in srgb, var(--qc-link) 16%, transparent)",
  });
  assert.equal(config.POINT_COLOR, "var(--qc-link)");
});

test("lots in a stage without limits are not assessed, and say so", () => {
  // Stage 2 is one lot long, so it has no moving range and no limits.
  const analysis = spc.analyzeParameter(dataset([...steady(12), 30], [0, 12]), PARAMETER, true);
  const last = analysis.points.at(-1);
  assert.equal(last.assessed, false);
  assert.deepEqual(plain(last.tests), []);
  const texts = spc.buildInsights(analysis).map((i) => i.text);
  assert.equal(texts[0], "The latest lot, L-13 (30.00 kg), was not assessed because its stage has no control limits.");
  assert.match(texts[1], /1 lot was not assessed because its stage has no control limits\.$/);
  const status = config.buildIndividualsChartConfig(analysis).series[0].data.at(-1).custom.status;
  assert.equal(status, "Not assessed: no control limits for this stage");
});

test("tests read as one phrase everywhere, and ties and equal spreads are not ranked", () => {
  assert.equal(spc.describeTests([1]), "Test 1");
  assert.equal(spc.describeTests([1, 2]), "Tests 1 and 2");
  assert.equal(spc.describeTests([1, 2, 3]), "Tests 1, 2 and 3");
  const values = [...steady(10), 30, ...steady(10, 20), 40];
  const texts = spc.buildInsights(spc.analyzeParameter(dataset(values, [0, 11]), PARAMETER, true)).map((i) => i.text);
  assert.ok(texts.some((text) => /most of them in stage 1 \(S1\) and stage 2 \(S2\) \(\d+ each\)/.test(text)), texts.join(" | "));
  const same = spc.buildInsights(spc.analyzeParameter(dataset([...steady(10), ...steady(10, 20)], [0, 10]), PARAMETER, true));
  assert.ok(same.some((insight) => insight.text === "Variation is about the same in every stage."));
});

test("the Data tab formats Rome time, searches every term and pages like takOS", () => {
  assert.equal(table.formatTimestamp("2026-02-12T09:06:00Z"), "12-02-2026 10:06");
  assert.equal(table.formatCell(null), "—");
  assert.equal(table.formatCell(12.5, "number"), "12.5");
  const columns = [{ key: "rec_id", kind: "text", unit: null }, { key: "Step4_EtOHAdded_kg", kind: "number", unit: "kg" }];
  const rows = [{ rec_id: "PG-0001", Step4_EtOHAdded_kg: 65.8 }, { rec_id: "PG-0002", Step4_EtOHAdded_kg: 12 }];
  const index = table.buildSearchIndex(columns, rows);
  assert.deepEqual(plain(table.filterRows(rows, index, "pg-0001 65.8")), [rows[0]]);
  assert.equal(table.columnHeader(columns[1]), "Step4_EtOHAdded_kg (kg)");
  assert.equal(table.rangeLabel(1, 60), "26–50 of 60 lots");
  assert.equal(table.pageCount(0, 25), 1);
});

test("the app owns /rieti-pisa and the chat reads the page snapshot", () => {
  const appState = readFileSync(new URL("../lib/app-state.ts", import.meta.url), "utf8");
  assert.match(appState, /\["\/rieti-pisa", "rieti_pisa"\]/);
  assert.match(appState, /id: "rieti_pisa", label: "Data Office Rieti\/Pisa"/);
  const tools = readFileSync(new URL("../lib/agent-tools.ts", import.meta.url), "utf8");
  assert.match(tools, /else if \(isRietiPisaRoute\(ctx\)\) \{\s+result\.rietiPisaContext = getRietiPisaContext\(\);/);
  assert.match(tools, /else if \(isRietiPisaRoute\(ctx\)\) \{\s+extra\.rietiPisaContext = getRietiPisaContext\(\);/);
  const panel = readFileSync(new URL("../components/rieti-pisa/ControlChartsPanel.tsx", import.meta.url), "utf8");
  assert.match(panel, /setRietiPisaCharts\(\{/);
  assert.match(panel, /dataset: "control_chart_points"/);
});
