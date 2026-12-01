"use client";

import { useRef, useState } from "react";
import { FileText, Send, StickyNote, UploadCloud, X } from "lucide-react";
import { type BridgeSession, uploadReport } from "@/lib/bridge-api";

const ACCEPTED = [".pbix", ".dax"];
const ACCEPTED_CONTEXT = [".xlsx", ".xls", ".docx", ".md", ".txt", ".pdf"];

export function UploadComposer({
  compact,
  onUploaded,
}: Readonly<{ compact?: boolean; onUploaded: (session: BridgeSession) => void }>) {
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [contextFiles, setContextFiles] = useState<File[]>([]);
  const [contextNotes, setContextNotes] = useState<string[]>([]);
  const [noteDraft, setNoteDraft] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const contextInputRef = useRef<HTMLInputElement>(null);

  function addNote() {
    const trimmed = noteDraft.trim();
    if (!trimmed) return;
    setContextNotes((prev) => [...prev, trimmed]);
    setNoteDraft("");
  }

  function stageFile(file: File | null | undefined) {
    if (!file) return;
    const suffix = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
    if (!ACCEPTED.includes(suffix)) {
      setError(`Only ${ACCEPTED.join(" / ")} files are accepted.`);
      return;
    }
    setError(null);
    setPendingFile(file);
  }

  function addContextFiles(files: FileList | null) {
    if (!files) return;
    const accepted: File[] = [];
    for (const file of Array.from(files)) {
      const suffix = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
      if (ACCEPTED_CONTEXT.includes(suffix)) accepted.push(file);
    }
    setContextFiles((prev) => [...prev, ...accepted]);
  }

  async function submit() {
    if (!pendingFile) return;
    setBusy(true);
    setError(null);
    try {
      const session = await uploadReport(pendingFile, contextFiles, contextNotes);
      setPendingFile(null);
      setContextFiles([]);
      setContextNotes([]);
      onUploaded(session);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  if (pendingFile) {
    return (
      <div
        className={`surface-soft rounded-[var(--r,12px)] border border-[var(--line-hi)] px-4 py-3.5 ${
          compact ? "" : "px-6 py-6"
        }`}
      >
        <div className="mb-3 flex items-center gap-2 text-[13px] text-[var(--bone-soft)]">
          <UploadCloud size={15} className="text-[var(--mint)]" />
          <span className="truncate">{pendingFile.name}</span>
          <button
            type="button"
            onClick={() => setPendingFile(null)}
            className="ml-auto text-[var(--muted)] transition-colors hover:text-[var(--coral)]"
          >
            <X size={14} />
          </button>
        </div>

        <div className="kicker mb-1.5 text-[var(--muted)]">[ Supporting documentation — optional ]</div>
        <p className="mb-2.5 text-[12.5px] text-[var(--muted)]">
          If this report has a calculated column with no explainable DAX formula (e.g. a value pre-computed
          upstream in a spreadsheet), attach the source Excel, a data dictionary, or a README — the agent will
          consult it before asking you or leaving a chart untranslated.
        </p>

        {contextFiles.length > 0 && (
          <ul className="mb-2.5 flex flex-col gap-1">
            {contextFiles.map((file, i) => (
              <li key={`${file.name}-${i}`} className="flex items-center gap-1.5 text-[12.5px] text-[var(--bone-soft)]">
                <FileText size={12} className="text-[var(--muted)]" />
                <span className="truncate">{file.name}</span>
                <button
                  type="button"
                  onClick={() => setContextFiles((prev) => prev.filter((_, j) => j !== i))}
                  className="text-[var(--muted)] transition-colors hover:text-[var(--coral)]"
                >
                  <X size={11} />
                </button>
              </li>
            ))}
          </ul>
        )}

        <button
          type="button"
          onClick={() => contextInputRef.current?.click()}
          className="mb-3 rounded-full border border-dashed border-[var(--line-hi)] px-3 py-1.5 text-[12px] text-[var(--muted)] transition-colors hover:border-[var(--mint)]/60 hover:text-[var(--bone-soft)]"
        >
          + Attach a document
        </button>
        <input
          ref={contextInputRef}
          type="file"
          multiple
          accept={ACCEPTED_CONTEXT.join(",")}
          className="hidden"
          onChange={(e) => {
            addContextFiles(e.target.files);
            e.target.value = "";
          }}
        />

        <div className="mb-3 rounded-[10px] bg-[var(--surface-soft)] px-3 py-2.5">
          <div className="kicker mb-1.5 flex items-center gap-1.5 text-[var(--muted)]">
            <StickyNote size={11} /> Or just tell it directly
          </div>
          {contextNotes.length > 0 && (
            <ul className="mb-2 flex flex-col gap-1">
              {contextNotes.map((note, i) => (
                <li key={i} className="flex items-start gap-1.5 text-[12.5px] text-[var(--bone-soft)]">
                  <span className="flex-1">{note}</span>
                  <button
                    type="button"
                    onClick={() => setContextNotes((prev) => prev.filter((_, j) => j !== i))}
                    className="text-[var(--muted)] transition-colors hover:text-[var(--coral)]"
                  >
                    <X size={11} />
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="flex gap-1.5">
            <input
              value={noteDraft}
              onChange={(e) => setNoteDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  addNote();
                }
              }}
              placeholder="e.g. Days Late is the actual delivery date minus the requested date…"
              className="flex-1 rounded-full border border-[var(--line-hi)] bg-transparent px-3 py-1.5 text-[12.5px] text-[var(--bone)] placeholder:text-[var(--muted)] focus:border-[var(--mint)]/60 focus:outline-none"
            />
            <button
              type="button"
              disabled={!noteDraft.trim()}
              onClick={addNote}
              className="flex items-center justify-center rounded-full bg-[var(--mint)] px-3 text-[var(--ink)] transition-opacity hover:opacity-90 disabled:opacity-40"
            >
              <Send size={13} />
            </button>
          </div>
        </div>

        {error && <p className="mb-2 text-[12.5px] text-[var(--coral)]">{error}</p>}

        <div className="flex gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => void submit()}
            className="rounded-full bg-[var(--mint)] px-4 py-1.5 text-[12.5px] font-medium text-[var(--ink)] transition-opacity hover:opacity-90 disabled:opacity-40"
          >
            {busy ? "Uploading…" : "Upload"}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        stageFile(e.dataTransfer.files[0]);
      }}
      onClick={() => inputRef.current?.click()}
      className={
        compact
          ? `surface-soft group flex cursor-pointer items-center gap-3 rounded-[var(--r,12px)] border border-dashed px-4 py-2.5 text-left transition-colors hover:border-[var(--mint)]/60 ${
              dragging ? "border-[var(--mint)] bg-[var(--mint)]/5" : "border-[var(--line-hi)]"
            }`
          : `surface-soft group relative flex cursor-pointer flex-col items-center justify-center gap-3 overflow-hidden rounded-[var(--r,12px)] border border-dashed px-6 py-12 text-center transition-colors hover:border-[var(--mint)]/60 ${
              dragging ? "border-[var(--mint)] bg-[var(--mint)]/5" : "border-[var(--line-hi)]"
            }`
      }
    >
      {!compact && (
        <div
          aria-hidden
          className="pointer-events-none absolute inset-0 opacity-0 transition-opacity duration-500 group-hover:opacity-100"
          style={{ background: "radial-gradient(circle at 50% 30%, rgba(122,243,208,0.08), transparent 60%)" }}
        />
      )}
      <UploadCloud
        size={compact ? 16 : 28}
        className={`relative transition-transform duration-300 group-hover:-translate-y-0.5 ${
          dragging ? "text-[var(--mint)]" : "text-[var(--muted)] group-hover:text-[var(--mint)]"
        }`}
      />
      {compact ? (
        <span className="kicker">[ Upload another report ]</span>
      ) : (
        <>
          <div className="kicker">[ Upload a PowerBI report ]</div>
          <p className="max-w-[420px] text-[13.5px] text-[var(--bone-soft)]">
            Drop a <code className="text-[var(--mint)]">.pbix</code> or{" "}
            <code className="text-[var(--mint)]">.dax</code> file, or click to browse. BYOP traces each table back
            to a real source table and asks you to confirm anything it can&apos;t resolve on its own.
          </p>
        </>
      )}
      {error && <p className="text-[12.5px] text-[var(--coral)]">{error}</p>}
      <input
        ref={inputRef}
        type="file"
        accept={ACCEPTED.join(",")}
        className="hidden"
        onChange={(e) => stageFile(e.target.files?.[0])}
      />
    </div>
  );
}
