"use client";

/**
 * The Control charts tab of the Rieti/Pisa page — a React port of the takOS
 * ControlChartsPanelComponent: parameter and limit-mode controls, summary tiles, I and MR
 * charts, rule-based insights, the out-of-control lot list and the process changes table.
 * Series come from the rieti_pisa domain; the SPC maths is the shared port in lib/rieti-pisa.
 */

import dynamic from "next/dynamic";
import { Sparkles } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useDomainQuery } from "@/lib/use-reporting-api";
import {
  CONTROL_TEST_LABELS,
  analyzeParameter,
  buildInsights,
  describeTests,
  formatValue,
  type ControlChartDataset,
  type ControlChartLot,
  type ControlChartParameter,
  type RietiPisaProduct,
} from "@/lib/rieti-pisa/control-chart";
import {
  HIGHLIGHT_BAND_ID,
  buildIndividualsChartConfig,
  buildMovingRangeChartConfig,
  highlightBand,
} from "@/lib/rieti-pisa/control-chart-config";
import { setRietiPisaCharts } from "@/lib/rieti-pisa-context";

const GenericChart = dynamic(() => import("../GenericChart").then((m) => ({ default: m.GenericChart })), {
  ssr: false,
});

export const DOMAIN = "rieti_pisa";
type Row = Record<string, unknown>;
type Staging = "stages" | "none";

const byProduct = (product: RietiPisaProduct) => [{ column: "Product", op: "eq", value: product }];

function parameterToString(parameter: ControlChartParameter): string {
  return parameter.unit ? `${parameter.label} (${parameter.unit})` : parameter.label;
}

/** Rebuild the takOS ControlChartDataset shape from the domain's long-format rows. */
export function toDataset(
  product: RietiPisaProduct,
  parameterRows: Row[],
  stageRows: Row[],
  pointRows: Row[],
): ControlChartDataset {
  const parameters: ControlChartParameter[] = parameterRows.map((row) => ({
    key: String(row["Parameter Key"]),
    label: String(row["Parameter"]),
    decimals: Number(row["Decimals"]),
    ...(row["Unit"] ? { unit: String(row["Unit"]) } : {}),
  }));
  const lots: ControlChartLot[] = [];
  for (const row of pointRows) {
    const index = Number(row["Lot Index"]);
    const existing = lots[index];
    const value = row["Value"] === null || row["Value"] === undefined ? null : Number(row["Value"]);
    const values = { ...(existing?.values ?? {}), [String(row["Parameter Key"])]: value };
    lots[index] = {
      lotId: String(row["Lot"]),
      values,
      ...(row["Note"] ? { note: String(row["Note"]) } : {}),
    };
  }
  const stages = [...stageRows]
    .sort((a, b) => Number(a["Stage"]) - Number(b["Stage"]))
    .map((row) => ({ label: String(row["Process Change"]), startIndex: Number(row["Start Index"]) }));
  return { product, parameters, stages, lots: lots.filter(Boolean), isSample: true };
}

/** Moves the highlight band on the live charts inside `host`, so the user's zoom survives a highlight change. */
async function applyHighlight(host: HTMLElement, index: number | null): Promise<void> {
  const { default: Highcharts } = await import("highcharts");
  for (const chart of Highcharts.charts) {
    // A destroyed chart leaves an undefined slot; charts elsewhere on the page are not ours.
    const axis = chart && host.contains(chart.container) ? chart.xAxis[0] : undefined;
    if (!axis) continue;
    axis.removePlotBand(HIGHLIGHT_BAND_ID);
    if (index !== null) axis.addPlotBand(highlightBand(index));
  }
}

const STAGING_OPTIONS: ReadonlyArray<{ value: Staging; label: string; testId: string }> = [
  { value: "stages", label: "By process change", testId: "control-charts-staged" },
  { value: "none", label: "One set for all lots", testId: "control-charts-unstaged" },
];

function ask(prompt: string) {
  window.dispatchEvent(new CustomEvent("takgen:ask-ai", { detail: { prompt } }));
}

const card = "rounded-lg border border-[var(--line)] bg-[var(--surface)]";

