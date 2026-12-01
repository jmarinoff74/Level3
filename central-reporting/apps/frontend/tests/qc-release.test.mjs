import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";
import React from "react";
import * as jsxRuntime from "react/jsx-runtime";
import { renderToStaticMarkup } from "react-dom/server";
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
const model = load("../components/qc/qc-model.ts", {}, { process: { env: {} }, URLSearchParams });
const plain = value => JSON.parse(JSON.stringify(value));

const line = (card, i, extra = {}) => ({ "Batch ID": "13100385", Card: card, Line: i, "Card Title": `${card} title`,
  "Card Severity": "High", "Card Summary": `${card} summary`, Headers: "Element|Current|Required|Variation|Impact",
  Element: `${card} ${i}`, Current: "c", Expected: "e", Variation: "39 days late", "Variation Tone": "bad", State: "Blocked", ...extra });

test("live batches and demo cases are told apart by id", () => {
  assert.equal(model.isDemoCase("QC-001"), true);
  assert.equal(model.isDemoCase("13100385"), false);
  assert.deepEqual(plain(model.releaseFilter("13100385")), [{ column: "Batch ID", op: "eq", value: "13100385" }]);
});

test("card rows regroup into cards in the server's line order", () => {
  const cards = model.releaseCards([line("deviations", 2), line("gates", 1), line("gates", 0)]);
  assert.deepEqual(plain(cards.map(c => c.key)), ["gates", "deviations"]);
  assert.deepEqual(plain(cards[0].lines.map(l => l.Line)), [0, 1]);
  assert.deepEqual(plain(cards[0].headers), ["Element", "Current", "Required", "Variation", "Impact"]);
});

test("freshness follows the one-day ODBR rule", () => {
  const now = new Date("2026-11-21T12:00:00Z");
  assert.deepEqual(plain(model.releaseFreshness("2026-10-07 16:45:21", now)), { label: "07 Oct 2026 · 45 days ago", stale: true });
  assert.deepEqual(plain(model.releaseFreshness("2026-11-21 06:00:00", now)), { label: "21 Nov 2026", stale: false });
  assert.equal(model.releaseFreshness("—", now), null);
});

test("dates and days to target read the way the cards write them", () => {
  assert.equal(model.formatDay("2026-10-13"), "13 Oct 2026");
  assert.equal(model.daysToTarget(-39), "39 days late");
  assert.equal(model.daysToTarget(0), "due today");
  assert.equal(model.daysToTarget(1), "1 day left");
});

test("the featured batch is the next deadline or the most recently missed one", () => {
  const oldest = { "Days To Target": -185 };
  const missed = { "Days To Target": -1 };
  const due = { "Days To Target": 0 };
  assert.equal(model.featuredRelease([oldest, missed, due]), due);
  assert.equal(model.featuredRelease([oldest, missed]), missed);
  assert.equal(model.featuredRelease([]), undefined);
});

test("evidence links encode the batch, source filter and destination section", () => {
  assert.equal(model.releaseDetailHref("12/34", "Example product", "tests"), "/qc/exception?id=12%2F34&product=Example+product&evidence=tests");
  assert.equal(model.releaseHomeHref("Example product"), "/qc?product=Example+product");
});

function renderDetail(results, props = {}) {
  const styles = new Proxy({}, { get: (_, key) => String(key) });
  const frame = {
    QcFrame: ({ children }) => React.createElement("main", null, children),
    QcBreadcrumb: ({ parent }) => React.createElement("a", { href: parent.href }, parent.label),
    QcState: () => null, QcIcon: () => null,
    AskQc: () => React.createElement("button", null, "Ask AI"),
    QcTag: ({ value }) => React.createElement("span", { "data-tag": value }, value),
  };
  const evidence = load("../components/qc/QcReleaseEvidence.tsx", {
    "react/jsx-runtime": jsxRuntime, "lucide-react": icons, "./QcFrame": frame,
    "./qc-model": model, "./QcWorkspace.module.css": { default: styles },
  });
  const { QcReleaseDetail } = load("../components/qc/QcReleaseDetail.tsx", {
    "react/jsx-runtime": jsxRuntime, "lucide-react": icons, react: React,
    "next/link": { default: ({ href, children, className }) => React.createElement("a", { href, className }, children) },
    "@/lib/use-reporting-api": { useDomainQuery: (_, spec) => ({ ...results[spec.dataset], mutate() {} }) },
    "./QcFrame": frame, "./QcReleaseEvidence": evidence,
    "./qc-model": model, "./QcWorkspace.module.css": { default: styles },
  });
  return renderToStaticMarkup(React.createElement(QcReleaseDetail, { batch: "13100385", ...props }));
}

test("the drilldown highlights the evidence behind the clicked card and preserves scope", () => {
  const rows = [line("gates", 0), line("deviations", 1), line("tests", 2, { Current: "12" }), line("shipments", 3, { State: "25 Nov 2026" })];
  const html = renderDetail({
    release_exceptions: { data: { rows: [{ "Batch ID": "13100385", Product: "Advate", Stage: "DS", "OTIF Target": "2026-10-13", "Days To Target": -39, "Loaded At": "2026-10-07 16:45:21" }] } },
    release_exception_cards: { data: { rows } },
    release_exception_summary: { data: { rows: [{ Title: "Lot release past its OTIF date", Summary: "Batch 13100385 is 39 days late.", Basis: "rule", Sources: 2, "Loaded At": "2026-10-07 16:45:21" }] } },
  }, { evidence: "tests", product: "Advate" });
  assert.match(html, /Release evidence · Batch 13100385/);
  assert.match(html, /<h1 class="title">Lot release past its OTIF date<\/h1>/);
  assert.match(html, /Sources: 2/);
  assert.match(html, /OTIF target 13 Oct 2026 · 39 days late/);
  assert.match(html, /Stale batch snapshot · 07 Oct 2026/);
  assert.match(html, /href="\/qc\?product=Advate">Dashboard/);
  assert.match(html, /id="release-evidence-tests" tabindex="-1" data-selected="true"/);
  assert.match(html, /Open samples by analysis and status/);
  assert.match(html, /data-tone="bad">39 days late/);
  assert.match(html, /data-tag="Blocked"/);
  assert.doesNotMatch(html, /data-tag="25 Nov 2026"/, "the shipments card keeps its last column as plain text");
});

test("while the headline is written the hero shows the Thinking state", () => {
  const html = renderDetail({
    release_exceptions: { data: { rows: [] } },
    release_exception_cards: { data: { rows: [line("gates", 0)] } },
    release_exception_summary: { isLoading: true },
  });
  assert.match(html, /aria-busy="true"/);
  assert.match(html, /Thinking…/);
  assert.match(html, /gates title/);
});
