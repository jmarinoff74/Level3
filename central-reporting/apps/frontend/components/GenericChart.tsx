"use client";

/**
 * One-time chart renderer.
 *
 * The backend assembles a full Highcharts options object and ships it
 * in a `Chart` widget node. This component does *nothing* but hand
 * that options blob to HighchartsReact. New chart kinds (heatmap,
 * scatter, stacked column, …) are pure backend work — the wire
 * contract never adds a new node type.
 */

import Highcharts from "highcharts";
// Highcharts v12: modules auto-register to window._Highcharts when imported
// as side effects in browser context. This file is loaded via next/dynamic
// with ssr:false, so window is always defined here.
import "highcharts/highcharts-more";
import "highcharts/modules/heatmap";
import "highcharts/modules/solid-gauge";
import "highcharts/modules/funnel";
import "highcharts/modules/treemap";
import "highcharts/modules/tilemap";
// Full Highcharts interaction surface for every chart in the app: the
// context-menu download/print/full-screen button (exporting), CSV/XLS/
// "view data" table entries appended to that same menu (export-data), and
// keyboard/screen-reader navigation (accessibility, otherwise Highcharts
// logs a console warning on every chart).
import "highcharts/modules/exporting";
import "highcharts/modules/export-data";
import "highcharts/modules/accessibility";
import "highcharts/modules/full-screen";
import HighchartsReact from "highcharts-react-official";
import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { ChartPaletteContext, type ChartPalette } from "@/lib/chart-palette";
import { useTheme, type Theme } from "@/lib/theme-state";
import { chartOptionsKey, cloneChartOptions, themedTooltipOptions } from "@/lib/chart-renderer-options";
import styles from "./GenericChart.module.css";

type Props = Readonly<{ options: Highcharts.Options }>;

// export-data registers this runtime API, but Highcharts' bundled public
// Exporting declaration currently omits it.
type DataExporting = Highcharts.Exporting & { hideData: () => void };

export function GenericChart({ options }: Props) {
  const ref = useRef<HighchartsReact.RefObject>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const backButtonRef = useRef<HTMLButtonElement>(null);
  const [tableVisible, setTableVisible] = useState(false);
  const [theme] = useTheme();
  const palette = useContext(ChartPaletteContext);
  const themedOptions = useMemo(() => withTheme(options, theme, palette), [options, theme, palette]);

  // Callers rebuild their options object on every render, and
  // highcharts-react compares by identity — so every parent re-render
  // (properties panel input, filter change, store tick) triggered an
  // animated chart.update() and the chart visibly flickered. Reuse the
  // previous object whenever the CONTENT is unchanged so Highcharts only
  // updates when something actually differs, including formatter closures.
  const lastJson = useRef<string>("");
  const lastOptions = useRef<Highcharts.Options | null>(null);
  const stableOptions = useMemo(() => {
    const json = chartOptionsKey(themedOptions);
    if (json !== lastJson.current || lastOptions.current === null) {
      lastJson.current = json;
      lastOptions.current = themedOptions;
    }
    return lastOptions.current;
  }, [themedOptions]);

  useEffect(() => {
    const chart = ref.current?.chart;
    if (!chart) return;
    const unbindView = Highcharts.addEvent(chart, "afterViewData", () => {
      setTableVisible(true);
      const table = hostRef.current?.querySelector<HTMLElement>(".highcharts-data-table");
      if (table) {
        table.tabIndex = 0;
        table.setAttribute("role", "region");
        table.setAttribute("aria-label", "Chart data table, scroll to see all rows and columns");
      }
    });
    const unbindHide = Highcharts.addEvent(chart, "afterHideData", () => setTableVisible(false));
    return () => { unbindView(); unbindHide(); };
  }, []);

  useEffect(() => {
    if (tableVisible) backButtonRef.current?.focus();
  }, [tableVisible]);

  // Reflow on container resize so the chart fills the canvas pane
  // smoothly when the user drags the dock width.
  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;

    const resizeChart = () => {
      const chart = ref.current?.chart;
      if (!chart) return;
      const width = Math.floor(host.clientWidth);
      const height = Math.floor(host.clientHeight);
      if (width > 0 && height > 0) chart.setSize(width, height, false);
    };

    const frame = window.requestAnimationFrame(resizeChart);
    if (typeof ResizeObserver === "undefined") {
      return () => window.cancelAnimationFrame(frame);
    }

    const ro = new ResizeObserver(resizeChart);
    ro.observe(host);
    return () => {
      window.cancelAnimationFrame(frame);
      ro.disconnect();
    };
  }, [themedOptions]);

  return (
    <div ref={hostRef} className={styles.host}>
      <HighchartsReact ref={ref} highcharts={Highcharts} options={stableOptions} />
      {tableVisible && <div className={styles.tableToolbar}>
        <span>Chart data</span>
        <button ref={backButtonRef} type="button" onClick={() => {
          (ref.current?.chart.exporting as DataExporting | undefined)?.hideData();
          setTableVisible(false);
          hostRef.current?.querySelector<HTMLElement>(".highcharts-contextbutton")?.focus();
        }}>Back to chart</button>
      </div>}
    </div>
  );
}

