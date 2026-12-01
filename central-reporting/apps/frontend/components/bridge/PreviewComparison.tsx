"use client";

import { useEffect, useState } from "react";
import { fetchSavedDashboards, type SavedDashboard } from "@/lib/api";
import type { Widget } from "@/lib/sandbox-store";
import { WidgetRenderer } from "@/components/WidgetRenderer";
import { CoverageSummary } from "./CoverageSummary";
import { OriginalReportPreview } from "./OriginalReportPreview";

type BridgeDashboardShape = { widgets: Widget[] };

/** Side-by-side congruency check: the original report's wireframe next to
 * the actually-ingested static-snapshot dashboard, so the user can see how
 * much of the original made it over 1:1 before (or after) trusting it. */
export function PreviewComparison({
  sessionId,
  dashboardId,
}: Readonly<{ sessionId: string; dashboardId: string | null }>) {
  const [dashboard, setDashboard] = useState<SavedDashboard<BridgeDashboardShape> | null>(null);
  const [dashboardError, setDashboardError] = useState<string | null>(null);

  useEffect(() => {
    if (!dashboardId) {
      setDashboard(null);
      setDashboardError(null);
      return;
    }
    let cancelled = false;
    setDashboard(null);
    setDashboardError(null);
    fetchSavedDashboards<BridgeDashboardShape>()
      .then((all) => {
        if (cancelled) return;
        const match = all.find((d) => d.id === dashboardId) ?? null;
        setDashboard(match);
        if (!match) setDashboardError("Ingested dashboard not found — it may have been deleted.");
      })
      .catch((err) => {
        if (!cancelled) setDashboardError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [dashboardId]);

  const firstWidget = dashboard?.dashboard?.widgets?.[0];
  const widgetTree = firstWidget && firstWidget.kind === "staticSnapshot" ? firstWidget.widgetTree : null;

  return (
    <div className="flex flex-col gap-4">
      <CoverageSummary sessionId={sessionId} />
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="min-w-0">
          <div className="kicker mb-2">[ Original report ]</div>
          <OriginalReportPreview sessionId={sessionId} />
        </div>
        <div className="min-w-0">
          <div className="kicker mb-2">[ Ingested dashboard ]</div>
          {!dashboardId && (
            <p className="text-[12.5px] text-[var(--muted)]">
              Not ingested yet — confirm the remaining mappings, then ingest to see it here.
            </p>
          )}
          {dashboardId && dashboardError && <p className="text-[12.5px] text-[var(--coral)]">{dashboardError}</p>}
          {dashboardId && !dashboard && !dashboardError && (
            <p className="text-[12.5px] text-[var(--muted)]">Loading ingested dashboard…</p>
          )}
          {widgetTree && (
            <div className="max-h-[600px] overflow-y-auto rounded-[10px] border border-[var(--line-hi)] bg-[var(--surface-soft)] p-3">
              <WidgetRenderer node={widgetTree} />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
