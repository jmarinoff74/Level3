"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Moon, ShieldCheck, Sun } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { Logo } from "@/components/Logo";
import { UtcClock } from "@/components/UtcClock";
import { StatusPill } from "@/components/StatusPill";
import { useTheme } from "@/lib/theme-state";
import { MoleculeCanvas } from "./MoleculeCanvas";
import { CursorReadout } from "./CursorReadout";

export default function LoginPage() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [theme, setTheme] = useTheme();
  const { status, error, isLocalDemo, signIn } = useAuth();

  // `useTheme` reads session-local browser state. Render the deterministic
  // dark-default control through hydration, then reflect the stored theme.
  // This keeps the server/client button labels and icons identical.
  useEffect(() => setMounted(true), []);
  useEffect(() => {
    // The explicit local-only auth bypass has a fixed identity and no IdP
    // redirect. Do not leave it on a faux "Redirecting to Entra" state.
    if (status === "authenticated") router.replace("/");
  }, [router, status]);
  const renderedTheme = mounted ? theme : "dark";

  const submit = () => {
    setBusy(true);
    void signIn().catch(() => setBusy(false));
  };

  return (
    <main className="relative min-h-screen overflow-hidden bg-[var(--ink-deep)]">
      <MoleculeCanvas />
      <div className="fixed inset-0 -z-0 grid-paper opacity-[0.18] pointer-events-none" />
      <div className="fixed inset-0 -z-0 noise opacity-[0.6] pointer-events-none mix-blend-overlay" />
      <div className="fixed inset-0 -z-0 pointer-events-none login-radial" />

      <header className="relative z-10 flex items-center justify-between px-8 py-6 reveal">
        <Logo />
        <div className="flex items-center gap-6">
          <StatusPill label="System Online" tone="mint" />
          <UtcClock />
          <button
            onClick={() => setTheme(renderedTheme === "dark" ? "light" : "dark")}
            title={`Switch to ${renderedTheme === "dark" ? "light" : "dark"} mode`}
            aria-label={`Switch to ${renderedTheme === "dark" ? "light" : "dark"} mode`}
            className="p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)] transition-colors"
          >
            {renderedTheme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
          </button>
        </div>
      </header>

      <section className="relative z-10 grid grid-cols-1 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)] gap-x-16 gap-y-10 items-start px-8 lg:px-14 pt-2 pb-8">
        <div className="max-w-[640px]">
          <div className="kicker mb-6 reveal" style={{ animationDelay: "60ms" }}>
            <span className="kicker-mint">[ Metric Warehouse · Operations ]</span>
            <span className="mx-3 text-[var(--line-hi)]">/</span>
            Operations Console
          </div>
          <h1 className="font-display text-[100px] sm:text-[124px] leading-[0.86] tracking-[-0.04em] text-[var(--bone)] reveal-blur" style={{ animationDelay: "120ms" }}>
            Operations.
          </h1>
          <p className="mt-7 max-w-[470px] text-[17px] text-[var(--bone-soft)] leading-snug reveal" style={{ animationDelay: "260ms" }}>
            A live operations console for teams running critical metric workflows. Sign in with your Takeda account to continue.
          </p>
        </div>

        <section className="relative reveal" style={{ animationDelay: "420ms" }}>
          <div className="surface-soft p-7 sm:p-9 backdrop-blur-sm scanlines">
            <div className="flex items-center justify-between mb-7">
              <div className="kicker">[ {isLocalDemo ? "Local demo" : "Takeda sign in"} ]</div>
              <span className="font-mono text-[10.5px] text-[var(--muted)]">{isLocalDemo ? "LOCAL" : "ENTRA"}</span>
            </div>
            <p className="text-[14px] text-[var(--bone-soft)] leading-snug">
              {isLocalDemo
                ? "This browser is using the explicitly local-only demo bypass. Open the demo to continue."
                : "The browser receives short-lived Entra access tokens. Central Reporting validates them before serving reporting data, ChatKit, voice, or saved dashboards."}
            </p>
            <button
              type="button"
              onClick={submit}
              disabled={busy || status === "loading" || status === "configuration-error"}
              className="btn-mint w-full mt-8 justify-center"
            >
              {busy ? (isLocalDemo ? "Opening local demo…" : "Redirecting to Entra…") : (isLocalDemo ? "Open local demo" : "Continue with Takeda SSO")}
              <ArrowRight size={14} strokeWidth={2.5} />
            </button>
            {error && <p className="mt-4 text-[12px] leading-snug text-[var(--coral)]" role="alert">{error}</p>}
            <div className="mt-6 flex items-center gap-2 font-mono text-[10.5px] text-[var(--muted)] tracking-wider">
              <ShieldCheck size={12} />
              ENTRA SSO · ACCESS TOKENS STAY IN SESSION STORAGE
            </div>
          </div>
          {["top-0 left-0 border-t border-l", "top-0 right-0 border-t border-r", "bottom-0 left-0 border-b border-l", "bottom-0 right-0 border-b border-r"].map((cls, i) => (
            <span key={i} className={`absolute ${cls} h-3 w-3 border-[var(--mint)]/60 pointer-events-none`} style={{ margin: "-1px" }} />
          ))}
        </section>
      </section>

      <section className="relative z-10 px-8 lg:px-14 pb-16">
        <div className="divider mb-6" />
        <div className="max-w-[620px] text-[13px] text-[var(--muted-hi)] leading-relaxed">
          Central Reporting uses the same Microsoft Entra single sign-on pattern as TakOS. Reporting data is not loaded until a valid application access token is present.
        </div>
      </section>

      <footer className="relative z-10 px-8 pb-5">
        <div className="divider mb-3" />
        <div className="flex items-center justify-between">
          <CursorReadout />
          <span className="font-mono text-[10.5px] tabular text-[var(--muted)] tracking-wider">Entra protected</span>
        </div>
      </footer>

      <style jsx>{`
        .login-radial { background: radial-gradient(60% 50% at 80% 20%, rgba(122,243,208,0.07), transparent 70%), radial-gradient(70% 60% at 10% 90%, rgba(180,160,255,0.05), transparent 70%); }
        :global(html[data-theme="light"]) .login-radial { background: radial-gradient(60% 50% at 80% 20%, rgba(13,122,96,0.10), transparent 70%), radial-gradient(70% 60% at 10% 90%, rgba(85,53,144,0.08), transparent 70%); }
      `}</style>
    </main>
  );
}
