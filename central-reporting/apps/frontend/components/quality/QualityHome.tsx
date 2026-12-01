"use client";

/**
 * The GSQ Quality application's homepage — inspection readiness.
 *
 * Built around one question an executive cannot answer today: for a given lot,
 * can we produce the complete evidence chain a regulator would ask for, and how
 * long does it take? The evidence is spread across MES, TrackWise, GLIMS, MODA,
 * Maximo, LMS and SAP, so nobody owns the answer.
 *
 * All figures are synthetic demo data served by the `gsq_quality` domain
 * through the generic QuerySpec contract.
 */

import { AlertTriangle, Repeat, Siren } from "lucide-react";
import { useMemo } from "react";
import { ChatAwareContainer } from "@/components/ChatAwareContainer";
import { DashboardHeader } from "@/components/DashboardHeader";
import { useAuth } from "@/lib/auth";
import { useDomainQuery } from "@/lib/use-reporting-api";

const DOMAIN = "gsq_quality";
type Row = Record<string, unknown>;

const TONE: Record<string, { dot: string; text: string; bg: string }> = {
  Ready: { dot: "bg-[var(--mint)]", text: "text-[var(--mint)]", bg: "bg-[var(--mint)]/10" },
  "At Risk": { dot: "bg-amber-400", text: "text-amber-400", bg: "bg-amber-400/10" },
  "Not Ready": { dot: "bg-red-400", text: "text-red-400", bg: "bg-red-400/10" },
};

function tone(status: unknown) {
  return TONE[String(status)] ?? TONE["At Risk"];
}
function num(value: unknown): number {
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}
function ask(prompt: string) {
  window.dispatchEvent(new CustomEvent("takgen:ask-ai", { detail: { prompt } }));
}

function Kicker({ children }: { children: React.ReactNode }) {
  return <div className="kicker kicker-mint">[ {children} ]</div>;
}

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

