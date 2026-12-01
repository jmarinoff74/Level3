"use client";

/**
 * The thin left application rail — switch between the enabled applications
 * (see lib/app-state.ts, driven by /api/app-config). Mirrors the takOS
 * insights-center shell rail: icon-only 52px strip, tooltip labels, active app
 * highlighted, one click navigates to that app's home and re-steers the
 * assistants. With fewer than two apps there is nothing to switch, so the rail
 * stays out of the way entirely.
 */

import { Activity, FlaskConical, Gauge, LayoutGrid, PackageCheck, Presentation, ShieldCheck } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { appIdForPath, setActiveApp, useActiveApp, useApps, type AppId } from "@/lib/app-state";
import qcPalette from "./qc/QcPalette.module.css";

const APP_ICONS: Record<string, React.ReactNode> = {
  metriqhub: <Gauge size={17} />,
  po_adherence: <PackageCheck size={17} />,
  gsq_leadership: <Presentation size={17} />,
  gsq_quality: <ShieldCheck size={17} />,
  qc_showcase: <FlaskConical size={17} />,
  rieti_pisa: <Activity size={17} />,
};

function appIcon(id: AppId): React.ReactNode {
  return APP_ICONS[id] ?? <LayoutGrid size={17} />;
}

export function AppRail() {
  const router = useRouter();
  const pathname = usePathname() ?? "";
  const activeApp = useActiveApp();
  const apps = useApps();
  const visible = apps.length > 1;
  const isQcWorkspace = appIdForPath(pathname) === "qc_showcase";

  // Route → app sync, and the guard for deep links into an app this
  // deployment no longer enables: bounce them to the first enabled app's home.
  // Shared routes (/spaces, /dashboard, /sandbox) and the root entry document
  // belong to no app and preserve the remembered selection.
  useEffect(() => {
    if (apps.length === 0) return;
    const owner = appIdForPath(pathname);
    if (!owner) return;
    if (apps.some((app) => app.id === owner)) setActiveApp(owner);
    else router.replace(apps[0].home);
  }, [pathname, apps, router]);

  // Reserve the rail's width so page layouts don't slide under it.
  useEffect(() => {
    if (!visible) return;
    document.body.style.paddingLeft = "52px";
    return () => { document.body.style.paddingLeft = ""; };
  }, [visible]);

  if (!visible) return null;

  return (
    <nav
      aria-label="Applications"
      className={`${isQcWorkspace ? qcPalette.palette : ""} fixed left-0 top-0 z-[60] flex h-screen w-[52px] flex-col items-center gap-1 border-r border-[var(--line)] bg-[var(--ink)] py-3`}
    >
      <span className="mb-2 inline-block h-2 w-2 rounded-full bg-[var(--mint)]" aria-hidden />
      {apps.map((app) => {
        const active = app.id === activeApp;
        return (
          <button
            key={app.id}
            type="button"
            title={app.label}
            aria-label={app.label}
            aria-current={active ? "page" : undefined}
            onClick={() => {
              setActiveApp(app.id);
              router.push(app.home);
            }}
            className={`relative grid h-10 w-10 place-items-center rounded-lg transition-colors ${
              active
                ? isQcWorkspace ? qcPalette.railSelected : "bg-[var(--mint)]/12 text-[var(--mint)]"
                : "text-[var(--muted)] hover:bg-[var(--surface-hi)] hover:text-[var(--bone-soft)]"
            }`}
          >
            {appIcon(app.id)}
            {active && <span className={`absolute left-0 top-2 bottom-2 w-[2.5px] rounded-full ${isQcWorkspace ? qcPalette.railMarker : "bg-[var(--mint)]"}`} />}
            <span className="sr-only">{app.label}</span>
          </button>
        );
      })}
      <div className="mt-1 flex flex-col items-center gap-0.5">
        {apps.map((app) => (
          <span key={app.id} className={`font-mono text-[7.5px] tracking-widest ${app.id === activeApp ? isQcWorkspace ? qcPalette.railLabel : "text-[var(--mint)]" : "text-transparent"}`}>
            {app.shortLabel}
          </span>
        ))}
      </div>
    </nav>
  );
}
