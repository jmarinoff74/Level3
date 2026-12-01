import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const module = { exports: {} };
const source = readFileSync(new URL("../lib/adherence-charts.ts", import.meta.url), "utf8");
vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, {
  module, exports: module.exports,
  require: () => ({ baseDashboardChart: () => ({ chart: {}, xAxis: {}, yAxis: {} }), CHART_MINT: "mint", SERIES_COLORS: ["mint", "blue"] }),
});
const { batchLatenessOptions, batchLatenessCaption, adherenceFacet, batchTooltip, batchChartFilters, plantTrendOptions, signalTrendChart, coverageChart, sdnWeeklyChart, CATEGORICAL_COLORS, stageStatuses, BATCH_STAGE_CODES, normalizeBatchStatus, statusDimension, statusColor } = module.exports;

test("Overview initializes its shared query and date-control window to 12M", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  assert.match(page, /const \[monthsBack, setMonthsBack\] = useState<number \| undefined>\(12\)/);
  assert.match(page, /<MonthsBackControl value=\{customDates \? -1 : monthsBack\}/);
  assert.match(page, /setMonthsBack\(value\); setCustomDates\(null\)/);
  const packCalls = [...page.matchAll(/useBridgePackFetch\(([^;]+)\);/g)]
    .filter(([, args]) => /"(?:md|ud)_/.test(args));
  assert.ok(packCalls.length > 0);
  for (const [, args] of packCalls) assert.match(args, /, reportFilters, monthsBack, reportDates$/);
});

test("Layout feedback places shared summary cards above the view and filter controls", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  const summary = page.indexOf('aria-label="Summary metrics"');
  const controls = page.indexOf('aria-label="Report view and filters"');
  assert.ok(summary > 0 && summary < controls);
  assert.equal((page.match(/aria-label="Summary metrics"/g) || []).length, 1);
});

