import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

function load(file, imports, globals = {}) {
  const module = { exports: {} };
  const source = readFileSync(new URL(file, import.meta.url), "utf8");
  vm.runInNewContext(ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText, {
    module, exports: module.exports,
    require: (id) => {
      assert.ok(id in imports, `Unexpected import ${id}`);
      return imports[id];
    },
    process: { env: { NEXT_PUBLIC_BASE_PATH: "/pic-central-reporting" } },
    ...globals,
  });
  return module.exports;
}

const apps = [
  { id: "metriqhub", home: "/" },
  { id: "po_adherence", home: "/adherence" },
  { id: "gsq_leadership", home: "/leadership" },
  { id: "gsq_quality", home: "/quality" },
];

function entry(activeApp) {
  let mounted = false;
  let effects = [];
  const navigations = [];
  const DashboardClient = () => null;
  const { default: Page } = load("../app/page.tsx", {
    "react": { useState: () => [mounted, (value) => { mounted = value; }], useEffect: (effect) => effects.push(effect) },
    "react/jsx-runtime": { jsx: (type, props) => ({ type, props }), jsxs: (type, props) => ({ type, props }) },
    "next/navigation": { useRouter: () => ({ replace: (path) => navigations.push(path) }) },
    "@/lib/app-state": { useActiveApp: () => activeApp, useApps: () => apps },
    "@/components/DashboardClient": { DashboardClient },
  }, { window: { location: { search: "?source=email", hash: "#report" } } });
  return { DashboardClient, navigations, render: () => Page(), mount: () => {
    const pending = effects;
    effects = [];
    pending.forEach((effect) => effect());
  } };
}

test("entry never mounts warehouse charts before restoring the remembered app", () => {
  const page = entry("po_adherence");
  assert.notEqual(page.render().type, page.DashboardClient);
  page.mount();
  assert.notEqual(page.render().type, page.DashboardClient);
  assert.deepEqual(page.navigations, ["/adherence?source=email#report"]);
});

test("entry opens every remembered app's own overview", () => {
  for (const app of apps.slice(1)) {
    const page = entry(app.id);
    page.render();
    page.mount();
    assert.deepEqual(page.navigations, [`${app.home}?source=email#report`]);
  }
});

test("MetriqHub still opens its warehouse after entry initialization", () => {
  const page = entry("metriqhub");
  assert.notEqual(page.render().type, page.DashboardClient);
  page.mount();
  assert.equal(page.render().type, page.DashboardClient);
  assert.deepEqual(page.navigations, []);
});

const routePath = load("../lib/route-path.ts", {});
const state = load("../lib/app-state.ts", {
  "react": {}, "./use-reporting-api": {}, "./assistant-state": {},
  "./dashboard-ownership": {}, "./route-path": routePath,
});

test("entry URLs leave the remembered app intact; explicit app routes own their content", () => {
  for (const path of ["/", "/index.html", "/pic-central-reporting/index.html", "/pic-central-reporting/"]) {
    assert.equal(state.appIdForPath(path), undefined, path);
  }
  assert.equal(state.appIdForPath("/pic-central-reporting/adherence/index.html"), "po_adherence");
  assert.equal(state.appIdForPath("/adherence/"), "po_adherence");
  assert.equal(state.appIdForPath("/leadership"), "gsq_leadership");
  assert.equal(state.appIdForPath("/quality"), "gsq_quality");
  assert.equal(state.appIdForPath("/adherence-other"), undefined);
  assert.equal(state.appIdForPath("/spaces"), undefined);
});
