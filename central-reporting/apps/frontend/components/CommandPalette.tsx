"use client";

/**
 * Command Palette — ⌘K / Ctrl-K from anywhere.
 *
 * Four kinds of actions:
 *   • Quick prompts ("Ask AI") — dispatch a question into the ChatKit dock.
 *   • Build templates       — call the agent's `create_dashboard` for you.
 *   • Navigate              — jump to / or /sandbox.
 *   • Reference items       — metrics, OPUs, sites, and brands from the
 *                              metric warehouse. ↩ opens chat with a focused
 *                              prompt; ⌘↩ pre-fills it.
 *
 * No external deps; fuzzy match is a tiny token scorer in this file.
 */

import {
  ArrowUpRight,
  Beaker,
  Building2,
  Command as CmdIcon,
  Compass,
  LayoutGrid,
  LineChart,
  Mic,
  Moon,
  PanelRight,
  Search,
  Sparkles,
  Sun,
  Tag,
  Wand2,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { chatPrefill, chatSend } from "@/lib/chat-bridge";
import { getDockState, useDockState } from "@/lib/dock-state";
import { clearSandbox, replaceSandbox } from "@/lib/sandbox-store";
import { useTheme } from "@/lib/theme-state";
import { useAppConfig, useEntities } from "@/lib/use-reporting-api";

type Section =
  | "ai" | "build" | "nav"
  | "metric" | "opu" | "site" | "brand"
  | "settings";

type Item = {
  id: string;
  section: Section;
  label: string;
  hint?: string;
  badge?: string;
  Icon: any;
  keywords?: string;
  run: () => void;
};

const SECTION_LABEL: Record<Section, string> = {
  ai:          "Ask the assistant",
  build:       "Build in Dashboard mode",
  nav:         "Navigate",
  metric:      "Jump to a metric",
  opu:         "Filter by OPU",
  site:        "Filter by site",
  brand:       "Filter by brand",
  settings:    "Settings",
};

const SECTION_ORDER: Section[] = [
  "ai", "build", "nav",
  "metric", "opu", "site", "brand",
  "settings",
];

export function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const router = useRouter();
  const [theme, setTheme] = useTheme();
  const [, setDock] = useDockState();
  const inputRef = useRef<HTMLInputElement>(null);

  const metrics = useEntities("metric");
  const opus    = useEntities("opu");
  const sites   = useEntities("site");
  const brands  = useEntities("brand");
  const appConfig = useAppConfig();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && (e.key === "k" || e.key === "K")) {
        e.preventDefault();
        setOpen((o) => !o);
      } else if (e.key === "Escape" && open) {
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setCursor(0);
      setTimeout(() => inputRef.current?.focus(), 10);
    }
  }, [open]);

  const items: Item[] = useMemo(() => {
    const metricNames = (metrics.data ?? []).map((m) => m.value);
    const defaultMetric = appConfig.data?.defaultFeaturedMetric || metricNames[0] || "the selected metric";
    const defaultOpu = appConfig.data?.defaultOpu || opus.data?.[0]?.value;
    const askPrompts: { label: string; q: string }[] =
      (appConfig.data?.demoPrompts ?? []).map((p) => ({ label: p.label, q: p.prompt }));
    if (askPrompts.length === 0) {
      askPrompts.push(
        {
          label: "Summarize KPI posture",
          q: "Summarize the latest KPI posture. Show which metrics have current actuals, which have targets, and the largest actual-vs-target gaps by category.",
        },
        {
          label: "Trend any metric",
          q: "Give me a trend for any available metric. Pick a metric with live actuals, explain why you chose it, and show the OPU, site, brand, range, category, and entity context behind the chart.",
        },
        {
          label: `Trend ${defaultMetric}`,
          q: `Show me ${defaultMetric} over time${defaultOpu ? ` for ${defaultOpu}` : ""}. Include the OPU, site, brand, range, category, entity, and whether the chart is aggregated or filtered.`,
        },
        {
          label: "List tracked metrics",
          q: "List the available metrics by category, including their range codes.",
        },
        {
          label: `Explain ${defaultMetric}`,
          q: `What does ${defaultMetric} measure and how should I interpret it? Cite the definition guide if available.`,
        },
      );
    }

    const buildTemplates: { label: string; hint: string; build: () => void }[] = [];
    const localTemplates = appConfig.data?.dashboardTemplates ?? [];
    for (const t of localTemplates) {
      if (typeof t.label !== "string" || !Array.isArray(t.widgets)) continue;
      const label = t.label;
      buildTemplates.push({
        label,
        hint: typeof t.hint === "string" ? t.hint : "local template",
        build: () => {
          replaceSandbox({
            title: typeof t.title === "string" ? t.title : label,
            subtitle: typeof t.subtitle === "string" ? t.subtitle : undefined,
            widgets: t.widgets as any[],
          });
          router.push("/sandbox");
        },
      });
    }
    if (buildTemplates.length === 0) {
      if (metricNames.length > 0) {
        buildTemplates.push({
          label: "Metric overview board",
          hint: metricNames.slice(0, 3).join(" + "),
          build: () => {
            replaceSandbox({
              title: "Metric overview",
              subtitle: "Current selected metrics, trend, and catalogue context.",
              widgets: [
                { kind: "kpi", metricName: metricNames[0], opu: defaultOpu },
                { kind: "trend", metricName: metricNames[0], opu: defaultOpu, variant: "area" },
                metricNames[1]
                  ? { kind: "sparkline", metricName: metricNames[1], opu: defaultOpu }
                  : { kind: "entities", entityKind: "metric" },
                metricNames[2]
                  ? { kind: "compare", metricNames: metricNames.slice(0, 3) }
                  : { kind: "metrics" },
                { kind: "note", markdown: "Generated from the current metric catalogue." },
              ],
            });
            router.push("/sandbox");
          },
        });
      }
    }

    const ITEMS: Item[] = [];

    for (const p of askPrompts) {
      ITEMS.push({
        id: "ai:" + p.label,
        section: "ai",
        label: p.label,
        hint:  "↩ to send · ⌘↩ to prefill",
        badge: "AI",
        Icon: Sparkles,
        keywords: p.q,
        run: () => { chatSend(p.q); setOpen(false); },
      });
    }

    for (const t of buildTemplates) {
      ITEMS.push({
        id: "build:" + t.label,
        section: "build",
        label: t.label,
        hint:  t.hint,
        badge: "TEMPLATE",
        Icon: Wand2,
        run: () => { t.build(); setOpen(false); },
      });
    }

    ITEMS.push(
      {
        id: "nav:/",
        section: "nav",
        label: "Overview",
        hint:  "/",
        Icon: LayoutGrid,
        run: () => { router.push("/"); setOpen(false); },
      },
      {
        id: "nav:/sandbox",
        section: "nav",
        label: "Dashboard mode",
        hint:  "durable dashboard editor",
        Icon: Beaker,
        run: () => { router.push("/sandbox"); setOpen(false); },
      },
      {
        id: "nav:chat",
        section: "nav",
        label: "Open chat dock",
        hint:  "⌘J",
        Icon: PanelRight,
        run: () => { setDock({ open: true, chatCollapsed: false, mode: "side" }); setOpen(false); },
      },
      {
        id: "nav:clear-sandbox",
        section: "nav",
        label: "Clear Dashboard mode",
        hint:  "danger",
        Icon: PanelRight,
        run: () => {
          if (confirm("Clear the current dashboard?")) clearSandbox();
          setOpen(false);
        },
      },
    );

    for (const m of metrics.data ?? []) {
      ITEMS.push({
        id: "metric:" + m.value,
        section: "metric",
        label: m.value,
        hint:  `${m.frequency} slices · ↩ plot trend`,
        badge: "KPI",
        Icon: LineChart,
        run: () => {
          chatSend(`Plot the ${m.value} trend in the inline Studio canvas without leaving this page.`);
          setDock({ open: true, chatCollapsed: false });
          setOpen(false);
        },
      });
    }

    for (const o of (opus.data ?? []).slice(0, 40)) {
      ITEMS.push({
        id: "opu:" + o.value,
        section: "opu",
        label: o.value,
        hint:  `${o.frequency} metrics`,
        badge: "OPU",
        Icon: Building2,
        run: () => {
          chatSend(`Show me the latest metrics for the ${o.value}. Plot the trends that are off-target.`);
          setOpen(false);
        },
      });
    }

    for (const s of (sites.data ?? []).slice(0, 60)) {
      ITEMS.push({
        id: "site:" + s.value,
        section: "site",
        label: s.value,
        hint:  `${s.frequency} metrics`,
        badge: "SITE",
        Icon: Building2,
        run: () => {
          chatSend(`What metrics do we track at ${s.value}? Show me their latest values.`);
          setOpen(false);
        },
      });
    }

    for (const b of (brands.data ?? []).slice(0, 60)) {
      ITEMS.push({
        id: "brand:" + b.value,
        section: "brand",
        label: b.value,
        hint:  `${b.frequency} metrics`,
        badge: "BRAND",
        Icon: Tag,
        keywords: b.value,
        run: () => {
          chatSend(`Show me the brand profile for ${b.value} — which metrics carry it, and what's tracked under it.`);
          setOpen(false);
        },
      });
    }

    ITEMS.push(
      {
        id: "set:theme",
        section: "settings",
        label: theme === "dark" ? "Switch to light mode" : "Switch to dark mode",
        Icon: theme === "dark" ? Sun : Moon,
        run: () => { setTheme(theme === "dark" ? "light" : "dark"); setOpen(false); },
      },
      {
        id: "set:voice",
        section: "settings",
        label: "Toggle chat dock",
        hint:  "⌘J",
        Icon: Mic,
        run: () => {
          const dock = getDockState();
          setDock(dock.open && dock.chatCollapsed ? { chatCollapsed: false } : { open: !dock.open, chatCollapsed: false });
          setOpen(false);
        },
      },
    );

    return ITEMS;
  }, [
    metrics.data, opus.data, sites.data, brands.data,
    appConfig.data, router, theme, setTheme, setDock,
  ]);

  const filtered = useMemo(() => filterAndScore(items, query), [items, query]);

  useEffect(() => {
    if (cursor >= filtered.length) setCursor(Math.max(0, filtered.length - 1));
  }, [filtered, cursor]);

  const grouped = useMemo(() => groupBy(filtered, (it) => it.section), [filtered]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal
      className="fixed inset-0 z-[90] flex items-start justify-center pt-[14vh] px-4 bg-[var(--ink-deep)]/70 backdrop-blur-md"
      onClick={() => setOpen(false)}
    >
      <div
        className="w-full max-w-[640px] rounded-2xl bg-[var(--ink-soft)]/95 border border-[var(--line-hi)] shadow-[0_40px_120px_-20px_rgba(0,0,0,0.7),0_0_0_1px_rgba(122,243,208,0.12)] overflow-hidden dock-pop"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-3 px-4 py-3 border-b border-[var(--line)]">
          <Search size={15} className="text-[var(--muted-hi)]" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setCursor((c) => Math.min(filtered.length - 1, c + 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setCursor((c) => Math.max(0, c - 1));
              } else if (e.key === "Enter") {
                e.preventDefault();
                filtered[cursor]?.run();
              }
            }}
            placeholder="Search metrics, OPUs, sites, brands — or ask the assistant…"
            className="flex-1 bg-transparent outline-none text-[15px] text-[var(--bone)] placeholder:text-[var(--muted)]"
          />
          <span className="font-mono text-[10px] text-[var(--muted)] tabular border border-[var(--line-hi)] rounded px-1.5 py-0.5">
            ESC
          </span>
        </div>

        <div className="max-h-[60vh] overflow-y-auto py-2">
          {filtered.length === 0 ? (
            <div className="py-14 text-center">
              <CmdIcon size={20} className="mx-auto text-[var(--muted)] opacity-50" />
              <div className="kicker mt-3">[ Nothing matches ]</div>
              <p className="mt-2 text-[12.5px] text-[var(--muted-hi)] max-w-[360px] mx-auto leading-snug">
                Try a metric, table, site, or owning group, or just type a question and hit{" "}
                <span className="font-mono text-[var(--mint)]">↩</span> to ask the assistant.
              </p>
              {query.trim() && (
                <button
                  onClick={() => { chatSend(query.trim()); setOpen(false); }}
                  className="mt-4 inline-flex items-center gap-2 font-mono text-[11px] tracking-[0.18em] uppercase px-3 py-1.5 rounded-md border border-[var(--mint)]/40 bg-[var(--mint)]/[0.08] text-[var(--mint)] hover:bg-[var(--mint)]/[0.12]"
                >
                  <Sparkles size={11} /> Ask AI · "{truncate(query, 28)}"
                </button>
              )}
            </div>
          ) : (
            SECTION_ORDER.map((s) => {
              const rows = grouped[s];
              if (!rows?.length) return null;
              return (
                <div key={s} className="px-2 py-1">
                  <div className="px-3 py-1 kicker text-[var(--muted)]">{SECTION_LABEL[s]}</div>
                  {rows.map((it) => {
                    const idx = filtered.indexOf(it);
                    return (
                      <Row
                        key={it.id}
                        item={it}
                        active={idx === cursor}
                        onHover={() => setCursor(idx)}
                        onActivate={(meta) => {
                          if (meta && it.section === "ai") {
                            chatPrefill(query.trim() || it.label);
                            setOpen(false);
                          } else {
                            it.run();
                          }
                        }}
                      />
                    );
                  })}
                </div>
              );
            })
          )}
        </div>

        <div className="flex items-center justify-between px-4 py-2 border-t border-[var(--line)] font-mono text-[10px] tracking-[0.16em] uppercase text-[var(--muted)]">
          <div className="flex items-center gap-3">
            <span><kbd className="kbd">↑</kbd><kbd className="kbd">↓</kbd> navigate</span>
            <span><kbd className="kbd">↩</kbd> run</span>
            <span><kbd className="kbd">⌘</kbd><kbd className="kbd">↩</kbd> prefill</span>
          </div>
          <div className="flex items-center gap-1.5">
            <Compass size={11} />
            <span>{filtered.length} / {items.length}</span>
          </div>
        </div>
      </div>
    </div>
  );
}

