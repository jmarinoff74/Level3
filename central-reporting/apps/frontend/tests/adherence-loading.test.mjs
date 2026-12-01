import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
import React from "react";
import * as jsxRuntime from "react/jsx-runtime";
import { renderToStaticMarkup } from "react-dom/server";

const source = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
const ast = ts.createSourceFile("overview.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const panel = ast.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === "ChartPanel");
const { outputText } = ts.transpileModule(panel.getText(ast) + "\nexport { ChartPanel };", {
  compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
});

function render(request, options = null) {
  const module = { exports: {} };
  vm.runInNewContext(outputText, {
    module, exports: module.exports,
    require: () => jsxRuntime,
    GenericChart: () => "Chart present",
    Loader2: () => "Spinner",
    useEffect: () => undefined,
    summarizeChartOptions: () => ({ series: [], truncated: false }),
    setAdherenceChart: () => undefined,
    removeAdherenceChart: () => undefined,
  });
  return renderToStaticMarkup(React.createElement(module.exports.ChartPanel, {
    title: "By plant", kicker: "Plant", options,
    request: { isLoading: false, mutate: async () => undefined, ...request },
  }));
}

test("changing filters shows a spinner rather than claiming there is no data", () => {
  const html = render({ isLoading: true });
  assert.match(html, /aria-label="Loading chart"/);
  assert.doesNotMatch(html, /No matching data/);
});

test("failed chart requests show an inline retry instead of empty data", () => {
  const html = render({ error: new Error("timeout") });
  assert.match(html, /Could not load this chart/);
  assert.match(html, /Retry chart/);
  assert.doesNotMatch(html, /No matching data/);
});

test("successful empty results are distinguished from loading and errors", () => {
  assert.match(render({}), /No matching data for the selected filters/);
});

test("same-filter refresh preserves an already loaded chart", () => {
  assert.match(render({ isLoading: true, error: new Error("timeout") }, {}), /Chart present/);
});

test("pack cold-fill retries are bounded and do not retry auth or validation errors", () => {
  const hooks = readFileSync(new URL("../lib/use-reporting-api.ts", import.meta.url), "utf8");
  const hooksAst = ts.createSourceFile("hooks.ts", hooks, ts.ScriptTarget.Latest, true);
  const hook = hooksAst.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === "useBridgePackFetch");
  const compiled = ts.transpileModule(hook.getText(hooksAst), {
    compilerOptions: { module: ts.ModuleKind.CommonJS },
  }).outputText;
  const context = {
    exports: {}, BRIDGE_SWR: {},
    useSWR: (_key, _fetch, options) => options,
  };
  vm.runInNewContext(compiled, context);
  const options = context.exports.useBridgePackFetch("md_primary_on_time_by_plant");
  assert.equal(options.errorRetryCount, 2);
  assert.equal(options.errorRetryInterval, 5000);
  assert.equal(options.shouldRetryOnError(new Error("/dashboards/pack-fetch returned 504")), true);
  for (const status of [400, 401, 403, 422, 500]) {
    assert.equal(options.shouldRetryOnError(new Error(`returned ${status}`)), false);
  }
});
