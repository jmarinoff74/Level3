"use client";

import { useSyncExternalStore } from "react";
import { usePathname } from "next/navigation";
import { appRoute } from "./route-path";
import { getCanvasWorkspace, subscribeCanvasWorkspace } from "./canvas-workspace";

export function useCanvasWorkspace() {
  const path = appRoute(usePathname() ?? "");
  return useSyncExternalStore(subscribeCanvasWorkspace, () => getCanvasWorkspace(path), () => null);
}
