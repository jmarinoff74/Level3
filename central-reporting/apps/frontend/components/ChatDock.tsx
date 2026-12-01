"use client";

import {
  Archive, CalendarRange, ChevronRight, ChevronUp, GripVertical, History, Loader2, Maximize2, MessageSquare, Mic,
  Minus, Moon, PanelRight, Plus, Sun, Trash2, X,
} from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ensureActivityStream, getActivity } from "@/lib/activity-store";
import { executeTool } from "@/lib/agent-tools";
import { chatTransport } from "@/lib/chat-api";
import type { WidgetAction } from "@/lib/chat-protocol";
import { ChatSession } from "@/lib/chat-session";
import {
  deleteSavedCanvas,
  fetchSavedCanvases,
  renderSavedCanvas,
  updateSavedCanvas,
  type ReportParams,
  type SavedCanvas,
} from "@/lib/api";
import { setSelectedAssistantId, useSelectedAssistantId } from "@/lib/assistant-state";
import { chatWorkEnded, chatWorkFailed, chatWorkStarted, registerChatBridge } from "@/lib/chat-bridge";
import {
  CANVAS_MAX_WIDTH, CANVAS_MIN_WIDTH, MAX_WIDTH, MIN_WIDTH,
  getDockState, useDockState, type DockMode,
} from "@/lib/dock-state";
import { closeCanvas, updateCanvas, useStudio } from "@/lib/studio-state";
import { useTheme } from "@/lib/theme-state";
import { useAppConfig } from "@/lib/use-reporting-api";
import { getChatAssistantConfig } from "@/lib/chat-assistant-config";
import { setThreadId as setVoiceThreadId, startVoice, useVoiceStatus } from "@/lib/voice-state";
import { ChatPanel, type ChatPanelHandle } from "./chat/ChatPanel";
import { StudioCanvas } from "./StudioCanvas";
import { VoiceButton } from "./VoiceButton";
import { quotedChatContext, setChatContext } from "@/lib/chat-context";
import { QcChatContext } from "./qc/QcChatContext";
import qcPalette from "./qc/QcPalette.module.css";
import { ChartPaletteContext } from "@/lib/chart-palette";
import { QC_DARK_CHART_PALETTE } from "./qc/qc-model";
import { qcFont } from "./qc/qc-font";
import { QcChatResult } from "./qc/QcChatResult";
import { QC_SPACE_PROMPTS } from "./qc/qc-space-prompts";
import { pushClientActivity } from "@/lib/activity-store";

/**
 * The chat dock — *one* persistent chat session across all modes.
 *
 * Layout grows depending on whether the agent canvas is open:
 *   • canvas closed → just the chat column (resizable from the left edge)
 *   • canvas open   → canvas is preserved while chat can collapse, anchored
 *     to the right viewport edge. The launcher restores chat on demand.
 *
 * Modes (side / floating / fullscreen) and "open" only change wrapper
 * classes — the ChatSession lives outside the tree, so the conversation
 * survives every UI change. Floating mode hides the canvas (it lives in
 * a tiny bubble); fullscreen mode splits the inset frame.
 */
