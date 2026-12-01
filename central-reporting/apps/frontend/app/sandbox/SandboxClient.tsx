"use client";

import { useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Eye, FilePlus2, Pencil } from "lucide-react";
import { useAuth } from "@/lib/auth";
import {
  autoArrangeDashboard,
  clearSandbox,
  ensureDashboardForApp,
  getSandbox,
  hydrateSandboxFromBackend,
  newDashboard,
  setActiveDashboard,
  setSandboxMeta,
  setDashboardMode,
  useSandbox,
  useSandboxSyncStatus,
} from "@/lib/sandbox-store";
import {
  activeReportPage,
  deriveReportPages,
  setSelectedPage,
  useSelectedPage,
} from "@/lib/dashboard-pages";
import { selectWidget } from "@/lib/selection-state";
import { useTheme } from "@/lib/theme-state";
import { useSummary } from "@/lib/use-reporting-api";
import { dashboardVisibleInApp, useActiveApp } from "@/lib/app-state";
import { ChatAwareContainer } from "@/components/ChatAwareContainer";
import { DashboardHeader } from "@/components/DashboardHeader";
import { Canvas } from "@/components/sandbox/Canvas";
import { ChartTools } from "@/components/sandbox/ChartTools";
import { DashboardSidebar } from "@/components/sandbox/DashboardSidebar";
import { FiltersBar } from "@/components/sandbox/FiltersBar";
import { NewWidgetMenu } from "@/components/sandbox/NewWidgetMenu";
import { ReportPageSelect } from "@/components/sandbox/ReportPageSelect";
import { PropertiesPanel } from "@/components/sandbox/PropertiesPanel";

const REFRESH_MS = 60_000;

