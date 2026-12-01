/**
 * Individuals / moving-range control charts for the Rieti/Pisa page — ported unchanged from the
 * takOS Data Office Rieti/Pisa app (control-chart.model.ts + control-chart.util.ts) so both pages,
 * and the rieti_pisa domain's Python port, flag the same lots with the same limits.
 */

export type RietiPisaProduct = "pptg" | "fracv" | "atd";

/** A numeric process parameter that can be charted lot by lot. */
export interface ControlChartParameter {
  readonly key: string;
  readonly label: string;
  readonly unit?: string;
  readonly decimals: number;
}

/** A process change: lots from `startIndex` up to the next stage share one mean and set of limits. */
export interface ProcessStage {
  readonly label: string;
  readonly startIndex: number;
}

export interface ControlChartLot {
  readonly lotId: string;
  readonly values: Readonly<Record<string, number | null>>;
  /** A one-off event worth showing on the chart, e.g. an annual maintenance. */
  readonly note?: string;
}

export interface ControlChartDataset {
  readonly product: RietiPisaProduct;
  readonly parameters: readonly ControlChartParameter[];
  readonly stages: readonly ProcessStage[];
  readonly lots: readonly ControlChartLot[];
  readonly isSample: boolean;
}

/** Minitab-style tests: 1 = beyond 3 sigma, 2 = nine in a row on one side, 3 = six in a row trending. */
export type ControlTest = 1 | 2 | 3;

export const CONTROL_TEST_LABELS: Readonly<Record<ControlTest, string>> = {
  1: 'Test 1: beyond the control limits',
  2: 'Test 2: 9 lots in a row on one side of the mean',
  3: 'Test 3: 6 lots in a row trending up or down',
};

export interface StageStatistics {
  readonly label: string;
  readonly start: number;
  /** Exclusive. */
  readonly end: number;
  readonly mean: number;
  readonly movingRangeMean: number;
  readonly sigma: number;
  readonly ucl: number;
  readonly lcl: number;
  readonly movingRangeUcl: number;
}

export interface ControlChartPoint {
  readonly index: number;
  readonly lotId: string;
  readonly value: number | null;
  readonly movingRange: number | null;
  readonly stageIndex: number;
  readonly tests: readonly ControlTest[];
  /** False when the lot has no value or its stage has no control limits, so no test could run. */
  readonly assessed: boolean;
  readonly note?: string;
}

export interface ControlChartAnalysis {
  readonly parameter: ControlChartParameter;
  readonly staged: boolean;
  readonly stages: readonly StageStatistics[];
  readonly points: readonly ControlChartPoint[];
}

export type InsightTone = 'attention' | 'info';

export interface ControlChartInsight {
  readonly tone: InsightTone;
  readonly text: string;
}

// Individuals chart constants: sigma = MR-bar / d2 (n = 2), MR chart UCL = D4 * MR-bar.
export const D2 = 1.128;
export const D4 = 3.267;
const TEST_2_RUN = 9;
const TEST_3_RUN = 6;
const INSIGHT_RUN_MIN = 5;
// Spreads within 5% of each other are reported as about the same.
const SIMILAR_VARIATION_RATIO = 1.05;
const ALL_LOTS = 'All lots';

export interface StageRange {
  readonly label: string;
  readonly start: number;
  /** Exclusive. */
  readonly end: number;
}

const isNumber = (value: number | null): value is number => value !== null;

/** Stages whose start is not after the previous stage's, or beyond the last lot, are ignored. */
function orderedStages(stages: readonly ProcessStage[], count: number): ProcessStage[] {
  const kept: ProcessStage[] = [];
  for (const stage of stages) {
    const previous = kept.at(-1);
    if (!previous) {
      kept.push({ ...stage, startIndex: 0 });
    } else if (stage.startIndex > previous.startIndex && stage.startIndex < count) {
      kept.push(stage);
    }
  }
  return kept;
}

/** Contiguous stage ranges covering every lot; the first always starts at lot 0. */
export function stageRanges(
  stages: readonly ProcessStage[],
  count: number,
  staged: boolean,
): StageRange[] {
  const ordered = staged ? orderedStages(stages, count) : [];
  if (ordered.length === 0) {
    return [{ label: ALL_LOTS, start: 0, end: count }];
  }
  return ordered.map((stage, index) => ({
    label: stage.label,
    start: stage.startIndex,
    end: ordered[index + 1]?.startIndex ?? count,
  }));
}

function mean(values: readonly number[]): number {
  return values.length === 0
    ? Number.NaN
    : values.reduce((sum, value) => sum + value, 0) / values.length;
}

