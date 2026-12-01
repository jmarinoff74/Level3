"use client";

import { ChevronDown, ChevronUp, Plus } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

// Only an explicit opt-in expands the palette: the dashboard is for reading,
// so it stays collapsed for everyone who hasn't chosen otherwise.
const STORAGE_KEY = "takgen-chart-tools-expanded";

export function ChartTools({ children, actions }: { children: ReactNode; actions?: ReactNode }) {
  const [expanded, setExpanded] = useState(false);
  // Clip the panel while it grows/shrinks, then let it overflow again so the
  // widget dropdowns inside aren't cut off by the animation wrapper.
  const [animating, setAnimating] = useState(false);

  useEffect(() => {
    try { setExpanded(window.localStorage.getItem(STORAGE_KEY) === "true"); } catch { /* optional preference */ }
  }, []);

  function toggle() {
    const next = !expanded;
    setExpanded(next);
    setAnimating(true);
    try { window.localStorage.setItem(STORAGE_KEY, String(next)); } catch { /* optional preference */ }
  }

  return (
    <section aria-label="Chart creation tools" className="mb-4">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={toggle}
          aria-expanded={expanded}
          aria-controls="dashboard-chart-tools"
          className="inline-flex items-center gap-1.5 rounded-md border border-[var(--line-hi)] px-3 py-1.5 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[var(--muted-hi)] transition-colors hover:bg-[var(--surface-hi)]/40 hover:text-[var(--bone)]"
        >
          <Plus size={13} />
          <span>Chart tools</span>
          {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </button>
        {actions && <div className="ml-auto flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      <div
        id="dashboard-chart-tools"
        inert={!expanded}
        onTransitionEnd={() => setAnimating(false)}
        className={`grid transition-all duration-300 ease-out motion-reduce:transition-none ${expanded ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0"}`}
      >
        <div className={expanded && !animating ? "overflow-visible" : "overflow-hidden"}>
          <div className="mt-2 flex flex-wrap items-center gap-2 rounded-md border border-[var(--line)] p-3">
            {children}
          </div>
        </div>
      </div>
    </section>
  );
}
