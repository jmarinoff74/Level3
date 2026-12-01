"use client";

import { useEffect, useState } from "react";
import { BarChart3, CreditCard, Filter, Shapes, Table2, type LucideIcon } from "lucide-react";
import {
  getLayout,
  type BridgeLayout,
  type BridgeLayoutVisual,
  type BridgeVisualCategory,
  type BridgeVisualStatus,
} from "@/lib/bridge-api";

const CATEGORY_ICON: Record<BridgeVisualCategory, LucideIcon> = {
  chart: BarChart3,
  table: Table2,
  card: CreditCard,
  filter: Filter,
  other: Shapes,
};

const STATUS_TONE: Record<BridgeVisualStatus, string> = {
  confirmed: "border-[var(--mint)]/50 bg-[var(--mint)]/10",
  needs_input: "border-[var(--amber)]/50 bg-[var(--amber)]/10",
  not_reached: "border-[var(--coral)]/50 bg-[var(--coral)]/10",
  no_fields: "border-[var(--line-hi)] bg-[var(--surface-hi)]",
};

function VisualBox({
  visual,
  pageWidth,
  pageHeight,
}: Readonly<{ visual: BridgeLayoutVisual; pageWidth: number; pageHeight: number }>) {
  const Icon = CATEGORY_ICON[visual.category];
  return (
    <div
      className={`absolute overflow-hidden rounded-[6px] border p-1.5 ${STATUS_TONE[visual.status]}`}
      style={{
        left: `${(visual.x / pageWidth) * 100}%`,
        top: `${(visual.y / pageHeight) * 100}%`,
        width: `${(visual.width / pageWidth) * 100}%`,
        height: `${(visual.height / pageHeight) * 100}%`,
      }}
      title={visual.title ?? visual.visual_type}
    >
      <div className="flex items-center gap-1 text-[10px] text-[var(--bone-soft)]">
        <Icon size={10} className="shrink-0" />
        <span className="truncate">{visual.title ?? visual.visual_type}</span>
      </div>
    </div>
  );
}

/** A "wireframe" of the original PBIX report's pages — real positions/sizes
 * from Report/Layout, each visual boxed by category (chart/table/card/
 * filter/other) and colored by whether its bound fields ended up confirmed,
 * still need input, or were never reached by a trace turn. Not a pixel-
 * accurate PowerBI render (no real chart/table data) — see
 * central_reporting_agent.bridge.pbix.layout_parser for why. */
export function OriginalReportPreview({ sessionId }: Readonly<{ sessionId: string }>) {
  const [layout, setLayout] = useState<BridgeLayout | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pageIndex, setPageIndex] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLayout(null);
    setError(null);
    setPageIndex(0);
    getLayout(sessionId)
      .then((data) => {
        if (!cancelled) setLayout(data);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  if (error) return <p className="text-[12.5px] text-[var(--coral)]">{error}</p>;
  if (!layout) return <p className="text-[12.5px] text-[var(--muted)]">Loading original report…</p>;
  if (!layout.available || layout.pages.length === 0) {
    return (
      <p className="text-[12.5px] text-[var(--muted)]">
        No visual preview available for this report — the original layout couldn&apos;t be parsed.
      </p>
    );
  }

  const page = layout.pages[Math.min(pageIndex, layout.pages.length - 1)];

  return (
    <div className="flex flex-col gap-3">
      {layout.pages.length > 1 && (
        <div className="flex flex-wrap gap-1.5">
          {layout.pages.map((p, i) => (
            <button
              key={p.name || i}
              type="button"
              onClick={() => setPageIndex(i)}
              className={`rounded-full border px-2.5 py-1 text-[11.5px] transition-colors ${
                i === pageIndex
                  ? "border-[var(--mint)] bg-[var(--mint)]/10 text-[var(--mint)]"
                  : "border-[var(--line-hi)] text-[var(--muted)] hover:text-[var(--bone-soft)]"
              }`}
            >
              {p.display_name}
            </button>
          ))}
        </div>
      )}
      <div
        className="relative w-full overflow-hidden rounded-[10px] border border-[var(--line-hi)] bg-[var(--surface-soft)]"
        style={{ aspectRatio: `${page.width} / ${page.height}` }}
      >
        {page.visuals.map((visual, i) => (
          <VisualBox
            key={visual.id || `${visual.x}-${visual.y}-${i}`}
            visual={visual}
            pageWidth={page.width}
            pageHeight={page.height}
          />
        ))}
      </div>
    </div>
  );
}