function Row({
  item, active, onHover, onActivate,
}: Readonly<{ item: Item; active: boolean; onHover: () => void; onActivate: (modifier: boolean) => void }>) {
  const Icon = item.Icon ?? ArrowUpRight;
  return (
    <button
      type="button"
      role="option"
      aria-selected={active}
      onMouseEnter={onHover}
      onClick={(e) => onActivate(e.metaKey || e.ctrlKey)}
      className={`w-full flex items-center gap-3 px-3 py-2 rounded-md text-left transition-colors ${
        active
          ? "bg-[var(--mint)]/[0.08] text-[var(--bone)]"
          : "text-[var(--bone-soft)] hover:bg-[var(--surface-hi)]/40"
      }`}
    >
      <Icon size={14} className={active ? "text-[var(--mint)]" : "text-[var(--muted-hi)]"} />
      <div className="flex-1 min-w-0">
        <div className="text-[13.5px] truncate">{item.label}</div>
        {item.hint && (
          <div className="text-[11px] text-[var(--muted-hi)] truncate font-mono">{item.hint}</div>
        )}
      </div>
      {item.badge && (
        <span className="font-mono text-[9.5px] tracking-[0.16em] uppercase text-[var(--muted)] border border-[var(--line-hi)] rounded px-1.5 py-0.5">
          {item.badge}
        </span>
      )}
      {active && <ArrowUpRight size={12} className="text-[var(--mint)]" />}
    </button>
  );
}

function filterAndScore(items: Item[], query: string): Item[] {
  const q = query.trim().toLowerCase();
  if (!q) return items;
  const tokens = q.split(/\s+/).filter(Boolean);
  const scored: { it: Item; s: number }[] = [];
  for (const it of items) {
    const hay = (it.label + " " + (it.hint ?? "") + " " + (it.keywords ?? "")).toLowerCase();
    let s = 0;
    let allHit = true;
    for (const t of tokens) {
      if (hay.includes(t)) {
        s += 10;
        if (it.label.toLowerCase().startsWith(t)) s += 5;
      } else {
        allHit = false;
        break;
      }
    }
    if (allHit) scored.push({ it, s });
  }
  scored.sort((a, b) => b.s - a.s);
  return scored.map((x) => x.it);
}

function groupBy<T, K extends string>(arr: T[], k: (t: T) => K): Record<K, T[]> {
  return arr.reduce<Record<K, T[]>>((acc, x) => {
    const key = k(x);
    (acc[key] ??= [] as T[]).push(x);
    return acc;
  }, {} as Record<K, T[]>);
}

function truncate(s: string, n: number): string {
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}