export function SandboxClient() {
  const activeApp = useActiveApp();
  const { status, identity, signIn } = useAuth();
  const dashboard = useSandbox();
  const sync = useSandboxSyncStatus();
  const [hydrated, setHydrated] = useState(false);
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const editing = dashboard.mode !== "view";
  useTheme();

  useEffect(() => {
    if (status === "unauthenticated") void signIn(window.location.href);
  }, [status, signIn]);

  // ?open=<dashboardId> — e.g. the "View dashboard" button shown right after
  // a Source Bridge ingest (see BridgeClient.tsx) — selects the just-created
  // dashboard once it's loaded, rather than leaving the user to find it
  // themselves in the sidebar. Read only after hydration resolves:
  // hydrateSandboxFromBackend() always resets activeId to the first saved
  // dashboard, so selecting any earlier would just get overwritten.
  useEffect(() => {
    if (status !== "authenticated") return;
    setHydrated(false);
    const openId = searchParams.get("open");
    let cancelled = false;
    void hydrateSandboxFromBackend().then(() => {
      if (cancelled) return;
      if (openId && getSandbox().dashboards[openId]) {
        setActiveDashboard(openId);
        router.replace(pathname);
      }
      setHydrated(true);
    });
    return () => {
      cancelled = true;
    };
  }, [status, searchParams, router, pathname]);

  // Selection must run even when the sidebar is collapsed, hidden on mobile,
  // or absent in view mode. Wait for remote hydration before creating drafts.
  useEffect(() => {
    if (status === "authenticated" && hydrated && sync.status !== "loading") {
      ensureDashboardForApp(activeApp);
    }
  }, [status, hydrated, sync.status, activeApp, dashboard]);

  const summary = useSummary();

  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState(dashboard.title);
  useEffect(() => setTitleDraft(dashboard.title), [dashboard.title]);

  // A dashboard ingested from a multi-page report shows one source page at a
  // time. Filtering is presentational only — every store mutation still keys
  // off widget ids, so the hidden pages are never touched or dropped on save.
  const reportPages = useMemo(() => deriveReportPages(dashboard.widgets), [dashboard.widgets]);
  const selectedPage = useSelectedPage(dashboard.id);
  const activePage = activeReportPage(reportPages, selectedPage);
  // A page's widgets keep the whole dashboard's row numbers, so page 2 would
  // render below page 1's empty rows. Lift them to the top for display only;
  // Canvas adds the offset back before it writes a position.
  const pageYOffset = activePage?.widgets.length
    ? Math.min(...activePage.widgets.map((w) => w.pos.y))
    : 0;
  const widgets = useMemo(
    () =>
      activePage
        ? activePage.widgets.map((w) => ({ ...w, pos: { ...w.pos, y: w.pos.y - pageYOffset } }))
        : dashboard.widgets,
    [activePage, pageYOffset, dashboard.widgets],
  );

  // Never flash another app's dashboard while hydration/selection completes.
  if (status === "authenticated" && (!hydrated || !dashboardVisibleInApp(dashboard, activeApp))) {
    return (
      <main className="relative min-h-screen bg-[var(--ink)]">
        <ChatAwareContainer>
          <div className="px-6 lg:px-10 pb-20">
            <DashboardHeader identity={identity} isFetching={false} refreshSec={60} />
            <div className="mx-auto mt-24 max-w-[52ch] text-center">
              <div className="kicker kicker-mint">[ DASHBOARDS ]</div>
              <h1 className="mt-3 font-display text-[30px] leading-tight text-[var(--bone)]">
                Opening your space…
              </h1>
            </div>
          </div>
        </ChatAwareContainer>
      </main>
    );
  }

  if (status !== "authenticated") {
    return (
      <main className="min-h-screen flex items-center justify-center bg-[var(--ink-deep)]">
        <span className="font-mono text-[11px] tracking-[0.18em] uppercase text-[var(--muted)]">
          Verifying session…
        </span>
      </main>
    );
  }

  return (
    <main className="relative min-h-screen bg-[var(--ink)] flex">
      <div className="fixed inset-0 pointer-events-none -z-0">
        <div className="absolute inset-0 grid-paper opacity-[0.04]" />
      </div>

      {editing && <DashboardSidebar />}

      <ChatAwareContainer className="flex-1 min-w-0">
        <div className="px-6 lg:px-10 pb-20">
          <DashboardHeader
            identity={identity}
            isFetching={summary.isValidating}
            refreshSec={REFRESH_MS / 1000}
          />

          <section className="pt-8 pb-4 reveal">
            <div className="kicker">
              {`[ SPACE · ${editing ? "LIVE EDITOR" : "VIEW MODE"} ] `}
              <span className="mx-2 text-[var(--line-hi)]">/</span>
              {widgets.length === 0 ? "empty" : `${widgets.length} widget${widgets.length === 1 ? "" : "s"}`}
            </div>

            {editingTitle && editing ? (
              <input
                autoFocus
                value={titleDraft}
                onChange={(e) => setTitleDraft(e.target.value)}
                onBlur={() => { setSandboxMeta({ title: titleDraft }); setEditingTitle(false); }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") { setSandboxMeta({ title: titleDraft }); setEditingTitle(false); }
                  if (e.key === "Escape") { setTitleDraft(dashboard.title); setEditingTitle(false); }
                }}
                className="font-display text-[56px] sm:text-[72px] leading-[0.9] tracking-[-0.04em] mt-2 bg-transparent outline-none border-b border-[var(--mint)] w-full"
              />
            ) : (
              <h1
                onClick={() => editing && setEditingTitle(true)}
                className={`font-display text-[56px] sm:text-[72px] leading-[0.9] tracking-[-0.04em] mt-2 text-[var(--bone)] ${editing ? "cursor-text hover:opacity-90" : ""}`}
                title={editing ? "Click to rename" : undefined}
              >
                {dashboard.title}
              </h1>
            )}
            {dashboard.subtitle && (
              <p className="mt-3 max-w-[680px] text-[14px] text-[var(--bone-soft)] leading-snug">
                {dashboard.subtitle}
              </p>
            )}
          </section>

          <div className="mt-5 mb-4 flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => { selectWidget(null); newDashboard("Untitled space", undefined, activeApp); }}
              className="inline-flex items-center gap-1.5 rounded-md border border-[var(--mint)]/35 px-3 py-2 font-mono text-[10px] uppercase tracking-[0.14em] text-[var(--mint)] hover:bg-[var(--mint)]/10"
            >
              <FilePlus2 size={13} /> New space
            </button>
            {activePage && (
              <ReportPageSelect
                pages={reportPages.map((page) => page.name)}
                value={activePage.name}
                onChange={(name) => { selectWidget(null); setSelectedPage(dashboard.id, name); }}
              />
            )}
            <div className="ml-auto inline-flex rounded-md border border-[var(--line-hi)] p-0.5">
              <button
                onClick={() => setDashboardMode("view")}
                className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1.5 font-mono text-[10px] uppercase tracking-[0.14em] transition-colors ${!editing ? "bg-[var(--mint)]/15 text-[var(--mint)]" : "text-[var(--muted-hi)] hover:text-[var(--bone)]"}`}
              >
                <Eye size={12} /> View
              </button>
              <button
                onClick={() => setDashboardMode("edit")}
                className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1.5 font-mono text-[10px] uppercase tracking-[0.14em] transition-colors ${editing ? "bg-[var(--mint)]/15 text-[var(--mint)]" : "text-[var(--muted-hi)] hover:text-[var(--bone)]"}`}
              >
                <Pencil size={12} /> Edit
              </button>
            </div>
          </div>

          <div className="mb-4">
            <FiltersBar />
          </div>

          {editing && <ChartTools
            actions={dashboard.widgets.length > 0 ? (
              <>
                <button
                  onClick={() => autoArrangeDashboard()}
                  className="font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--mint)] hover:bg-[var(--mint)]/10 px-3 py-1.5 border border-[var(--mint)]/35 rounded-md transition-colors"
                >
                  Auto arrange
                </button>
                <button
                  onClick={() => {
                    // Scoped to the visible page when one is selected —
                    // wiping pages the canvas isn't showing would be a trap.
                    if (activePage) {
                      if (!confirm(`Clear the "${activePage.name}" report page?`)) return;
                      const ids = activePage.widgets.map((w) => w.id);
                      clearSandbox(activePage.markerId ? [...ids, activePage.markerId] : ids);
                      return;
                    }
                    if (confirm("Clear all widgets in this space?")) clearSandbox();
                  }}
                  className="font-mono text-[10.5px] tracking-[0.18em] uppercase text-[var(--muted-hi)] hover:text-[var(--coral)] px-3 py-1.5 border border-[var(--line-hi)] rounded-md transition-colors"
                >
                  {activePage ? "Clear page" : "Clear all"}
                </button>
              </>
            ) : undefined}
          >
            <NewWidgetMenu />
          </ChartTools>}

          {widgets.length === 0 ? (
            <EmptyState />
          ) : (
            <Canvas widgets={widgets} filters={dashboard.filters} editable={editing} yOffset={pageYOffset} />
          )}
        </div>
      </ChatAwareContainer>

      {editing && <PropertiesPanel />}
    </main>
  );
}

function EmptyState() {
  return (
    <div className="surface-soft p-10 text-center reveal">
      <div className="kicker">[ NOTHING HERE YET ]</div>
      <h3 className="font-display text-[40px] mt-3 text-[var(--bone)]">A blank canvas.</h3>
      <p className="mt-3 max-w-[520px] mx-auto text-[14px] text-[var(--bone-soft)] leading-snug">
        Add widgets from the menu above, drag them anywhere on the grid, resize from the corners.
        Or open the chat and ask it to build a space for one of the available metrics.
      </p>
    </div>
  );
}