function stageMovingRanges(stageValues: ReadonlyArray<number | null>): Array<number | null> {
  let previous: number | null = null;
  return stageValues.map((value, offset) => {
    const range =
      offset === 0 || value === null || previous === null ? null : Math.abs(value - previous);
    previous = value;
    return range;
  });
}

/** Moving range between consecutive lots of one stage; the first lot of a stage has none. */
export function movingRanges(
  values: ReadonlyArray<number | null>,
  ranges: readonly StageRange[],
): Array<number | null> {
  return ranges.flatMap((range) => stageMovingRanges(values.slice(range.start, range.end)));
}

export function stageStatistics(
  values: ReadonlyArray<number | null>,
  ranges: readonly StageRange[],
): StageStatistics[] {
  return ranges.map((range) => {
    const stageValues = values.slice(range.start, range.end);
    const stageMean = mean(stageValues.filter(isNumber));
    const ranged = stageMovingRanges(stageValues).filter(isNumber);
    // Without two consecutive lots there is no spread estimate, so no limits (NaN) rather than
    // zero-width limits that would flag every lot under Test 1.
    const movingRangeMean = mean(ranged);
    const sigma = movingRangeMean / D2;
    return {
      label: range.label,
      start: range.start,
      end: range.end,
      mean: stageMean,
      movingRangeMean,
      sigma,
      ucl: stageMean + 3 * sigma,
      lcl: stageMean - 3 * sigma,
      movingRangeUcl: D4 * movingRangeMean,
    };
  });
}

interface RunState {
  side: number;
  sideRun: number;
  direction: number;
  trendRun: number;
  previous: number | null;
}

const freshRun = (): RunState => ({
  side: 0,
  sideRun: 0,
  direction: 0,
  trendRun: 1,
  previous: null,
});

/** Test 2: true once this lot completes a run of nine on the same side of the mean. */
function advanceSide(state: RunState, value: number, stageMean: number): boolean {
  const side = Math.sign(value - stageMean);
  state.sideRun = side !== 0 && side === state.side ? state.sideRun + 1 : 1;
  state.side = side;
  return side !== 0 && state.sideRun >= TEST_2_RUN;
}

/** Test 3: true once this lot completes six lots in a row all rising or all falling. */
function advanceTrend(state: RunState, value: number): boolean {
  const previous = state.previous;
  state.previous = value;
  if (previous === null) {
    return false;
  }
  const step = Math.sign(value - previous);
  state.trendRun = step !== 0 && step === state.direction ? state.trendRun + 1 : 2;
  state.direction = step;
  return step !== 0 && state.trendRun >= TEST_3_RUN;
}

function stageTests(
  stageValues: ReadonlyArray<number | null>,
  stage: StageStatistics,
): ControlTest[][] {
  let state = freshRun();
  return stageValues.map((value) => {
    if (value === null) {
      state = freshRun();
      return [];
    }
    const tests: ControlTest[] = [];
    if (value > stage.ucl || value < stage.lcl) {
      tests.push(1);
    }
    if (advanceSide(state, value, stage.mean)) {
      tests.push(2);
    }
    if (advanceTrend(state, value)) {
      tests.push(3);
    }
    return tests;
  });
}

/** Flags each lot with the tests it breaks; runs restart at every stage boundary. */
export function detectTests(
  values: ReadonlyArray<number | null>,
  stats: readonly StageStatistics[],
): ControlTest[][] {
  return stats.flatMap((stage) => stageTests(values.slice(stage.start, stage.end), stage));
}

export function analyzeParameter(
  dataset: ControlChartDataset,
  parameter: ControlChartParameter,
  staged: boolean,
): ControlChartAnalysis {
  const values = dataset.lots.map((lot) => lot.values[parameter.key] ?? null);
  const ranges = stageRanges(dataset.stages, values.length, staged);
  const stats = stageStatistics(values, ranges);
  const ranged = movingRanges(values, ranges);
  const tests = detectTests(values, stats);
  const stageOf = ranges.flatMap((range, stageIndex) =>
    Array.from({ length: range.end - range.start }, () => stageIndex),
  );
  const points: ControlChartPoint[] = dataset.lots.map((lot, index) => {
    const value = values[index] ?? null;
    const stageIndex = stageOf[index] ?? 0;
    return {
      index,
      lotId: lot.lotId,
      value,
      movingRange: ranged[index] ?? null,
      stageIndex,
      tests: tests[index] ?? [],
      assessed: value !== null && hasLimits(stats[stageIndex]),
      ...(lot.note ? { note: lot.note } : {}),
    };
  });
  return { parameter, staged, stages: stats, points };
}

