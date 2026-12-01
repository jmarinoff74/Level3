import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
import React from "react";
import * as jsxRuntime from "react/jsx-runtime";
import { renderToStaticMarkup } from "react-dom/server";
import { ChevronDown, ChevronUp, LogOut, Moon, Plus, Search, Sun } from "lucide-react";

// Run the actual TypeScript store without a browser or network. No additional
// test runtime is needed; React hooks and API I/O are injected at the boundary.
function loadModule(path, imports = {}, globals = {}) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  });
  const module = { exports: {} };
  vm.runInNewContext(outputText, {
    ...globals,
    module, exports: module.exports,
    require(name) {
      assert.ok(name in imports, `Unexpected import: ${name}`);
      return imports[name];
    },
  });
  return module.exports;
}

const ownership = loadModule("../lib/dashboard-ownership.ts");
const { dashboardFilterContext } = loadModule("../lib/dashboard-filter-context.ts");

test("dependent filters key all active selections, dates and report family, not returned options", () => {
  const dashboard = {
    filters: { dateStart: "2026-01-01", dateEnd: "2026-03-31" }, daysLateBasis: "upd",
    customFilters: [
      { id: "cf_brand", value: "MARIBAVIR", options: ["MARIBAVIR"] },
      { id: "cf_stage", value: "S" }, { id: "cf_plant", value: "Bray" },
      { id: "cf_plant_id", value: "1501" }, { id: "cf_batch", value: "batch-1" },
      { id: "cf_status", value: "Complete" },
    ],
  };
  const widgets = [{ pack: "md_delivery_matrix" }];
  const context = dashboardFilterContext(dashboard, widgets);
  assert.equal(JSON.stringify(context), JSON.stringify({
    family: "md", basis: "upd", date_start: "2026-01-01", date_end: "2026-03-31",
    brand: "MARIBAVIR", stage: "S", plant_nm: "Bray", plant_id: "1501", batch: "batch-1", status: "Complete",
  }));
  dashboard.customFilters[0].options = ["OTHER"];
  assert.equal(JSON.stringify(dashboardFilterContext(dashboard, widgets)), JSON.stringify(context));
  assert.equal(dashboardFilterContext(dashboard, [{ pack: "ud_release_matrix" }]).family, "ud");
  dashboard.customFilters[0].value = undefined;
  assert.equal(dashboardFilterContext(dashboard, widgets).brand, undefined);
});

test("every app links its Dashboard home and the canonical Spaces route", () => {
  for (const [id, home] of [
    ["metriqhub", "/"],
    ["po_adherence", "/adherence"],
    ["gsq_leadership", "/leadership"],
    ["gsq_quality", "/quality"],
  ]) {
    const { DashboardHeader } = loadModule("../components/DashboardHeader.tsx", {
      "react/jsx-runtime": jsxRuntime,
      "lucide-react": { LogOut, Moon, Search, Sun },
      "next/link": { default: (props) => React.createElement("a", props) },
      "next/navigation": { usePathname: () => home },
      "./Logo": { Logo: () => null },
      "./StatusPill": { StatusPill: () => null },
      "./UtcClock": { UtcClock: () => null },
      "@/lib/app-state": { useActiveApp: () => id, useApps: () => [{ id, home, label: id }] },
      "@/lib/auth": { useAuth: () => ({ signOut: () => undefined }) },
      "@/lib/theme-state": { useTheme: () => ["light", () => undefined] },
    });
    const html = renderToStaticMarkup(React.createElement(DashboardHeader, {
      identity: null, isFetching: false, refreshSec: 60,
    }));
    assert.ok(html.includes(`href="${home}" class="text-[var(--bone)]">Dashboard</a>`), id);
    assert.match(html, /href="\/spaces"[^>]*>Spaces<\/a>/);
    assert.doesNotMatch(html, /Snapshot/);
  }
});

test("legacy Dashboard redirects to Spaces with saved-report query and hash intact", () => {
  for (const [search, hash] of [["", ""], ["?open=report%2F42&mode=view", "#details"]]) {
    const replacements = [];
    const { default: Page } = loadModule("../app/dashboard/page.tsx", {
      "react/jsx-runtime": jsxRuntime,
      react: { useEffect: (effect) => effect() },
      "next/link": { default: (props) => React.createElement("a", props) },
      "next/navigation": { useRouter: () => ({ replace: (path) => replacements.push(path) }) },
    }, { window: { location: { search, hash } } });
    const html = renderToStaticMarkup(React.createElement(Page));
    assert.deepEqual(replacements, [`/spaces${search}${hash}`]);
    assert.match(html, /href="\/spaces"/);
  }
});

