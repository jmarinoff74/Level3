import { pushClientActivity } from "@/lib/activity-store";

/** Network + server time for one QC API operation, excluding browser paint. */
export async function timedQcRequest<T>(phase: string, canvasId: string, work: () => Promise<T>, widgetId?: string): Promise<T> {
  const started = performance.now();
  let status = "error";
  try { const result = await work(); status = "ok"; return result; }
  finally {
    const duration_ms = Math.round(performance.now() - started);
    try { pushClientActivity({ kind: "info", name: `QC ${phase}`, duration_ms,
      result: { phase, duration_ms, canvas_id: canvasId, widget_id: widgetId, status } }); } catch { /* Reporting is best effort. */ }
  }
}