test("PRED Signals uses one governed snapshot pack with shared stage/brand/site scope", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  assert.match(page, /useBridgePackFetch\(view === "signals" \? "pred_signals" : null/);
  assert.match(page, /batchChartFilters\(\{ \.\.\.signalSelections, stage: BATCH_STAGE_CODES\[statusStage\]/);
  assert.match(page, /dateStart: "2025-01-01"/);
  assert.match(page, /aria-label="PRED Signals"/);
  assert.match(page, /not the number that was urgent at each historical month-end/);
  assert.match(page, /const FG_STATUS_CAPTION = "Status as of today\. Count reflects distinct material numbers\. Urgent: Projected delivery to LOC occurs after stockout;/);
  assert.match(page, /caption=\{statusStage === "FG" \? FG_STATUS_CAPTION/);
  assert.match(page, /caption="Batches created since 1 Jan 2025 · current status grouped by batch-creation month/);
});

test("homepage uses primary-leg chart packs and facets without changing Dashboard packs", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  assert.match(page, /view === "release" \? "ud_primary_days_late_chart"/);
  assert.match(page, /view === "delivery" \? "md_primary_days_late_chart"/);
  assert.match(page, /family: view === "delivery" \? "md_primary" : "ud_primary"/);
  assert.match(page, /useBridgePackFetch\(validDates \? "ud_primary_avg_days_late_breakdown"/);
  assert.match(page, /title=\{statusGrouping.title\}/);
  assert.equal(statusDimension("FG").title, "Materials by brand and status");
  for (const stage of ["BDP", "API"]) assert.equal(statusDimension(stage).title, "Batches by brand and status");
  assert.equal((page.match(/r\[statusGrouping.column\]/g) || []).length, 2);
});

test("batch display sorts naturally without mutating or hiding the worst-tail selection", () => {
  const rows = [{ batch_num: "B10", value: 520 }, { batch_num: "B2", value: -80 }, { batch_num: "B1", value: "0" }];
  const options = batchLatenessOptions(rows, "Days late");
  assert.equal(options.xAxis.categories.join(","), "B1,B2,B10");
  assert.equal(options.series[0].data.join(","), "0,-80,520");
  assert.equal(rows[0].batch_num, "B10");
  assert.ok(options.yAxis.min < -80 && options.yAxis.min > -200);
  assert.ok(options.yAxis.max > 520 && options.yAxis.max < 600);
  assert.equal(options.yAxis.endOnTick, false);
  assert.match(batchLatenessCaption(3), /3 batches with the greatest lateness/);
});

test("200 bars receive readable width and missing values are not zero", () => {
  const options = batchLatenessOptions(Array.from({ length: 200 }, (_, i) => ({ batch_num: i, value: i ? i : null })), "Days");
  assert.equal(options.chart.scrollablePlotArea.minWidth, 6400);
  assert.equal(options.series[0].data[0], null);
  assert.equal(batchLatenessOptions([], "Days"), null);
  const zero = batchLatenessOptions([{ batch_num: "B1", value: 0 }], "Days");
  assert.equal(zero.yAxis.min, 0);
  assert.equal(zero.yAxis.max, 1);
});

test("latest-batch samples render chronologically and initially scroll to newest", () => {
  const input = [
    { batch_num: "B1", sample_date: "2026-09-20", value: 1 },
    { batch_num: "B10", sample_date: "2026-08-01", value: 4 },
    { batch_num: "B2", sample_date: "2026-08-01", value: -2 },
  ];
  const options = batchLatenessOptions(input, "Days");
  assert.equal(options.xAxis.categories.join(","), "B2,B10,B1");
  assert.equal(options.series[0].data.join(","), "-2,4,1");
  assert.equal(options.chart.scrollablePlotArea.scrollPositionX, 1);
  assert.match(options.tooltip.formatter.call({ index: 2 }), /2026-09-20/);
  assert.match(batchLatenessCaption(3, true), /3 latest batches/);
  assert.equal(input[0].batch_num, "B1");
});

test("Overview Brand, Site and Stage facets intersect other selections and sort alphabetically", () => {
  const rows = [
    { brand: "MARIBAVIR", plant_name: "Zurich", stage: "S" },
    { brand: "MARIBAVIR", plant_name: "Bray", stage: "B" },
    { brand: "MARIBAVIR", plant_name: "Bray", stage: "S" },
    { brand: "OTHER", plant_name: "Tokyo", stage: "1" },
  ];
  assert.equal(adherenceFacet(rows, { brand: "MARIBAVIR" }, "plant_name").join(","), "Bray,Zurich");
  assert.equal(adherenceFacet(rows, { brand: "MARIBAVIR", stage: "B" }, "plant_name").join(","), "Bray");
  assert.equal(adherenceFacet(rows, { brand: "MARIBAVIR", plant_name: "Zurich" }, "stage").join(","), "S");
  assert.equal(adherenceFacet(rows, { brand: "MARIBAVIR", plant_name: "Tokyo" }, "brand").join(","), "OTHER");
});

test("hover details follow the sorted batch and escape dimension text", () => {
  const rows = [{ batch_num: "B10", value: 3, brand: "Brand 10" }, { batch_num: "B2", value: -2, brand: "A&B", plant_name: "<plant>", stage: "S", status: "Complete" }];
  const options = batchLatenessOptions(rows, "Days");
  const tooltip = options.tooltip.formatter.call({ index: 0 });
  assert.match(tooltip, /B2/);
  assert.match(tooltip, /A&amp;B/);
  assert.match(tooltip, /&lt;plant&gt;/);
  assert.match(tooltip, /Complete/);
  assert.doesNotMatch(tooltip, /Brand 10|<plant>/);
  assert.match(batchTooltip({ batch_num: "B1" }, "Days"), /—/);
});

test("batch filters forward all selections using approved lookup bindings", () => {
  const filters = batchChartFilters({ brand: "MARIBAVIR", plant_name: "Bray", stage: "S" });
  assert.equal(filters.length, 3);
  assert.equal(filters[0].via.target, "glbl_brand_nm");
  assert.equal(filters[1].via.target, "batch_stg_cd");
  assert.equal(filters[2].via.target, "plant_nm");
  assert.equal(batchChartFilters({ brand: "", plant_name: "", stage: "" }).length, 0);
});

test("stage status families match FG, BDP and API without incomplete batches", () => {
  assert.equal(BATCH_STAGE_CODES.FG, "S");
  assert.equal(BATCH_STAGE_CODES.BDP, "B");
  assert.equal(BATCH_STAGE_CODES.API, "1");
  assert.equal(stageStatuses("FG").join(","), "urgent,priority,in_progress");
  for (const stage of ["BDP", "API"]) assert.equal(stageStatuses(stage).join(","), "late,due_in_30,due_in_60,in_progress");
  assert.equal(normalizeBatchStatus(" In Progress "), "in_progress");
  assert.equal(normalizeBatchStatus("urgent", "API"), "late");
  assert.equal(normalizeBatchStatus("urgent", "BDP"), "late");
  assert.equal(normalizeBatchStatus("urgent", "FG"), "urgent");
  assert.equal(normalizeBatchStatus("due_30_days", "API"), "due_in_30");
  assert.equal(normalizeBatchStatus("due_60_days", "BDP"), "due_in_60");
});

test("risk colors use report red/yellow/green, independent of count", () => {
  for (const s of ["urgent", "late"]) assert.equal(statusColor(s), "#FFC7CE");
  for (const s of ["priority", "due_in_30", "due_in_60"]) assert.equal(statusColor(s), "#FFEB84");
  assert.equal(statusColor("in_progress"), "#C6EFCE");
});

test("report matrices fill their card width while retaining scrollable readable columns", () => {
  const renderer = readFileSync(new URL("../components/sandbox/WidgetRenderer.tsx", import.meta.url), "utf8");
  const matrix = renderer.slice(renderer.indexOf("export function BridgeMatrixView"), renderer.indexOf("const TRANSFORM_HEADER_SUFFIX"));
  assert.match(matrix, /<table className="w-full text-\[11\.5px\] border-collapse"/);
  assert.match(matrix, /min-h-0 overflow-auto/);
  assert.match(matrix, /min-w-\[220px\]/);
  assert.match(matrix, /whitespace-nowrap/);
});

test("both Dashboard views keep details behind their matrix with shared scope and back navigation", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  for (const view of ["delivery", "release"]) {
    assert.match(page, new RegExp(`<AdherenceReport key="${view}" view="${view}" kind="matrix"[^>]+monthsBack=\\{monthsBack\\}`));
    assert.doesNotMatch(page, new RegExp(`<AdherenceReport view="${view}" kind="detail"`));
  }
  const report = readFileSync(new URL("../components/adherence/AdherenceReport.tsx", import.meta.url), "utf8");
  assert.match(report, /md_primary_delivery/);
  assert.match(report, /ud_primary_release/);
  assert.match(report, /visible && enabled \? pack : null/);
  assert.match(report, /IntersectionObserver/);
  assert.match(report, /BridgeMatrixView/);
  assert.match(report, /BridgeTableView/);
  assert.match(report, /filters, monthsBack, dates\)/);
  assert.match(report, /h-\[520px\]/);
  assert.match(report, /View batch details/);
  assert.match(report, /Back to matrix/);
  assert.match(report, /latestAtRight/);
});

test("report tabs isolate Highcharts instances so percentage axes cannot leak into QA days", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  assert.match(page, /view === "delivery" \? \(\s*<section key="delivery"/);
  assert.match(page, /view === "release" \? \(\s*<section key="release"/);
  assert.match(page, /view === "signals" && <section key="signals"/);
});

// Evaluate the real option builders, without mocking the calculations inside them.
function pageExpression(pattern, context = {}) {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  const match = page.match(pattern);
  assert.ok(match, "page option builder exists");
  return vm.runInNewContext(ts.transpileModule(match[1], {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText, {
    baseDashboardChart: () => ({ chart: {}, xAxis: {}, yAxis: {} }),
    CHART_MINT: "mint", CHART_MUTED: "muted", stageStatuses, normalizeBatchStatus, statusColor,
    useMemo: (build) => build(), ...context,
  });
}

test("status heatmap retains more than 12 brands/markets and enables horizontal scrolling", () => {
  for (const stage of ["FG", "BDP", "API"]) {
    const grouping = statusDimension(stage);
    const rows = Array.from({ length: 40 }, (_, i) => ({ [grouping.column]: `Group ${i}`, batch_stat_desc: "urgent", value: i + 1 }));
    const options = pageExpression(/const brandStatusOptions = (useMemo<Highcharts.Options \| null>\([\s\S]*?\n  \}, \[brandStatusRows[^;]+);/, {
      brandStatusRows: rows, statusStage: stage, statusGrouping: grouping,
    });
    assert.equal(options.xAxis.categories.length, 40);
    assert.equal(options.series[0].data.length, 40);
    assert.equal(options.chart.scrollablePlotArea.minWidth, 4400);
    assert.equal(options.xAxis.labels.step, 1);
    assert.equal(options.series[0].data[0].color, "#FFC7CE");
    assert.equal(options.series[0].colorAxis, false);
    assert.equal(options.series[0].name, stage === "FG" ? "Materials" : "Batches");
  }
});

test("status heatmap orders by urgent count before total volume and enlarges counts", () => {
  const rows = [
    { glbl_brand_nm: "High volume", batch_stat_desc: "in_progress", value: 1000 },
    { glbl_brand_nm: "High volume", batch_stat_desc: "urgent", value: 1 },
    { glbl_brand_nm: "High risk", batch_stat_desc: "urgent", value: 5 },
  ];
  const options = pageExpression(/const brandStatusOptions = (useMemo<Highcharts.Options \| null>\([\s\S]*?\n  \}, \[brandStatusRows[^;]+);/, {
    brandStatusRows: rows, statusStage: "FG", statusGrouping: statusDimension("FG"),
  });
  assert.equal(options.xAxis.categories.join(","), "High risk,High volume");
  assert.equal(options.series[0].dataLabels.style.fontSize, "14px");
});

test("on-time percentage axes stay at 0-100 including all-zero populations", () => {
  for (const values of [[0, 0], [0, 50, 100], [12.8, 86.9]]) {
    const rows = values.map((value, i) => ({ label: `Plant ${i}`, value, total_count: 10 }));
    const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
    const builder = page.match(/(function pctColumnOptions\([\s\S]*?\n\})/)[1];
    const column = vm.runInNewContext(ts.transpileModule(`${builder}\npctColumnOptions(rows, "On time")`, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText, {
      rows, baseDashboardChart: () => ({ yAxis: {}, xAxis: {} }), CHART_MINT: "mint", CHART_MUTED: "muted",
    });
    const trend = plantTrendOptions(rows.map((row, i) => ({ ...row, label: "Plant", bucket: `2026-${String(i+1).padStart(2,"0")}` })));
    for (const options of [column, trend]) {
      assert.equal(options.yAxis.min, 0);
      assert.equal(options.yAxis.max, 100);
      assert.equal(options.yAxis.startOnTick, false);
      assert.equal(options.series[0].data.map((p) => p.y).join(), values.join());
    }
  }
});

test("dependent on-time filters are shared by trend, matrix and both breakdowns", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  assert.match(page, /const reportFilters = batchChartFilters\(selections\)/);
  for (const pack of ["md_primary_on_time_plant_trend", "md_primary_on_time_by_plant", "md_primary_on_time_by_brand"]) {
    assert.match(page, new RegExp(`${pack}" : null, basis, tolerance, reportFilters, monthsBack, reportDates`));
  }
  assert.match(page, /aria-label="Shared report filters"/);
  assert.doesNotMatch(page, /setMdBrand|setUdBrand|onTimeSelections|batchControls/);
});

test("plant trends retain independent denominators and missing-month gaps", () => {
  const options = plantTrendOptions([
    { label: "A", bucket: "2026-07", value: 58.3, total_count: 24 },
    { label: "A", bucket: "2026-08", value: 41.7, total_count: 12 },
    { label: "B", bucket: "2026-08", value: 0, total_count: 3 },
  ]);
  assert.equal(options.series.length, 2);
  assert.equal(options.chart.scrollablePlotArea.scrollPositionX, 1);
  assert.equal(options.series[0].data.map((point) => point.y).join(), "58.3,41.7");
  assert.equal(options.series[0].data[1].custom.n, 12);
  assert.equal(options.series[1].data[0], null);
  assert.equal(options.series[1].data[1].y, 0);
  assert.equal(options.series[1].connectNulls, false);
  const qa = plantTrendOptions([
    { row_label: "A", bucket: "2026-07", batches_to_be_released: 26, late_released: 15, on_time_released: 5 },
    { row_label: "B", bucket: "2026-07", batches_to_be_released: 4, late_released: 0, on_time_released: 0 },
  ], true);
  // Pending batches (26 - 15 - 5) stay out of the release percentage.
  assert.equal(qa.series[0].data[0].y, 25);
  assert.equal(qa.series[0].data[0].custom.n, 20);
  assert.equal(qa.series[1].data[0], null);
});

test("long monthly trends keep readable spacing and open at the newest month", () => {
  const rows = Array.from({ length: 24 }, (_, i) => ({
    label: "Plant", row_label: "Plant", bucket: `${2025 + Math.floor(i / 12)}-${String(i % 12 + 1).padStart(2, "0")}`,
    value: 80, total_count: 10, batches_to_be_released: 10, late_released: 2, on_time_released: 8,
  }));
  for (const released of [false, true]) {
    const options = plantTrendOptions(rows, released);
    assert.equal(options.chart.scrollablePlotArea.minWidth, 24 * 72);
    assert.equal(options.chart.scrollablePlotArea.scrollPositionX, 1);
    assert.equal(options.xAxis.categories.at(-1), "2026-12");
  }
  const signals = signalTrendChart(rows.map(row => ({ brand: "Brand", bucket: row.bucket, status: "urgent", value: 3 })),
    { status: "urgent", stage: "FG" });
  assert.equal(signals.chart.scrollablePlotArea.minWidth, 24 * 72);
  assert.equal(signals.chart.scrollablePlotArea.scrollPositionX, 1);
  assert.equal(signals.series[0].data.length, 24);
});

test("shared filter translation includes plant ID, batch and completion status", () => {
  const filters = batchChartFilters({ brand: "Brand", plant_name: "CMO A", plant_id: "1501", stage: "S", batch: "123", status: "Pending" });
  assert.equal(filters.find((filter) => filter.via?.target === "plant_id").value, "1501");
  assert.equal(filters.find((filter) => filter.column === "batch_num" && !filter.via).value, "123");
  assert.equal(filters.find((filter) => filter.column === "event_actual_dt").op, "null");
});

test("Overview always uses manufacturing-site delivery averages, FG risk, and clear date copy", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  assert.match(page, /const mdBreakdown = useBridgePackFetch\(validDates \? "md_primary_avg_days_late_breakdown"/);
  assert.doesNotMatch(page, /mdBrand \? "md_primary|plant rank 1|Markets holding urgent|brands in the live vocabulary/);
  assert.match(page, /useBridgePackFetch\("fg_urgent_markets_summary"\)/);
  assert.match(page, /Markets at Risk of Stockout Before Delivery to LOC/);
  assert.match(page, /based on original date/);
  assert.match(page, /based on updated date \(original date when no update exists\)/);
  assert.match(page, /based on expected QA release date/);
  assert.match(page, /End-to-end visibility of delivery performance, QA release cycle times, and patient supply/);
  assert.match(page, /global brands\./);
  assert.doesNotMatch(page, /label="On-time delivery %"|const onTimeCard/);
  assert.ok(page.indexOf('title="Delivered on time % by brand"') < page.indexOf('title={`Delivered on time % —'));
});

test("shared report filters follow the agreed layout order", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  const order = ['facetSelect("brand"', 'facetSelect("stage"', 'facetSelect("plant_name", "Plant name"',
    'facetSelect("plant_id"', 'aria-label="Batch number"', 'facetSelect("status"'].map((token) => page.indexOf(token));
  assert.ok(order.every((index) => index > 0), "every filter control is present");
  assert.deepEqual([...order].sort((a, b) => a - b), order);
});

test("PRED Signals headline ties out to the Urgent markets card", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  assert.match(page, /urgentSummary\?\.material_count/);
  assert.match(page, / FG material numbers`/);
  assert.match(page, /signalSummary\.urgent_markets/);
  assert.match(page, /signalSummary\.urgent_materials/);
  assert.match(page, /Same figures as the Urgent markets card above\./);
  assert.doesNotMatch(page, /these totals need not match/);
  assert.doesNotMatch(page, /caption=\{`Batches created on or after 1 Jan 2025/);
});


test("monthly urgents keep eight validated hues, one shared tooltip and SKU axis", () => {
  const brands = Array.from({ length: 19 }, (_, i) => `BRAND ${String(i).padStart(2, "0")}`);
  const monthly = brands.flatMap((brand, i) => ["2025-01", "2025-02"].map((bucket) => ({ brand, bucket, status: "urgent", value: 19 - i })));
  for (const theme of ["light", "dark"]) {
    const options = signalTrendChart(monthly, { status: "urgent", stage: "FG", theme });
    const colors = options.series.map((series) => series.color);
    assert.deepEqual([...colors.slice(0, 8)], [...CATEGORICAL_COLORS[theme]]);
    assert.equal(new Set(colors.slice(8)).size, 1, "brands past the eighth share one neutral");
    assert.ok(!CATEGORICAL_COLORS[theme].includes(colors[8]));
    assert.equal(colors.filter((c) => c === CATEGORICAL_COLORS[theme][3]).length, 1, "yellow appears once");
    assert.equal(options.series[0].name, "BRAND 00", "largest brand takes slot one");
  }
  const options = signalTrendChart(monthly, { status: "urgent", stage: "FG" });
  assert.equal(options.tooltip.shared, true);
  assert.ok(options.xAxis.crosshair);
  assert.equal(options.yAxis.title.text, "Material numbers / SKUs");
  assert.equal(signalTrendChart(monthly, { status: "late", stage: "BDP" }).yAxis.title.text, "Batches");
  const html = options.tooltip.formatter.call({ x: "2025-02", points: [
    { y: 2, color: "#a", series: { name: "B<i>" } }, { y: 0, color: "#b", series: { name: "Zero" } }, { y: 5, color: "#c", series: { name: "A" } },
  ] });
  assert.ok(html.indexOf("<b>5</b> A") < html.indexOf("<b>2</b> B&lt;i&gt;"), "largest first, names escaped");
  assert.doesNotMatch(html, /Zero/);
});

test("SDN/WL coverage shows two count bars and urgent markets on hover", () => {
  const coverage = [
    { dimension: "brand", label: "SMALL", total_count: 3, covered_count: 1, market_count: 2 },
    { dimension: "brand", label: "BIG", total_count: 38, covered_count: 30, market_count: 21 },
    { dimension: "site", label: "MFCT A", total_count: 9, covered_count: 9, market_count: 4 },
  ];
  const options = coverageChart(coverage, "brand", "FG");
  assert.deepEqual([...options.xAxis.categories], ["BIG", "SMALL"]);
  assert.deepEqual([...options.series.map((s) => s.name)], ["Urgent material numbers", "With SDN/WL"]);
  assert.deepEqual(JSON.parse(JSON.stringify(options.series.map((s) => s.data))), [[38, 3], [30, 1]]);
  const html = options.tooltip.formatter.call({ points: [{ index: 0 }] });
  assert.match(html, /<b>38<\/b> urgent material numbers · <b>21<\/b> urgent markets/);
  assert.match(html, /<b>30<\/b> with SDN\/WL \(79%\)/);
  assert.deepEqual([...coverageChart(coverage, "site", "FG").xAxis.categories], ["MFCT A"]);
  assert.doesNotMatch(coverageChart(coverage, "brand", "BDP").tooltip.formatter.call({ points: [{ index: 0 }] }), /markets/);
});

test("SDN/WL coverage lists unlinked material numbers and markets in the hover and data table", () => {
  const missing = Array.from({ length: 10 }, (_, i) => ({ unit: String(610 + i), market: i === 0 ? "GBR" : "THA" }));
  missing.push({ unit: "610", market: "IRL" });
  const coverage = [{ dimension: "brand", label: "LISDEX", total_count: 17, covered_count: 7, market_count: 7, missing }];
  const options = coverageChart(coverage, "brand", "FG");
  const html = options.tooltip.formatter.call({ points: [{ index: 0 }] });
  assert.match(html, /Without SDN\/WL \(Mat No · Mkt\):<\/span><br\/>610 · GBR, IRL<br\/>611 · THA/);
  assert.doesNotMatch(html, /618 · THA/);
  assert.match(html, /and 2 more$/);
  const dataRows = [["Category", "Urgent material numbers", "With SDN/WL"], ["LISDEX", 17, 7]];
  options.chart.events.exportData({ dataRows });
  assert.equal(dataRows[0][3], "Without SDN/WL (Mat No · Mkt)");
  assert.match(dataRows[1][3], /^610 · GBR, IRL; 611 · THA; .*619 · THA$/);
  const bulk = coverageChart([{ ...coverage[0], missing: [] }], "brand", "BDP");
  assert.doesNotMatch(bulk.tooltip.formatter.call({ points: [{ index: 0 }] }), /Without/);
});

test("plant trends keep the eight busiest sites with a vertical, best-first tooltip", () => {
  const rows = Array.from({ length: 12 }, (_, i) => ({ bucket: "2026-09", label: `SITE ${String(i).padStart(2, "0")}`, value: 50 + i, total_count: 100 - i }));
  const options = plantTrendOptions(rows, false, "dark");
  assert.equal(options.series.length, 8);
  assert.deepEqual([...options.series.map((s) => s.name)], rows.slice(0, 8).map((r) => r.label));
  assert.deepEqual([...options.series.map((s) => s.color)], [...CATEGORICAL_COLORS.dark]);
  assert.equal(options.tooltip.shared, true);
  assert.ok(options.xAxis.crosshair);
  const html = options.tooltip.formatter.call({ x: "2026-09", points: [
    { y: 40, color: "#a", custom: { n: 7 }, series: { name: "LOW" } },
    { y: 90.25, color: "#b", custom: { n: 1200 }, series: { name: "HIGH" } },
  ] });
  assert.equal(html.split("<br/>").length, 3, "header plus one row per site");
  assert.ok(html.indexOf("HIGH") < html.indexOf("LOW"));
  assert.match(html, /<b>90\.3%<\/b> HIGH <span[^>]*>· 1,200 records/);
});

test("weekly SDN/WL coverage draws new-link columns and a cumulative line on one % axis", () => {
  const rows = [
    { week_start: "2026-03-30", iso_week: "2026-W14", urgent_units: 40, new_linked_units: 0, cumulative_linked_units: 4, new_linked_pct: 0, cumulative_linked_pct: 10 },
    { week_start: "2026-03-23", iso_week: "2026-W13", urgent_units: 40, new_linked_units: 4, cumulative_linked_units: 4, new_linked_pct: 10, cumulative_linked_pct: 10 },
    { week_start: "2026-04-06", iso_week: "2026-W15", urgent_units: 40, new_linked_units: 26, cumulative_linked_units: 30, new_linked_pct: 65, cumulative_linked_pct: 75 },
  ];
  for (const theme of ["light", "dark"]) {
    const options = sdnWeeklyChart(rows, { stage: "FG", theme });
    assert.deepEqual([...options.xAxis.categories], ["2026-W13", "2026-W14", "2026-W15"], "sorted by week_start");
    assert.equal(options.yAxis.min, 0);
    assert.equal(options.yAxis.max, 100);
    assert.equal(options.yAxis.labels.format, "{value}%");
    assert.deepEqual([...options.series.map((s) => s.type)], ["column", "line"]);
    assert.deepEqual([...options.series.map((s) => s.name)], ["New SDN/WL per week", "Cumulative coverage"]);
    assert.equal(options.series[0].color, CATEGORICAL_COLORS[theme][1], "matches the With SDN/WL bar above");
    assert.equal(options.series[1].color, CATEGORICAL_COLORS[theme][0]);
    assert.deepEqual([...options.series[0].data.map((p) => p.y)], [10, 0, 65], "zero weeks are 0, not gaps");
    assert.deepEqual([...options.series[1].data.map((p) => p.y)], [10, 10, 75]);
    assert.equal(options.series[1].connectNulls, false);
  }
  const options = sdnWeeklyChart(rows, { stage: "FG" });
  assert.equal(options.tooltip.shared, true);
  assert.equal(options.chart.scrollablePlotArea.scrollPositionX, 1);
  const html = options.tooltip.formatter.call({ points: [{ index: 2 }] });
  assert.match(html, /<b>2026-W15<\/b> · week of 2026-04-06/);
  assert.match(html, /<b>26<\/b> new SDN\/WL this week \(65\.0% of 40 urgent material numbers\)/);
  assert.match(html, /<b>30<\/b> \/ 40 linked to date \(<b>75\.0%<\/b>\)/);
  assert.match(sdnWeeklyChart(rows, { stage: "BDP" }).tooltip.formatter.call({ points: [{ index: 0 }] }), /late batches/);
  assert.equal(sdnWeeklyChart([], { stage: "FG" }), null);
  assert.equal(sdnWeeklyChart([{ ...rows[0], urgent_units: 0, cumulative_linked_pct: 0 }], { stage: "FG" }), null,
    "an empty population is 'no data', not a flat zero chart");
});

test("PRED Signals weekly SDN/WL trend has its own validated window and leaves the snapshot pack untouched", () => {
  const page = readFileSync(new URL("../components/adherence/AdherenceHome.tsx", import.meta.url), "utf8");
  assert.match(page, /const SDN_WEEKS_DEFAULT = 26;/);
  assert.match(page, /useState<\{ start: string; end: string \}>\(\(\) => weeksBackRange\(SDN_WEEKS_DEFAULT\)\)/);
  assert.match(page, /const sdnWeeklyValid = !!sdnWeeklyDates\.start && !!sdnWeeklyDates\.end && sdnWeeklyDates\.start <= sdnWeeklyDates\.end/);
  assert.match(page, /useBridgePackFetch\(view === "signals" && sdnWeeklyValid \? "pred_signals_sdn_weekly" : null, "orig", 0, signalFilters,\s*undefined, \{ dateStart: sdnWeeklyDates\.start, dateEnd: sdnWeeklyDates\.end \}\)/);
  assert.match(page, /sdnWeeklyChart\(sdnWeeklyRows, \{ stage: statusStage, theme \}\)/);
  assert.match(page, /kicker="SDN \/ watchlist trend"/);
  assert.match(page, /"Weekly SDN\/WL coverage for urgent material numbers" : "Weekly SDN\/WL coverage for late batches"/);
  assert.match(page, /aria-label="SDN\/WL trend start date"/);
  assert.match(page, /aria-label="SDN\/WL trend end date"/);
  assert.match(page, /first warehouse load date/);
  assert.match(page, /ends at today's coverage/);
  assert.match(page, /sdnWeeklyWindow: sdnWeeklyValid \? `\$\{sdnWeeklyDates\.start\} to \$\{sdnWeeklyDates\.end\}`/);
  // The snapshot pack keeps its fixed 2025-01-01 floor and is still fetched exactly as before.
  assert.match(page, /useBridgePackFetch\(view === "signals" \? "pred_signals" : null, "orig", 0, signalFilters,\s*undefined, \{ dateStart: "2025-01-01" \}\)/);
  assert.equal((page.match(/"pred_signals_sdn_weekly"/g) || []).length, 1);
  const coverage = page.indexOf('kicker="SDN / watchlist coverage"');
  const weekly = page.indexOf('kicker="SDN / watchlist trend"');
  assert.ok(coverage > 0 && coverage < weekly, "weekly trend sits below the coverage chart it ties out to");
});