export function QualityHome() {
  const { identity } = useAuth();

  const alerts = useDomainQuery(DOMAIN, { dataset: "supply_alerts", order: ["-Shortfall Days"] });
  const rft = useDomainQuery(DOMAIN, { dataset: "right_first_time", order: ["Month"] });
  const readiness = useDomainQuery(DOMAIN, { dataset: "inspection_readiness", order: ["Evidence Complete %"] });
  const sites = useMemo(() => (readiness.data?.rows ?? []) as Row[], [readiness.data]);

  const queries = [alerts, rft, readiness];
  const loadError = queries.map((q) => q.error as Error | undefined).find(Boolean);
  const isAuthError = /msal|timed_out|token|unauthor|401/i.test(loadError?.message ?? "");

  const totals = useMemo(() => {
    const rftRows = (rft.data?.rows ?? []) as Row[];
    const bySite = new Map<string, number[]>();
    for (const row of rftRows) {
      const site = String(row["Site"]);
      if (!bySite.has(site)) bySite.set(site, []);
      bySite.get(site)!.push(num(row["Right First Time %"]));
    }
    return {
      rftBySite: [...bySite.entries()]
        .map(([name, series]) => ({
          name,
          series,
          now: series[series.length - 1] ?? 0,
          delta: (series[series.length - 1] ?? 0) - (series[0] ?? 0),
        }))
        .sort((a, b) => a.now - b.now),
    };
  }, [rft.data]);

  return (
    <main className="relative min-h-screen bg-[var(--ink)]">
      <ChatAwareContainer>
        <div className="mx-auto w-full max-w-[1680px] px-5 pb-16 lg:px-8 2xl:px-10">
          <DashboardHeader identity={identity} isFetching={readiness.isLoading} refreshSec={60} />

          <section className="relative pt-6 pb-2 reveal">
            <Kicker>GSQ QUALITY &amp; SUPPLY</Kicker>
            <h1 className="mt-2 font-display text-[40px] leading-[0.95] tracking-[-0.03em] text-[var(--bone)] lg:text-[48px]">
              Good morning, Elaine
            </h1>
            <p className="mt-3 max-w-[74ch] text-[13px] leading-relaxed text-[var(--muted)]">
              Your global quality and supply in one view — what needs you today, and what you can
              do about it from here.
            </p>
          </section>

          {loadError && (
            <div className="mt-4 rounded-lg border border-red-400/40 bg-red-400/10 p-4 reveal">
              <div className="flex items-center gap-2 text-[13px] font-medium text-red-400">
                <AlertTriangle size={14} /> Demo data could not be loaded
              </div>
              <p className="mt-1.5 text-[12px] text-[var(--muted)]">{loadError.message}</p>
              <p className="mt-1 text-[11px] text-[var(--muted)]">
                The figures below are placeholders, not results.{" "}
                {isAuthError
                  ? "This is a sign-in problem — your session has expired. Sign out and back in."
                  : "Check that the gsq_quality domain is registered on the backend."}
              </p>
            </div>
          )}

          {/* ---------- proactive: this arrived, she did not ask for it ---------- */}
          {(() => {
            const rows = ((alerts.data?.rows ?? []) as Row[]).filter((a) => a["Alert Status"] === "New");
            const critical = rows.filter((a) => a["Severity"] === "Critical");
            if (critical.length === 0) return null;
            const top = critical[0];
            return (
              <section className="mt-5 reveal">
                <div className="overflow-hidden rounded-lg border border-red-400/45 bg-red-400/[0.07]">
                  <div className="flex items-center justify-between gap-3 border-b border-red-400/25 px-4 py-2">
                    <span className="inline-flex items-center gap-2 font-mono text-[10px] uppercase tracking-[0.16em] text-red-400">
                      <Siren size={13} /> Supply at risk — raised {String(top["Raised"]).slice(11, 16)} today
                    </span>
                    <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-[var(--muted)]">
                      {critical.length > 1 ? `${critical.length} critical` : "1 critical"}
                    </span>
                  </div>
                  <div className="px-4 py-4">
                    <div className="font-display-stand text-[21px] leading-snug text-[var(--bone)]">
                      {String(top["Market"])} supply of {String(top["Product"])} falls through its{" "}
                      {num(top["Minimum Cover Policy Days"])}-day minimum cover in{" "}
                      {num(top["Days of Cover Remaining"])} days.
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[11.5px]">
                      <span className="text-red-400">
                        Lot needs <span className="text-[15px] font-medium">{num(top["Projected Days To Release"])}</span> more days
                      </span>
                      <span className="text-[var(--muted)]">Decide by <span className="text-[var(--bone-soft)]">{String(top["Decision Needed By"])}</span></span>
                      <span className="text-[var(--muted)]">Owner <span className="text-[var(--bone-soft)]">{String(top["Owner"])}</span></span>
                    </div>
                    {top["Clock Conflict"] ? (
                      <p className="mt-2 text-[12px] text-amber-400">{String(top["Clock Conflict"])}.</p>
                    ) : null}
                    <div className="mt-3 rounded-md border border-[var(--line-hi)] bg-[var(--surface-hi)]/40 px-3 py-2">
                      <div className="font-mono text-[9.5px] uppercase tracking-[0.14em] text-[var(--muted)]">
                        Where this came from
                      </div>
                      <div className="mt-1 font-mono text-[11px] text-[var(--bone-soft)]">
                        {String(top["Source Records"])}
                      </div>
                      <div className="mt-1 text-[11px] text-[var(--muted)]">
                        Sent to you via {String(top["Notified Via"])} at {String(top["Notified At"]).slice(11, 16)}, before you opened this page.
                      </div>
                    </div>
                    <AskButton
                      label="What are my options?"
                      prompt={`Lot ${String(top["Lot Number"])} at ${String(top["Site"])} is holding up ${String(top["Product"])} for ${String(top["Market"])}, and cover falls through the 30-day minimum in ${num(top["Days of Cover Remaining"])} days while the lot needs ${num(top["Projected Days To Release"])}. Walk me through the options: what would expediting the investigation take, what evidence is still outstanding on that lot, and has this happened before at this site?`}
                    />
                  </div>
                </div>
              </section>
            );
          })()}

          {/* ---------- right first time, the leading indicator ---------- */}
          <section className="mt-6 reveal">
            <Kicker>RIGHT FIRST TIME</Kicker>
            <div className="font-display-stand text-[22px] mt-0.5 text-[var(--bone)]">Twelve months, by site</div>
            <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {totals.rftBySite.map((site) => {
                const falling = site.delta < 0;
                const max = 100;
                return (
                  <div key={site.name} className="surface-soft p-4">
                    <div className="flex items-baseline justify-between">
                      <span className="text-[12.5px] text-[var(--bone)]">{site.name}</span>
                      <span className={`text-[15px] font-medium ${falling ? "text-amber-400" : "text-[var(--mint)]"}`}>
                        {site.now.toFixed(1)}%
                      </span>
                    </div>
                    <div className="mt-2.5 flex h-8 items-end gap-[3px]">
                      {site.series.map((value, index) => (
                        <span
                          key={index}
                          title={`${value.toFixed(1)}%`}
                          className={`flex-1 rounded-sm ${falling ? "bg-amber-400/70" : "bg-[var(--mint)]/70"}`}
                          style={{ height: `${Math.max(((value - 70) / (max - 70)) * 100, 6)}%` }}
                        />
                      ))}
                    </div>
                    <div className={`mt-2 text-[11px] ${falling ? "text-amber-400" : "text-[var(--mint)]"}`}>
                      {site.delta >= 0 ? "+" : ""}{site.delta.toFixed(1)} pts · {falling ? "declining" : "improving"}
                    </div>
                  </div>
                );
              })}
            </div>
            <AskButton
              label="When did the decline start?"
              prompt="Chart right-first-time over the last twelve months for the sites that are declining, and tell me when the decline started and whether it is still getting worse. Which site worries you most?"
            />
          </section>

          {/* ---------- readiness by site ---------- */}
          <section className="mt-6 reveal">
            <Kicker>INSPECTION READINESS, BY SITE</Kicker>
            <div className="font-display-stand text-[22px] mt-0.5 text-[var(--bone)]">Worst first, with the reason</div>
            <div className="mt-3 overflow-hidden rounded-lg border border-[var(--line)]">
              <table className="w-full text-[12px]">
                <thead className="bg-[var(--surface-hi)] text-[10px] uppercase tracking-wider text-[var(--muted)]">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium">Site</th>
                    <th className="px-3 py-2 text-right font-medium">Evidence complete</th>
                    <th className="px-3 py-2 text-right font-medium">Missing</th>
                    <th className="px-3 py-2 text-right font-medium">Repeat devs</th>
                    <th className="px-3 py-2 text-right font-medium">Failed CAPA</th>
                    <th className="px-3 py-2 text-right font-medium">Days to assemble</th>
                    <th className="px-3 py-2 text-left font-medium">Why</th>
                  </tr>
                </thead>
                <tbody>
                  {sites.map((row) => {
                    const t = tone(row["Readiness Status"]);
                    return (
                      <tr key={String(row["Site"])} className="border-t border-[var(--line)] hover:bg-[var(--surface-hi)]/50">
                        <td className="px-3 py-2">
                          <span className="inline-flex items-center gap-2">
                            <span className={`h-1.5 w-1.5 rounded-full ${t.dot}`} />
                            <span className="text-[var(--bone)]">{String(row["Site"])}</span>
                          </span>
                        </td>
                        <td className={`px-3 py-2 text-right font-medium ${t.text}`}>{num(row["Evidence Complete %"]).toFixed(1)}%</td>
                        <td className="px-3 py-2 text-right text-[var(--muted-hi)]">{num(row["Items Missing"])}</td>
                        <td className="px-3 py-2 text-right text-[var(--muted-hi)]">{num(row["Repeat Deviations"])}</td>
                        <td className="px-3 py-2 text-right text-[var(--muted-hi)]">{num(row["Failed CAPA Effectiveness"])}</td>
                        <td className="px-3 py-2 text-right text-[var(--muted-hi)]">{num(row["Days To Assemble Pack"])}</td>
                        <td className="px-3 py-2 text-[var(--muted)]">{String(row["Status Driver"] ?? "")}</td>
                      </tr>
                    );
                  })}
                  {!readiness.isLoading && sites.length === 0 && (
                    <tr className="border-t border-[var(--line)]">
                      <td colSpan={7} className="px-3 py-6 text-center text-[12px] text-[var(--muted)]">
                        {loadError ? "Could not load readiness data." : "No sites returned."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <AskButton
              label="Which two sites need me?"
              prompt="Show inspection readiness by site, worst first: evidence completeness, items missing or expired, repeat deviations, failed CAPA effectiveness checks, and the reason each site has the status it has. Tell me which two need me."
            />
          </section>

          <p className="mt-8 text-[11px] leading-relaxed text-[var(--muted)]">
            Every figure on this page is synthetic demo data. The shape follows the real quality
            estate — evidence spread across MES, TrackWise, GLIMS, MODA, Maximo, LMS and SAP — so the
            experience is representative; the numbers are not. Nothing here is read from a Takeda system.
          </p>
        </div>
      </ChatAwareContainer>
    </main>
  );
}
