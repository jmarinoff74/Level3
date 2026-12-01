"use client";

import { useEffect, useRef, useState } from "react";
import { FilePlus2, Layers3, LayoutGrid, MoreHorizontal, PanelLeftClose, PanelLeftOpen, Pencil, Trash2 } from "lucide-react";
import type { QcSpace } from "./qc-spaces";
import styles from "./QcWorkspace.module.css";

const COLLAPSED_KEY = "qc-spaces-history-collapsed";
type Action = { kind: "rename" | "delete"; space: QcSpace };

export function QcSpaceLibrary({ spaces, canvasId, loading, busy, collapsed, onCollapse, onOpen, onCreate, onExplore, onRename, onDelete }: Readonly<{
  spaces: QcSpace[]; canvasId: string | null; loading: boolean; busy: boolean; collapsed: boolean;
  onCollapse: (collapsed: boolean) => void; onOpen: (id: string) => void; onCreate: () => void; onExplore: () => void;
  onRename: (space: QcSpace, name: string) => Promise<void>; onDelete: (space: QcSpace) => Promise<void>;
}>) {
  const [menu, setMenu] = useState<string | null>(null);
  const [action, setAction] = useState<Action | null>(null);
  const [name, setName] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    try { onCollapse(localStorage.getItem(COLLAPSED_KEY) === "true"); } catch { /* Storage is optional. */ }
  }, [onCollapse]);
  useEffect(() => { if (action) dialog.current?.showModal(); }, [action]);
  const toggle = () => {
    const next = !collapsed;
    onCollapse(next); setMenu(null);
    try { localStorage.setItem(COLLAPSED_KEY, String(next)); } catch { /* Still works for this visit. */ }
  };
  const close = () => { setAction(null); setError(""); requestAnimationFrame(() => trigger.current?.focus()); };
  const choose = (kind: Action["kind"], space: QcSpace) => {
    setName(space.title.replace(/^QC · /, "")); setError(""); setMenu(null); setAction({ kind, space });
  };
  const submit = async () => {
    if (!action || pending) return;
    setPending(true); setError("");
    try {
      if (action.kind === "rename") await onRename(action.space, name);
      else await onDelete(action.space);
      close();
    } catch (e) { setError(e instanceof Error ? e.message : "The Space could not be updated. Please try again."); }
    finally { setPending(false); }
  };
  return <>
    <aside className={styles.spaceNav} aria-label="QC Spaces">
      <div className={styles.spaceNavHead}>{!collapsed && <strong>Spaces</strong>}<button type="button" className={styles.iconButton} aria-label={`${collapsed ? "Expand" : "Collapse"} Spaces history`} title={`${collapsed ? "Expand" : "Collapse"} Spaces history`} aria-expanded={!collapsed} aria-controls="qc-spaces-history" onClick={toggle}>{collapsed ? <PanelLeftOpen size={20} /> : <PanelLeftClose size={20} />}</button></div>
      <button type="button" className={`${styles.button} ${styles.newCanvas}`} disabled={busy} aria-label="New canvas" title={collapsed ? "New canvas" : undefined} onClick={onCreate}><FilePlus2 size={17} />{!collapsed && "New canvas"}</button>
      <button type="button" className={styles.spaceLink} aria-label="Explore templates" title={collapsed ? "Explore templates" : undefined} onClick={onExplore}>{collapsed ? <LayoutGrid size={17} /> : "Explore templates"}</button>
      <div id="qc-spaces-history" hidden={collapsed}>
        <div className={styles.privateLabel}>Private spaces</div>
        {loading && <p className={styles.hint} role="status">Loading saved spaces…</p>}
        <div className={styles.spaceHistory}>{spaces.map(space => {
          const title = space.title.replace(/^QC · /, "");
          return <div key={space.id} className={styles.spaceHistoryItem} onKeyDown={e => { if (e.key === "Escape") { setMenu(null); trigger.current?.focus(); } }}>
            <button type="button" className={styles.spaceLink} title={title} aria-current={space.id === canvasId ? "page" : undefined} onClick={() => { setMenu(null); onOpen(space.id); }}><Layers3 size={15} /><span>{title}</span></button>
            <button type="button" className={styles.iconButton} disabled={busy} aria-label={`Actions for ${title}`} aria-haspopup="menu" aria-expanded={menu === space.id} onClick={e => { trigger.current = e.currentTarget; setMenu(menu === space.id ? null : space.id); }}><MoreHorizontal size={16} /></button>
            {menu === space.id && <div role="menu" aria-label={`Space actions for ${title}`} className={styles.spaceActions}>
              <button type="button" role="menuitem" onClick={() => choose("rename", space)}><Pencil size={14} />Rename</button>
              <button type="button" role="menuitem" onClick={() => choose("delete", space)}><Trash2 size={14} />Delete</button>
            </div>}
          </div>;
        })}</div>
        {!loading && !spaces.length && <p className={styles.hint}>Your saved explorations will appear here.</p>}
        <p className={styles.libraryFootnote}>Private to you<br />Synthetic QC source data · Read only</p>
      </div>
    </aside>
    {action && <dialog ref={dialog} className={styles.spaceDialog} aria-labelledby="qc-space-action-title" onCancel={e => { if (pending) e.preventDefault(); else close(); }}>
      <form onSubmit={e => { e.preventDefault(); void submit(); }}>
        <h2 id="qc-space-action-title">{action.kind === "rename" ? "Rename Space" : "Delete Space?"}</h2>
        {action.kind === "rename" ? <label>Space name<input autoFocus value={name} onChange={e => setName(e.target.value)} maxLength={195} required disabled={pending} /></label> : <p>Delete “{action.space.title.replace(/^QC · /, "")}” and its saved widget layout? This cannot be undone. Source data is not affected.</p>}
        {error && <p className={styles.dialogError} role="alert">{error}</p>}
        <div className={styles.dialogActions}><button type="button" className={styles.button} disabled={pending} onClick={close}>Cancel</button><button type="submit" className={`${styles.button} ${styles.primary}`} disabled={pending || busy || action.kind === "rename" && !name.trim()}>{pending ? action.kind === "delete" ? "Deleting…" : "Saving…" : action.kind === "rename" ? "Save name" : "Delete Space"}</button></div>
      </form>
    </dialog>}
  </>;
}