const MAX_DECIMALS = 20;

/** A stage without observations has no mean or limits; show a dash instead of NaN. */
export function formatValue(value: number, parameter: ControlChartParameter): string {
  if (!Number.isFinite(value)) {
    return '—';
  }
  // toFixed throws outside 0-100; a source with a bad `decimals` must not break the panel.
  const decimals = Math.min(Math.max(Math.trunc(parameter.decimals) || 0, 0), MAX_DECIMALS);
  const text = value.toFixed(decimals);
  return parameter.unit ? `${text} ${parameter.unit}` : text;
}

/** "a", "a and b", "a, b and c". */
export function joinWords(words: readonly string[]): string {
  if (words.length < 2) {
    return words.join('');
  }
  return `${words.slice(0, -1).join(', ')} and ${words.at(-1) ?? ''}`;
}

/** The one phrasing for broken tests, used by insights, tooltips and the lot list: "Tests 1 and 2". */
export function describeTests(tests: readonly ControlTest[]): string {
  return `${tests.length === 1 ? 'Test' : 'Tests'} ${joinWords(tests.map(String))}`;
}

export function stageName(analysis: ControlChartAnalysis, stageIndex: number): string {
  const label = analysis.stages[stageIndex]?.label ?? '';
  return analysis.staged ? `stage ${stageIndex + 1} (${label})` : label.toLowerCase();
}

const signed = (text: string, change: number): string => `${change >= 0 ? '+' : ''}${text}`;

// Beyond this a percentage of the earlier mean says little (a mean near zero); use the unit instead.
const MAX_PERCENT_SHIFT = 1000;

/** Percent of the earlier mean, or the change in the parameter's unit when that mean is (near) zero. */
function describeShift(from: number, to: number, parameter: ControlChartParameter): string {
  const change = to - from;
  const percent = from === 0 ? Number.POSITIVE_INFINITY : (change / Math.abs(from)) * 100;
  if (Math.abs(percent) > MAX_PERCENT_SHIFT) {
    return signed(formatValue(change, parameter), change);
  }
  return signed(`${percent.toFixed(1)}%`, change);
}

const hasObservations = (stage: StageStatistics): boolean => Number.isFinite(stage.mean);
function hasLimits(stage: StageStatistics | undefined): boolean {
  return stage !== undefined && Number.isFinite(stage.ucl) && Number.isFinite(stage.lcl);
}

function largestShift(analysis: ControlChartAnalysis): ControlChartInsight | null {
  if (!analysis.staged) {
    return null;
  }
  // Stages without observations are skipped, so the shift compares the nearest stages with data.
  const measured = [...analysis.stages.entries()].filter(([, stage]) => hasObservations(stage));
  let best: { shift: number; fromIndex: number; toIndex: number } | null = null;
  for (const [position, [toIndex, to]] of measured.entries()) {
    const previous = measured[position - 1];
    if (!previous) {
      continue;
    }
    const [fromIndex, from] = previous;
    const shift = Math.abs(to.mean - from.mean);
    if (!best || shift > best.shift) {
      best = { shift, fromIndex, toIndex };
    }
  }
  const from = best ? analysis.stages[best.fromIndex] : undefined;
  const to = best ? analysis.stages[best.toIndex] : undefined;
  if (!best || !from || !to) {
    return null;
  }
  return {
    tone: 'info',
    text: `The largest shift in the mean is ${describeShift(from.mean, to.mean, analysis.parameter)}, from ${stageName(analysis, best.fromIndex)} to ${stageName(analysis, best.toIndex)}.`,
  };
}

/** Lots no test could run on: no value, or a stage without control limits. */
function notAssessedNote(analysis: ControlChartAnalysis): string {
  const missing = analysis.points.filter((point) => point.value === null).length;
  const unlimited = analysis.points.filter(
    (point) => point.value !== null && !point.assessed,
  ).length;
  const notes: string[] = [];
  if (missing > 0) {
    notes.push(
      missing === 1
        ? '1 lot has no value and was not assessed.'
        : `${missing} lots have no value and were not assessed.`,
    );
  }
  if (unlimited > 0) {
    notes.push(
      unlimited === 1
        ? '1 lot was not assessed because its stage has no control limits.'
        : `${unlimited} lots were not assessed because their stage has no control limits.`,
    );
  }
  return notes.map((note) => ` ${note}`).join('');
}

