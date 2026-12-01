"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth";
import { setHomeAppConfig, setHomeSummary } from "@/lib/home-context";
import { useActiveApp, useApps } from "@/lib/app-state";
import { useTheme } from "@/lib/theme-state";
import {
  useAppConfig,
  useMetrics,
  useSummary,
} from "@/lib/use-reporting-api";
import { ChatAwareContainer } from "./ChatAwareContainer";
import { DashboardHeader } from "./DashboardHeader";
import { KpiCards } from "./KpiCards";
import { Leaderboards } from "./Leaderboards";
import { ProductsTable } from "./ProductsTable";
import { TrendChart } from "./TrendChart";

const REFRESH_MS = 60_000;

export function DashboardClient() {
  const { status, identity, signIn } = useAuth();

  useEffect(() => {
    if (status === "unauthenticated") void signIn(window.location.href);
  }, [status, signIn]);

  // --- Metric warehouse ------------------------------------------------
  const summary = useSummary();
  // Only fetch slices that have an actual recorded; catalogue-only rows can
  // otherwise dominate dashboard defaults.
  const metrics = useMetrics({ hasActual: true, limit: 200 });

  const appConfig = useAppConfig();

  useTheme();

  const [featured, setFeatured] = useState("");
  const activeApp = useActiveApp();
  const appLabel = useApps().find((a) => a.id === activeApp)?.label ?? "MetriqHub";

  const liveRows = metrics.data ?? [];
  const metricOptions = Array.from(
    new Set(liveRows.filter((row) => row.latest_actual != null).map((row) => row.metric)),
  );
  const configuredMetric = appConfig.data?.defaultFeaturedMetric ?? "";
  const defaultMetric = metricOptions.includes(configuredMetric)
    ? configuredMetric
    : metricOptions[0] ?? "";
  const activeMetric = featured || defaultMetric;
  const validOpus = Array.from(
    new Set(
      liveRows
        .filter((row) => row.metric === activeMetric && row.latest_actual != null && row.opu)
        .map((row) => row.opu as string),
    ),
  );
  const configuredOpu = appConfig.data?.defaultOpu;
  const defaultOpu = configuredOpu && validOpus.includes(configuredOpu)
    ? configuredOpu
    : validOpus[0];

  useEffect(() => {
    // Wait for appConfig to resolve before falling back to metricOptions[0] —
    // otherwise, if the metric entity list loads first, `featured` locks
    // onto whatever's alphabetically/frequency-first and never re-syncs to
    // the configured default once appConfig catches up (the `!featured`
    // guard only fires once).
    if (featured || appConfig.isLoading) return;
    if (defaultMetric) setFeatured(defaultMetric);
  }, [defaultMetric, featured, appConfig.isLoading]);

  useEffect(() => {
    if (!summary.data) return;
    setHomeSummary({
      distinctMetrics: summary.data.distinct_metrics,
      metricSlices: summary.data.metric_slices,
      brands: summary.data.brands,
      sites: summary.data.sites,
      observations: summary.data.observations,
      latestPeriod: summary.data.latest_period,
      categories: summary.data.categories.map((c) => c.value),
    });
  }, [summary.data]);

  useEffect(() => {
    if (!appConfig.data) return;
    setHomeAppConfig({
      dataSourceLabel: appConfig.data.dataSourceLabel,
      businessUnitLabel: appConfig.data.businessUnitLabel,
      defaultFeaturedMetric: appConfig.data.defaultFeaturedMetric,
      defaultOpu: appConfig.data.defaultOpu,
    });
  }, [appConfig.data]);

  const primaryError = summary.error ?? metrics.error;
  const isLoading = !primaryError && (status !== "authenticated" || summary.isLoading || metrics.isLoading);
  const isFetching = summary.isValidating || metrics.isValidating;
  const retryPrimaryData = () => {
    void Promise.all([
      summary.mutate(),
      metrics.mutate(),
    ]);
  };

  if (status !== "authenticated") {
    return (
      <main className="min-h-screen flex items-center justify-center bg-[var(--ink-deep)]">
        <span className="font-mono text-[11px] tracking-[0.18em] uppercase text-[var(--muted)]">
          Verifying session…
        </span>
      </main>
    );
  }

  const s = summary.data;
  const latestPeriod = s?.latest_period ?? "—";

  return (
    <main className="relative min-h-screen bg-[var(--ink)]">
      <div className="fixed inset-0 pointer-events-none -z-0">
        <div className="absolute inset-0 grid-paper opacity-[0.07]" />
        <div
          className="absolute inset-0"
          style={{
            background:
              "radial-gradient(60% 50% at 75% -10%, rgba(122,243,208,0.05), transparent 65%), radial-gradient(70% 60% at -10% 100%, rgba(180,160,255,0.03), transparent 65%)",
          }}
        />
      </div>

      <ChatAwareContainer>
        <div className="mx-auto w-full max-w-[2240px] px-5 pb-16 lg:px-8 2xl:px-10">
          <DashboardHeader
            identity={identity}
            isFetching={isFetching}
            refreshSec={REFRESH_MS / 1000}
          />

          <section className="pt-6 pb-4 reveal" style={{ animationDelay: "60ms" }}>
            <div className="kicker">
              {`[ ${latestPeriod} ] `}
              <span className="mx-2 text-[var(--line-hi)]">/</span>
              {` ${appConfig.data?.dataSourceLabel ?? "Metric Warehouse"} · ${appConfig.data?.businessUnitLabel ?? "Operations"}`}
            </div>
            <h1 className="mt-2 font-display text-[clamp(30px,3.1vw,50px)] leading-[1.06] tracking-[-0.03em] text-[var(--bone)]">
              {appLabel} <span className="text-[var(--mint)]">Live</span>
              {"."}
            </h1>
            <p className="mt-3 max-w-[760px] text-[15px] leading-snug text-[var(--bone-soft)]">
              {s ? (
                <>
                  {s.distinct_metrics.toLocaleString()} KPIs · {s.metric_slices.toLocaleString()} slices across{" "}
                  {s.brands.toLocaleString()} brands and {s.sites.toLocaleString()} sites ·{" "}
                  {s.observations.toLocaleString()} live metric slices.
                </>
              ) : primaryError ? (
                <>Warehouse summary is temporarily unavailable.</>
              ) : (
                <>Loading the warehouse summary…</>
              )}
              {" "}Ask the assistant anything you can't find on this page.
            </p>
          </section>

          <section className="flex min-w-0 flex-col gap-4">
            {isLoading ? (
              <SkeletonGrid />
            ) : primaryError && !metrics.data ? (
              <DashboardDataError error={primaryError} onRetry={retryPrimaryData} />
            ) : (
              <KpiCards metrics={metrics.data ?? []} />
            )}

            <TrendChart
              metricName={activeMetric}
              opu={defaultOpu}
              options={metricOptions}
              onMetricChange={setFeatured}
            />

            <Leaderboards />

            {metrics.data && <ProductsTable metrics={metrics.data} />}

            {s && (
              <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,160px),1fr))] gap-4 reveal" style={{ animationDelay: "420ms" }}>
                {s.categories.slice(0, 4).map((c) => (
                  <FactStat
                    key={c.value}
                    kicker={c.value}
                    value={c.frequency.toLocaleString()}
                    label="slices"
                  />
                ))}
              </div>
            )}

            {primaryError && metrics.data && (
              <DashboardDataError error={primaryError} onRetry={retryPrimaryData} compact />
            )}
          </section>
        </div>
      </ChatAwareContainer>
    </main>
  );
}