test("Spaces mounts the existing saved-report editor", () => {
  const { default: Page } = loadModule("../app/spaces/page.tsx", {
    "react/jsx-runtime": jsxRuntime,
    react: { Suspense: React.Suspense },
    "../sandbox/SandboxClient": { SandboxClient: () => React.createElement("div", null, "Saved report editor") },
  });
  assert.match(renderToStaticMarkup(React.createElement(Page)), /Saved report editor/);
});

test("agent tools recognize Spaces and retain legacy editor aliases", () => {
  const source = readFileSync(new URL("../lib/agent-tools.ts", import.meta.url), "utf8");
  const predicate = source.match(/function isSandboxRoute\([\s\S]*?\n\}/)?.[0];
  assert.ok(predicate);
  const { outputText } = ts.transpileModule(predicate, {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  });
  const { appRoute } = loadModule("../lib/route-path.ts");
  const context = { routePath: (ctx) => appRoute(ctx.currentPath, "/pic-central-reporting") };
  vm.runInNewContext(outputText, context);
  for (const path of ["/spaces", "/spaces/", "/dashboard", "/sandbox", "/pic-central-reporting/spaces/"]) {
    assert.equal(context.isSandboxRoute({ currentPath: path }), true, path);
  }
  for (const path of ["/", "/adherence", "/spaces-other"]) {
    assert.equal(context.isSandboxRoute({ currentPath: path }), false, path);
  }
});

function store(saved = []) {
  return loadModule("../lib/sandbox-store.ts", {
    react: {},
    "./dashboard-ownership": ownership,
    "./dashboard-dates": loadModule("../lib/dashboard-dates.ts"),
    "./dashboard-pages": {},
    "./api": {
      fetchSavedDashboards: async () => saved,
      openSavedDashboard: async () => undefined,
      updateSavedDashboard: async () => undefined,
      createSavedDashboard: async () => undefined,
      deleteSavedDashboard: async () => undefined,
    },
  });
}

test("empty drafts respect explicit app ownership", () => {
  for (const appId of ["metriqhub", "po_adherence", "gsq_leadership", "gsq_quality"]) {
    const dashboard = { appId, widgets: [] };
    assert.equal(ownership.dashboardVisibleInApp(dashboard, appId), true);
    assert.equal(ownership.dashboardVisibleInApp(dashboard, "other"), false);
    const other = appId === "metriqhub" ? "po_adherence" : "metriqhub";
    assert.equal(ownership.dashboardVisibleInApp(dashboard, other), false);
  }
  assert.equal(ownership.dashboardVisibleInApp(undefined, "metriqhub"), false);
});

test("empty dependent options preserve saved selections", () => {
  const s = store();
  s.ensureDashboardForApp("po_adherence");
  s.syncSeededCustomFilters([{ id: "cf_brand", label: "Brand", column: "batch_num", options: ["MARIBAVIR"], seeded: true }]);
  s.setCustomFilterValue("cf_brand", "MARIBAVIR");
  s.syncSeededCustomFilters([{ id: "cf_brand", label: "Brand", column: "batch_num", options: [], seeded: true }]);
  const chip = s.getActiveDashboard().customFilters[0];
  assert.equal(chip.value, "MARIBAVIR");
  assert.equal(chip.options.length, 0);
});

test("legacy widget ownership and untagged snapshots remain compatible", () => {
  assert.equal(ownership.dashboardAppId({ widgets: [{ kind: "bridgeMatrix" }] }), "po_adherence");
  assert.equal(ownership.dashboardAppId({ widgets: [{ kind: "kpi" }] }), "metriqhub");
  assert.equal(ownership.dashboardAppId({ widgets: [{ kind: "staticSnapshot" }] }), "both");
});

test("first empty dashboard becomes an app-scoped editable Untitled draft", () => {
  const s = store();
  s.ensureDashboardForApp("metriqhub");
  const dashboard = s.getActiveDashboard();
  assert.equal(dashboard.title, "Untitled dashboard");
  assert.equal(dashboard.mode, "edit");
  assert.equal(dashboard.appId, "metriqhub");
  assert.equal(s.getSandbox().order.length, 1);
});

test("dashboard store initializes dates once and preserves a cleared range", () => {
  const s = store();
  s.ensureDashboardForApp("po_adherence");
  assert.ok(s.getActiveDashboard().filters.dateStart);
  assert.ok(s.getActiveDashboard().filters.dateEnd);
  s.clearFilters();
  assert.equal(s.getActiveDashboard().filters.dateStart, undefined);
  assert.equal(s.getActiveDashboard().filters.dateRangeInitialized, true);
  s.setFilters({ dateStart: "2025-01-01", dateEnd: "2025-02-01" });
  assert.equal(s.getActiveDashboard().filters.dateStart, "2025-01-01");
  s.setFilters({ dateStart: undefined, dateEnd: undefined });
  assert.equal(s.getActiveDashboard().filters.dateRangeInitialized, true);
});

