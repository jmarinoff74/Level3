"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { ChevronLeft, ChevronRight, FileSearch2, Sparkles, Trash2, UploadCloud, Waypoints } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { type BridgeSession, deleteSession, ingestSession, listSessions, retrySession } from "@/lib/bridge-api";
import { refreshActiveSession, setActiveSession, useBridgeSession } from "@/lib/bridge-session-state";
import { chatSend } from "@/lib/chat-bridge";
import { DashboardHeader } from "@/components/DashboardHeader";
import { BridgeMessageList } from "./BridgeMessageList";
import { MappingChat } from "./MappingChat";
import { MeasureMappingChat } from "./MeasureMappingChat";
import { NoteComposer } from "./NoteComposer";
import { PreviewComparison } from "./PreviewComparison";
import { QuestionChat } from "./QuestionChat";
import { SessionSidebar } from "./SessionSidebar";
import { FailedBanner, StatusStepper } from "./StatusStepper";
import { UploadComposer } from "./UploadComposer";

const PANELS = [
  { key: "history", label: "History" },
  { key: "preview", label: "Coverage & preview" },
] as const;
type PanelKey = (typeof PANELS)[number]["key"];

const PIPELINE = [
  { key: "upload", label: "Upload", icon: UploadCloud },
  { key: "trace", label: "Trace lineage", icon: Waypoints },
  { key: "confirm", label: "Confirm mappings", icon: FileSearch2 },
  { key: "ingest", label: "Ingest", icon: Sparkles },
] as const;

function pipelineStage(status: string | undefined): number {
  switch (status) {
    case "uploaded":
    case "extracting":
      return 0;
    case "tracing":
    case "awaiting_human":
      return 1;
    case "resolved":
      return 2;
    case "ingesting":
    case "ingested":
      return 3;
    default:
      return -1;
  }
}

