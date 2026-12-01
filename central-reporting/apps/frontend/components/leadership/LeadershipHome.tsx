"use client";

/**
 * The GSQ Leadership application's homepage — the executive surface.
 *
 * Deliberately not a KPI wall: a leader already knows the metrics. Every panel
 * answers a decision question instead ("where am I behind", "what needs me",
 * "what is slipping"), and each one is a starting point for the assistant
 * rather than the destination.
 *
 * All figures are synthetic demo data served by the `gsq_leadership` domain
 * through the generic QuerySpec contract — the same path a real domain uses.
 */

import { AlertTriangle, Plane } from "lucide-react";
import { useMemo } from "react";
import { ChatAwareContainer } from "@/components/ChatAwareContainer";
import { DashboardHeader } from "@/components/DashboardHeader";
import { useAuth } from "@/lib/auth";
import { useDomainQuery } from "@/lib/use-reporting-api";

const DOMAIN = "gsq_leadership";
type Row = Record<string, unknown>;

const STATUS_TONE: Record<string, { dot: string; text: string; bg: string }> = {
  "On Track": { dot: "bg-[var(--mint)]", text: "text-[var(--mint)]", bg: "bg-[var(--mint)]/10" },
  "At Risk": { dot: "bg-amber-400", text: "text-amber-400", bg: "bg-amber-400/10" },
  "Off Track": { dot: "bg-red-400", text: "text-red-400", bg: "bg-red-400/10" },
};

/** Hand a question to the assistant — the same window event the other app
 * homes use, so the dock opens and the active domain assistant answers. */
function ask(prompt: string) {
  window.dispatchEvent(new CustomEvent("takgen:ask-ai", { detail: { prompt } }));
}

function tone(status: unknown) {
  return STATUS_TONE[String(status)] ?? STATUS_TONE["At Risk"];
}

