"use client";

import { LogOut, Moon, Search, Sun } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Logo } from "./Logo";
import { StatusPill } from "./StatusPill";
import { UtcClock } from "./UtcClock";
import { useActiveApp, useApps } from "@/lib/app-state";
import { type Identity, useAuth } from "@/lib/auth";
import { useTheme } from "@/lib/theme-state";

export function DashboardHeader({
  identity,
  isFetching,
  refreshSec,
}: {
  identity: Identity | null;
  isFetching: boolean;
  refreshSec: number;
}) {
  const { signOut } = useAuth();
  const pathname = usePathname();
  const [theme, setTheme] = useTheme();
  const activeApp = useActiveApp();
  const activeAppDef = useApps().find((a) => a.id === activeApp);
  const appLabel = activeAppDef?.label ?? "MetriqHub";
  // "Overview" means this app's own landing page. Hardcoding "/" sent every
  // app that is not Order Adherence back to MetriqHub.
  const appHome = activeAppDef?.home ?? "/";
  const initials =
    identity?.name?.split(/\s+/).map((part) => part[0]).join("").slice(0, 2).toUpperCase()
    ?? identity?.username?.split("@")[0]?.slice(0, 2).toUpperCase()
    ?? "—";

  const navLink = (href: string, label: string) => {
    const active = pathname === href || (href !== "/" && pathname?.startsWith(href));
    return (
      <Link
        href={href}
        className={
          active
            ? "text-[var(--bone)]"
            : "text-[var(--muted)] hover:text-[var(--bone-soft)] transition-colors"
        }
      >
        {label}
      </Link>
    );
  };

  return (
    <header className="relative z-10">
      <div className="flex items-center justify-between gap-6 py-4 reveal">
        <div className="flex items-center gap-6">
          <Logo />
          <span className="hidden sm:inline-flex items-center rounded-full border border-[var(--mint)]/35 bg-[var(--mint)]/10 px-2 py-0.5 font-mono text-[9.5px] tracking-[0.18em] uppercase text-[var(--mint)]">
            {appLabel}
          </span>
          <span className="hidden sm:inline-block h-6 w-px bg-[var(--line-hi)]" />
          <nav className="hidden sm:flex items-center gap-6 font-mono text-[11px] tracking-[0.18em] uppercase">
            {activeApp === "po_adherence" ? (
              <>
                {navLink("/adherence", "Dashboard")}
                {navLink("/spaces", "Spaces")}
                {navLink("/bridge", "BYOP")}
              </>
            ) : (
              <>
                {navLink(appHome, "Dashboard")}
                {navLink("/spaces", "Spaces")}
              </>
            )}
          </nav>
        </div>

        <div className="flex items-center gap-5">
          {activeApp === "metriqhub" && <button
            type="button"
            onClick={() => {
              window.dispatchEvent(
                new KeyboardEvent("keydown", { key: "k", metaKey: true, bubbles: true }),
              );
            }}
            className="hidden md:flex items-center gap-2 px-3 py-1.5 rounded-md border border-[var(--line)] bg-[var(--surface-hi)]/30 text-[var(--muted-hi)] hover:text-[var(--bone)] hover:border-[var(--bone-soft)] transition-colors cursor-pointer"
            title="Open command palette"
          >
            <Search size={13} />
            <span className="font-mono text-[11px] tracking-wider">Search metrics, OPUs, sites…</span>
            <span className="ml-3 font-mono text-[10px] text-[var(--muted)] tabular border border-[var(--line-hi)] rounded px-1.5">⌘K</span>
          </button>}

          <StatusPill
            label={isFetching ? "Refreshing" : `Live · ${refreshSec}s`}
            tone="mint"
            pulsing={isFetching}
          />
          <UtcClock />

          <button
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
            aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
            className="p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)] transition-colors"
          >
            {theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
          </button>

          {identity && (
            <div className="flex items-center gap-2 pl-3 border-l border-[var(--line-hi)]">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-full bg-[var(--bone)] text-[var(--ink)] font-mono text-[10.5px] tracking-wider">
                {initials}
              </span>
              <button
                onClick={() => { void signOut(); }}
                className="p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)]"
                title="Sign out"
              >
                <LogOut size={14} />
              </button>
            </div>
          )}
        </div>
      </div>
      <div className="divider" />
    </header>
  );
}
