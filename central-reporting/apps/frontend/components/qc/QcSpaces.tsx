"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowUp, ArrowUpRight, Layers3, Mic, RefreshCw } from "lucide-react";
import useSWR from "swr";
import { createSavedCanvas, fetchSavedCanvases, renderSavedCanvas, updateSavedCanvas } from "@/lib/api";
import { chatOpen, chatSend } from "@/lib/chat-bridge";
import { getChatContext, setChatContext } from "@/lib/chat-context";
import { canvasWidgets, canvasWriter, getCanvasWorkspace, registerCanvasWorkspace, type WidgetEdit } from "@/lib/canvas-workspace";
import { startVoice, useVoiceStatus } from "@/lib/voice-state";
import { clearCanvas, closeCanvas, updateCanvas } from "@/lib/studio-state";
import { QcFrame, QcIcon, QcState } from "./QcFrame";
import { QcCanvas } from "./QcCanvas";
import { QcSpaceTitle } from "./QcSpaceTitle";
import { QcSpaceLibrary } from "./QcSpaceLibrary";
import { qcAsset, QC_DOMAIN } from "./qc-model";
import { QC_EXPLORATIONS } from "./qc-explorations";
import { QC_SPACE_PROMPTS } from "./qc-space-prompts";
import { timedQcRequest } from "./qc-timings";
import { deleteQcSpace, isQcCanvas, openQcSpace, qcSpaceUpdate, renameQcSpace, type QcSpace } from "./qc-spaces";
import styles from "./QcWorkspace.module.css";

