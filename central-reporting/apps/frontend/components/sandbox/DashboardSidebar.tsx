"use client";

/**
 * Left rail listing every saved dashboard. New / Duplicate / Rename /
 * Delete actions. Click a row to switch. Subtle "modified just now" hint
 * under the active one.
 */

import { Copy, FilePlus2, PanelLeftClose, PanelLeftOpen, Pencil, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import {
  deleteAllDashboards,
  deleteDashboard,
  duplicateDashboard,
  newDashboard,
  renameDashboard,
  setActiveDashboard,
  useSandboxState,
  useSandboxSyncStatus,
} from "@/lib/sandbox-store";
import { dashboardVisibleInApp, useActiveApp } from "@/lib/app-state";

export function DashboardSidebar() {
  const s = useSandboxState();
  const sync = useSandboxSyncStatus();
  const activeApp = useActiveApp();
  // The list is scoped to the active APPLICATION: bridge (ingested PowerBI)
  // dashboards belong to Order Adherence, metric dashboards to MetriqHub;
  // Explicitly scoped empty drafts stay with their creating application.
  const visibleOrder = s.order.filter((id) => dashboardVisibleInApp(s.dashboards[id], activeApp));

  const [collapsed, setCollapsed] = useState(true);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [confirmingDeleteAll, setConfirmingDeleteAll] = useState(false);

  useEffect(() => {
    try { setCollapsed(window.localStorage.getItem("takgen-dashboard-sidebar") !== "expanded"); } catch { /* default collapsed */ }
  }, []);

  const toggle = () => {
    setCollapsed((value) => {
      const next = !value;
      try { window.localStorage.setItem("takgen-dashboard-sidebar", next ? "collapsed" : "expanded"); } catch { /* ignore */ }
      return next;
    });
  };

  if (collapsed) {
    return (
      <aside
        className="hidden lg:flex flex-col items-center shrink-0 w-12 border-r border-[var(--line)] py-4 sticky top-0 self-start"
        style={{ height: "calc(100vh - 0px)" }}
      >
        <button
          onClick={toggle}
          title="Expand spaces list"
          aria-label="Expand spaces list"
          className="p-2 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)] transition-colors"
        >
          <PanelLeftOpen size={16} />
        </button>
        <span className="mt-4 inline-block h-2 w-2 rounded-full bg-[var(--mint)]" title="Active space" />
      </aside>
    );
  }

  return (
    <aside
      className="hidden lg:flex flex-col shrink-0 w-[240px] border-r border-[var(--line)] py-4 px-2 sticky top-0 self-start"
      style={{ height: "calc(100vh - 0px)" }}
    >
      <div className="px-2 mb-1 flex items-center justify-between">
        <span className="kicker">[ Spaces ]</span>
        <div className="flex items-center gap-0.5">
          <button
            onClick={() => {
              const d = newDashboard("Untitled space", undefined, activeApp);
              setRenamingId(d.id);
              setDraft(d.title);
            }}
            title="New space"
            className="p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)] transition-colors"
          >
            <FilePlus2 size={13} />
          </button>
          <button
            onClick={toggle}
            title="Collapse spaces list"
            aria-label="Collapse spaces list"
            className="p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)] transition-colors"
          >
            <PanelLeftClose size={13} />
          </button>
        </div>
      </div>

      {s.order.length > 1 && (
        <div className="px-2 mb-2 flex items-center justify-end gap-1">
          {confirmingDeleteAll ? (
            <>
              <button
                onClick={() => {
                  deleteAllDashboards();
                  setConfirmingDeleteAll(false);
                }}
                className="rounded-full bg-[var(--coral)] px-2 py-0.5 text-[10px] font-medium text-[var(--ink)]"
              >
                Delete all ({s.order.length})?
              </button>
              <button
                onClick={() => setConfirmingDeleteAll(false)}
                className="rounded-full border border-[var(--line-hi)] px-2 py-0.5 text-[10px] text-[var(--muted-hi)]"
              >
                Cancel
              </button>
            </>
          ) : (
            <button
              onClick={() => setConfirmingDeleteAll(true)}
              title="Delete all spaces"
              className="flex items-center gap-1 rounded-md px-1.5 py-1 text-[10px] text-[var(--muted)] hover:bg-[var(--coral)]/15 hover:text-[var(--coral)] transition-colors"
            >
              <Trash2 size={10} />
              Delete all
            </button>
          )}
        </div>
      )}

      <ul className="flex-1 min-h-0 overflow-y-auto space-y-0.5">
        {visibleOrder.map((id) => {
          const d = s.dashboards[id];
          if (!d) return null;
          const active = id === s.activeId;
          return (
            <li key={id}>
              {renamingId === id ? (
                <input
                  autoFocus
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  onBlur={() => { renameDashboard(id, draft.trim() || "Untitled"); setRenamingId(null); }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") { renameDashboard(id, draft.trim() || "Untitled"); setRenamingId(null); }
                    if (e.key === "Escape") setRenamingId(null);
                  }}
                  className="w-full bg-transparent border border-[var(--mint)] rounded-md px-2 py-1.5 text-[12.5px] text-[var(--bone)] outline-none"
                />
              ) : (
                <div
                  className={`group flex items-center gap-1.5 px-2 py-1.5 rounded-md text-[12.5px] cursor-pointer transition-colors ${
                    active
                      ? "bg-[var(--mint)]/[0.08] text-[var(--bone)]"
                      : "text-[var(--bone-soft)] hover:bg-[var(--surface-hi)]/40"
                  }`}
                  onClick={() => setActiveDashboard(id)}
                  title={d.title}
                >
                  <span className={`inline-block h-1.5 w-1.5 rounded-full shrink-0 ${active ? "bg-[var(--mint)]" : "bg-[var(--muted)]"}`} />
                  <span className="truncate flex-1">{d.title}</span>
                  <span className="opacity-0 group-hover:opacity-100 flex items-center gap-0.5 transition-opacity">
                    <button
                      onClick={(e) => { e.stopPropagation(); setRenamingId(id); setDraft(d.title); }}
                      title="Rename"
                      className="p-1 rounded text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)]"
                    >
                      <Pencil size={10} />
                    </button>
                    <button
                      onClick={(e) => { e.stopPropagation(); duplicateDashboard(id); }}
                      title="Duplicate"
                      className="p-1 rounded text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)]"
                    >
                      <Copy size={10} />
                    </button>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        if (confirm(`Delete space "${d.title}"?`)) deleteDashboard(id);
                      }}
                      title="Delete"
                      className="p-1 rounded text-[var(--muted-hi)] hover:text-[var(--coral)] hover:bg-[var(--coral)]/10"
                    >
                      <Trash2 size={10} />
                    </button>
                  </span>
                </div>
              )}
              {active && d.widgets.length > 0 && (
                <div className="px-2 pb-1 font-mono text-[9.5px] text-[var(--muted)] tracking-wider uppercase">
                  {d.widgets.length} widget{d.widgets.length === 1 ? "" : "s"}
                </div>
              )}
            </li>
          );
        })}
      </ul>

      <div className="px-2 pt-2 mt-2 border-t border-[var(--line)] font-mono text-[9.5px] text-[var(--muted)] tracking-wider uppercase">
        {sync.status === "synced" && "Saved to workspace"}
        {sync.status === "saving" && "Saving workspace"}
        {sync.status === "loading" && "Loading workspace"}
        {sync.status === "error" && "Local copy · sync issue"}
        {sync.status === "local" && "Local copy"}
      </div>
    </aside>
  );
}
