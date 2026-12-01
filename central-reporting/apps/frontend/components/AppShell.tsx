"use client";

import { usePathname } from "next/navigation";
import { useAuth } from "@/lib/auth";
import { stopVoice } from "@/lib/voice-state";
import { AgentActivity } from "./AgentActivity";
import { AppRail } from "./AppRail";
import { ChatDock } from "./ChatDock";
import { CommandPalette } from "./CommandPalette";
import { VoiceOverlay } from "./VoiceOverlay";

/**
 * Persistent app shell. Mounted once at the root layout, this keeps the
 * chat dock (and its live ChatKit + voice connection) alive across
 * route changes — without this, navigating from `/` to `/sandbox` would
 * unmount and remount the dock, orphaning any in-flight voice session.
 *
 * Hosts the Command Palette (⌘K), live Agent Activity panel, and the
 * Siri-style Voice Overlay so they're available everywhere except login.
 *
 * Source Bridge (`/bridge`) has its own, separate Claude-backed conversation
 * (upload → trace → confirm), unrelated to the Metric Warehouse ChatKit
 * agent this dock talks to — showing both at once is confusing and the
 * ChatKit dock has nothing useful to say there, so it (and the voice
 * overlay tied to the same agent) stay hidden on that route.
 */
export function AppShell() {
  const pathname = usePathname() ?? "";
  const { status } = useAuth();
  if (pathname.startsWith("/login") || status !== "authenticated") return null;
  const isSourceBridge = pathname.startsWith("/bridge");
  return (
    <>
      <AppRail />
      {!isSourceBridge && <ChatDock />}
      <CommandPalette />
      <AgentActivity />
      {!isSourceBridge && <VoiceOverlay onClose={stopVoice} />}
    </>
  );
}
