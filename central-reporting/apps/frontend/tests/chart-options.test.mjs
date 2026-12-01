import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const module = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../lib/chart-renderer-options.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, { module, exports: module.exports });
const { cloneChartOptions, chartOptionsKey, themedTooltipOptions } = module.exports;

test("outside chart tooltips stay opaque above page content in either theme", () => {
  const formatter = () => "VEDOLIZUMAB · urgent: 3 materials";
  for (const palette of [
    { surface: "#ffffff", text: "#161310", lineHi: "#aaa" },
    { surface: "#2c2c33", text: "#e9e6dd", lineHi: "#555" },
  ]) {
    const input = { formatter, shared: false, style: { fontSize: "14px" } };
    const tooltip = themedTooltipOptions(input, palette);
    assert.equal(tooltip.backgroundColor, palette.surface);
    assert.equal(tooltip.style.color, palette.text);
    assert.ok(tooltip.style.zIndex > 10, "outside tooltip must clear the page's z-10 stacking context");
    assert.ok(tooltip.style.zIndex < 30, "tooltip must remain below the assistant and dialogs");
    assert.equal(tooltip.borderWidth, 1);
    assert.equal(tooltip.formatter, formatter);
    assert.equal(tooltip.shared, false);
    assert.equal(tooltip.style.fontSize, "14px");
    assert.deepEqual(input.style, { fontSize: "14px" });
  }
});

test("chart theming clones nested options without discarding hover callbacks", () => {
  const formatter = () => "Brand A / Site B";
  const options = { tooltip: { formatter }, series: [{ data: [1, 2] }] };
  const clone = cloneChartOptions(options);
  assert.equal(clone.tooltip.formatter, formatter);
  assert.equal(clone.tooltip.formatter(), "Brand A / Site B");
  clone.series[0].data.push(3);
  assert.equal(options.series[0].data.length, 2);
  assert.equal(chartOptionsKey(options), chartOptionsKey(cloneChartOptions(options)));
  assert.notEqual(chartOptionsKey(options), chartOptionsKey({ ...options, tooltip: { formatter: () => "Other site" } }));
});

test("data table is a scrollable panel with a persistent keyboard-accessible return action", () => {
  const component = readFileSync(new URL("../components/GenericChart.tsx", import.meta.url), "utf8");
  const css = readFileSync(new URL("../components/GenericChart.module.css", import.meta.url), "utf8");
  assert.match(component, /afterViewData/);
  assert.match(component, /afterHideData/);
  assert.match(component, /chart\.exporting as DataExporting \| undefined\)\?\.hideData\(\)/);
  assert.match(component, /Back to chart/);
  assert.match(component, /table\.tabIndex = 0/);
  assert.match(component, /backButtonRef\.current\?\.focus\(\)/);
  assert.match(css, /highcharts-data-table\)\s*\{[^}]*overflow: auto/s);
  assert.match(css, /inset: 38px 0 0/);
});