/** Every stage tied for the most flagged lots, so an equally affected stage is never left out. */
function worstStages(
  analysis: ControlChartAnalysis,
  flagged: readonly ControlChartPoint[],
): string {
  const perStage = analysis.stages.map(
    (_, stageIndex) => flagged.filter((point) => point.stageIndex === stageIndex).length,
  );
  const most = Math.max(...perStage);
  const names = perStage.flatMap((count, stageIndex) =>
    count === most ? [stageName(analysis, stageIndex)] : [],
  );
  return names.length === 1
    ? `, most of them in ${names.join('')}`
    : `, most of them in ${joinWords(names)} (${most} each)`;
}

function outOfControlSummary(analysis: ControlChartAnalysis): ControlChartInsight {
  const flagged = analysis.points.filter((point) => point.tests.length > 0);
  const missing = notAssessedNote(analysis);
  if (flagged.length === 0) {
    const scope = missing ? 'assessed lot' : 'lot';
    return {
      tone: 'info',
      text: `Every ${scope} is within the control limits and no run rule is broken.${missing}`,
    };
  }
  const beyond = flagged.filter((point) => point.tests.includes(1)).length;
  const where = analysis.staged ? worstStages(analysis, flagged) : '';
  return {
    tone: 'attention',
    text: `${flagged.length} of ${analysis.points.length} lots break a rule (${beyond} beyond the control limits)${where}.${missing}`,
  };
}

function currentRun(analysis: ControlChartAnalysis): ControlChartInsight | null {
  const last = analysis.stages.at(-1);
  if (!last || !hasLimits(last)) {
    return null;
  }
  let run = 0;
  let side = 0;
  for (const point of analysis.points.slice(last.start, last.end).reverse()) {
    const current = point.value === null ? 0 : Math.sign(point.value - last.mean);
    if (current === 0 || (side !== 0 && current !== side)) {
      break;
    }
    side = current;
    run++;
  }
  if (run < INSIGHT_RUN_MIN) {
    return null;
  }
  return {
    tone: 'attention',
    text: `The last ${run} lots are all ${side > 0 ? 'above' : 'below'} the mean of ${stageName(analysis, analysis.stages.length - 1)}.`,
  };
}

function lastLot(analysis: ControlChartAnalysis): ControlChartInsight | null {
  const point = [...analysis.points].reverse().find((candidate) => candidate.value !== null);
  const latest = point?.value ?? null;
  if (!point || latest === null) {
    return null;
  }
  const value = formatValue(latest, analysis.parameter);
  // If the newest lots have no value, say so rather than calling an older lot the latest.
  const subject = point === analysis.points.at(-1) ? 'The latest lot' : 'The latest measured lot';
  if (!point.assessed) {
    return {
      tone: 'info',
      text: `${subject}, ${point.lotId} (${value}), was not assessed because its stage has no control limits.`,
    };
  }
  return point.tests.length === 0
    ? { tone: 'info', text: `${subject}, ${point.lotId} (${value}), is in control.` }
    : {
        tone: 'attention',
        text: `${subject}, ${point.lotId} (${value}), breaks ${describeTests(point.tests).toLowerCase()}.`,
      };
}

function variability(analysis: ControlChartAnalysis): ControlChartInsight | null {
  const usable = analysis.stages
    .map((stage, index) => ({ stage, index }))
    .filter(({ stage }) => stage.sigma > 0);
  const [first] = usable;
  if (!analysis.staged || !first || usable.length < 2) {
    return null;
  }
  const widest = usable.reduce((a, b) => (b.stage.sigma > a.stage.sigma ? b : a), first);
  const narrowest = usable.reduce((a, b) => (b.stage.sigma < a.stage.sigma ? b : a), first);
  const ratio = widest.stage.sigma / narrowest.stage.sigma;
  // Near-equal spreads are not ranked: "highest, 1.0x that of" would claim a difference there is not.
  if (ratio < SIMILAR_VARIATION_RATIO) {
    return { tone: 'info', text: 'Variation is about the same in every stage.' };
  }
  return {
    tone: 'info',
    text: `Variation is highest in ${stageName(analysis, widest.index)}, ${ratio.toFixed(1)}× that of ${stageName(analysis, narrowest.index)}.`,
  };
}

/** Plain-language findings computed from the analysis; no model involved. */
export function buildInsights(analysis: ControlChartAnalysis): ControlChartInsight[] {
  if (!analysis.stages.some(hasObservations)) {
    return [
      {
        tone: 'info',
        text: 'No values are recorded for this parameter, so there is nothing to assess.',
      },
    ];
  }
  return [
    lastLot(analysis),
    outOfControlSummary(analysis),
    currentRun(analysis),
    largestShift(analysis),
    variability(analysis),
  ].filter((insight): insight is ControlChartInsight => insight !== null);
}
