"use client";

import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useTheme } from "@/lib/theme-state";
import {
  readOnePages, readOneWidgetData, readOneWidgets,
  type OnePage, type OneWidget, type OneWidgetData,
} from "@/lib/one-dashboarding-api";
import type { ReportVisual, ResultColumn, VisualKind, VisualResult } from "@/lib/reports-api";
import { QcFrame, QcState } from "./QcFrame";
import { VisualContent } from "./QcReportViewer";
import styles from "./QcReports.module.css";

const kinds: Partial<Record<string, VisualKind>> = {
  BAR_CHART: "BAR_CHART", STACKED_BAR_CHART: "STACKED_BAR_CHART", LINE_CHART: "LINE_CHART",
  PIE_CHART: "PIE_CHART", KPI_CARD: "KPI_CARD", TABLE: "TABLE",
};

function renderModel(widget: OneWidget, data: OneWidgetData): [ReportVisual, VisualResult] | null {
  const kind = kinds[widget.widget_kind.split("@")[0]];
  if (!kind) return null;
  const rows = data.chart_data;
  const keys = [...new Set(rows.flatMap(row => Object.keys(row)))];
  const columns: ResultColumn[] = keys.map(key => ({
    key, label: key,
    role: kind === "TABLE" ? "column" : key === "series" ? "series" : key === "value" ? "value" : "category",
  }));
  const visual: ReportVisual = {
    id: widget.widget_id, title: widget.widget_title, kind, widget_kind: widget.widget_kind,
    source_type: kind, fit: "EXACT", status: "READY", reason: null,
    grid: widget.config_metadata.layouts[0] ?? { x: 0, y: 0, w: 4, h: 4 },
    horizontal: false, donut: false, category: "category", series: "series", values: [],
    accepts_filters: [], cross_filter_targets: [], top_n: null, approximate: false, notes: [],
  };
  return [visual, {
    status: data.row_limit_applied ? "truncated" : "ok",
    columns, rows, row_count: rows.length, truncated: data.row_limit_applied,
    cached: false, applied_filters: [], skipped_filters: [],
  }];
}

type Tile = { widget: OneWidget; data?: OneWidgetData; error?: string };

export function OneDashboardView({ type }: { type: OnePage["dashboard_type"] }) {
  const [theme] = useTheme();
  const [pages, setPages] = useState<OnePage[]>([]);
  const [selected, setSelected] = useState<string>("");
  const [tiles, setTiles] = useState<Tile[]>([]);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void readOnePages(type, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setPages(result);
      setSelected(previous => result.some(page => page.dashboard_id === previous)
        ? previous : (result[0]?.dashboard_id ?? ""));
      setLoading(false);
    }, failure => {
      if (controller.signal.aborted) return;
      setError(failure);
      setLoading(false);
    });
    return () => controller.abort();
  }, [type, attempt]);
  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    void (async () => {
      try {
        const widgets = await readOneWidgets(selected, controller.signal);
        const resolved = await Promise.all(widgets.map(async widget => {
          try {
            return { widget, data: await readOneWidgetData(widget.widget_id, controller.signal) };
          } catch (failure) {
            return { widget, error: failure instanceof Error ? failure.message : "Widget data unavailable." };
          }
        }));
        if (!controller.signal.aborted) setTiles(resolved);
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure as Error);
      }
    })();
    return () => controller.abort();
  }, [selected, attempt]);
  const page = pages.find(item => item.dashboard_id === selected);
  return <QcFrame>
    <h1>{type === "SPACE" ? "Spaces" : "Dashboard"}</h1>
    <QcState loading={loading} error={error} retry={() => { setError(null); setLoading(true); setAttempt(n => n + 1); }} />
    {pages.length > 1 && <label>Page <select value={selected} onChange={event => {
      setTiles([]); setError(null); setSelected(event.target.value);
    }}>{pages.map(item => <option key={item.dashboard_id} value={item.dashboard_id}>{item.dashboard_title}</option>)}</select></label>}
    {page && <h2>{page.dashboard_title}</h2>}
    {!loading && !error && !pages.length && <p>No published pages found.</p>}
    <div className={styles.reportGrid}>{tiles.map(({ widget, data, error: widgetError }) => {
      const model = data && renderModel(widget, data);
      return <article className={styles.visual} key={widget.widget_id}
        data-wide={(widget.config_metadata.layouts[0]?.w ?? 0) >= 8 || undefined}>
        <h3>{widget.widget_title}</h3>
        {widgetError ? <p role="alert">{widgetError}</p> : data?.config?.content ? <p>{data.config.content}</p>
          : !model ? <p>Unsupported widget type.</p>
          : !model[1].rows.length ? <p>No data.</p>
          : <VisualContent visual={model[0]} result={model[1]} dark={theme === "dark"} selected={undefined} />}
        {data?.row_limit_applied && <p>Showing a limited set of rows.</p>}
      </article>;
    })}</div>
  </QcFrame>;
}

export function DashboardingSource({ type, children }: { type: OnePage["dashboard_type"]; children: React.ReactNode }) {
  const params = useSearchParams();
  return params.get("source") === "one" ? <OneDashboardView type={type} /> : children;
}
