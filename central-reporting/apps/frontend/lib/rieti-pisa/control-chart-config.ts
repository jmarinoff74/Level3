/**
 * Highcharts options for the Rieti/Pisa I and MR charts — ported from takOS
 * control-chart-config.util.ts. Only the types (plain Highcharts) and colours (the takOS-style
 * QC palette variables this page runs under) differ.
 */

import type Highcharts from "highcharts";

import { describeTests, formatValue } from "./control-chart";
import type { ControlChartAnalysis, ControlChartPoint, StageStatistics } from "./control-chart";

type ChartConfig = Highcharts.Options;

// Highcharts renders labels, tooltips and descriptions as markup, so source strings are escaped.
// Local because the charts package root also loads the Highcharts map modules.
function escapeHtml(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

type XAxisPlotLinesOptions = Highcharts.XAxisPlotLinesOptions;
type XAxisPlotBandsOptions = Highcharts.XAxisPlotBandsOptions;
type SeriesLineOptions = Highcharts.SeriesLineOptions;

// Palette variables (QcPalette.module.css), so the charts follow the page's light and dark themes.
export const POINT_COLOR = "var(--qc-link)";
const FLAG_COLOR = "var(--coral)";
const MEAN_COLOR = "var(--mint)";
const LIMIT_COLOR = "var(--coral)";
const STAGE_COLOR = "var(--muted)";
const HIGHLIGHT_COLOR = "color-mix(in srgb, var(--qc-link) 16%, transparent)";
const LABEL_COLOR = "var(--muted)";

const I_CHART_HEIGHT = 340;
const MR_CHART_HEIGHT = 220;
// Limit segments stop just short of the stage edges, so neighbouring stages never join up.
const SEGMENT_INSET = 0.45;
// Every 16th lot (takOS uses 8): the chart is narrower here, beside the docked chat.
const LABEL_STEP = 16;
/** Id of the highlight band the panel adds to the live chart, so a highlight never rebuilds it. */
export const HIGHLIGHT_BAND_ID = "highlight";

type PointMarker = Highcharts.PointMarkerOptionsObject;

function marker(flagged: boolean): PointMarker {
  return flagged
    ? { symbol: 'square', radius: 5, fillColor: FLAG_COLOR }
    : { symbol: 'circle', radius: 3.5, fillColor: POINT_COLOR };
}

function stagePlotLines(analysis: ControlChartAnalysis): XAxisPlotLinesOptions[] {
  const stageLines: XAxisPlotLinesOptions[] = analysis.staged
    ? analysis.stages.map((stage, index) => ({
        value: stage.start - 0.5,
        color: STAGE_COLOR,
        dashStyle: 'Dash',
        width: index === 0 ? 0 : 1,
        label: {
          text: String(index + 1),
          rotation: 0,
          x: 4,
          y: 14,
          style: { color: LABEL_COLOR, fontSize: '11px', fontWeight: '600' },
        },
      }))
    : [];
  const noteLines: XAxisPlotLinesOptions[] = analysis.points.flatMap((point) =>
    point.note
      ? [
          {
            value: point.index,
            color: STAGE_COLOR,
            dashStyle: 'Dot',
            width: 1,
            label: {
              text: escapeHtml(point.note),
              rotation: 0,
              x: 4,
              y: 30,
              style: { color: LABEL_COLOR, fontSize: '11px' },
            },
          },
        ]
      : [],
  );
  return [...stageLines, ...noteLines];
}

export function highlightBand(highlightIndex: number): XAxisPlotBandsOptions {
  return {
    id: HIGHLIGHT_BAND_ID,
    from: highlightIndex - 0.5,
    to: highlightIndex + 0.5,
    color: HIGHLIGHT_COLOR,
  };
}

/** One flat segment per stage, linked into a single legend entry. */
function segmentSeries(
  name: string,
  stages: readonly StageStatistics[],
  value: (stage: StageStatistics) => number,
  options: { readonly color: string; readonly dashed: boolean; readonly id: string },
): SeriesLineOptions[] {
  return stages
    .filter((stage) => Number.isFinite(value(stage)))
    .map((stage, index) => ({
      type: 'line',
      name,
      ...(index === 0 ? { id: options.id } : { linkedTo: options.id }),
      color: options.color,
      lineWidth: options.dashed ? 1.5 : 2,
      dashStyle: options.dashed ? 'ShortDash' : 'Solid',
      marker: { enabled: false },
      enableMouseTracking: false,
      states: { hover: { enabled: false }, inactive: { enabled: false } },
      data: [
        [stage.start - SEGMENT_INSET, value(stage)],
        [stage.end - 1 + SEGMENT_INSET, value(stage)],
      ],
    }));
}

function pointStatus(point: ControlChartPoint): string {
  if (!point.assessed) {
    return 'Not assessed: no control limits for this stage';
  }
  return point.tests.length === 0
    ? 'In control'
    : `Breaks ${describeTests(point.tests).toLowerCase()}`;
}

function baseConfig(analysis: ControlChartAnalysis, height: number, yTitle: string): ChartConfig {
  return {
    chart: { height, zooming: { type: 'x' } },
    title: { text: '' },
    xAxis: {
      categories: analysis.points.map((point) => escapeHtml(point.lotId)),
      plotLines: stagePlotLines(analysis),
      labels: { step: LABEL_STEP, style: { color: LABEL_COLOR } },
    },
    yAxis: { title: { text: escapeHtml(yTitle) }, labels: { style: { color: LABEL_COLOR } } },
    legend: { enabled: true },
    tooltip: { shared: false },
  };
}

export function buildIndividualsChartConfig(analysis: ControlChartAnalysis): ChartConfig {
  const { parameter } = analysis;
  const values: SeriesLineOptions = {
    type: 'line',
    name: escapeHtml(parameter.label),
    color: POINT_COLOR,
    lineWidth: 1,
    marker: { enabled: true },
    tooltip: {
      pointFormat: '{series.name}: <b>{point.custom.formatted}</b><br/>{point.custom.status}',
    },
    data: analysis.points.map((point) =>
      point.value === null
        ? null
        : {
            y: point.value,
            marker: marker(point.tests.length > 0),
            custom: {
              formatted: escapeHtml(formatValue(point.value, parameter)),
              status: pointStatus(point),
            },
          },
    ),
  };
  return {
    ...baseConfig(analysis, I_CHART_HEIGHT, parameter.unit ?? parameter.label),
    accessibility: {
      description: `Individuals control chart of ${escapeHtml(parameter.label)} for ${analysis.points.length} lots.`,
    },
    series: [
      values,
      ...segmentSeries('Mean', analysis.stages, (stage) => stage.mean, {
        color: MEAN_COLOR,
        dashed: false,
        id: 'mean',
      }),
      ...segmentSeries('UCL', analysis.stages, (stage) => stage.ucl, {
        color: LIMIT_COLOR,
        dashed: true,
        id: 'ucl',
      }),
      ...segmentSeries('LCL', analysis.stages, (stage) => stage.lcl, {
        color: LIMIT_COLOR,
        dashed: true,
        id: 'lcl',
      }),
    ],
  };
}

export function buildMovingRangeChartConfig(analysis: ControlChartAnalysis): ChartConfig {
  const { parameter } = analysis;
  const ranges: SeriesLineOptions = {
    type: 'line',
    name: 'Moving range',
    color: POINT_COLOR,
    lineWidth: 1,
    marker: { enabled: true },
    tooltip: { pointFormat: '{series.name}: <b>{point.custom.formatted}</b>' },
    data: analysis.points.map((point) => {
      if (point.movingRange === null) {
        return null;
      }
      // A stage without a spread estimate has no MR limit (NaN): nothing in it is flagged.
      const limit = analysis.stages[point.stageIndex]?.movingRangeUcl ?? Number.NaN;
      return {
        y: point.movingRange,
        marker: marker(Number.isFinite(limit) && point.movingRange > limit),
        custom: { formatted: escapeHtml(formatValue(point.movingRange, parameter)) },
      };
    }),
  };
  return {
    ...baseConfig(analysis, MR_CHART_HEIGHT, 'Moving range'),
    accessibility: {
      description: `Moving range chart of ${escapeHtml(parameter.label)} for ${analysis.points.length} lots.`,
    },
    series: [
      ranges,
      ...segmentSeries('MR mean', analysis.stages, (stage) => stage.movingRangeMean, {
        color: MEAN_COLOR,
        dashed: false,
        id: 'mr-mean',
      }),
      ...segmentSeries('MR UCL', analysis.stages, (stage) => stage.movingRangeUcl, {
        color: LIMIT_COLOR,
        dashed: true,
        id: 'mr-ucl',
      }),
    ],
  };
}
