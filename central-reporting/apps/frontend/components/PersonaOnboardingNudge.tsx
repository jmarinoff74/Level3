"use client";

/**
 * First-run persona onboarding nudge, shared by both homepages. Renders
 * only while the current user has never completed (or skipped) onboarding;
 * "Personalize" launches the Get Started assistant's chat interview via the
 * app-wide takgen:ask-ai bus, "Not now" persists a skip server-side (so the
 * decision follows the user across devices/pods, not a localStorage flag).
 * Any persona-fetch failure renders nothing — defaults everywhere.
 */

import { useState } from "react";
import { setPersonaOnboarding } from "@/lib/api";
import { usePersona } from "@/lib/use-reporting-api";

const KICKOFF_PROMPT = "Let's start my onboarding interview — set up my persona.";

export default function PersonaOnboardingNudge() {
  const persona = usePersona();
  const [hidden, setHidden] = useState(false);

  const summary = persona.data?.persona?.summary;
  const onboardingStatus = summary?.onboarding?.status;
  const show =
    !hidden && persona.data !== undefined && !persona.data.onboarded && onboardingStatus !== "skipped";
  if (!show) return null;

  const start = () => {
    setHidden(true);
    window.dispatchEvent(
      new CustomEvent("takgen:ask-ai", {
        detail: { prompt: KICKOFF_PROMPT, assistantId: "onboarding" },
      }),
    );
  };

  const dismiss = () => {
    setHidden(true);
    void setPersonaOnboarding("skipped").catch(() => undefined);
  };

  return (
    <div className="reveal flex items-center justify-between gap-4 rounded-xl border border-dashed border-[var(--line-hi)] bg-[rgba(122,243,208,0.05)] px-4 py-3">
      <div className="min-w-0">
        <div className="text-[13px] font-medium text-[var(--bone)]">
          Personalize your reporting agent
        </div>
        <div className="mt-0.5 text-[12px] leading-snug text-[var(--muted-hi)]">
          A 3-minute interview about your role and the metrics you watch — your homepage and
          chat suggestions adapt from day one.
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <button
          type="button"
          onClick={start}
          className="rounded-lg bg-[var(--mint)] px-3 py-1.5 font-mono text-[11px] font-semibold uppercase tracking-[0.08em] text-black transition-opacity hover:opacity-85"
        >
          Personalize
        </button>
        <button
          type="button"
          onClick={dismiss}
          className="rounded-lg px-2 py-1.5 text-[12px] text-[var(--muted)] transition-colors hover:text-[var(--bone)]"
        >
          Not now
        </button>
      </div>
    </div>
  );
}
