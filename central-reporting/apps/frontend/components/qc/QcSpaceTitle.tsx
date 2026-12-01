"use client";

import { useState } from "react";
import { Pencil } from "lucide-react";
import styles from "./QcWorkspace.module.css";

export function QcSpaceTitle({ title, busy, onRename }: Readonly<{ title: string; busy: boolean; onRename: (name: string) => Promise<void> }>) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(title);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const cancel = () => { if (!pending) { setEditing(false); setError(""); } };
  if (!editing) return <div className={styles.spaceTitle}><h1>{title}</h1><button type="button" className={styles.iconButton} aria-label="Rename Space" title="Rename Space" disabled={busy} onClick={() => { setName(title); setError(""); setEditing(true); }}><Pencil size={16} /></button></div>;
  return <form className={styles.titleForm} onSubmit={async e => {
    e.preventDefault();
    if (pending || busy || !name.trim()) return;
    setPending(true); setError("");
    try { await onRename(name); setEditing(false); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "The name could not be saved. Try again."); }
    finally { setPending(false); }
  }}>
    <label className="sr-only" htmlFor="qc-space-title">Space name</label>
    <input id="qc-space-title" autoFocus value={name} maxLength={195} required disabled={pending || busy} onChange={e => setName(e.target.value)} onKeyDown={e => { if (e.key === "Escape") { e.preventDefault(); cancel(); } }} />
    <button type="submit" className={`${styles.button} ${styles.primary}`} disabled={pending || busy || !name.trim()}>{pending ? "Saving…" : "Save name"}</button>
    <button type="button" className={styles.button} disabled={pending} onClick={cancel}>Cancel</button>
    {error && <span role="alert">{error}</span>}
  </form>;
}
