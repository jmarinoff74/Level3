import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
import React from "react";
import * as jsxRuntime from "react/jsx-runtime";
import { renderToStaticMarkup } from "react-dom/server";

// Exercise the actual widget functions, isolating only their data hooks and
// unrelated chart-library imports. Extraction uses the TS AST, not copied UI.
const source = readFileSync(new URL("../components/sandbox/WidgetRenderer.tsx", import.meta.url), "utf8");
const ast = ts.createSourceFile("widgets.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const names = ["BridgeCardBody", "BridgeRefreshNotice", "BridgeFetchError", "PartialNoteBadge"];
const functions = ast.statements.filter((node) => ts.isFunctionDeclaration(node) && names.includes(node.name?.text));
assert.equal(functions.length, names.length);
const { outputText } = ts.transpileModule(
  functions.map((node) => node.getText(ast)).join("\n") + "\nexport { BridgeCardBody };",
  { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX } },
);

function render(result) {
  const module = { exports: {} };
  vm.runInNewContext(outputText, {
    module, exports: module.exports, Error,
    require(name) { assert.equal(name, "react/jsx-runtime"); return jsxRuntime; },
    useSandbox: () => ({ filters: {} }),
    activeCustomEquals: () => [],
    useBridgePackFetch: () => ({ mutate: async () => undefined, ...result }),
    useBridgeFetch: () => ({}),
    VALUE_ALIAS: "value",
    Loading: () => "Loading",
    NotFound: () => "No data",
  });
  return renderToStaticMarkup(React.createElement(module.exports.BridgeCardBody, {
    widget: { kind: "bridgeCard", pack: "ud_avg_days_late_card", table: "events" }, filters: {},
  }));
}

test("same-key background refresh retains the loaded card with a notice", () => {
  const html = render({ data: { rows: [{ value: 6.47 }] }, isLoading: true, isValidating: true });
  assert.match(html, /6\.47/);
  assert.match(html, /Refreshing… showing last loaded data/);
  assert.doesNotMatch(html, /QUERY FAILED/);
});

test("refresh failure preserves loaded data and offers retry", () => {
  const html = render({ data: { rows: [{ value: 6.47 }] }, error: new Error("timeout"), isValidating: false });
  assert.match(html, /6\.47/);
  assert.match(html, /showing last loaded data for these filters/);
  assert.match(html, /Retry refresh/);
});

test("initial failure offers query retry without inventing a value", () => {
  const html = render({ error: new Error("request timed out"), isValidating: false });
  assert.match(html, /request timed out/);
  assert.match(html, /Retry query/);
  assert.doesNotMatch(html, /hero-num/);
});