function FactStat({ kicker, value, label }: Readonly<{ kicker: string; value: string; label: string }>) {
  return (
    <div className="surface-soft min-w-0 overflow-hidden p-5">
      <div className="kicker truncate">{kicker}</div>
      <div className="hero-num mt-1 block max-w-full overflow-hidden text-ellipsis whitespace-nowrap text-[var(--bone)]">{value}</div>
      <div className="text-[12.5px] text-[var(--muted-hi)] mt-1.5">{label}</div>
    </div>
  );
}

function SkeletonGrid() {
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,180px),1fr))] gap-3">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="surface-soft p-5 animate-pulse">
          <div className="h-3 w-24 bg-[var(--line-hi)] rounded" />
          <div className="mt-4 h-10 w-24 bg-[var(--line-hi)] rounded" />
          <div className="mt-3 h-3 w-32 bg-[var(--line-hi)] rounded" />
        </div>
      ))}
    </div>
  );
}

function DashboardDataError({
  error,
  onRetry,
  compact = false,
}: Readonly<{ error: unknown; onRetry: () => void; compact?: boolean }>) {
  const message = error instanceof Error ? error.message : "Metric Warehouse request failed";
  return (
    <div
      className={`surface border-[var(--coral)]/40 text-[var(--coral)] ${compact ? "p-4" : "p-6"}`}
      role="alert"
    >
      <div className="font-mono text-[10.5px] tracking-[0.18em] uppercase">
        [ Data request failed ]
      </div>
      <p className="mt-2 text-[13px] normal-case text-[var(--bone-soft)]">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="mt-3 rounded-md border border-[var(--coral)]/50 px-3 py-1.5 font-mono text-[10.5px] tracking-[0.14em] uppercase hover:bg-[var(--coral)]/10"
      >
        Retry dashboard data
      </button>
    </div>
  );
}
