import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const module = { exports: {} };
const source = readFileSync(new URL("../lib/adherence-context.ts", import.meta.url), "utf8");
vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText,
  { module, exports: module.exports, Date });
const ctx = module.exports;
const plain = (value) => JSON.parse(JSON.stringify(value));

test("cards and charts publish, replace by key, and unpublish on unmount", () => {
  ctx.setAdherenceView("PRED Signals", { stage: "FG" });
  ctx.setAdherenceCard({ label: "Urgent markets", value: "64", hint: "old" });
  ctx.setAdherenceCard({ label: "Urgent markets", value: "38", hint: "68 FG material numbers" });
  ctx.setAdherenceChart({ kicker: "k", title: "Materials by brand and status", status: "loading", series: [], truncated: false });
  let state = plain(ctx.getAdherenceContext());
  assert.equal(state.route, "/adherence");
  assert.equal(state.view, "PRED Signals");
  assert.deepEqual(state.cards, [{ label: "Urgent markets", value: "38", hint: "68 FG material numbers" }]);
  assert.equal(state.charts.length, 1);
  ctx.removeAdherenceChart("Materials by brand and status");
  ctx.removeAdherenceCard("Urgent markets");
  state = plain(ctx.getAdherenceContext());
  assert.deepEqual([state.cards, state.charts], [[], []]);
});

test("chart summaries keep categories, heatmap cells and status groups", () => {
  const column = ctx.summarizeChartOptions({ xAxis: { categories: ["A", "B"] },
    series: [{ type: "column", name: "On time %", data: [{ y: 91.5 }, 80] }] });
  assert.deepEqual(plain(column), { truncated: false,
    series: [{ name: "On time %", points: [{ category: "A", value: 91.5 }, { category: "B", value: 80 }] }] });
  const heat = ctx.summarizeChartOptions({ xAxis: { categories: ["LISDEXAMFETAMINE"] }, yAxis: { categories: ["urgent", "priority"] },
    series: [{ type: "heatmap", name: "Materials", data: [{ x: 0, y: 0, value: 14 }, { x: 0, y: 1, value: 57 }] }] });
  assert.deepEqual(plain(heat.series[0].points), [
    { category: "LISDEXAMFETAMINE", group: "urgent", value: 14 },
    { category: "LISDEXAMFETAMINE", group: "priority", value: 57 }]);
});

test("long trends keep the latest months and flag truncation", () => {
  const months = Array.from({ length: 50 }, (_, i) => `m${i}`);
  const out = ctx.summarizeChartOptions({ xAxis: { categories: months }, series: [{ type: "line", name: "X", data: months.map((_, i) => i) }] });
  assert.equal(out.truncated, true);
  assert.equal(out.series[0].points.length, 40);
  assert.equal(out.series[0].points.at(-1).category, "m49");
});

test("inspect_workspace returns the adherence snapshot on /adherence", () => {
  const tools = readFileSync(new URL("../lib/agent-tools.ts", import.meta.url), "utf8");
  // The route comes from the tool context: window.location carries the deployed base path.
  assert.match(tools, /handler: async \(\{ includeScreenshot \}, ctx\) =>/);
  assert.match(tools, /else if \(isAdherenceRoute\(ctx\)\) \{\s+result\.adherenceContext = getAdherenceContext\(\);/);
  assert.match(tools, /else if \(isAdherenceRoute\(ctx\)\) \{\s+extra\.adherenceContext = getAdherenceContext\(\);/);
  assert.match(tools, /path === "\/adherence" \|\| path\.startsWith\("\/adherence\/"\)/);
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  assert.match(page, /setAdherenceCard\(\{ label, value, hint \}\)/);
  assert.match(page, /setAdherenceChart\(\{ kicker, title, caption, status, \.\.\.summary \}\)/);
});