export function QcSpaces() {
  const canvasId = useSearchParams().get("canvas");
  const router = useRouter();
  const [prompt, setPrompt] = useState("");
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(0);
  const [collapsed, setCollapsed] = useState(false);
  const libraryMutation = useRef(false);
  const pendingWrites = useRef(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selectedRef = useRef(selectedId);
  const voiceStatus = useVoiceStatus();
  const library = useSWR("qc-canvas-library", fetchSavedCanvases, { revalidateOnFocus: true });
  const { mutate: refreshLibrary } = library;
  const spaces: QcSpace[] = (library.data ?? []).filter(c => c.title.startsWith("QC · "));
  const canvas = useSWR(canvasId ? ["qc-space", canvasId] : null, async () => {
    const rendered = await renderSavedCanvas(canvasId!);
    if (!isQcCanvas(rendered.sections, rendered.title)) throw new Error("This saved canvas belongs to another workspace.");
    return rendered;
  }, { refreshInterval: 60_000, keepPreviousData: false });
  const current = canvas.data;
  const currentRef = useRef(current);
  const { mutate: refreshCanvas } = canvas;
  useEffect(() => { currentRef.current = current; selectedRef.current = selectedId; }, [current, selectedId]);
  const activeId = current?.id;
  useEffect(() => {
    if (!activeId) return;
    let active = true;
    selectedRef.current = null;
    setSelectedId(null);
    const write = canvasWriter({
      canvasId: activeId, domain: QC_DOMAIN, active: () => active,
      read: async () => {
        const latest = await timedQcRequest("canvas_read", activeId, () => renderSavedCanvas(activeId));
        if (!isQcCanvas(latest.sections, latest.title)) throw new Error("This canvas belongs to another workspace.");
        return latest;
      },
      save: sections => timedQcRequest("canvas_save", activeId, () => updateSavedCanvas(activeId, qcSpaceUpdate(currentRef.current?.title ?? "", sections))),
      applied: saved => {
        const previous = currentRef.current;
        if (previous?.id !== activeId) return;
        const next = { ...previous, ...saved };
        const oldIds = new Set(canvasWidgets(activeId, previous.sections).map(w => w.workspace.id));
        const nextWidgets = canvasWidgets(activeId, saved.sections);
        const attached = getChatContext();
        if (attached?.domain === QC_DOMAIN && attached.source.canvasId === activeId) {
          const target = nextWidgets.find(w => w.workspace.id === attached.source.widgetId);
          if (attached.source.widgetId) setChatContext(target ? { ...attached, title: String(target.title ?? attached.title), source: { ...attached.source, section: target, reportParams: saved.report_params } } : null);
          else setChatContext({ ...attached, title: saved.title.replace(/^QC · /, ""), source: { ...attached.source, sections: saved.sections, reportParams: saved.report_params } });
        }
        const added = nextWidgets.filter(w => !oldIds.has(w.workspace.id)).at(-1);
        const selection = added?.workspace.id ?? (nextWidgets.some(w => w.workspace.id === selectedRef.current) ? selectedRef.current : null);
        selectedRef.current = selection;
        setSelectedId(selection);
        currentRef.current = next;
        void refreshCanvas(next, { revalidate: false });
        void refreshLibrary();
      },
    });
    const unregister = registerCanvasWorkspace({
      route: "/qc/spaces", domain: QC_DOMAIN, canvasId: activeId,
      inspect: () => ({ title: currentRef.current?.title ?? "", widgets: canvasWidgets(activeId, currentRef.current?.sections ?? []), selectedId: selectedRef.current }),
      edit: async edits => {
        if (libraryMutation.current) throw new Error("Please wait for the Space update to finish.");
        pendingWrites.current++;
        setSaving(n => n + 1); setError(undefined);
        try { return await write(edits); }
        catch (e) { if (active) setError(e); throw e; }
        finally { pendingWrites.current--; if (active) setSaving(n => Math.max(0, n - 1)); }
      },
    });
    return () => { active = false; unregister(); };
  }, [activeId, refreshCanvas, refreshLibrary]);
  useEffect(() => {
    const changed = () => { void refreshCanvas(); void refreshLibrary(); };
    window.addEventListener("takgen:saved-canvases-changed", changed);
    return () => window.removeEventListener("takgen:saved-canvases-changed", changed);
  }, [refreshCanvas, refreshLibrary]);
  useEffect(() => { if (canvasId) void refreshLibrary(); }, [canvasId, refreshLibrary]);
  useEffect(() => {
    if (!current) return;
    updateCanvas({ title: current.title, widget: current.widget, canvasId: current.id, reportParams: current.report_params });
    closeCanvas();
  }, [current]);
  const generate = () => {
    if (!prompt.trim()) return;
    chatSend(`Explore QC data: ${prompt.trim()}`);
    setPrompt("");
  };
  const edit = (edits: WidgetEdit[]) => {
    if (libraryMutation.current) return;
    const workspace = getCanvasWorkspace("/qc/spaces");
    if (workspace?.canvasId === canvasId) void workspace.edit(edits).catch(() => undefined);
  };
  const newCanvas = async () => {
    setBusy(true); setError(undefined);
    try {
      const saved = await createSavedCanvas({ title: "QC · New exploration", sections: [] });
      void refreshLibrary(); router.push(`/qc/spaces?canvas=${encodeURIComponent(saved.id)}`);
    } catch (e) { setError(e); } finally { setBusy(false); }
  };
  const starter = async (id: string, title: string) => {
    setBusy(true); setError(undefined);
    try {
      const saved = await openQcSpace(id, title);
      void library.mutate();
      router.push(`/qc/spaces?canvas=${encodeURIComponent(saved.id)}`);
    } catch (e) { setError(e); } finally { setBusy(false); }
  };
  const renameSpace = async (space: QcSpace, name: string) => {
    if (pendingWrites.current || libraryMutation.current) throw new Error("Wait for the current changes to finish.");
    libraryMutation.current = true; setBusy(true);
    try {
      const saved = await renameQcSpace(space, name);
      await refreshLibrary(list => list?.map(item => item.id === space.id ? { ...item, title: saved.title } : item), { revalidate: false });
      if (currentRef.current?.id === space.id) {
        const next = { ...currentRef.current, title: saved.title, updated_at: saved.updated_at };
        currentRef.current = next;
        await refreshCanvas(next, { revalidate: false });
      }
      const attached = getChatContext();
      if (attached?.id === space.id && attached.domain === QC_DOMAIN) setChatContext({ ...attached, title: saved.title.replace(/^QC · /, "") });
    } finally { libraryMutation.current = false; setBusy(false); }
  };
  const deleteSpace = async (space: QcSpace) => {
    if (pendingWrites.current || libraryMutation.current) throw new Error("Wait for the current changes to finish.");
    libraryMutation.current = true; setBusy(true);
    try {
      await deleteQcSpace(space);
      await refreshLibrary(list => list?.filter(item => item.id !== space.id), { revalidate: false });
      if (getChatContext()?.source.canvasId === space.id) setChatContext(null);
      if (currentRef.current?.id === space.id) {
        clearCanvas(); router.replace("/qc/spaces");
      }
    } finally { libraryMutation.current = false; setBusy(false); }
  };
  return <QcFrame>
    <div className={`${styles.spaces} ${collapsed ? styles.spacesCollapsed : ""}`}>
      <QcSpaceLibrary spaces={spaces} canvasId={canvasId} loading={library.isLoading} busy={busy || saving > 0} collapsed={collapsed} onCollapse={setCollapsed} onOpen={id => router.push(`/qc/spaces?canvas=${encodeURIComponent(id)}`)} onCreate={() => void newCanvas()} onExplore={() => router.push("/qc/spaces")} onRename={renameSpace} onDelete={deleteSpace} />
      <div className={styles.spaceMain}>
        <QcState error={error ?? canvas.error ?? library.error} loading={Boolean(canvasId) && canvas.isLoading} retry={() => { setError(undefined); void canvas.mutate(); void library.mutate(); }} />
        {canvasId && current ? <>
          <div className={styles.canvasToolbar}><div><span className={styles.hint}>Spaces / Private canvas</span><QcSpaceTitle key={current.id} title={current.title.replace(/^QC · /, "")} busy={busy || saving > 0} onRename={name => renameSpace(current, name)} /></div>
            <div className={styles.cardActions}><button className={styles.iconButton} aria-label="Refresh canvas" disabled={saving > 0} onClick={() => void canvas.mutate()}><RefreshCw size={16} className={canvas.isValidating ? "animate-spin" : ""} /></button><button className={styles.button} disabled={voiceStatus !== "idle"} onClick={() => { chatOpen(); startVoice(); }}><Mic size={16} />{voiceStatus === "idle" ? "Voice mode" : "Voice active"}</button><button className={`${styles.button} ${styles.ask}`} onClick={() => { setChatContext({ id: current.id, domain: QC_DOMAIN, title: current.title.replace(/^QC · /, ""), subtitle: "Spaces canvas", source: { domain: QC_DOMAIN, canvasId: current.id, sections: current.sections, reportParams: current.report_params, selectedId } }); chatOpen(); }}><QcIcon name="agent" />Ask AI</button></div>
          </div>
          <QcCanvas key={current.id} canvasId={current.id} widgets={canvasWidgets(current.id, current.sections)} reportParams={current.report_params} selectedId={selectedId} onSelect={id => { selectedRef.current = id; setSelectedId(id); }} onEdit={edit} saving={saving > 0 || busy} saveFailed={Boolean(error)} />
        </> : !canvasId && <>
          <section className={styles.prompt}>
            <h1>What insights do you want to envision?</h1><p>Explore your QC data with AI. Keep the visualizations you need in a private canvas.</p>
            <div className={styles.composer}>
              <label className="sr-only" htmlFor="qc-exploration">Describe your QC exploration</label><textarea id="qc-exploration" value={prompt} onChange={e => setPrompt(e.target.value)} placeholder="Describe a chart to plot, compare, or add to your canvas…" onKeyDown={e => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); generate(); } }} />
              <div className={styles.composerFooter}>
                <div className={styles.cardActions}><details className={styles.sources}><summary><QcIcon name="database" />QC demo data<QcIcon name="down" /></summary><div><strong>One synthetic source · 15 datasets</strong><p>Lab tests, environmental readings, CAPA, instruments and the source evidence for three QC cases.</p><span>Six sites · Nov 2025–Oct 2026 · October partial</span></div></details><span className={`${styles.tag} ${styles.critical}`}><QcIcon name="agent" />QC Workspace agent</span></div>
                <button disabled={!prompt.trim()} className={`${styles.button} ${styles.primary}`} aria-label="Explore with AI" onClick={generate}><ArrowUp size={18} /></button>
              </div>
            </div>
            <div className={styles.promptChips}>{QC_SPACE_PROMPTS.map(hint => <button key={hint.label} title={hint.prompt} onClick={() => setPrompt(hint.prompt)}>{hint.label}</button>)}</div>
          </section>
          <section className={styles.inspiration}>
            <h2>Get inspired</h2><p>Open a canvas and start exploring. Every visualization reads from the QC demo data.</p>
            <div className={styles.templateGrid}>{QC_EXPLORATIONS.map((exploration, i) => <TemplateCard key={exploration.id} tone={(["red", "green", "blue", "yellow", "blue"] as const)[i]} title={exploration.title} description={exploration.description} label={exploration.type} disabled={busy} onClick={() => void starter(exploration.id, exploration.title)} />)}</div>
          </section>
          <section className={styles.caseExplorations}><h2>Continue an investigation</h2><div>{[["QC-001", "Assay investigation"], ["QC-002", "Environmental recurrence"]].map(([id, title]) => <button key={id} className={styles.button} disabled={busy} onClick={() => void starter(id, title)}><Layers3 size={15} />{title}<ArrowUpRight size={14} /></button>)}</div></section>
        </>}
      </div>
    </div>
  </QcFrame>;
}

function TemplateCard({ tone, title, description, label, disabled, onClick }: Readonly<{ tone: "red" | "green" | "blue" | "yellow"; title: string; description: string; label: string; disabled: boolean; onClick: () => void }>) {
  return <button className={styles.templateCard} disabled={disabled} onClick={onClick}>
    <span className={`${styles.templateArt} ${styles[tone]}`}>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={qcAsset(`explore-${tone}.png`)} alt="" />
    </span><span className={styles.templateContent}><strong>{title}</strong><span>{description}</span><small>{label}<ArrowUpRight size={12} /></small></span>
  </button>;
}
