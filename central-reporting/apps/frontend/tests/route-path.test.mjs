import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const module = { exports: {} };
const source = readFileSync(new URL("../lib/route-path.ts", import.meta.url), "utf8");
vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText,
  { module, exports: module.exports, process: { env: {} } });
const { appRoute } = module.exports;

test("deployed paths under the base path resolve to the app route", () => {
  assert.equal(appRoute("/pic-central-reporting/adherence/", "/pic-central-reporting"), "/adherence");
  assert.equal(appRoute("/pic-central-reporting/", "/pic-central-reporting/"), "/");
  assert.equal(appRoute("/pic-central-reporting", "/pic-central-reporting"), "/");
  assert.equal(appRoute("/pic-central-reporting/spaces/abc", "/pic-central-reporting"), "/spaces/abc");
});

test("local paths and router paths pass through without a base path", () => {
  assert.equal(appRoute("/adherence/", ""), "/adherence");
  assert.equal(appRoute("/adherence", ""), "/adherence");
  assert.equal(appRoute("/", ""), "/");
  assert.equal(appRoute("", ""), "/");
});

test("static index documents resolve to the same routes as clean URLs", () => {
  assert.equal(appRoute("/pic-central-reporting/index.html", "/pic-central-reporting"), "/");
  assert.equal(appRoute("/pic-central-reporting/adherence/index.html", "/pic-central-reporting"), "/adherence");
  assert.equal(appRoute("/index.html", ""), "/");
});

test("a route that only shares the base path's prefix is left alone", () => {
  assert.equal(appRoute("/pic-central-reporting-old/adherence", "/pic-central-reporting"), "/pic-central-reporting-old/adherence");
});