export function ControlChartsPanel({ product }: Readonly<{ product: RietiPisaProduct }>) {
  const parametersQuery = useDomainQuery(DOMAIN, { dataset: "control_chart_parameters", filters: byProduct(product) });
  const stagesQuery = useDomainQuery(DOMAIN, { dataset: "process_changes", filters: byProduct(product) });
  const pointsQuery = useDomainQuery(DOMAIN, {
    dataset: "control_chart_points",
    filters: byProduct(product),
    order: ["Lot Index"],
    limit: 5000,
  });
  const queries = [parametersQuery, stagesQuery, pointsQuery];
  const error = queries.map((q) => q.error as Error | undefined).find(Boolean);
  const loaded = queries.every((q) => q.data);

  const dataset = useMemo(
    () =>
      loaded
        ? toDataset(
            product,
            parametersQuery.data?.rows ?? [],
            stagesQuery.data?.rows ?? [],
            pointsQuery.data?.rows ?? [],
          )
        : null,
    [loaded, product, parametersQuery.data, stagesQuery.data, pointsQuery.data],
  );

  const [parameterKey, setParameterKey] = useState<string | null>(null);
  const [staging, setStaging] = useState<Staging>("stages");
  const [highlightIndex, setHighlightIndex] = useState<number | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const parameter =
    dataset?.parameters.find((candidate) => candidate.key === parameterKey) ?? dataset?.parameters[0] ?? null;

  const analysis = useMemo(
    () => (dataset && parameter ? analyzeParameter(dataset, parameter, staging === "stages") : null),
    [dataset, parameter, staging],
  );
  const insights = useMemo(() => (analysis ? buildInsights(analysis) : []), [analysis]);
  const flaggedPoints = useMemo(() => analysis?.points.filter((point) => point.tests.length > 0) ?? [], [analysis]);

  const kpis = useMemo(() => {
    const current = analysis?.stages.at(-1);
    if (!analysis || !current) return [];
    const scope = analysis.staged ? ` (stage ${analysis.stages.length})` : "";
    return [
      { label: `Mean${scope}`, value: formatValue(current.mean, analysis.parameter), testId: "mean" },
      { label: `UCL${scope}`, value: formatValue(current.ucl, analysis.parameter), testId: "ucl" },
      { label: `LCL${scope}`, value: formatValue(current.lcl, analysis.parameter), testId: "lcl" },
      { label: "Out of control", value: `${flaggedPoints.length} of ${analysis.points.length} lots`, testId: "flagged" },
    ];
  }, [analysis, flaggedPoints]);

  const stageRows = useMemo(() => {
    if (!analysis?.staged) return [];
    return analysis.stages.map((stage, index) => ({
      number: index + 1,
      label: stage.label,
      lots: `${analysis.points[stage.start]?.lotId ?? ""} – ${analysis.points[stage.end - 1]?.lotId ?? ""}`,
      mean: formatValue(stage.mean, analysis.parameter),
    }));
  }, [analysis]);

  // Highlighting is applied to the live charts, so these configs only change with the data.
  const individualsConfig = useMemo(() => (analysis ? buildIndividualsChartConfig(analysis) : null), [analysis]);
  const movingRangeConfig = useMemo(() => (analysis ? buildMovingRangeChartConfig(analysis) : null), [analysis]);

  useEffect(() => {
    const host = panelRef.current;
    if (host) void applyHighlight(host, highlightIndex);
  }, [highlightIndex]);

  /** One short polite announcement per parameter or limit change, instead of live-region noise. */
  const announcement = analysis
    ? `${parameterToString(analysis.parameter)}, ${
        analysis.staged ? "limits by process change" : "one set of limits for all lots"
      }: ${flaggedPoints.length} of ${analysis.points.length} lots out of control.`
    : "";

  // Publish what is on screen for the chat agent's inspect_workspace.
  useEffect(() => {
    if (!analysis) return;
    setRietiPisaCharts({
      parameter: parameterToString(analysis.parameter),
      limits: analysis.staged ? "by process change" : "one set for all lots",
      tiles: kpis.map(({ label, value }) => ({ label, value })),
      insights: insights.map((insight) => insight.text),
      flaggedLots: flaggedPoints.map((point) => ({
        lot: point.lotId,
        value: point.value === null ? "—" : formatValue(point.value, analysis.parameter),
        tests: describeTests(point.tests),
        processChange: analysis.stages[point.stageIndex]?.label ?? "",
      })),
    });
  }, [analysis, kpis, insights, flaggedPoints]);

  if (error) {
    return (
      <div className={`${card} p-4`}>
        <div className="flex items-center gap-3" role="alert" data-testid="control-charts-error">
          <p className="text-sm text-[var(--coral)]">The control chart data could not be loaded.</p>
          <button
            type="button"
            className="rounded-md px-2 py-1 text-sm text-[var(--qc-link)] hover:underline"
            onClick={() => queries.forEach((q) => void q.mutate())}
          >
            Retry
          </button>
        </div>
      </div>
    );
  }
  if (!dataset) {
    return (
      <p className="text-sm text-[var(--muted)]" aria-live="polite">
        Loading control charts…
      </p>
    );
  }
  if (!analysis || !parameter) {
    return (
      <p className="text-sm text-[var(--muted)]" data-testid="control-charts-empty">
        No parameters are available for this product.
      </p>
    );
  }

  return (
    <div ref={panelRef} className="flex flex-col gap-4" data-testid="control-charts-panel">
      {dataset.isSample && (
        <p className="text-sm text-[var(--muted)]" data-testid="control-charts-sample-notice">
          Sample control-chart series. Live process data is not connected yet.
        </p>
      )}
      <p className="sr-only" aria-live="polite" data-testid="control-charts-announcement">
        {announcement}
      </p>
      <div className="flex flex-wrap items-end gap-4">
        <label className="flex flex-col gap-1">
          <span className="text-xs font-semibold text-[var(--muted)]">Parameter</span>
          <select
            className="h-8 w-96 max-w-full rounded-md border border-[var(--line-hi)] bg-[var(--surface)] px-2 text-sm text-[var(--bone)]"
            value={parameter.key}
            onChange={(event) => {
              setParameterKey(event.target.value);
              setHighlightIndex(null);
            }}
          >
            {dataset.parameters.map((item) => (
              <option key={item.key} value={item.key}>
                {parameterToString(item)}
              </option>
            ))}
          </select>
        </label>

        <div className="flex flex-col gap-1">
          <span id="rp-limits-label" className="text-xs font-semibold text-[var(--muted)]">
            Limits
          </span>
          <div role="group" aria-labelledby="rp-limits-label" className="flex gap-2">
            {STAGING_OPTIONS.map((option) => {
              const pressed = staging === option.value;
              return (
                <button
                  key={option.value}
                  type="button"
                  aria-pressed={pressed}
                  data-testid={option.testId}
                  onClick={() => {
                    // Either change can unflag the highlighted lot, so the highlight is cleared.
                    setStaging(option.value);
                    setHighlightIndex(null);
                  }}
                  className={`h-8 rounded-md border px-3 text-sm transition-colors ${
                    pressed
                      ? "border-[var(--qc-link)] bg-[var(--qc-link)] font-semibold text-[var(--surface)]"
                      : "border-[var(--line-hi)] text-[var(--bone)] hover:border-[var(--qc-link)] hover:text-[var(--qc-link)]"
                  }`}
                >
                  {option.label}
                </button>
              );
            })}
          </div>
        </div>

        <button
          type="button"
          onClick={() =>
            ask(
              `Explain the ${parameterToString(parameter)} control chart for ${product === "pptg" ? "PptG" : "FracV"} that I am looking at: the current limits, which lots are flagged and why, and what I should check next.`,
            )
          }
          className="ml-auto inline-flex h-8 items-center gap-1.5 rounded-md border border-[var(--line-hi)] px-3 text-sm text-[var(--bone)] transition-colors hover:border-[var(--qc-link)] hover:text-[var(--qc-link)]"
        >
          <Sparkles size={14} /> Ask about this chart
        </button>
      </div>

      <ul className="grid grid-cols-2 gap-3 lg:grid-cols-4" aria-label="Control chart summary">
        {kpis.map((kpi) => (
          <li key={kpi.testId} className={`${card} h-full p-3`}>
            <p className="text-xs font-semibold text-[var(--muted)]">{kpi.label}</p>
            <p className="mt-1 text-lg font-semibold text-[var(--bone)]" data-testid={`control-charts-kpi-${kpi.testId}`}>
              {kpi.value}
            </p>
          </li>
        ))}
      </ul>

      <section className={`${card} p-4`}>
        <h3 className="text-base font-semibold text-[var(--bone)]">
          Individuals chart · {parameterToString(analysis.parameter)}
        </h3>
        <p className="mb-2 text-sm text-[var(--muted)]">
          One point per lot. Red squares break a test; mean and 3σ limits are{" "}
          {analysis.staged ? "recalculated for each process change" : "calculated across all lots"}. Drag across the
          chart to zoom.
        </p>
        <div data-testid="control-charts-individuals">{individualsConfig && <GenericChart options={individualsConfig} />}</div>
      </section>

      <section className={`${card} p-4`}>
        <h3 className="text-base font-semibold text-[var(--bone)]">Moving range chart</h3>
        <p className="mb-2 text-sm text-[var(--muted)]">Absolute difference between consecutive lots.</p>
        <div data-testid="control-charts-moving-range">{movingRangeConfig && <GenericChart options={movingRangeConfig} />}</div>
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className={`${card} p-4`}>
          <h3 className="mb-2 text-base font-semibold text-[var(--bone)]">Insights</h3>
          <ul className="flex flex-col gap-2" data-testid="control-charts-insights">
            {insights.map((insight) => (
              <li key={insight.text} className="flex gap-2 text-sm text-[var(--bone)]">
                <span className={`font-semibold ${insight.tone === "attention" ? "text-[var(--amber)]" : "text-[var(--muted)]"}`}>
                  {insight.tone === "attention" ? "Attention" : "Note"}
                </span>
                <span>{insight.text}</span>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-xs text-[var(--muted)]">
            Calculated from the chart data with the rules below; no AI model is involved.
          </p>
        </section>

        <section className={`${card} p-4`}>
          <h3 className="mb-2 text-base font-semibold text-[var(--bone)]">Out-of-control lots</h3>
          {flaggedPoints.length === 0 ? (
            <p className="text-sm text-[var(--muted)]">No lot breaks a test.</p>
          ) : (
            <>
              <p className="mb-2 text-xs text-[var(--muted)]">Select a lot to highlight it on the charts.</p>
              <ul className="flex max-h-64 flex-col gap-1 overflow-auto" data-testid="control-charts-flagged">
                {flaggedPoints.map((point) => (
                  <li key={point.index}>
                    <button
                      type="button"
                      aria-pressed={highlightIndex === point.index}
                      onClick={() => setHighlightIndex((current) => (current === point.index ? null : point.index))}
                      className={`rounded-md px-2 py-1 text-left text-sm transition-colors ${
                        highlightIndex === point.index
                          ? "bg-[var(--qc-selection)] font-semibold text-[var(--qc-link)]"
                          : "text-[var(--qc-link)] hover:bg-[var(--surface-hi)]"
                      }`}
                    >
                      {point.lotId} · {point.value === null ? "—" : formatValue(point.value, analysis.parameter)} ·{" "}
                      {describeTests(point.tests)}
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      </div>

      {stageRows.length > 0 && (
        <section className={`${card} p-4`}>
          <h3 className="mb-2 text-base font-semibold text-[var(--bone)]">Process changes</h3>
          <table className="w-full text-left text-sm text-[var(--bone)]" data-testid="control-charts-stages">
            <caption className="sr-only">Process changes with their lots and mean</caption>
            <thead className="text-xs text-[var(--muted)]">
              <tr>
                <th scope="col" className="py-1 pr-3 font-semibold">Stage</th>
                <th scope="col" className="py-1 pr-3 font-semibold">Process change</th>
                <th scope="col" className="py-1 pr-3 font-semibold">Lots</th>
                <th scope="col" className="py-1 text-right font-semibold">Mean</th>
              </tr>
            </thead>
            <tbody>
              {stageRows.map((row) => (
                <tr key={row.number} className="border-t border-[var(--line)]">
                  <td className="py-1 pr-3">{row.number}</td>
                  <td className="py-1 pr-3">{row.label}</td>
                  <td className="py-1 pr-3">{row.lots}</td>
                  <td className="py-1 text-right">{row.mean}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      <p className="text-xs text-[var(--muted)]">
        Rules: {Object.values(CONTROL_TEST_LABELS).join(" · ")}. Sigma is estimated from the average moving range. These
        sample series are separate from the table&apos;s sample lots.
      </p>
    </div>
  );
}