export function BridgeClient() {
  const { status, identity, signIn } = useAuth();
  const router = useRouter();
  const [sessions, setSessions] = useState<BridgeSession[]>([]);
  const [ingestBusy, setIngestBusy] = useState(false);
  const [ingestError, setIngestError] = useState<string | null>(null);
  const [retryBusy, setRetryBusy] = useState(false);
  const [confirmingDeleteAll, setConfirmingDeleteAll] = useState(false);
  const [deleteAllBusy, setDeleteAllBusy] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [activePanel, setActivePanel] = useState<PanelKey>("history");
  const bridge = useBridgeSession();
  const historyRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (status === "unauthenticated") void signIn(window.location.href);
  }, [status, signIn]);

  // Keep the newest event in view as the agent narrates, since the panel is
  // now internally scrollable instead of growing the whole page.
  useEffect(() => {
    const el = historyRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [bridge.events]);

  const refreshSessions = useCallback(() => {
    void listSessions()
      .then(setSessions)
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    if (status === "authenticated") refreshSessions();
  }, [status, refreshSessions]);

  // Keep the sidebar's session list in sync as the active session's status changes.
  useEffect(() => {
    if (bridge.session) refreshSessions();
  }, [bridge.session?.status, refreshSessions]); // eslint-disable-line react-hooks/exhaustive-deps

  if (status !== "authenticated") {
    return (
      <main className="flex min-h-screen items-center justify-center bg-[var(--ink-deep)]">
        <span className="font-mono text-[11px] tracking-[0.18em] uppercase text-[var(--muted)]">
          Verifying session…
        </span>
      </main>
    );
  }

  // measure_name is set only on a DAX-measure column/SQL proposal (see
  // propose_measure_sql) — those need MeasureMappingChat, never MappingChat,
  // and must not re-open a field whose table is already confirmed.
  const pendingFieldIds = Array.from(
    new Set(bridge.candidates.filter((c) => c.status === "proposed" && !c.measure_name).map((c) => c.field_id)),
  );
  const pendingMeasureCandidates = bridge.candidates.filter((c) => c.status === "proposed" && c.measure_name);
  const openQuestions = bridge.questions.filter((q) => q.status === "open");
  const dashboardIdValue = bridge.session?.state?.dashboard_id;
  const dashboardId = typeof dashboardIdValue === "string" ? dashboardIdValue : null;

  async function handleDeleteSession(sessionId: string) {
    try {
      await deleteSession(sessionId);
      setSessions((prev) => prev.filter((s) => s.id !== sessionId));
      if (bridge.activeSessionId === sessionId) setActiveSession(null);
    } catch {
      // Best-effort refresh so the list still reflects real backend state
      // even if the DELETE itself failed (e.g. a stale/already-gone session).
      refreshSessions();
    }
  }

  async function handleDeleteAllSessions() {
    setDeleteAllBusy(true);
    try {
      const ids = sessions.map((s) => s.id);
      await Promise.allSettled(ids.map((id) => deleteSession(id)));
      if (ids.includes(bridge.activeSessionId ?? "")) setActiveSession(null);
    } finally {
      setDeleteAllBusy(false);
      setConfirmingDeleteAll(false);
      refreshSessions();
    }
  }

  async function handleRetry() {
    if (!bridge.activeSessionId) return;
    setRetryBusy(true);
    try {
      await retrySession(bridge.activeSessionId);
      refreshActiveSession();
    } catch {
      refreshActiveSession();
    } finally {
      setRetryBusy(false);
    }
  }

  async function handleIngest() {
    if (!bridge.activeSessionId) return;
    setIngestBusy(true);
    setIngestError(null);
    try {
      await ingestSession(bridge.activeSessionId);
      refreshSessions();
      // The dashboard now exists (and the backend is prewarming its widget
      // fetches) — take the user straight there instead of leaving them to
      // find their own way over.
      router.push("/spaces");
    } catch (error) {
      setIngestError(error instanceof Error ? error.message : String(error));
    } finally {
      setIngestBusy(false);
    }
  }

  return (
    <main className="relative min-h-screen bg-[var(--ink)]">
      <div className="mx-auto w-full max-w-[2240px] px-5 pb-16 lg:px-8 2xl:px-10">
        <DashboardHeader identity={identity} isFetching={false} refreshSec={0} />

        <section className="relative pt-6 pb-4 reveal">
          <div
            aria-hidden
            className="pointer-events-none absolute -top-10 -left-10 h-56 w-56 rounded-full opacity-30 blur-3xl"
            style={{ background: "radial-gradient(circle, var(--mint), transparent 70%)", animation: "halo-pulse 6s ease-in-out infinite" }}
          />
          <div className="kicker relative kicker-mint">[ BYOP ]</div>
          <h1 className="relative mt-2 font-display text-[44px] leading-[0.95] tracking-[-0.03em] text-[var(--bone)] lg:text-[52px]">
            Bring your own <span className="text-[var(--mint)]">PowerBI</span> report.
          </h1>
          <p className="relative mt-3 max-w-[700px] text-[15px] leading-snug text-[var(--bone-soft)]">
            Upload a report and an agent traces its tables back to real source tables — confirming with you
            whenever it can&apos;t be sure — then ingests it as a live dashboard here.
          </p>

          <div className="relative mt-6 flex flex-wrap items-center gap-2">
            {PIPELINE.map((stage, i) => {
              const current = pipelineStage(bridge.session?.status);
              const done = current > i;
              const active = current === i;
              const Icon = stage.icon;
              return (
                <div key={stage.key} className="flex items-center gap-2">
                  <div
                    className={`flex items-center gap-2 rounded-full border px-3 py-1.5 text-[12px] font-medium transition-all duration-300 ${
                      active
                        ? "border-[var(--mint)] bg-[var(--mint)]/10 text-[var(--mint)] shadow-[0_0_16px_rgba(122,243,208,0.25)]"
                        : done
                        ? "border-[var(--line-hi)] bg-[var(--surface-hi)] text-[var(--bone-soft)]"
                        : "border-[var(--line-hi)] text-[var(--muted)]"
                    }`}
                  >
                    <Icon size={13} className={active ? "animate-pulse" : ""} />
                    {stage.label}
                  </div>
                  {i < PIPELINE.length - 1 && (
                    <div className={`h-px w-6 ${done ? "bg-[var(--mint)]/50" : "bg-[var(--line-hi)]"}`} />
                  )}
                </div>
              );
            })}
          </div>
        </section>

        <div
          className={`grid grid-cols-1 gap-5 ${sidebarCollapsed ? "lg:grid-cols-[40px_1fr]" : "lg:grid-cols-[260px_1fr]"}`}
        >
          <aside className="surface-soft p-3">
            <div className="mb-2 flex items-center justify-between gap-1">
              {!sidebarCollapsed && <div className="kicker">[ Sessions ]</div>}
              {!sidebarCollapsed && sessions.length > 0 && (
                <div className="ml-auto flex items-center gap-1">
                  {confirmingDeleteAll ? (
                    <>
                      <button
                        type="button"
                        disabled={deleteAllBusy}
                        onClick={() => void handleDeleteAllSessions()}
                        className="rounded-full bg-[var(--coral)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--ink)] disabled:opacity-40"
                      >
                        {deleteAllBusy ? "Deleting…" : `Delete all (${sessions.length})?`}
                      </button>
                      <button
                        type="button"
                        disabled={deleteAllBusy}
                        onClick={() => setConfirmingDeleteAll(false)}
                        className="rounded-full border border-[var(--line-hi)] px-2 py-0.5 text-[10.5px] text-[var(--muted-hi)]"
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmingDeleteAll(true)}
                      title="Delete all sessions"
                      className="rounded p-1 text-[var(--muted)] hover:bg-[var(--coral)]/15 hover:text-[var(--coral)]"
                    >
                      <Trash2 size={13} />
                    </button>
                  )}
                </div>
              )}
              <button
                type="button"
                onClick={() => setSidebarCollapsed((v) => !v)}
                title={sidebarCollapsed ? "Expand sessions" : "Collapse sessions"}
                className={`rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-hi)] hover:text-[var(--bone-soft)] ${sidebarCollapsed ? "ml-auto" : ""}`}
              >
                {sidebarCollapsed ? <ChevronRight size={14} /> : <ChevronLeft size={14} />}
              </button>
            </div>
            {!sidebarCollapsed && (
              <SessionSidebar
                sessions={sessions}
                activeSessionId={bridge.activeSessionId}
                onSelect={setActiveSession}
                onDelete={(sessionId) => void handleDeleteSession(sessionId)}
              />
            )}
          </aside>

          <div className="flex flex-col gap-5">
            <UploadComposer
              compact={Boolean(bridge.activeSessionId)}
              onUploaded={(session) => {
                setSessions((prev) => [session, ...prev]);
                setActiveSession(session.id);
              }}
            />

            {bridge.activeSessionId && (
              <div className="surface-soft p-4">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-3">
                    <div className="kicker">[ Conversation ]</div>
                    {bridge.session && <StatusStepper status={bridge.session.status} />}
                  </div>
                  {bridge.session && (
                    <button
                      type="button"
                      onClick={() =>
                        chatSend(
                          `What's the status of my report migration session ${bridge.activeSessionId}? Show me what still needs my input.`,
                        )
                      }
                      className="rounded-full border border-[var(--line-hi)] px-3 py-1.5 text-[12.5px] text-[var(--bone-soft)] transition-colors hover:border-[var(--mint)] hover:text-[var(--bone)]"
                      title="Continue this migration conversationally in the chat dock"
                    >
                      Continue in chat
                    </button>
                  )}
                  {bridge.session?.status === "resolved" && (
                    <button
                      type="button"
                      disabled={ingestBusy}
                      onClick={() => void handleIngest()}
                      className="rounded-full bg-[var(--mint)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--ink)] transition-opacity hover:opacity-90 disabled:opacity-40"
                    >
                      {ingestBusy ? "Ingesting…" : "Ingest as dashboard"}
                    </button>
                  )}
                  {bridge.session?.status === "ingested" && (
                    <button
                      type="button"
                      onClick={() => dashboardId && router.push(`/spaces?open=${encodeURIComponent(dashboardId)}`)}
                      disabled={!dashboardId}
                      className="rounded-full bg-[var(--mint)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--ink)] transition-opacity hover:opacity-90 disabled:opacity-40"
                    >
                      View dashboard →
                    </button>
                  )}
                </div>
                {ingestError && <p className="mb-3 text-[12.5px] text-[var(--coral)]">{ingestError}</p>}
                {bridge.session &&
                  bridge.session.status !== "ingested" &&
                  bridge.session.status !== "cancelled" && <NoteComposer sessionId={bridge.session.id} />}
                {bridge.session?.status === "failed" && (
                  <div className="mb-4">
                    <FailedBanner
                      errorText={bridge.session.error_text}
                      busy={retryBusy}
                      onRetry={() => void handleRetry()}
                    />
                  </div>
                )}

                {/* Action items first — what actually needs a response — so you
                    never have to scroll past the whole narration history to find
                    them. History stays below for context, not in the way. */}
                {(openQuestions.length > 0 || pendingFieldIds.length > 0 || pendingMeasureCandidates.length > 0) && (
                  <div className="mb-4 flex flex-col gap-3">
                    <div className="kicker text-[var(--amber)]">
                      [ Needs your input (
                      {openQuestions.length + pendingFieldIds.length + pendingMeasureCandidates.length}) ]
                    </div>
                    {openQuestions.map((question) => (
                      <QuestionChat key={question.id} sessionId={bridge.activeSessionId!} question={question} />
                    ))}
                    {pendingFieldIds.map((fieldId) => (
                      <MappingChat
                        key={fieldId}
                        sessionId={bridge.activeSessionId!}
                        fieldId={fieldId}
                        candidates={bridge.candidates.filter(
                          (c) => c.field_id === fieldId && c.status === "proposed" && !c.measure_name,
                        )}
                      />
                    ))}
                    {pendingMeasureCandidates.map((candidate) => (
                      <MeasureMappingChat
                        key={candidate.id}
                        sessionId={bridge.activeSessionId!}
                        fieldId={candidate.field_id}
                        candidate={candidate}
                      />
                    ))}
                  </div>
                )}

                <div className="mb-2 flex flex-wrap gap-1.5">
                  {PANELS.map((panel) => (
                    <button
                      key={panel.key}
                      type="button"
                      onClick={() => setActivePanel(panel.key)}
                      className={`rounded-full border px-3 py-1 text-[11.5px] font-medium transition-colors ${
                        activePanel === panel.key
                          ? "border-[var(--mint)] bg-[var(--mint)]/10 text-[var(--mint)]"
                          : "border-[var(--line-hi)] text-[var(--muted)] hover:text-[var(--bone-soft)]"
                      }`}
                    >
                      {panel.label}
                    </button>
                  ))}
                </div>

                {activePanel === "history" && (
                  <div ref={historyRef} className="max-h-[420px] overflow-y-auto pr-1">
                    <BridgeMessageList events={bridge.events} />
                  </div>
                )}
                {activePanel === "preview" && (
                  <PreviewComparison sessionId={bridge.activeSessionId} dashboardId={dashboardId} />
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </main>
  );
}
