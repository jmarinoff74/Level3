"use client";

import { createContext } from "react";

/** Optional presentation scope. Apps without a provider keep the shared theme. */
export type ChartPalette = {
  text: string;
  soft: string;
  line: string;
  lineHi: string;
  surface: string;
  tooltip?: { surface: string; text: string; lineHi: string };
};
export const ChartPaletteContext = createContext<ChartPalette | null>(null);