function num(value: unknown): number {
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function Kicker({ children }: { children: React.ReactNode }) {
  return <div className="kicker kicker-mint">[ {children} ]</div>;
}

/** Every panel is a prompt: clicking hands the question to the assistant. */
function AskButton({ label, prompt }: { label: string; prompt: string }) {
  return (
    <button
      type="button"
      onClick={() => ask(prompt)}
      className="mt-3 inline-flex items-center gap-1.5 rounded-md border border-[var(--line-hi)] px-2.5 py-1 text-[11px] text-[var(--muted-hi)] transition-colors hover:border-[var(--mint)] hover:text-[var(--mint)]"
    >
      {label}
    </button>
  );
}

export function LeadershipHome() {
  const { identity } = useAuth();

  const scorecard = useDomainQuery(DOMAIN, { dataset: "site_scorecard", order: ["Attainment %"] });
  const slipping = useDomainQuery(DOMAIN, {
    dataset: "milestones",
    filters: [
      { column: "Slippage (Days)", op: "gt", value: 30 },
      { column: "Actual Date", op: "isnull" },
    ],
    order: ["-Slippage (Days)"],
    limit: 5,
  });
  const sites = useMemo(() => (scorecard.data?.rows ?? []) as Row[], [scorecard.data]);

  // A failed fetch must never look like a healthy portfolio of zeros — that is
  // indistinguishable from real data and worse than an obvious error.
  const queries = [scorecard, slipping];
  const loadError = queries.map((q) => q.error as Error | undefined).find(Boolean);
  const loading = queries.some((q) => q.isLoading);
  // An expired MSAL session fails before any request leaves the browser, which
  // looks identical to a backend fault unless we say otherwise.
  const isAuthError = /msal|timed_out|token|unauthor|401/i.test(loadError?.message ?? "");

  return (
    <main className="relative min-h-screen bg-[var(--ink)]">
      <ChatAwareContainer>
      <div className="mx-auto w-full max-w-[1680px] px-5 pb-16 lg:px-8 2xl:px-10">
        <DashboardHeader identity={identity} isFetching={scorecard.isLoading} refreshSec={60} />

        <section className="relative pt-6 pb-2 reveal">
          <Kicker>GSQ LEADERSHIP</Kicker>
          <h1 className="mt-2 font-display text-[40px] leading-[0.95] tracking-[-0.03em] text-[var(--bone)] lg:text-[48px]">
            Good morning, Alan
          </h1>
          <p className="mt-2.5 text-[14px] text-[var(--muted)]">Your portfolio, this morning</p>
        </section>

        {loadError && (
          <div className="mt-4 rounded-lg border border-red-400/40 bg-red-400/10 p-4 reveal">
            <div className="flex items-center gap-2 text-[13px] font-medium text-red-400">
              <AlertTriangle size={14} /> Demo data could not be loaded
            </div>
            <p className="mt-1.5 text-[12px] text-[var(--muted)]">
              {loadError.message}
            </p>
            <p className="mt-1 text-[11px] text-[var(--muted)]">
              The figures below are placeholders, not results.{" "}
              {isAuthError
                ? "This is a sign-in problem, not a data one — your session has expired. Sign out and back in."
                : "Check that the gsq_leadership domain is registered on the backend."}
            </p>
          </div>
        )}

        {/* ---------- site roll-up: the visit entry point ---------- */}
        <section className="mt-6 reveal">
          <Kicker>WHERE YOU STAND, BY SITE</Kicker>
          <div className="font-display-stand text-[22px] mt-0.5 text-[var(--bone)]">Worst first, with the reason</div>
          <div className="mt-3 overflow-hidden rounded-lg border border-[var(--line)]">
            <table className="w-full text-[12px]">
              <thead className="bg-[var(--surface-hi)] text-[10px] uppercase tracking-wider text-[var(--muted)]">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Site</th>
                  <th className="px-3 py-2 text-left font-medium">OpU</th>
                  <th className="px-3 py-2 text-right font-medium">Attainment</th>
                  <th className="px-3 py-2 text-right font-medium">Projects</th>
                  <th className="px-3 py-2 text-right font-medium">Off track</th>
                  <th className="px-3 py-2 text-right font-medium">High risks</th>
                  <th className="px-3 py-2 text-left font-medium">Why</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {sites.map((row) => {
                  const t = tone(row["Overall Status"]);
                  const site = String(row["Site"]);
                  return (
                    <tr key={site} className="border-t border-[var(--line)] hover:bg-[var(--surface-hi)]/50">
                      <td className="px-3 py-2">
                        <span className="inline-flex items-center gap-2">
                          <span className={`h-1.5 w-1.5 rounded-full ${t.dot}`} />
                          <span className="text-[var(--bone)]">{site}</span>
                        </span>
                      </td>
                      <td className="px-3 py-2 text-[var(--muted)]">{String(row["Product OpU"] ?? "")}</td>
                      <td className={`px-3 py-2 text-right font-medium ${t.text}`}>{num(row["Attainment %"]).toFixed(1)}%</td>
                      <td className="px-3 py-2 text-right text-[var(--muted-hi)]">{num(row["Projects"])}</td>
                      <td className="px-3 py-2 text-right text-[var(--muted-hi)]">{num(row["Off Track"])}</td>
                      <td className="px-3 py-2 text-right text-[var(--muted-hi)]">{num(row["High Risks"])}</td>
                      <td className="px-3 py-2 text-[var(--muted)]">{String(row["Status Driver"] ?? "")}</td>
                      <td className="px-3 py-2 text-right">
                        <button
                          type="button"
                          onClick={() => ask(
                            `I am visiting ${site}. Prepare me: the site's status and why, its off-track projects, and any milestone slipping more than 30 days.`,
                          )}
                          className="inline-flex items-center gap-1 text-[11px] text-[var(--muted)] transition-colors hover:text-[var(--mint)]"
                        >
                          <Plane size={11} /> brief me
                        </button>
                      </td>
                    </tr>
                  );
                })}
                {!loading && sites.length === 0 && (
                  <tr className="border-t border-[var(--line)]">
                    <td colSpan={8} className="px-3 py-6 text-center text-[12px] text-[var(--muted)]">
                      {loadError ? "Could not load site data." : "No sites returned."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* ---------- slipping milestones ---------- */}
        <section className="mt-6 reveal">
          <Kicker>SLIPPING AGAINST BASELINE</Kicker>
          <div className="font-display-stand text-[20px] mt-0.5 text-[var(--bone)]">More than 30 days late, still open</div>
          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-5">
            {((slipping.data?.rows ?? []) as Row[]).map((row, index) => (
              <div key={index} className="surface-soft p-4">
                <div className="text-[11px] uppercase tracking-wider text-[var(--muted)]">{String(row["Site"])}</div>
                <div className="mt-1 text-[13px] text-[var(--bone)]">{String(row["Milestone Name"])}</div>
                <div className="mt-2 text-[20px] font-medium text-red-400">+{num(row["Slippage (Days)"])}d</div>
                <div className="mt-1 text-[11px] text-[var(--muted)]">
                  baseline {String(row["Baseline Date"])}
                </div>
              </div>
            ))}
          </div>
          <AskButton
            label="Summarise the portfolio for the leadership meeting"
            prompt="Give me the portfolio position across all sites, worst first: value attainment against target, how many projects are off track, and the reason each site has the status it has. Then summarise the two that need me, in a form I can read out in a leadership meeting."
          />
        </section>

        <p className="mt-8 text-[11px] leading-relaxed text-[var(--muted)]">
          Every figure on this page is synthetic demo data. The schema mirrors the real
          Portfolio Dashboard semantic model (SPOT-AGORA) so the experience is representative;
          the numbers are not. Nothing here is read from a Takeda system.
        </p>
      </div>
      </ChatAwareContainer>
    </main>
  );
}
