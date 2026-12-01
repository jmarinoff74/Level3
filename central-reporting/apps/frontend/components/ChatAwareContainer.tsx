"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { dockReservedWidth, useDockState } from "@/lib/dock-state";
import { useStudio } from "@/lib/studio-state";

/**
 * Reserves right-hand space for the side-docked chat (and its canvas pane)
 * so page content reflows next to the dock instead of sliding under it.
 * Below the lg breakpoint no side space is reserved. QC overlays the page.
 */
export function ChatAwareContainer({
  className = "",
  children,
}: Readonly<{ className?: string; children: React.ReactNode }>) {
  const [dock] = useDockState();
  const studio = useStudio();
  const pathname = usePathname();
  const isQcWorkspace = pathname === "/qc" || pathname?.startsWith("/qc/");
  const canvasVisible = !isQcWorkspace && studio.open && !!studio.widget && dock.mode !== "floating" && dock.open;
  const reserved = dockReservedWidth(dock, canvasVisible);
  const [isLg, setIsLg] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const apply = () => setIsLg(mq.matches);
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, []);
  return (
    <div
      className={`relative z-10 transition-[padding-right] duration-200 ${className}`}
      style={{ paddingRight: isLg && reserved > 0 ? `${reserved}px` : 0 }}
    >
      {children}
    </div>
  );
}
