"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import type { BridgePackFilter } from "@/lib/bridge-api";
import type { Widget } from "@/lib/sandbox-store";
import { useBridgePackFetch } from "@/lib/use-reporting-api";

const Matrix = dynamic(() => import("../sandbox/WidgetRenderer").then((m) => m.BridgeMatrixView), { ssr: false });
const Detail = dynamic(() => import("../sandbox/WidgetRenderer").then((m) => m.BridgeTableView), { ssr: false });

const DELIVERY_COLUMNS = {
  brand: "Brand", material_no: "Material Number", material_description: "Material Description",
  batch_no: "Batch Number", po_no: "PO Number", plant_id: "Plant ID", plant_name: "Plant Name",
  req_del_date: "Requested Delivery Date", actual_del_date: "Actual Delivery Date",
  measuring_plant_name: "Delivery Measuring Site", measuring_plant_rank: "Delivery Lane Rank",
  evaluated_delivery_date: "Date Used for Calculation",
  days_late: "Days Late", status: "Status", comments: "Comments",
};
const RELEASE_COLUMNS = {
  brand: "Brand", stage: "Stage", plant_name: "Plant Name", material_number: "Material Number",
  material_description: "Material Description", batch_number: "Batch Number", ud_start_date: "UD Start Date",
  ud_expected_end_date: "UD Expected End Date", ud_actual_date: "UD Actual Date",
  days_late: "Days Late", status: "Status", comments: "Comments",
};

/** Reuse the PBIX visual renderers, with Dashboard-specific governed packs.
 * Fetch only near the viewport so tables do not compete with the first paint. */
export function AdherenceReport({ view, kind, basis, tolerance, filters, monthsBack, dates, enabled = true }: Readonly<{
  view: "delivery" | "release"; kind: "matrix" | "detail"; basis: "orig" | "upd";
  tolerance: number; filters: BridgePackFilter[]; monthsBack?: number;
  dates?: { dateStart?: string; dateEnd?: string }; enabled?: boolean;
}>) {
  const container = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [showDetail, setShowDetail] = useState(false);
  useEffect(() => {
    if (!container.current) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) { setVisible(true); observer.disconnect(); }
    }, { rootMargin: "200px" });
    observer.observe(container.current);
    return () => observer.disconnect();
  }, []);
  const delivery = view === "delivery";
  const activeKind = kind === "detail" || showDetail ? "detail" : "matrix";
  const pack = `${delivery ? "md_primary_delivery" : "ud_primary_release"}_${activeKind}`;
  const result = useBridgePackFetch(visible && enabled ? pack : null, delivery ? basis : "orig", tolerance, filters, monthsBack, dates);
  const windowLabel = dates?.dateStart && dates?.dateEnd ? `${dates.dateStart} to ${dates.dateEnd}` : `last ${monthsBack ?? 18} months`;
  const scope = `Manufacturing and packaging sites · ${windowLabel} · ${delivery
    ? basis === "upd" ? "based on updated date (original date when no update exists)" : "based on original date"
    : "based on expected QA release date"}`;
  const common = { id: pack, pos: { x: 0, y: 0, w: 12, h: 6 }, pack };
  const matrix: Extract<Widget, { kind: "bridgeMatrix" }> = {
    ...common, kind: "bridgeMatrix", rowLabel: "Plant Name",
    title: delivery ? "Delivered On Time" : "Released On Time",
    caption: `Top 8 sites by ${delivery ? "measured" : "completed"} volume · ${scope}`,
    measures: delivery ? [
      { key: "total_batches", label: "Total Batches" },
      { key: "late_batches", label: "Late Batches" },
      { key: "on_time_batches", label: "On Time Batches" },
      { key: "pct_on_time", label: "% Batches Delivered On Time", percentOf: ["on_time_batches", "late_batches"] },
    ] : [
      { key: "batches_to_be_released", label: "Batches to be Released" },
      { key: "late_released", label: "Late Released Batches" },
      { key: "on_time_released", label: "On Time Released Batches" },
      { key: "pct_on_time", label: "% Released On Time", percentOf: ["on_time_released", "late_released"] },
    ],
  };
  const labels = delivery ? DELIVERY_COLUMNS : RELEASE_COLUMNS;
  const detail: Extract<Widget, { kind: "bridgeTable" }> = {
    ...common, kind: "bridgeTable", schema_name: "po_adh", table: "txn_event_dtl_glbl",
    title: `${delivery ? "Material Delivered" : "Usage Decision"} — batch detail`,
    caption: `Up to 200 rows by days late · ${scope} · scroll horizontally for all columns`,
    columns: Object.keys(labels), columnLabels: labels,
    colorRules: { days_late: "lateness", status: "status", comments: "adherence" },
  };
  return <div ref={container} className="surface-soft mt-4 h-[520px] min-w-0 overflow-hidden flex flex-col" aria-label={activeKind === "matrix" ? matrix.title : detail.title}>
    {kind === "matrix" && <div className="flex justify-end border-b border-[var(--line)] px-4 py-2">
      <button type="button" className="text-xs text-[var(--mint)] underline underline-offset-4"
        aria-expanded={showDetail} onClick={() => setShowDetail((current) => !current)}>
        {showDetail ? "← Back to matrix" : "View batch details →"}
      </button>
    </div>}
    <div className="flex-1 min-h-0 min-w-0">
    {!visible ? <p className="p-4 text-xs text-[var(--muted)]">Report loads when in view.</p>
      : activeKind === "matrix" ? <Matrix widget={matrix} result={result} latestAtRight /> : <Detail widget={detail} result={result} />}
    </div>
  </div>;
}
