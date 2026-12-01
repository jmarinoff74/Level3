"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { DashboardClient } from "@/components/DashboardClient";
import { useActiveApp, useApps } from "@/lib/app-state";

export default function Page() {
  const router = useRouter();
  const activeApp = useActiveApp();
  const apps = useApps();
  const home = (apps.find((app) => app.id === activeApp) ?? apps[0])?.home ?? "/";
  const [initialized, setInitialized] = useState(false);

  useEffect(() => {
    // Wait for the browser's remembered app before mounting warehouse queries.
    setInitialized(true);
    if (home !== "/") {
      router.replace(`${home}${window.location.search}${window.location.hash}`);
    }
  }, [home, router]);

  if (initialized && home === "/") return <DashboardClient />;

  return (
    <main className="min-h-screen flex items-center justify-center bg-[var(--ink-deep)]" aria-busy="true">
      <span role="status" className="font-mono text-[11px] tracking-[0.18em] uppercase text-[var(--muted)]">
        Opening overview…
      </span>
    </main>
  );
}
