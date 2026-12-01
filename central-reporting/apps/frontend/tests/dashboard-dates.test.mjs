import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const module = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../lib/dashboard-dates.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
}).outputText, { module, exports: module.exports });
const { presetRange, defaultDashboardDates, weeksBackRange } = module.exports;
const now = new Date(2026, 8, 18, 0, 15);

test("26W starts on the Monday 25 ISO weeks back and ends today, using local dates", () => {
  const range = weeksBackRange(26, now); // now is a Friday
  assert.equal(range.start, "2026-03-23"); // a Monday, 175 days before Monday 2026-09-14
  assert.equal(range.end, "2026-09-18");
  assert.equal(new Date(2026, 2, 23).getDay(), 1);
  // A Sunday belongs to the week that started the previous Monday.
  assert.equal(weeksBackRange(1, new Date(2026, 8, 20)).start, "2026-09-14");
  // Crossing the year boundary stays on local calendar dates.
  assert.equal(weeksBackRange(4, new Date(2026, 0, 2)).start, "2025-12-08");
});

test("12M includes this month and eleven prior calendar months, using local dates", () => {
  const range = presetRange(12, now);
  assert.equal(range.start, "2025-10-01");
  assert.equal(range.end, "2026-09-18");
  assert.equal(presetRange(3, new Date(2026, 0, 2)).start, "2025-11-01");
});

test("new/legacy dashboards default to 12M without replacing explicit or cleared ranges", () => {
  const defaults = defaultDashboardDates({ brand: "A" }, now);
  assert.equal(defaults.dateStart, "2025-10-01");
  assert.equal(defaults.dateRangeInitialized, true);
  assert.equal(defaults.brand, "A");
  for (const selected of [{ dateStart: "2024-01-01" }, { dateEnd: "2025-01-01" }, { dateRangeInitialized: true }]) {
    assert.equal(defaultDashboardDates(selected, now), selected);
  }
});