test("switching apps creates only one draft per app and preserves existing dashboards", () => {
  const s = store();
  s.ensureDashboardForApp("po_adherence");
  const adherence = s.getActiveDashboard().id;
  s.ensureDashboardForApp("metriqhub");
  const metrics = s.getActiveDashboard().id;
  assert.notEqual(metrics, adherence);
  s.ensureDashboardForApp("metriqhub");
  s.ensureDashboardForApp("po_adherence");
  assert.equal(s.getActiveDashboard().id, adherence);
  assert.equal(s.getSandbox().order.length, 2);
  s.ensureDashboardForApp("metriqhub");
  assert.equal(s.getActiveDashboard().id, metrics);
});

test("selects existing in-app dashboards even when the active one is in view mode", () => {
  const s = store();
  const metrics = s.newDashboard("Metrics", undefined, "metriqhub");
  s.newDashboard("Adherence", undefined, "po_adherence");
  s.setDashboardMode("view");
  const count = s.getSandbox().order.length;
  s.ensureDashboardForApp("metriqhub");
  assert.equal(s.getActiveDashboard().id, metrics.id);
  assert.equal(s.getSandbox().order.length, count);
});

test("keeps an already selected dashboard within the same app", () => {
  const s = store();
  s.newDashboard("First", undefined, "metriqhub");
  const second = s.newDashboard("Second", undefined, "metriqhub");
  s.ensureDashboardForApp("metriqhub");
  assert.equal(s.getActiveDashboard().id, second.id);
});

test("hydration retains appId and selects a saved app dashboard before creating one", async () => {
  const s = store([
    { id: "oa", title: "Adherence", dashboard: { widgets: [], appId: "po_adherence" } },
    { id: "mh", title: "Metrics", dashboard: { widgets: [], appId: "metriqhub" } },
  ]);
  await s.hydrateSandboxFromBackend();
  assert.equal(s.getSandboxSync().status, "synced");
  assert.equal(s.getActiveDashboard().appId, "po_adherence");
  s.ensureDashboardForApp("metriqhub");
  assert.equal(s.getActiveDashboard().id, "mh");
  assert.equal(s.getSandbox().order.length, 2);
});

test("duplicating an empty dashboard retains its app scope", () => {
  const s = store();
  const dashboard = s.newDashboard("Metrics", undefined, "metriqhub");
  const duplicate = s.duplicateDashboard(dashboard.id);
  assert.equal(duplicate.appId, "metriqhub");
  assert.equal(ownership.dashboardVisibleInApp(duplicate, "po_adherence"), false);
});

test("unsupported applications do not create dashboards", () => {
  const s = store();
  const initial = s.getSandbox();
  s.ensureDashboardForApp("unknown");
  assert.equal(s.getSandbox(), initial);
});

test("chart toolbar minimizes, expands, and restores its saved preference", () => {
  let expanded = false;
  let hookIndex = 0;
  let mountEffect;
  const preferences = new Map();
  const hooks = {
    useState: () => hookIndex++ === 0 ? [expanded, (value) => { expanded = value; }] : [false, () => {}],
    useEffect: (effect) => { mountEffect = effect; },
  };
  const { ChartTools } = loadModule("../components/sandbox/ChartTools.tsx", {
    react: hooks,
    "react/jsx-runtime": jsxRuntime,
    "lucide-react": { ChevronDown, ChevronUp, Plus },
  }, { window: { localStorage: { getItem: (key) => preferences.get(key), setItem: (key, value) => preferences.set(key, value) } } });
  const render = () => { hookIndex = 0; return ChartTools({ children: React.createElement("button", null, "Column chart") }); };
  const toggle = (tree) => tree.props.children[0].props.children[0];
  let tree = render();
  assert.match(renderToStaticMarkup(tree), /Column chart/);
  assert.equal(toggle(tree).props["aria-expanded"], false);
  assert.equal(tree.props.children[1].props.inert, true);
  toggle(tree).props.onClick();
  tree = render();
  assert.equal(toggle(tree).props["aria-expanded"], true);
  assert.equal(tree.props.children[1].props.inert, false);
  assert.match(renderToStaticMarkup(tree), /Chart tools/);
  expanded = false; // Simulate a remount, then restore the browser preference.
  mountEffect();
  assert.equal(expanded, true);
  toggle(render()).props.onClick();
  assert.equal(render().props.children[1].props.inert, true);
  assert.match(renderToStaticMarkup(render()), /Column chart/);
});

test("deleting the last scoped dashboard provides a replacement for the current app", () => {
  const s = store();
  s.ensureDashboardForApp("po_adherence");
  s.deleteDashboard(s.getActiveDashboard().id);
  s.ensureDashboardForApp("po_adherence");
  assert.equal(s.getActiveDashboard().title, "Untitled dashboard");
  assert.equal(s.getActiveDashboard().appId, "po_adherence");
  assert.equal(s.getSandbox().order.length, 1);
});