export function ChatDock() {
  const [dock, setDock] = useDockState();
  const voiceStatus = useVoiceStatus();
  const [theme, setTheme] = useTheme();
  const studio = useStudio();
  const router = useRouter();
  const pathname = usePathname();
  const isQcWorkspace = pathname === "/qc" || pathname?.startsWith("/qc/");
  const [savedOpen, setSavedOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const panelRef = useRef<ChatPanelHandle>(null);
  // Active curated assistant, defined in backend config (appConfig.assistants).
  // Source of truth is the SHARED selection (lib/assistant-state): the app
  // rail sets it when switching applications, the composer picker sets it,
  // and voice reads the same value. The local state only exists as a
  // re-render ordering-safe fallback.
  const sharedAssistantId = useSelectedAssistantId();
  const [localAssistantId, setAssistantId] = useState<string | null>(null);
  const requestedAssistantId = sharedAssistantId ?? localAssistantId;
  const [savedItems, setSavedItems] = useState<SavedCanvas[]>([]);
  const [savedBusy, setSavedBusy] = useState(false);
  const [savedError, setSavedError] = useState<string | null>(null);
  const [reportPanelOpen, setReportPanelOpen] = useState(false);
  const [reportBusy, setReportBusy] = useState(false);
  const [reportDraft, setReportDraft] = useState<ReportParams>({});
  const [assistantPickerOpen, setAssistantPickerOpen] = useState(false);
  const appConfig = useAppConfig();
  const canvasOpenRef = useRef<string | null>(null);

  // QC starts with its exception queue or canvas in focus. Asking a question
  // opens this same persistent chat; leaving QC restores the previous app's dock.
  useEffect(() => {
    if (!isQcWorkspace) return;
    const previous = getDockState();
    setDock({ open: false });
    return () => { setChatContext(null); setDock(previous); };
  }, [isQcWorkspace, setDock]);

  const canvasVisible =
    !isQcWorkspace && studio.open && !!studio.widget && dock.mode !== "floating" && dock.open;
  const hasReportParams = Object.keys(studio.reportParams).length > 0;

  const loadSavedCanvases = useCallback(async () => {
    setSavedBusy(true);
    setSavedError(null);
    try {
      setSavedItems(await fetchSavedCanvases());
    } catch (error) {
      setSavedError(String(error));
    } finally {
      setSavedBusy(false);
    }
  }, []);

  const openSavedCanvas = useCallback(async (id: string) => {
    setSavedBusy(true);
    setSavedError(null);
    try {
      const rendered = await renderSavedCanvas(id);
      updateCanvas({ title: rendered.title, widget: rendered.widget, canvasId: rendered.id, reportParams: rendered.report_params });
      setReportDraft(rendered.report_params);
      setDock({ mode: dock.mode === "floating" ? "side" : dock.mode, open: true, chatCollapsed: true });
      setSavedOpen(false);
      void loadSavedCanvases();
    } catch (error) {
      setSavedError(String(error));
    } finally {
      setSavedBusy(false);
    }
  }, [dock.mode, loadSavedCanvases, setDock]);

  const removeSavedCanvas = useCallback(async (id: string) => {
    setSavedBusy(true);
    setSavedError(null);
    try {
      await deleteSavedCanvas(id);
      setSavedItems((items) => items.filter((item) => item.id !== id));
    } catch (error) {
      setSavedError(String(error));
    } finally {
      setSavedBusy(false);
    }
  }, []);

  const refreshCanvas = useCallback(async (canvasId: string, reportParams?: ReportParams) => {
    const rendered = await renderSavedCanvas(canvasId, reportParams);
    updateCanvas({
      title: rendered.title,
      widget: rendered.widget,
      canvasId: rendered.id,
      reportParams: rendered.report_params,
    });
    return rendered;
  }, []);

  /** Persists the draft date range/filters onto the canvas, then re-renders
   * live with them — the report-generator control that replaced the old
   * auto-update on/off toggle (see saved_canvases.py's module docstring). */
  const applyReportParams = useCallback(async () => {
    if (!studio.canvasId || reportBusy) return;
    setReportBusy(true);
    try {
      await updateSavedCanvas(studio.canvasId, { report_params: reportDraft });
      await refreshCanvas(studio.canvasId);
      void loadSavedCanvases();
      setReportPanelOpen(false);
    } catch (error) {
      setSavedError(String(error));
    } finally {
      setReportBusy(false);
    }
  }, [loadSavedCanvases, refreshCanvas, reportBusy, reportDraft, studio.canvasId]);

  // A turn that ends on a client tool call runs it here. We forward to the
  // shared executeTool which mutates the sandbox-store / canvas-store /
  // routes the user; the result resumes the turn.
  const onClientTool = useCallback(
    async ({ name, params }: { name: string; params: Record<string, unknown> }) => {
      chatWorkStarted();
      try {
        const result = await executeTool(name, params ?? {}, { router, currentPath: pathname });
        if (isQcWorkspace && (name === "update_canvas" || name === "append_canvas")) {
          // QC results live on its own Spaces page. Retain the id for the
          // chat link and follow-up tools without opening a cross-app pane.
          closeCanvas();
        }
        try {
          const parsed = JSON.parse(result.output);
          if (parsed && typeof parsed === "object") return parsed as Record<string, unknown>;
          return { ok: result.ok, value: parsed };
        } catch {
          return { ok: result.ok, output: result.output };
        }
      } finally {
        chatWorkEnded();
      }
    },
    [pathname, router, isQcWorkspace],
  );

  const configuredPrompts = appConfig.data?.demoPrompts ?? [];
  const fallbackPromptMetric = appConfig.data?.defaultFeaturedMetric || appConfig.data?.metricNames?.[0] || "an available metric";
  const fallbackPrompts = configuredPrompts.length > 0
    ? configuredPrompts
    : [
        { label: "KPI posture", prompt: "Summarize the latest KPI posture. Show which metrics have current actuals, which have targets, and the largest actual-vs-target gaps by category.", icon: "lucide:gauge" },
        { label: "Trend any metric", prompt: "Give me a trend for any available metric. Pick a metric with live actuals, explain why you chose it, and show the OPU, site, brand, range, category, and entity context behind the chart.", icon: "lucide:line-chart" },
        { label: `${fallbackPromptMetric} trend`, prompt: `Show me ${fallbackPromptMetric} over time. Include the OPU, site, brand, range, category, entity, and whether the chart is aggregated or filtered.`, icon: "lucide:line-chart" },
        { label: "List metrics", prompt: "List the available metrics by category, including range codes where available.", icon: "lucide:list" },
      ];
  // Backend-configured assistants (takgen.local.json `assistants`, or the
  // server's built-in MetriqHub/Order-Adherence pair). Selecting one in the
  // composer swaps the start-screen prompts here AND rides each message as
  // inference_options.model for server-side steering.
  const { assistants, activeAssistant, startPrompts } = getChatAssistantConfig(
    appConfig.data?.assistants ?? [], requestedAssistantId, fallbackPrompts,
  );
  const assistantId = activeAssistant?.id;
  const spacePrompts = assistantId === "qc_showcase" && (pathname === "/qc/spaces" || pathname?.startsWith("/qc/spaces/"))
    ? QC_SPACE_PROMPTS : startPrompts;
  const startGreeting =
    activeAssistant?.greeting ??
    `Ask about ${appConfig.data?.dataSourceLabel ?? "the metric warehouse"} metrics, entities, trends, definitions, and ingested report data.`;

  // One session for the app's lifetime; the tool runner is read through a ref
  // so it always sees the current route.
  const clientToolRef = useRef(onClientTool);
  clientToolRef.current = onClientTool;
  const [session] = useState(
    () =>
      new ChatSession(chatTransport, {
        measureTurn: model => model === "qc_showcase",
        onTiming: timing => pushClientActivity({ kind: "info", name: `QC ${timing.phase}`, thread_id: timing.thread_id,
          duration_ms: timing.duration_ms, result: timing }),
        quotedContext: quotedChatContext,
        runClientTool: (name, args) => clientToolRef.current({ name, params: args }),
        onTurnStart: chatWorkStarted,
        onTurnEnd: chatWorkEnded,
        onTurnError: chatWorkFailed,
        onThreadChange: setVoiceThreadId,
      }),
  );
  const chat = useSyncExternalStore(session.subscribe, session.getSnapshot, session.getSnapshot);

  const pickAssistant = useCallback((id: string) => {
    setAssistantId(id);
    // Voice sessions read the selection from the shared module state.
    setSelectedAssistantId(id);
  }, []);

  // Server-handled buttons (byop.pick_candidate etc.) round-trip through
  // /chatkit; client-handled ones (BYOP cards) act here.
  const onWidgetAction = useCallback((itemId: string, action: WidgetAction) => {
    if (action.handler !== "client") {
      void session.act(itemId, action);
      return;
    }
    const payload = action.payload ?? {};
    if (action.type === "byop.open_dashboard" && typeof payload.dashboard_id === "string") {
      router.push(`/spaces?open=${encodeURIComponent(payload.dashboard_id)}`);
      return;
    }
    if (action.type === "byop.prefill_search" && typeof payload.hint === "string") {
      setDock({ open: true, chatCollapsed: false });
      panelRef.current?.prefill(payload.hint);
    }
  }, [router, session, setDock]);

  // BYOP thread-mirror refresh: the backend writes progress widgets to the
  // store out-of-turn, so the browser only sees them if it asks. Two earlier
  // attempts gated that ask on receiving a byop_progress event whose thread_id
  // matched the on-screen thread — and both left the thread frozen, because
  // that match depends on onThreadChange having fired and on the activity
  // stream still being alive. Neither is guaranteed.
  //
  // So the poll is now unconditional while the chat is open: refresh()
  // costs one request for the current thread and is idempotent. Events are
  // kept only as the fast path, and as the completion signal.
  useEffect(() => {
    if (!dock.open || dock.chatCollapsed) return;
    ensureActivityStream();
    let lastTs = Date.now() / 1000;
    let ticks = 0;

    const timer = setInterval(() => {
      const fresh = getActivity().filter((e) => e.ts > lastTs);
      if (fresh.length) lastTs = Math.max(...fresh.map((e) => e.ts));
      const progress = fresh.filter((e) => e.kind === "byop_progress");

      // The migration's whole point is the dashboard — land the user on it
      // rather than leaving them to find a button in the thread.
      const done = progress.find(
        (e) => e.status === "ingested" && typeof e.dashboard_id === "string",
      );
      if (done) {
        void session
          .refresh()
          .finally(() => router.push(`/spaces?open=${encodeURIComponent(done.dashboard_id as string)}`));
        return;
      }

      ticks += 1;
      if (progress.length || ticks >= 2) {
        ticks = 0;
        void session.refresh();
      }
    }, 2500);
    return () => clearInterval(timer);
  }, [dock.open, dock.chatCollapsed, router, session]);

  const startNewThread = useCallback(() => {
    setChatContext(null);
    setHistoryOpen(false);
    session.newThread();
    panelRef.current?.focus();
  }, [session]);

  const toggleHistory = useCallback(() => {
    if (!historyOpen) void session.loadHistory();
    setHistoryOpen(!historyOpen);
  }, [historyOpen, session]);

  // Keep the SHARED assistant in step with the resolved one (app rail
  // switches, voice, homepage prompt buttons), so every send steers the same.
  useEffect(() => {
    if (assistantId) setSelectedAssistantId(assistantId);
  }, [assistantId]);

  // "Ask AI" affordances elsewhere in the app (e.g. the widget Properties
  // rail, the Order Adherence homepage prompts) route their instruction
  // through this chat agent — it already owns the dashboard tools and the
  // selected-widget context, so a free-text edit can rebind a widget to any
  // source (warehouse metric OR an ingested PO-adherence dataset).
  useEffect(() => {
    const onAskAi = (event: Event) => {
      const detail = (event as CustomEvent<{ prompt?: string; assistantId?: string }>).detail;
      const prompt = detail?.prompt;
      if (typeof prompt !== "string" || !prompt.trim()) return;
      // Ignore obsolete onboarding events while the interview is disabled.
      if (detail?.assistantId === "onboarding") return;
      // An explicit assistant in the event wins over the app's selection.
      const targetAssistant = detail?.assistantId || assistantId;
      if (detail?.assistantId) setSelectedAssistantId(detail.assistantId);
      setDock({ open: true, chatCollapsed: false });
      void session.send(prompt, { model: targetAssistant });
    };
    window.addEventListener("takgen:ask-ai", onAskAi);
    return () => window.removeEventListener("takgen:ask-ai", onAskAi);
  }, [assistantId, session, setDock]);

  const setMode = (m: DockMode) => setDock({ mode: m, open: true, chatCollapsed: false });
  const minimize = () => setDock(canvasVisible ? { chatCollapsed: true } : { open: false });

  // A newly opened canvas is the reporting surface. Keep it visible, but
  // collapse the chat rail so the dashboard regains that horizontal space.
  useEffect(() => {
    // The QC showcase keeps the answer in chat and opens its saved result in
    // its own Spaces route, rather than adding a second canvas beside it.
    if (isQcWorkspace) return;
    const key = studio.open && studio.widget ? studio.canvasId ?? "__unsaved__" : null;
    if (!key) {
      canvasOpenRef.current = null;
      return;
    }
    if (canvasOpenRef.current === key) return;
    canvasOpenRef.current = key;
    const mode = dock.mode === "floating" ? "side" : dock.mode;
    setDock({ mode, open: true, chatCollapsed: true });
  }, [dock.mode, setDock, studio.canvasId, studio.open, studio.widget, isQcWorkspace]);

  // Voice answers land in this thread: when voice starts, show the open canvas
  // (chat collapsed) or else the chat panel. The user can rearrange after that.
  const voiceWasIdleRef = useRef(true);
  useEffect(() => {
    const started = voiceWasIdleRef.current && voiceStatus !== "idle";
    voiceWasIdleRef.current = voiceStatus === "idle";
    if (!started) return;
    setDock(canvasVisible ? { chatCollapsed: true } : { open: true, chatCollapsed: false });
  }, [canvasVisible, setDock, voiceStatus]);

  // Every canvas is live now — replay its current report params once a
  // minute so an open canvas doesn't go stale (a fixed historical date
  // range just re-hits the query cache, no extra DB load).
  useEffect(() => {
    if (!studio.open || !studio.canvasId || isQcWorkspace) return;
    const timer = window.setInterval(() => {
      void refreshCanvas(studio.canvasId!).catch((error) => setSavedError(String(error)));
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [refreshCanvas, studio.canvasId, studio.open, isQcWorkspace]);

  useEffect(() => {
    if (savedOpen) void loadSavedCanvases();
  }, [savedOpen, loadSavedCanvases]);

  useEffect(() => {
    const onChanged = () => {
      if (savedOpen) void loadSavedCanvases();
    };
    window.addEventListener("takgen:saved-canvases-changed", onChanged);
    return () => window.removeEventListener("takgen:saved-canvases-changed", onChanged);
  }, [savedOpen, loadSavedCanvases]);

  // ---- resize handles ---------------------------------------------------

  const dragRef = useRef<{ startX: number; startW: number; target: "chat" | "canvas" } | null>(null);
  const startResize = (target: "chat" | "canvas") => (e: React.MouseEvent) => {
    e.preventDefault();
    const startW = target === "chat" ? dock.width : dock.canvasWidth;
    dragRef.current = { startX: e.clientX, startW, target };
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    const onMove = (ev: MouseEvent) => {
      if (!dragRef.current) return;
      const dx = dragRef.current.startX - ev.clientX;
      const next = dragRef.current.startW + dx;
      if (dragRef.current.target === "chat") setDock({ width: next });
      else setDock({ canvasWidth: next });
    };
    const onUp = () => {
      dragRef.current = null;
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
    };
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  };

  const resetChatWidth = () => setDock({ width: 420 });
  const resetCanvasWidth = () => setDock({ canvasWidth: 720 });

  // keyboard shortcut: ⌘/Ctrl-J toggles open
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && (e.key === "j" || e.key === "J")) {
        e.preventDefault();
        if (dock.open && dock.chatCollapsed) setDock({ chatCollapsed: false });
        else setDock({ open: !dock.open, chatCollapsed: false });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dock.chatCollapsed, dock.open, setDock]);

  // Expose chat actions to the rest of the app (CommandPalette, quick prompts).
  useEffect(() => {
    return registerChatBridge({
      // While voice is live and a canvas is up, keep the canvas in front.
      open: () => {
        if (voiceStatus !== "idle" && canvasVisible) {
          setDock({ open: true, chatCollapsed: true });
          return;
        }
        setDock({ open: true, chatCollapsed: false });
      },
      focus: () => requestAnimationFrame(() => panelRef.current?.focus()),
      prefill: (text: string) => panelRef.current?.prefill(text),
      send: (text: string) => {
        setHistoryOpen(false);
        void session.send(text, { model: assistantId });
      },
      syncThread: async (threadId: string | null) => {
        setHistoryOpen(false);
        if (threadId && threadId !== session.getSnapshot().threadId) await session.openThread(threadId);
        else await session.refresh();
      },
      // Voice questions run as ordinary turns in the open thread, under the selected assistant.
      ask: async (text: string) => {
        setHistoryOpen(false);
        await session.send(text, { model: assistantId });
      },
      threadId: () => session.getSnapshot().threadId,
    });
  }, [assistantId, canvasVisible, session, setDock, voiceStatus]);

  // ---- wrapper class per mode/state -------------------------------------

  const chatVisible = dock.open && !dock.chatCollapsed;
  const visible = dock.open && (chatVisible || canvasVisible);
  let wrapperCls = "flex overflow-hidden bg-[var(--ink-soft)] dock-pop";
  let wrapperStyle: React.CSSProperties = {};

  if (dock.mode === "side") {
    // At narrow widths QC overlays the page instead of reserving a side column.
    wrapperCls += " fixed right-0 top-0 bottom-0 border-l border-[var(--line-hi)]";
    wrapperCls += isQcWorkspace ? " z-50 lg:z-30" : " hidden lg:flex z-30";
    wrapperStyle = {
      width: `${(chatVisible ? dock.width : 0) + (canvasVisible ? dock.canvasWidth : 0)}px`,
      maxWidth: "100vw",
    };
  } else if (dock.mode === "floating") {
    wrapperCls += " fixed bottom-6 right-6 z-50 surface ring-mint";
    wrapperStyle = {
      width: "min(400px, calc(100vw - 48px))",
      height: "min(600px, calc(100dvh - 48px))",
      maxWidth: "calc(100vw - 48px)",
      maxHeight: "calc(100dvh - 48px)",
    };
  } else {
    // fullscreen
    wrapperCls += " fixed inset-4 sm:inset-8 z-50 surface";
  }

  if (!visible) wrapperCls += " hidden";

  // ---- header -----------------------------------------------------------

  const headerIconBtn =
    "p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)] transition-colors";
  const savedCanvasBtn = `${headerIconBtn} ${
    savedOpen ? "text-[var(--mint)] bg-[var(--mint)]/10" : ""
  }`;

  // Progressive disclosure for header chrome. Mode toggle + minimize are
  // load-bearing and always render. Everything else drops out as the chat
  // column narrows so nothing clips off the right edge.
  //   <  520 → drop the kicker label + separators
  //   <  470 → drop the Theme toggle
  //   <  420 → keep New-thread, History, and Saved canvases visible because
  //            the composer affordances are reduced in split/canvas mode.
  const chromeWidth = dock.mode === "floating" ? 400 : dock.width;
  const narrow = (dock.mode === "side" || dock.mode === "floating") && chromeWidth < 520;
  const veryNarrow = (dock.mode === "side" || dock.mode === "floating") && chromeWidth < 470;
  const composerVoiceCompact = (dock.mode === "side" || dock.mode === "floating") && chromeWidth < 420;

  const chatHeader = (
    <div className="flex items-center justify-between gap-2 px-3 py-2.5 border-b border-[var(--line)] bg-[var(--surface)]/60 backdrop-blur-sm shrink-0">
      <div className="flex items-center gap-2 min-w-0 flex-1">
        <span className="inline-block h-1.5 w-1.5 rounded-full bg-[var(--mint)] dot-breathe shrink-0"
              style={{ boxShadow: "0 0 10px var(--mint)" }} />
        {!narrow && (
          <span className="kicker truncate">[ Ops Assistant ]</span>
        )}
      </div>
      <div className="flex items-center gap-0.5 shrink-0">
        <button onClick={startNewThread} title="New chat" aria-label="New chat" className={headerIconBtn}>
          <Plus size={14} />
        </button>
        <button
          onClick={toggleHistory}
          title="Chat history"
          aria-label="Chat history"
          aria-pressed={historyOpen}
          className={`${headerIconBtn} ${historyOpen ? "text-[var(--mint)] bg-[var(--mint)]/10" : ""}`}
        >
          <History size={14} />
        </button>
        <button
          onClick={() => setSavedOpen((v) => !v)}
          title="Canvas library"
          aria-label="Canvas library"
          className={savedCanvasBtn}
        >
          <Archive size={14} />
        </button>
        {!veryNarrow && (
          <button
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
            className={headerIconBtn}
          >
            {theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
          </button>
        )}
        {!narrow && <span className="mx-1 h-4 w-px bg-[var(--line-hi)]" />}
        <ModeToggle mode={dock.mode} setMode={setMode} />
        <button onClick={minimize} title="Minimize (⌘/Ctrl-J)" className={`ml-0.5 ${headerIconBtn}`}>
          {dock.mode === "fullscreen" ? <X size={14} /> : <Minus size={14} />}
        </button>
      </div>
    </div>
  );

  const canvasHeader = (
    // Solid background + raised stacking: with the previous translucent
    // /60 background and no z-index, canvas content scrolling underneath
    // showed through the header and read as content overlaying the chrome.
    <div className="relative z-20 flex items-center justify-between px-4 py-2.5 border-b border-[var(--line)] bg-[var(--surface)] shrink-0">
      <div className="flex items-center gap-2 min-w-0">
        <span className="inline-block h-1.5 w-1.5 rounded-full bg-[var(--mint)] dot-breathe"
              style={{ boxShadow: "0 0 10px var(--mint)" }} />
        <span className="kicker truncate">[ CANVAS ]</span>
        {studio.title && (
          <>
            <span className="mx-1 text-[var(--line-hi)]">/</span>
            <span className="text-[12.5px] text-[var(--bone-soft)] truncate max-w-[360px]">
              {studio.title}
            </span>
          </>
        )}
      </div>
      <div className="flex items-center gap-1">
        <div className="relative">
          <button
            type="button"
            disabled={!studio.canvasId}
            onClick={() => {
              setReportDraft(studio.reportParams);
              setReportPanelOpen((v) => !v);
            }}
            title={
              studio.canvasId
                ? "Report generator: set a from/till date range and filters, applied live to every widget"
                : "Available after the canvas is saved"
            }
            className={`flex items-center gap-1.5 h-7 px-2 rounded-md border font-mono text-[9px] tracking-[0.12em] uppercase transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
              hasReportParams
                ? "border-[var(--mint)]/45 bg-[var(--mint)]/10 text-[var(--mint)]"
                : "border-[var(--line-hi)] bg-[var(--surface-hi)] text-[var(--muted-hi)]"
            }`}
          >
            <CalendarRange size={12} />
          </button>
          {reportPanelOpen && (
            <div className="absolute right-0 top-full z-20 mt-1 w-64 rounded-md border border-[var(--line-hi)] bg-[var(--surface-hi)] p-3 shadow-lg">
              <div className="kicker mb-2 text-[var(--muted-hi)]">[ REPORT PARAMS ]</div>
              <div className="grid grid-cols-2 gap-2">
                <label className="flex flex-col gap-1 text-[10px] text-[var(--muted-hi)]">
                  From
                  <input
                    type="date"
                    value={reportDraft.fromDate ?? ""}
                    onChange={(e) => setReportDraft((d) => ({ ...d, fromDate: e.target.value || undefined }))}
                    className="rounded border border-[var(--line-hi)] bg-[var(--surface-soft)] px-1.5 py-1 text-[11px] text-[var(--bone)]"
                  />
                </label>
                <label className="flex flex-col gap-1 text-[10px] text-[var(--muted-hi)]">
                  Till
                  <input
                    type="date"
                    value={reportDraft.tillDate ?? ""}
                    onChange={(e) => setReportDraft((d) => ({ ...d, tillDate: e.target.value || undefined }))}
                    className="rounded border border-[var(--line-hi)] bg-[var(--surface-soft)] px-1.5 py-1 text-[11px] text-[var(--bone)]"
                  />
                </label>
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2">
                {(["brand", "opu", "site", "category"] as const).map((field) => (
                  <input
                    key={field}
                    placeholder={field[0].toUpperCase() + field.slice(1)}
                    value={reportDraft[field] ?? ""}
                    onChange={(e) => setReportDraft((d) => ({ ...d, [field]: e.target.value || undefined }))}
                    className="rounded border border-[var(--line-hi)] bg-[var(--surface-soft)] px-1.5 py-1 text-[11px] text-[var(--bone)] placeholder:text-[var(--muted)]"
                  />
                ))}
              </div>
              <div className="mt-3 flex items-center justify-between gap-2">
                <button
                  type="button"
                  onClick={() => setReportDraft({})}
                  className="text-[10px] text-[var(--muted-hi)] underline decoration-dotted hover:text-[var(--bone)]"
                >
                  Clear
                </button>
                <button
                  type="button"
                  disabled={reportBusy}
                  onClick={() => void applyReportParams()}
                  className="flex items-center gap-1.5 rounded-md border border-[var(--mint)]/45 bg-[var(--mint)]/10 px-2.5 py-1 text-[10px] uppercase tracking-[0.1em] text-[var(--mint)] disabled:opacity-50"
                >
                  {reportBusy && <Loader2 size={11} className="animate-spin" />}
                  Apply
                </button>
              </div>
            </div>
          )}
        </div>
        <button
          onClick={() => setSavedOpen((v) => !v)}
          title="Canvas library"
          aria-label="Canvas library"
          className={savedCanvasBtn}
        >
          <Archive size={14} />
        </button>
        <button
          onClick={() => {
            closeCanvas();
            if (dock.chatCollapsed) setDock({ chatCollapsed: false });
          }}
          title="Close canvas"
          className={`flex items-center gap-1 ${headerIconBtn}`}
        >
          <ChevronRight size={14} />
          <X size={13} />
        </button>
      </div>
    </div>
  );

  // Chat-column resize handle: lives on the left edge of the right rail.
  // When canvas is closed → it's the dock's outer left edge.
  // When canvas is open  → it sits between canvas and chat, keeping chat
  // anchored on the right while canvas owns the reporting space to its left.

  const chatResizeHandle = dock.mode === "side" && chatVisible && (
    <div
      onMouseDown={startResize("chat")}
      onDoubleClick={resetChatWidth}
      title="Drag to resize chat · double-click to reset"
      className="absolute left-0 top-0 bottom-0 w-1.5 cursor-col-resize hover:bg-[var(--mint)]/20 group z-10 hidden lg:block"
    >
      <div className="absolute left-0 top-1/2 -translate-y-1/2 w-1.5 h-12 flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity">
        <GripVertical size={12} className="text-[var(--mint)]" />
      </div>
    </div>
  );

  const canvasResizeHandle = dock.mode === "side" && canvasVisible && (
    <div
      onMouseDown={startResize("canvas")}
      onDoubleClick={resetCanvasWidth}
      title="Drag to resize canvas · double-click to reset"
      className="absolute left-0 top-0 bottom-0 w-1.5 cursor-col-resize z-10 -translate-x-[3px]"
    />
  );

  // Column widths inside the wrapper.
  // Side mode → fixed pixel widths (matches reserved horizontal space).
  // Fullscreen → percentages so the split scales with the frame.
  const chatColStyle: React.CSSProperties =
    dock.mode === "fullscreen"
      ? canvasVisible ? { flex: "0 0 42%" } : { flex: "1 1 100%" }
      : dock.mode === "floating"
        ? { width: "100%", minWidth: 0, flex: "1 1 auto" }
      : { width: `${dock.width}px`, maxWidth: "100%", flex: "0 0 auto" };

  const canvasColStyle: React.CSSProperties =
    dock.mode === "fullscreen"
      ? chatVisible ? { flex: "1 1 58%" } : { flex: "1 1 100%" }
      : { width: `${dock.canvasWidth}px`, flex: "0 0 auto" };

  return (
    <ChartPaletteContext.Provider value={isQcWorkspace && theme === "dark" ? QC_DARK_CHART_PALETTE : null}>
    <div className={isQcWorkspace ? `${qcFont.variable} ${qcPalette.palette} ${qcPalette.chat}` : undefined} data-chat-palette={isQcWorkspace ? "qc" : undefined}>
      <div className={wrapperCls} style={wrapperStyle}>
        {/* Canvas column (LEFT) — only when the agent has authored content */}
        {canvasVisible && (
          <div className="relative flex flex-col min-w-0 h-full canvas-slide" style={canvasColStyle}>
            {canvasResizeHandle}
            {canvasHeader}
            <div className="flex-1 min-h-0 overflow-hidden">
              <StudioCanvas key={studio.rev} title={studio.title} widget={studio.widget} />
            </div>
          </div>
        )}

        {/* Chat column (RIGHT) — independently collapsible from the canvas. */}
        <div
          className={`relative flex flex-col min-w-0 h-full bg-[var(--ink-soft)] ${chatVisible ? "" : "hidden"}`}
          style={chatColStyle}
        >
          {chatResizeHandle}
          {chatHeader}
          <div className="relative flex-1 min-h-0">
            <ChatPanel
              ref={panelRef}
              session={session}
              chat={chat}
              greeting={startGreeting}
              prompts={spacePrompts}
              placeholder={activeAssistant?.placeholder ?? "Ask about metrics, OPUs, sites, or ingested report data…"}
              assistants={assistants}
              assistantId={assistantId}
              onPickAssistant={pickAssistant}
              onWidgetAction={onWidgetAction}
              historyOpen={historyOpen}
              onCloseHistory={() => setHistoryOpen(false)}
              voice={<VoiceButton compact={composerVoiceCompact} variant="composer" />}
              disclaimer={isQcWorkspace ? "" : `Demo build · ${appConfig.data?.dataSourceLabel ?? "configured metric data"} · not for production use`}
              result={isQcWorkspace && assistantId === "qc_showcase" ? <QcChatResult streaming={chat.streaming} threadId={chat.threadId} items={chat.items} /> : undefined}
              context={isQcWorkspace && assistantId === "qc_showcase" ? <QcChatContext /> : undefined}
            />
          </div>
        </div>

        {/* Canvas library — hoisted to the dock wrapper (NOT inside the chat
            column): the library toggle also lives in the canvas header, and
            with chat collapsed the chat column is `hidden`, so a drawer
            rendered inside it could be "opened" yet never appear. Anchored
            to the dock, it overlays whichever columns are visible. */}
        {savedOpen && (
          <SavedCanvasDrawer
            items={savedItems}
            busy={savedBusy}
            error={savedError}
            currentId={studio.canvasId}
            onOpen={openSavedCanvas}
            onDelete={removeSavedCanvas}
            onRefresh={loadSavedCanvases}
            onClose={() => setSavedOpen(false)}
          />
        )}
      </div>

      {/* Backdrop for fullscreen */}
      {dock.mode === "fullscreen" && visible && (
        <div className="fixed inset-0 z-40 bg-[var(--ink-deep)]/85 backdrop-blur-md" />
      )}

      {/* The menu delegates voice to the persistent composer-owned session. */}
      <div
        className={`fixed bottom-6 right-6 z-50 ${chatVisible ? "lg:hidden" : ""}`}
        hidden={chatVisible && (isQcWorkspace || dock.mode !== "side")}
      >
        {assistantPickerOpen && (
          <div
            role="menu"
            aria-label="Choose assistant mode"
            className="absolute bottom-[calc(100%+10px)] right-0 w-[272px] rounded-2xl border border-[var(--line-hi)] bg-[var(--surface)] p-2 shadow-[0_20px_60px_-18px_rgba(0,0,0,0.45)] dock-pop"
          >
            <p className="px-3 pt-2 pb-1 font-mono text-[9px] tracking-[0.16em] uppercase text-[var(--muted-hi)]">
              Choose assistant mode
            </p>
            <button
              role="menuitem"
              onClick={() => {
                setAssistantPickerOpen(false);
                setDock({ open: true, chatCollapsed: false });
              }}
              className="flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left transition-colors hover:bg-[var(--surface-hi)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--mint)]"
            >
              <span className="grid h-9 w-9 place-items-center rounded-lg bg-[var(--ink-soft)] text-[var(--bone)]">
                <MessageSquare size={15} />
              </span>
              <span>
                <span className="block text-[15px] font-semibold text-[var(--bone)]">Chat</span>
                <span className="block text-[13px] text-[var(--muted-hi)]">Open the chat window</span>
              </span>
            </button>
            <button
              role="menuitem"
              onClick={() => {
                setAssistantPickerOpen(false);
                startVoice();
              }}
              className="flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left transition-colors hover:bg-[var(--surface-hi)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--mint)]"
            >
              <span className="grid h-9 w-9 place-items-center rounded-lg bg-[var(--ink-soft)] text-[var(--bone)]">
                <Mic size={15} />
              </span>
              <span>
                <span className="block text-[15px] font-semibold text-[var(--bone)]">Voice</span>
                <span className="block text-[13px] text-[var(--muted-hi)]">Talk to the assistant</span>
              </span>
            </button>
            <button
              role="menuitem"
              onClick={() => {
                setAssistantPickerOpen(false);
                if (studio.open && studio.widget) {
                  setDock({ mode: dock.mode === "floating" ? "side" : dock.mode, open: true, chatCollapsed: true });
                } else {
                  setDock({ open: true, chatCollapsed: false });
                  setSavedOpen(true);
                }
              }}
              className="flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left transition-colors hover:bg-[var(--surface-hi)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--mint)]"
            >
              <span className="grid h-9 w-9 place-items-center rounded-lg bg-[var(--ink-soft)] text-[var(--bone)]">
                <PanelRight size={15} />
              </span>
              <span>
                <span className="block text-[15px] font-semibold text-[var(--bone)]">Canvas</span>
                <span className="block text-[13px] text-[var(--muted-hi)]">
                  {studio.open && studio.widget ? "Reopen the current canvas" : "Browse saved canvases"}
                </span>
              </span>
            </button>
          </div>
        )}
        <button
          onClick={() => setAssistantPickerOpen((open) => !open)}
          aria-expanded={assistantPickerOpen}
          aria-haspopup="menu"
          aria-label="Choose assistant mode"
          className="flex items-center gap-2.5 rounded-full bg-[var(--bone)] px-5 py-3.5 text-[var(--ink)] shadow-[0_18px_60px_-12px_rgba(122,243,208,0.45)] dock-pop"
        >
          <span className="inline-block h-2 w-2 rounded-full bg-[var(--mint)] dot-breathe"
                style={{ boxShadow: "0 0 12px var(--mint)" }} />
          <span className="font-mono text-[11px] tracking-[0.18em] uppercase">Ask Ops</span>
          {assistantPickerOpen ? <ChevronUp size={14} /> : <MessageSquare size={14} />}
        </button>
      </div>

      <style jsx>{`
        .canvas-slide {
          animation: canvas-slide 280ms cubic-bezier(0.16, 1, 0.3, 1);
        }
        @keyframes canvas-slide {
          from { opacity: 0; transform: translateX(24px); }
          to   { opacity: 1; transform: translateX(0); }
        }
      `}</style>
    </div>
    </ChartPaletteContext.Provider>
  );
}

function SavedCanvasDrawer({
  items,
  busy,
  error,
  currentId,
  onOpen,
  onDelete,
  onRefresh,
  onClose,
}: Readonly<{
  items: SavedCanvas[];
  busy: boolean;
  error: string | null;
  currentId: string | null;
  onOpen: (id: string) => void | Promise<void>;
  onDelete: (id: string) => void | Promise<void>;
  onRefresh: () => void | Promise<void>;
  onClose: () => void;
}>) {
  return (
    <div className="absolute right-3 top-[52px] z-40 w-[min(340px,calc(100%-24px))] max-h-[70vh] overflow-hidden rounded-md border border-[var(--line-hi)] bg-[var(--surface)] shadow-[0_22px_60px_-22px_rgba(0,0,0,0.8)]">
      <div className="flex items-center justify-between gap-2 px-3 py-2.5 border-b border-[var(--line)] bg-[var(--surface-hi)]/40">
        <div className="min-w-0">
          <div className="kicker text-[var(--mint)]">[ SAVED CANVASES ]</div>
          <div className="text-[11.5px] text-[var(--muted-hi)] truncate">
            Rebuilds from current metric data
          </div>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <button
            onClick={() => onRefresh()}
            title="Refresh list"
            className="p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)]"
            disabled={busy}
          >
            {busy ? <Loader2 size={13} className="animate-spin" /> : <History size={13} />}
          </button>
          <button
            onClick={onClose}
            title="Close saved canvases"
            className="p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)]"
          >
            <X size={13} />
          </button>
        </div>
      </div>

      {error && (
        <div className="px-3 py-2 text-[11px] text-[var(--coral)] border-b border-[var(--line)]">
          {error}
        </div>
      )}

      <div className="max-h-[calc(70vh-62px)] overflow-y-auto py-1">
        {items.length === 0 && !busy ? (
          <div className="px-4 py-6 text-center text-[12.5px] text-[var(--muted-hi)]">
            No canvases yet. Ask the agent to show or plot something.
          </div>
        ) : (
          items.map((item) => {
            const active = item.id === currentId;
            return (
              <div
                key={item.id}
                className={`group mx-1.5 my-1 rounded-md border ${
                  active ? "border-[var(--mint)]/45 bg-[var(--mint)]/10" : "border-transparent hover:border-[var(--line)] hover:bg-[var(--surface-hi)]/40"
                }`}
              >
                <button
                  onClick={() => onOpen(item.id)}
                  className="w-full text-left px-3 py-2.5"
                  disabled={busy}
                >
                  <div className="flex items-center gap-2">
                    <span className={`h-1.5 w-1.5 rounded-full shrink-0 ${active ? "bg-[var(--mint)]" : "bg-[var(--line-hi)]"}`} />
                    <span className="text-[13px] text-[var(--bone)] truncate">{item.title}</span>
                  </div>
                  <div className="mt-1 pl-3.5 text-[10.5px] font-mono tracking-[0.12em] uppercase text-[var(--muted-hi)]">
                    {formatCanvasTime(item.updated_at)}
                  </div>
                </button>
                <div className="flex justify-end px-2 pb-2 -mt-1 opacity-0 group-hover:opacity-100 transition-opacity">
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      void onDelete(item.id);
                    }}
                    className="p-1.5 rounded-md text-[var(--muted-hi)] hover:text-[var(--coral)] hover:bg-[var(--surface-hi)]"
                    title="Delete saved canvas"
                    disabled={busy}
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

function formatCanvasTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function ModeToggle({
  mode,
  setMode,
}: Readonly<{ mode: DockMode; setMode: (m: DockMode) => void }>) {
  const modes: { id: DockMode; icon: React.ReactNode; label: string }[] = [
    { id: "floating",   icon: <MessageSquare size={13} />, label: "Floating" },
    { id: "side",       icon: <PanelRight size={13} />,    label: "Side" },
    { id: "fullscreen", icon: <Maximize2 size={13} />,     label: "Full" },
  ];
  return (
    <div className="flex items-center gap-0.5 p-0.5 rounded-md border border-[var(--line)] bg-[var(--surface-hi)]/40">
      {modes.map((m) => {
        const active = mode === m.id;
        return (
          <button
            key={m.id}
            onClick={() => setMode(m.id)}
            title={m.label}
            className={`flex items-center justify-center h-6 w-7 rounded transition-colors ${
              active
                ? "bg-[var(--bone)] text-[var(--ink)]"
                : "text-[var(--muted-hi)] hover:text-[var(--bone)]"
            }`}
          >
            {m.icon}
          </button>
        );
      })}
    </div>
  );
}

export { MIN_WIDTH, MAX_WIDTH, CANVAS_MIN_WIDTH, CANVAS_MAX_WIDTH };