function withTheme(options: Highcharts.Options, theme: Theme, override: ChartPalette | null): Highcharts.Options {
  const palette: ChartPalette = override ?? (theme === "light"
    ? {
        text: "#161310",
        soft: "#6f6557",
        line: "rgba(28,22,12,0.10)",
        lineHi: "rgba(28,22,12,0.22)",
        surface: "#ffffff",
      }
    : {
        text: "#e9e6dd",
        soft: "#b4b1a8",
        line: "#35353c",
        lineHi: "#3a3a42",
        surface: "#2c2c33",
      });

  const next = cloneChartOptions(options);
  next.chart = {
    ...(next.chart ?? {}),
    backgroundColor: "transparent",
    // No redraw animation: initial series entrance still animates, but a
    // chart.update() (live refresh, recolor) swaps cleanly instead of
    // wobbling every bar — the "flickering" the picker made obvious.
    animation: false,
  };
  const currentTitle = next.title as Highcharts.TitleOptions | undefined;
  next.title = {
    ...(currentTitle ?? {}),
    text: currentTitle?.text ?? "",
    style: { ...(currentTitle?.style ?? {}), color: palette.text },
  };
  next.subtitle = {
    ...(next.subtitle ?? {}),
    style: { ...((next.subtitle as Highcharts.SubtitleOptions | undefined)?.style ?? {}), color: palette.soft },
  };
  next.legend = {
    ...(next.legend ?? {}),
    itemStyle: {
      ...((next.legend as Highcharts.LegendOptions | undefined)?.itemStyle ?? {}),
      color: palette.soft,
      fontWeight: "normal",
    },
    itemHoverStyle: {
      ...((next.legend as Highcharts.LegendOptions | undefined)?.itemHoverStyle ?? {}),
      color: palette.text,
    },
  };
  next.tooltip = themedTooltipOptions(next.tooltip, palette.tooltip ?? palette);
  next.xAxis = themeAxes(next.xAxis, palette);
  next.yAxis = themeAxes(next.yAxis, palette);
  next.colorAxis = themeAxes(next.colorAxis, palette);
  next.exporting = {
    ...(next.exporting ?? {}),
    buttons: {
      ...(next.exporting?.buttons ?? {}),
      contextButton: {
        ...(next.exporting?.buttons?.contextButton ?? {}),
        symbolStroke: palette.soft,
        theme: { fill: "transparent", ...(next.exporting?.buttons?.contextButton?.theme ?? {}) },
      },
    },
  };
  next.navigation = {
    ...(next.navigation ?? {}),
    menuStyle: { background: palette.surface, border: `1px solid ${palette.lineHi}` },
    menuItemStyle: { color: palette.soft, fontSize: "11.5px" },
    menuItemHoverStyle: { background: palette.line, color: palette.text },
  };
  return next;
}

function themeAxes<T>(
  axis: T | T[] | undefined,
  palette: { soft: string; line: string },
): T | T[] | undefined {
  if (!axis) return axis;
  if (Array.isArray(axis)) return axis.map((item) => themeAxis(item, palette));
  return themeAxis(axis, palette);
}

function themeAxis<T>(axis: T, palette: { soft: string; line: string }): T {
  if (!axis || typeof axis !== "object") return axis;
  const current = axis as Record<string, any>;
  return {
    ...current,
    gridLineColor: palette.line,
    lineColor: palette.line,
    tickColor: palette.line,
    labels: {
      ...(current.labels ?? {}),
      style: { ...(current.labels?.style ?? {}), color: palette.soft },
    },
    title: {
      ...(current.title ?? {}),
      style: { ...(current.title?.style ?? {}), color: palette.soft },
    },
  } as T;
}
