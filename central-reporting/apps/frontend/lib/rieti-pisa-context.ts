"use client";

/**
 * Data Office Rieti/Pisa page ("/rieti-pisa") snapshot for the chat agent, mirroring
 * adherence-context.ts: the page publishes what it shows and inspect_workspace returns it,
 * so "explain this chart" reads the screen rather than re-deriving it.
 */

export type RietiPisaFlaggedLot = { lot: string; value: string; tests: string; processChange: string };

export type RietiPisaContext = {
  route: "/rieti-pisa";
  view: "data" | "charts";
  product: string;
  /** Present on the Control charts tab. */
  charts: {
    parameter: string;
    limits: "by process change" | "one set for all lots";
    tiles: Array<{ label: string; value: string }>;
    insights: string[];
    flaggedLots: RietiPisaFlaggedLot[];
  } | null;
  /** Present on the Data tab; `live` is true when the sheet comes from the DEV table. */
  data: { search: string; matchingLots: number; columns: number; live: boolean } | null;
  /** The control charts are always sample data. */
  sample: true;
  updatedAt: number;
};

const MAX_FLAGGED = 40;

let state: RietiPisaContext = {
  route: "/rieti-pisa",
  view: "data",
  product: "",
  charts: null,
  data: null,
  sample: true,
  updatedAt: 0,
};

export function getRietiPisaContext(): RietiPisaContext {
  return state;
}

export function setRietiPisaView(view: RietiPisaContext["view"], product: string): void {
  state = { ...state, view, product, updatedAt: Date.now() };
}

export function setRietiPisaCharts(charts: NonNullable<RietiPisaContext["charts"]>): void {
  state = {
    ...state,
    charts: { ...charts, flaggedLots: charts.flaggedLots.slice(0, MAX_FLAGGED) },
    updatedAt: Date.now(),
  };
}

export function setRietiPisaData(data: NonNullable<RietiPisaContext["data"]>): void {
  state = { ...state, data, updatedAt: Date.now() };
}
