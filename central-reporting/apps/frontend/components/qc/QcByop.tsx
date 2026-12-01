"use client";

/**
 * BYOP, following the Central Reporting Figma BYOP flow (section 1790:69350):
 * landing composer, upload status timeline, result card (ingested or
 * additional setup required) and the upload-failed toast, with the In progress
 * and Ingested rail on the left. The design's agent narration is replaced by
 * what this PoC actually did: read the PBIX and match it to L3 through the
 * Databricks MCP.
 */

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import {
  getIngestion, listIngestions, publishIngestion, REPORTS_DOMAIN, updateMapping, uploadPbix,
  type Ingestion, type IngestionReview, type IngestionSummary, type MappingPatch, type ReviewField,
} from "@/lib/reports-api";
import { QcFrame, QcTag } from "./QcFrame";
import { qcAsset } from "./qc-model";
import { reportHref } from "./QcReports";
import styles from "./QcByop.module.css";
import qc from "./QcWorkspace.module.css";

const MAX_BYTES = 200 * 1024 * 1024;
const STATUS_LABEL: Record<string, string> = { READY: "Live", UNBOUND: "Needs mapping", UNSUPPORTED: "Not supported" };

type Toast = { title: string; detail: string };

function Icon({ name, size }: Readonly<{ name: string; size: number }>) {
  // Figma exports keep their native dimensions.
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={qcAsset(`byop/${name}.svg`)} alt="" width={size} height={size} className={styles.icon} />;
}

/** The assistant marker the QC Spaces design uses for the agent. */
function AgentGlyph() {
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={qcAsset("agent.svg")} alt="" width={16} height={16} className={styles.icon} />;
}

function FileGlyph() {
  return <span className={styles.fileGlyph} aria-hidden="true">
    {/* eslint-disable-next-line @next/next/no-img-element */}
    <img src={qcAsset("byop/file-page.svg")} alt="" width={20} height={24} />
    <span>PBX</span>
  </span>;
}

const sizeLabel = (bytes: number) => bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)}MB` : `${Math.max(1, Math.round(bytes / 1024))}KB`;
const stem = (name: string) => name.replace(/\.pbix$/i, "");

export function QcByop() {
  const params = useSearchParams();
  const router = useRouter();
  const ingestionId = params.get("ingestion");
  const [ingestion, setIngestion] = useState<Ingestion | null>(null);
  const [history, setHistory] = useState<IngestionSummary[]>([]);
  const [uploading, setUploading] = useState<{ name: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<Toast | null>(null);

  const refreshHistory = () => listIngestions(REPORTS_DOMAIN).then(setHistory, () => undefined);
  useEffect(() => { void refreshHistory(); }, [ingestion?.id, ingestion?.status]);
  useEffect(() => {
    if (!ingestionId) { setIngestion(null); return; }
    if (ingestion?.id === ingestionId) return;
    getIngestion(ingestionId).then(setIngestion, (e) => setToast({ title: "Upload not found.", detail: e instanceof Error ? e.message : "" }));
  }, [ingestionId, ingestion?.id]);
  // The model step runs after the upload answers; reload until it is done.
  const stepRunning = ingestion?.measure_step?.status === "running";
  useEffect(() => {
    if (!stepRunning || !ingestion) return;
    const timer = setInterval(() => {
      getIngestion(ingestion.id).then((next) => { if (next.measure_step?.status !== "running") { setIngestion(next); void refreshHistory(); } }, () => undefined);
    }, 4000);
    return () => clearInterval(timer);
    // refreshHistory is recreated each render; the id and the step status decide the polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stepRunning, ingestion?.id]);
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 9000);
    return () => clearTimeout(timer);
  }, [toast]);

  const open = (next: Ingestion) => {
    setIngestion(next);
    router.replace(`/qc/byop?ingestion=${encodeURIComponent(next.id)}`, { scroll: false });
  };

  const send = async (file: File, context: string) => {
    setUploading({ name: file.name });
    setIngestion(null);
    try {
      open(await uploadPbix(REPORTS_DOMAIN, file, context));
    } catch (e) {
      const message = e instanceof Error ? e.message : "";
      // An unreadable PBIX gets the design's wording; anything else (size, network) says what happened.
      const unreadable = !message || /could not be read|has no report pages/.test(message);
      setToast({ title: "Unable to upload file.", detail: unreadable ? "The file may be corrupted or in an unsupported format. Check the file and try again." : message });
      router.replace("/qc/byop", { scroll: false });
    } finally {
      setUploading(null);
    }
  };

  const patch = async (change: MappingPatch) => {
    if (!ingestion) return;
    setBusy(true);
    // The rail's "Waiting for your input" depends on the answer, so it reloads after each one.
    try { setIngestion(await updateMapping(ingestion.id, change)); void refreshHistory(); }
    catch (e) { setToast({ title: "The mapping was not saved.", detail: e instanceof Error ? e.message : "" }); }
    finally { setBusy(false); }
  };

  const publish = async (title: string) => {
    if (!ingestion) return;
    setBusy(true);
    try {
      const { report_id } = await publishIngestion(ingestion.id, title.trim() || undefined);
      router.push(reportHref(report_id));
    } catch (e) {
      setToast({ title: "Publishing failed.", detail: e instanceof Error ? e.message : "" });
      setBusy(false);
    }
  };

  const showing = uploading || ingestion;
  return <QcFrame>
    <div className={styles.layout}>
      <Rail history={history} current={ingestion?.id ?? null} uploading={uploading?.name ?? null} />
      <section className={styles.main}>
        {!showing && <Landing onSend={send} onReject={setToast} />}
        {showing && <div className={styles.chat}>
          <div className={styles.fileBar}><FileGlyph /><span>{uploading?.name ?? ingestion?.file_name}</span>
            {!uploading && <Link href="/qc/byop" className={styles.fileClose} aria-label="Close this upload"><Icon name="xmark" size={18} /></Link>}
          </div>
          {ingestion?.context && <p className={styles.contextNote}>{ingestion.context}</p>}
          {uploading ? <Timeline steps={[]} working="Reading the report…" /> : ingestion && <Conversation
            key={ingestion.id} ingestion={ingestion} busy={busy} onPatch={patch} onPublish={publish} />}
        </div>}
      </section>
    </div>
    {toast && <div className={styles.toast} role="alert">
      <Icon name="warning-circle" size={24} />
      <div><strong>{toast.title}</strong><p>{toast.detail}</p></div>
      <button type="button" aria-label="Dismiss" onClick={() => setToast(null)}><Icon name="toast-xmark" size={24} /></button>
    </div>}
  </QcFrame>;
}

function Rail({ history, current, uploading }: Readonly<{ history: IngestionSummary[]; current: string | null; uploading: string | null }>) {
  const [openSections, setOpenSections] = useState({ progress: true, ingested: true });
  const [filter, setFilter] = useState<string | null>(null);
  const inProgress = history.filter((h) => h.status_cd !== "PUBLISHED");
  const ingested = history.filter((h) => h.status_cd === "PUBLISHED" && (!filter || h.file_nm.toLowerCase().includes(filter.toLowerCase())));
  const href = (id: string) => `/qc/byop?ingestion=${encodeURIComponent(id)}`;
  return <aside className={styles.rail} aria-label="Your reports">
    <Link href="/qc/byop" className={styles.newReport} aria-current={!current && !uploading ? "page" : undefined}><Icon name="plus-circle" size={16} />New Report</Link>
    <hr className={styles.rule} />
    <button type="button" className={styles.railHead} aria-expanded={openSections.progress} onClick={() => setOpenSections((s) => ({ ...s, progress: !s.progress }))}>
      <Icon name="nav-arrow-down" size={16} /><span>IN PROGRESS</span>
    </button>
    {openSections.progress && <ul className={styles.railList}>
      {uploading && <li><span className={styles.fileItem} aria-current="page"><span><strong>{uploading}</strong><small>Processing…</small></span></span></li>}
      {inProgress.map((h) => <li key={h.ingestion_id}><Link href={href(h.ingestion_id)} className={styles.fileItem} aria-current={h.ingestion_id === current ? "page" : undefined}>
        <span><strong>{h.file_nm}</strong><small>{h.needs_input ? "Waiting for your input" : "Ready to publish"}</small></span>
        {h.needs_input && <Icon name="badge-dot" size={6} />}
      </Link></li>)}
      {!uploading && inProgress.length === 0 && <li className={styles.railEmpty}>Nothing in progress</li>}
    </ul>}
    <hr className={styles.rule} />
    <div className={styles.railHead}>
      <button type="button" aria-expanded={openSections.ingested} onClick={() => setOpenSections((s) => ({ ...s, ingested: !s.ingested }))}>
        <Icon name="nav-arrow-down" size={16} /><span>INGESTED</span>
      </button>
      <button type="button" className={styles.railFilter} aria-label="Filter ingested reports" aria-pressed={filter !== null} onClick={() => setFilter((f) => (f === null ? "" : null))}><Icon name="filter-list" size={16} /></button>
    </div>
    {filter !== null && <input className={styles.railSearch} autoFocus value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter by file name" />}
    {openSections.ingested && <ul className={styles.railList}>
      {ingested.map((h) => <li key={h.ingestion_id}><Link href={href(h.ingestion_id)} className={`${styles.fileItem} ${styles.ingestedItem}`} aria-current={h.ingestion_id === current ? "page" : undefined}><span><strong>{h.file_nm}</strong></span></Link></li>)}
      {ingested.length === 0 && <li className={styles.railEmpty}>{filter ? "No match" : "Nothing ingested yet"}</li>}
    </ul>}
  </aside>;
}

type Dictation = { start: () => void; stop: () => void; onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null; onend: (() => void) | null; interimResults: boolean; lang: string };

function useDictation(onText: (text: string) => void) {
  const [listening, setListening] = useState(false);
  const ref = useRef<Dictation | null>(null);
  const [supported, setSupported] = useState(false);
  useEffect(() => {
    const ctor = (window as unknown as { SpeechRecognition?: new () => Dictation; webkitSpeechRecognition?: new () => Dictation }).SpeechRecognition
      ?? (window as unknown as { webkitSpeechRecognition?: new () => Dictation }).webkitSpeechRecognition;
    setSupported(Boolean(ctor));
  }, []);
  const toggle = () => {
    if (listening) { ref.current?.stop(); return; }
    const ctor = (window as unknown as { SpeechRecognition?: new () => Dictation; webkitSpeechRecognition?: new () => Dictation }).SpeechRecognition
      ?? (window as unknown as { webkitSpeechRecognition?: new () => Dictation }).webkitSpeechRecognition;
    if (!ctor) return;
    const recognition = new ctor();
    recognition.interimResults = false;
    recognition.lang = "en-GB";
    recognition.onresult = (e) => onText(Array.from(e.results).map((r) => r[0].transcript).join(" "));
    recognition.onend = () => setListening(false);
    ref.current = recognition;
    recognition.start();
    setListening(true);
  };
  return { supported, listening, toggle };
}

function Landing({ onSend, onReject }: Readonly<{ onSend: (file: File, context: string) => void; onReject: (t: Toast) => void }>) {
  const [file, setFile] = useState<File | null>(null);
  const [context, setContext] = useState("");
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const dictation = useDictation((text) => setContext((c) => (c ? `${c} ${text}` : text)));
  const choose = (picked: File | undefined) => {
    if (!picked) return;
    if (!picked.name.toLowerCase().endsWith(".pbix")) {
      onReject({ title: "Unable to upload file.", detail: "Only .pbix files can be uploaded. Export the report from Power BI Desktop and try again." });
      return;
    }
    if (picked.size > MAX_BYTES) {
      onReject({ title: "Unable to upload file.", detail: "The file is larger than 200 MB." });
      return;
    }
    setFile(picked);
  };
  return <div className={styles.landing}>
    <header className={styles.promptHeader}>
      <h1>Already have a Report?</h1>
      <p>Begin extracting insights from your reports and enhance your experience with agentification.</p>
    </header>
    <div className={styles.prompt} data-dragging={dragging || undefined}
      onDragOver={(e) => { e.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)}
      onDrop={(e) => { e.preventDefault(); setDragging(false); choose(e.dataTransfer.files[0]); }}>
      {!file && <div className={styles.uploadArea}>
        <span><Icon name="upload" size={16} />Upload a .PBIX file through browse or drag and drop below.</span>
        <button type="button" className={styles.browse} onClick={() => input.current?.click()}>Browse</button>
      </div>}
      <div className={styles.promptBox} data-has-file={file ? true : undefined}>
        {file && <div className={styles.fileChip}>
          <FileGlyph />
          <span><strong>{file.name}</strong><small>{sizeLabel(file.size)}</small></span>
          <button type="button" aria-label={`Remove ${file.name}`} onClick={() => setFile(null)}><Icon name="xmark" size={18} /></button>
        </div>}
        <textarea value={context} onChange={(e) => setContext(e.target.value)} placeholder="Add context to the file you’re thinking to upload..." aria-label="Context for the report" rows={file ? 2 : 3} />
        <div className={styles.promptFooter}>
          {dictation.supported && <button type="button" className={styles.mic} aria-pressed={dictation.listening} aria-label={dictation.listening ? "Stop dictation" : "Dictate context"} onClick={dictation.toggle}><Icon name="microphone" size={20} /></button>}
          {file && <button type="button" className={styles.sendButton} aria-label="Upload and read the report" onClick={() => onSend(file, context)}><Icon name="arrow-up" size={20} /></button>}
        </div>
      </div>
      <input ref={input} type="file" accept=".pbix" hidden onChange={(e) => { choose(e.target.files?.[0]); e.target.value = ""; }} />
    </div>
    <p className={styles.sampleLine}>
      The report is matched to L3 through the Databricks MCP; its charts then read L3 live. Reading a report from its Power BI link is not available in this PoC.
    </p>
  </div>;
}

type Step = { title: string; detail?: string };

function steps(ingestion: Ingestion): Step[] {
  const { review } = ingestion;
  const { counts } = review;
  const tables = review.tables.filter((t) => t.dataset);
  const fields = review.fields.length;
  const mapped = fields - counts.unmapped_fields;
  const outside = review.fields.filter((f) => f.status === "UNMAPPED" && f.source === "auto" && f.not_in_l3).length;
  const waiting = review.fields.filter((f) => f.status === "UNMAPPED" && f.source === "auto").length - outside;
  const textOnly = review.fields.filter((f) => f.status === "UNMAPPED" && f.source === "agent").length;
  const leftOut = counts.unmapped_fields - waiting - textOnly - outside;
  return [
    { title: "Report read", detail: `${review.format === "PBIR" ? "PBIR layout" : "Legacy layout"}: ${counts.pages} pages, ${counts.visuals} visuals and ${counts.filters} slicers.` },
    { title: "Matched to L3", detail: `${tables.length} of ${review.tables.length} Power BI tables match an L3 table through the Databricks MCP${tables.length ? `: ${[...new Set(tables.map((t) => t.dataset))].join(", ")}` : ""}.` },
    { title: "Fields mapped", detail: `${mapped} of ${fields} fields and measures map to L3`
      + `${waiting ? `; ${waiting} ${waiting === 1 ? "needs" : "need"} your input` : ""}${leftOut ? `; ${leftOut} left out by you` : ""}`
      + `${textOnly ? `; ${textOnly} text ${textOnly === 1 ? "measure" : "measures"}` : ""}`
      + `${outside ? `; ${outside} cannot come from L3 as they are` : ""}.` },
    { title: ingestion.report_id ? "Published to My Reports" : ingestion.publish_blocker ? "Review before publishing" : "Ready to publish" },
  ];
}

function Timeline({ steps: items, working }: Readonly<{ steps: Step[]; working?: string }>) {
  return <ol className={styles.timeline}>
    {items.map((s) => <li key={s.title}><span className={styles.node}><Icon name="dot" size={6} /></span><div><span>{s.title}</span>{s.detail && <p>{s.detail}</p>}</div></li>)}
    {working && <li data-working><span className={styles.node}><span className={styles.spinner} /></span><div><span>{working}</span></div></li>}
  </ol>;
}

function Badge({ tone, icon, children }: Readonly<{ tone: "success" | "warning" | "neutral"; icon: string; children: React.ReactNode }>) {
  return <span className={styles.badge} data-tone={tone}><Icon name={icon} size={16} />{children}</span>;
}

function summary(review: IngestionReview, ingestion: Ingestion): string {
  const { counts } = review;
  const unsupported = review.pages.flatMap((p) => p.visuals).filter((v) => v.status === "UNSUPPORTED");
  const types = [...new Set(unsupported.map((v) => v.source_type))].join(", ");
  return `“${stem(ingestion.file_name)}” has ${counts.pages} page${counts.pages === 1 ? "" : "s"} (${review.pages.map((p) => p.name).join(", ")}). `
    + `${counts.ready} of ${counts.visuals} visuals will read live L3 data with ${counts.filters} slicers as filters`
    + (unsupported.length ? `; ${unsupported.length} ${unsupported.length === 1 ? "uses" : "use"} a visual type My Reports does not draw yet (${types}).` : ".");
}

function ResultCard({ ingestion, busy, onPublish }: Readonly<{
  ingestion: Ingestion; busy: boolean; onPublish: (title: string) => void;
}>) {
  const { review } = ingestion;
  const [title, setTitle] = useState(stem(ingestion.file_name));
  const datasets = [...new Set(review.tables.map((t) => t.dataset).filter(Boolean))] as string[];
  const left = review.fields.filter((f) => f.status === "UNMAPPED");
  const published = Boolean(ingestion.report_id);
  const publishBlocker = ingestion.publish_blocker
    ?? (review.verdict === "NOTHING_TO_SHOW" ? "No data visual is mapped yet." : null);
  return <>
    <article className={styles.card}>
      <div className={styles.chips}>
        <Badge tone="success" icon="check">File analysis complete</Badge>
        {published ? <Badge tone="success" icon="check">Published to My Reports</Badge>
          : publishBlocker ? <Badge tone="warning" icon="warning-triangle">Review before publishing</Badge>
            : <Badge tone="success" icon="check">Ready to publish</Badge>}
      </div>
      <section className={styles.cardSection}>
        <h2>Source Facts</h2>
        <p>{summary(review, ingestion)}{left.length > 0 && ` ${left.length} field${left.length === 1 ? " was" : "s were"} left out: ${left.map((f) => f.name).join(", ")}.`}</p>
      </section>
      {datasets.length > 0 && <><hr className={styles.divider} />
        <section className={styles.cardSection}><h2>Key Entities</h2>
          <div className={styles.chips}>{datasets.map((d) => <Badge key={d} tone="neutral" icon="database">{d}</Badge>)}</div>
        </section></>}
      <hr className={styles.divider} />
      <section className={styles.cardSection}>
        <h2>{published ? "It is in My Reports" : "Name it in My Reports"}</h2>
        {published
          ? <p className={styles.muted}>Publishing again adds a new version of the same report.</p>
          : <input className={styles.titleInput} value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Report name" />}
      </section>
      <div className={styles.actions}>
        {published && <button type="button" className={styles.secondary} disabled={busy || Boolean(publishBlocker)} onClick={() => onPublish(title)}>Publish a new version</button>}
        {published
          ? <Link className={styles.primary} href={reportHref(ingestion.report_id!)}><Icon name="shortcuts" size={20} />Open in My Reports</Link>
          : <button type="button" className={styles.primary} disabled={busy || Boolean(publishBlocker)} onClick={() => onPublish(title)}><Icon name="shortcuts" size={20} />Publish</button>}
      </div>
    </article>
    <p className={styles.footnote}>{published
      ? "Your .PBIX report is in My Reports. Its charts read live L3 data with your filters."
      : publishBlocker ?? "Your .PBIX report is analysed and ready for My Reports."}</p>
  </>;
}

/* ------------------------------------------------------------------------
 * The follow-up conversation. Questions come from the mapping review, one
 * at a time: a Power BI table with no dataset first, then each field with no
 * column or governed measure. An answered question (any user choice, including
 * leaving a field out) is stored as a mapping override, so the thread rebuilds
 * the same way after a reload.
 * --------------------------------------------------------------------- */

type Option = { label: string; value: string };
type Question = {
  id: string; title: string; ask: string; options: Option[]; all: Option[];
  answer?: string | null; answered: boolean; remembered?: boolean; fromModel?: boolean; textOnly?: boolean;
  note?: string | null;
  patch: (value: string | null) => MappingPatch;
};

const words = (text: string) => text.toLowerCase().replace(/[^a-z0-9%]+/g, " ").trim();
function bigrams(text: string): Set<string> {
  const t = words(text).replace(/ /g, "");
  return new Set(Array.from({ length: Math.max(0, t.length - 1) }, (_, i) => t.slice(i, i + 2)));
}
function similarity(a: string, b: string): number {
  const x = bigrams(a), y = bigrams(b);
  if (!x.size || !y.size) return 0;
  let shared = 0;
  for (const g of x) if (y.has(g)) shared += 1;
  const tokens = new Set(words(a).split(" ")), other = words(b).split(" ");
  return (2 * shared) / (x.size + y.size) + (other.some((w) => tokens.has(w)) ? 0.3 : 0);
}
const suggest = (name: string, all: Option[]) => [...all].sort((p, q) => similarity(name, q.label) - similarity(name, p.label)).slice(0, 3);

function questions(review: IngestionReview): Question[] {
  const out: Question[] = [];
  const datasets = Object.keys(review.options.datasets).map((d) => ({ label: d, value: d }));
  for (const t of review.tables) {
    if (t.dataset !== null && t.source !== "user") continue;
    if (t.columns_used === 0 && t.source === "auto") continue; // only measures live in it
    if (t.not_in_l3 && t.source === "auto") continue; // the PBIX says why no L3 table holds it
    out.push({
      id: `table:${t.table}`, title: t.table,
      ask: t.suggested_by === "model"
        ? `I looked for “${t.table}” in L3 with the Databricks MCP. My best match is ${t.suggested}${t.note ? ` (${t.note})` : ""}, but I am not sure. Use it?`
        : t.suggested_by === "refresh"
        ? `“${t.table}” is Power BI’s own refresh time (set when the report is refreshed), so it has no L3 table. The closest L3 value is when the data was last loaded, in ${t.suggested}. Use that?`
        : `The Databricks MCP found no L3 table for the Power BI table “${t.table}”${t.suggested ? ` with enough confidence (its best guess is ${t.suggested})` : ""}. Which L3 table holds it?`,
      options: t.suggested ? [{ label: t.suggested, value: t.suggested }, ...suggest(t.table, datasets.filter((d) => d.value !== t.suggested)).slice(0, 2)] : suggest(t.table, datasets),
      all: datasets, answer: t.dataset, answered: t.source !== "auto", remembered: t.source === "memory",
      patch: (value) => ({ tables: { [t.table]: value } }),
    });
  }
  // Asked in a fixed order (columns, then measures, by name) so an answered thread reads the same after a reload.
  const ordered = [...review.fields].sort((a, b) => a.kind.localeCompare(b.kind) || a.key.localeCompare(b.key));
  for (const f of ordered) {
    if (f.status === "MAPPED" && f.source === "auto") continue;
    if (f.kind === "COLUMN" && !f.dataset) continue; // asked through its table first
    if (f.not_in_l3 && f.source === "auto") continue; // the PBIX says why L3 cannot have it
    if (f.kind === "MEASURE" && !f.used_by.length) continue; // no visual shows it
    const all = f.kind === "MEASURE"
      ? f.choices?.length ? f.choices : review.options.measures.map((m) => ({ label: m.label, value: m.id }))
      : (review.options.datasets[f.dataset!] ?? []).map((c) => ({ label: c, value: c }));
    const usedBy = f.used_by.length ? ` It is used by ${f.used_by.join(", ")}.` : "";
    const where = f.home_dataset ? ` from ${f.home_dataset}` : "";
    out.push({
      id: `${f.kind}:${f.key}`, title: f.key,
      ask: f.kind === "MEASURE"
        ? f.dax ? `I couldn’t turn the DAX of “${f.name}” into an L3 query: ${f.dax}${f.dax.length >= 160 ? "…" : ""}.${usedBy} Which figure${where} should it show?`
          : `The measure “${f.name}” has no match.${usedBy} Which figure${where} should it show?`
        : `“${f.name}” is not a column in ${f.dataset}.${usedBy} Which column holds it?`,
      options: suggest(f.name, all), all,
      answer: f.target, answered: f.source !== "auto",
      remembered: f.source === "memory", fromModel: f.source === "agent", note: f.note,
      textOnly: f.source === "agent" && f.status === "UNMAPPED",
      patch: (value) => (f.kind === "MEASURE" ? { measures: { [f.key]: value } } : { columns: { [f.key]: value } }),
    });
  }
  return out;
}

type Said = { from: "user" | "assistant"; text: string };

function Conversation({ ingestion, busy, onPatch, onPublish }: Readonly<{
  ingestion: Ingestion; busy: boolean; onPatch: (p: MappingPatch) => void; onPublish: (title: string) => void;
}>) {
  const { review } = ingestion;
  const step = ingestion.measure_step;
  const running = step?.status === "running";
  // While the model works, ask nothing: it may settle the question itself.
  const all = running ? [] : questions(review);
  const resolvedTables = review.tables.filter((t) => t.source === "agent");
  const pending = all.find((q) => !q.answered) ?? null;
  const rest = all.filter((q) => !q.answered);
  // One answer for every open question, when a report has more of them than is worth going through.
  const leaveRest = () => onPatch(rest.reduce<MappingPatch>((patch, q) => {
    const part = q.patch(null);
    for (const group of ["tables", "columns", "measures"] as const) {
      if (part[group]) patch[group] = { ...patch[group], ...part[group] };
    }
    return patch;
  }, {}));
  const unsupported = review.pages.flatMap((p) => p.visuals).filter((v) => v.status === "UNSUPPORTED");
  const [said, setSaid] = useState<Said[]>([]);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [said.length, pending?.id]);

  // The answered question rebuilds from the saved mapping, so only the patch is sent.
  const answer = (q: Question, value: string | null) => onPatch(q.patch(value));
  const reply = (text: string) => {
    const typed = text.trim();
    if (!typed) return;
    if (pending) {
      if (/^(skip|leave( it)? out|none|no|not needed|drop it)\.?$/i.test(typed)) { answer(pending, null); return; }
      const wanted = words(typed);
      const match = pending.all.find((o) => words(o.label) === wanted || o.value.toLowerCase() === typed.toLowerCase())
        ?? pending.all.find((o) => words(o.label).includes(wanted) || wanted.includes(words(o.label)));
      if (match) { answer(pending, match.value); return; }
      setSaid((s) => [...s, { from: "user", text: typed }, { from: "assistant",
        text: `I couldn’t match “${typed}” to ${pending.id.startsWith("MEASURE") ? "a measure" : pending.id.startsWith("table") ? "an L3 table" : "a column"}. Pick a suggestion, choose from the list, or say “leave it out”.` }]);
      return;
    }
    setSaid((s) => [...s, { from: "user", text: typed }]);
    if (/publish/i.test(typed) && !ingestion.report_id && !ingestion.publish_blocker && review.verdict !== "NOTHING_TO_SHOW") { onPublish(stem(ingestion.file_name)); return; }
    setSaid((s) => [...s, { from: "assistant", text: ingestion.report_id
      ? "This report is already in My Reports. Say “publish” on a new upload, or use Publish a new version below."
      : "Nothing is waiting on you. Say “publish” to send it to My Reports, or change a field under Full mapping." }]);
  };

  return <>
    <ol className={styles.timeline}>
      {steps(ingestion).slice(0, 3).map((s) => <Node key={s.title} title={s.title} detail={s.detail} />)}
      {unsupported.length > 0 && <Node assistant title="BYOP assistant"
        detail={`${unsupported.map((v) => `“${v.title}” (${v.source_type})`).join(", ")} ${unsupported.length === 1 ? "has" : "have"} no widget in My Reports yet, so ${unsupported.length === 1 ? "it shows" : "they show"} as not supported. Nothing to answer there.`} />}
      {resolvedTables.length > 0 && <Node assistant title="BYOP assistant"
        detail={`The name matcher missed ${resolvedTables.length} table${resolvedTables.length === 1 ? "" : "s"}, so I looked ${resolvedTables.length === 1 ? "it" : "them"} up in L3 with the Databricks MCP: ${resolvedTables.map((t) => `${t.table} is ${t.dataset}${t.note ? ` (${t.note})` : ""}`).join("; ")}.`} />}
      {!running && <OutsideNode fields={review.fields.filter((f) => f.status === "UNMAPPED" && f.source === "auto" && f.not_in_l3)} />}
      <AnsweredNodes questions={all.filter((q) => q.answered)} />
      {said.map((m, i) => m.from === "user" ? <UserReply key={i} text={m.text} /> : <Node key={i} assistant title="BYOP assistant" detail={m.text} />)}
      {pending && <li data-assistant>
        <span className={styles.node}><AgentGlyph /></span>
        <div><span>BYOP assistant</span><p>{pending.ask}</p>
          <div className={styles.replies}>
            {pending.options.map((o) => <button type="button" key={o.value} disabled={busy} onClick={() => answer(pending, o.value)}>{o.label}</button>)}
            <select disabled={busy} value="" aria-label={`Choose for ${pending.title}`} onChange={(e) => {
              const o = pending.all.find((x) => x.value === e.target.value);
              if (o) answer(pending, o.value);
            }}><option value="">Something else…</option>{pending.all.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>
            <button type="button" disabled={busy} onClick={() => answer(pending, null)}>Leave it out</button>
            {rest.length > 1 && <button type="button" disabled={busy} onClick={() => leaveRest()}>Leave the other {rest.length - 1} out</button>}
          </div>
        </div>
      </li>}

      {running && <li data-working><span className={styles.node}><span className={styles.spinner} /></span>
        <div><span>{step?.phase === "measures"
          ? `Reading ${step.count} measure${step.count === 1 ? "" : "s"} from ${step.count === 1 ? "its" : "their"} DAX with the model…`
          : step?.phase === "design"
            ? `Checking the presentation of ${step.count} pages with Claude…`
            : "Looking up L3 tables through the Databricks MCP…"}</span>
          <p>This can take a few minutes. Questions appear here only for what it cannot settle.</p></div></li>}
      {step?.status === "failed" && <Node assistant title="BYOP assistant" detail="Claude could not finish authoring. Review the mappings and gaps below." />}
      {!pending && !running && <Node title={steps(ingestion)[3].title} />}
    </ol>
    <div ref={end} />
    {!pending && !running && <ResultCard ingestion={ingestion} busy={busy} onPublish={onPublish} />}
    <FullMapping ingestion={ingestion} busy={busy} onPatch={onPatch} />
    <Composer pending={pending} onSend={reply} busy={busy} />
  </>;
}

function Node({ title, detail, assistant }: Readonly<{ title: string; detail?: string; assistant?: boolean }>) {
  return <li data-assistant={assistant || undefined}>
    <span className={styles.node}>{assistant ? <AgentGlyph /> : <Icon name="dot" size={6} />}</span>
    <div><span>{title}</span>{detail && <p>{detail}</p>}</div>
  </li>;
}

function UserReply({ text }: Readonly<{ text: string }>) {
  return <li className={styles.userReply}><p>{text}</p></li>;
}

/** Answers in the thread: each mapping on its own; remembered ones, and many left-out ones, as one note each. */
function AnsweredNodes({ questions: answered }: Readonly<{ questions: Question[] }>) {
  const remembered = answered.filter((q) => q.remembered);
  const model = answered.filter((q) => q.fromModel);
  const leftOut = answered.filter((q) => !q.remembered && !q.fromModel && !q.answer);
  const grouped = leftOut.length > 3;
  const single = answered.filter((q) => !q.remembered && !q.fromModel && (q.answer || !grouped));
  const names = (qs: Question[]) => qs.map((q) => q.title).join(", ");
  return <>
    {remembered.length > 0 && <li data-assistant>
      <span className={styles.node}><AgentGlyph /></span>
      <div><span>BYOP assistant</span>
        <p>Used your answers from earlier uploads for {remembered.length} field{remembered.length === 1 ? "" : "s"}, so I did not ask again.</p>
        <details className={styles.answerList}><summary>Show them</summary>
          <ul>{remembered.map((q) => <li key={q.id}>{q.title}: {q.answer ? q.all.find((o) => o.value === q.answer)?.label ?? q.answer : "left out"}</li>)}</ul>
        </details>
      </div>
    </li>}
    {model.length > 0 && <ModelNode questions={model} />}
    {single.map((q) => <AnsweredNode key={q.id} q={q} />)}
    {grouped && <>
      <UserReply text={`Leave ${leftOut.length} out`} />
      <Node assistant title="BYOP assistant" detail={`Left ${leftOut.length} fields out; the visuals that use them show as not mapped: ${names(leftOut).slice(0, 400)}${names(leftOut).length > 400 ? "…" : ""}`} />
    </>}
  </>;
}

/** Fields L3 cannot give as they are, by the PBIX's own account: Excel sources, DAX tables and columns,
 *  calendar columns, Power Query joins and computed columns, and measures no single L3 query computes. */
function OutsideNode({ fields }: Readonly<{ fields: ReviewField[] }>) {
  if (!fields.length) return null;
  const reasons = new Map<string, ReviewField[]>();
  for (const f of fields) reasons.set(f.not_in_l3!, [...(reasons.get(f.not_in_l3!) ?? []), f]);
  return <li data-assistant>
    <span className={styles.node}><AgentGlyph /></span>
    <div><span>BYOP assistant</span>
      <p>{fields.length} field{fields.length === 1 ? "" : "s"} cannot come from L3 as {fields.length === 1 ? "it is" : "they are"}, so I did not ask about {fields.length === 1 ? "it" : "them"}: {[...reasons.entries()].map(([why, found]) => `${found.length} because ${why}`).join("; ")}.</p>
      <details className={styles.answerList}><summary>Show them</summary>
        <ul>{[...reasons.entries()].flatMap(([why, found]) => found.map((f) => <li key={f.key}>{f.key}: {why}{f.note ? ` (${f.note})` : ""}</li>))}</ul>
      </details>
      <p className={styles.muted}>If L3 does hold one of them under another name, map it under Full mapping.</p>
    </div>
  </li>;
}

/** What the model read from DAX the rule-based reader could not: approximate, so each says what it does. */
function ModelNode({ questions: model }: Readonly<{ questions: Question[] }>) {
  const textOnly = model.filter((q) => q.textOnly);
  const columns = model.filter((q) => q.id.startsWith("COLUMN:"));
  const queries = model.filter((q) => !q.textOnly && !q.id.startsWith("COLUMN:"));
  return <li data-assistant>
    <span className={styles.node}><AgentGlyph /></span>
    <div><span>BYOP assistant</span>
      <p>{queries.length > 0 && `I read ${queries.length} measure${queries.length === 1 ? "" : "s"} from ${queries.length === 1 ? "its" : "their"} DAX with the model and checked ${queries.length === 1 ? "it" : "them"} against L3. They are approximate, so each says what it computes.`}
        {queries.length > 0 && textOnly.length > 0 && " "}
        {textOnly.length > 0 && `${textOnly.length} ${textOnly.length === 1 ? "is a text measure" : "are text measures"} (labels, messages, tooltips) with nothing to chart, so I left ${textOnly.length === 1 ? "it" : "them"} out.`}
        {columns.length > 0 && ` I also found the L3 column for ${columns.length} field${columns.length === 1 ? "" : "s"} the matcher left open.`}</p>
      <details className={styles.answerList}><summary>Show them</summary>
        <ul>{model.map((q) => <li key={q.id}>{q.title}: {q.note || (q.textOnly ? "text" : q.answer ? `${q.answer}` : "read by the model")}</li>)}</ul>
      </details>
      <p className={styles.muted}>Change any of them under Full mapping.</p>
    </div>
  </li>;
}

function AnsweredNode({ q }: Readonly<{ q: Question }>) {
  const label = q.answer ? q.all.find((o) => o.value === q.answer)?.label ?? q.answer : null;
  if (q.remembered) {
    return <Node assistant title="BYOP assistant" detail={label
      ? `Used your earlier answer for ${q.title}: ${label}.`
      : `You left ${q.title} out on an earlier upload, so it is left out again.`} />;
  }
  return <>
    <Node assistant title="BYOP assistant" detail={q.ask} />
    <UserReply text={label ?? "Leave it out"} />
    <Node assistant title="BYOP assistant" detail={label ? `Mapped ${q.title} to ${label}.` : `Left ${q.title} out. The visuals that use it show as not mapped.`} />
  </>;
}

function Composer({ pending, onSend, busy }: Readonly<{ pending: Question | null; onSend: (text: string) => void; busy: boolean }>) {
  const [text, setText] = useState("");
  const submit = () => { if (!busy && text.trim()) { onSend(text); setText(""); } };
  return <form className={styles.composer} onSubmit={(e) => { e.preventDefault(); submit(); }}>
    <textarea value={text} onChange={(e) => setText(e.target.value)} rows={2} aria-label="Write a message"
      placeholder={pending ? `Answer about ${pending.title}, or say “leave it out”…` : "Write a message…"}
      onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }} />
    <button type="submit" className={styles.sendButton} disabled={busy || !text.trim()} aria-label="Send"><Icon name="arrow-up" size={20} /></button>
  </form>;
}

function FieldSelect({ field, review, busy, onPatch }: Readonly<{ field: ReviewField; review: IngestionReview; busy: boolean; onPatch: (p: MappingPatch) => void }>) {
  const { options } = review;
  if (field.kind === "MEASURE") {
    const choices = field.choices?.length ? field.choices : options.measures.map((m) => ({ value: m.id, label: `${m.label} (${m.dataset})` }));
    const current = field.target ?? (field.status === "MAPPED" ? "__read" : "");
    return <select value={current} disabled={busy} onChange={(e) => onPatch({ measures: { [field.key]: e.target.value || null } })} aria-label={`Map ${field.key}`}>
      <option value="">Not mapped</option>
      {current === "__read" && <option value="__read" disabled>{field.source === "agent" ? "Read by the model" : "Read from its DAX"}</option>}
      {choices.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
    </select>;
  }
  if (!field.dataset) return <span className={styles.muted}>Map its table first</span>;
  return <select value={field.target ?? ""} disabled={busy} onChange={(e) => onPatch({ columns: { [field.key]: e.target.value || null } })} aria-label={`Map ${field.key}`}>
    <option value="">Not mapped</option>
    {(options.datasets[field.dataset] ?? []).map((c) => <option key={c} value={c}>{c}</option>)}
  </select>;
}

function FullMapping({ ingestion, busy, onPatch }: Readonly<{ ingestion: Ingestion; busy: boolean; onPatch: (p: MappingPatch) => void }>) {
  const { review } = ingestion;
  return <details className={styles.full}>
    <summary>Full mapping: {review.tables.length} tables, {review.fields.length} fields, {review.counts.visuals} visuals</summary>
    <h3>Tables</h3>
    <table className={qc.table}><thead><tr><th>Power BI table</th><th>L3 table</th><th>Match</th></tr></thead>
      <tbody>{review.tables.map((t) => <tr key={t.table}><td>{t.table}</td><td>
        <select value={t.dataset ?? ""} disabled={busy} onChange={(e) => onPatch({ tables: { [t.table]: e.target.value || null } })} aria-label={`Dataset for ${t.table}`}>
          <option value="">Not mapped</option>
          {Object.keys(review.options.datasets).map((d) => <option key={d} value={d}>{d}</option>)}
        </select></td>
        <td>{t.source === "user" ? "Your choice" : t.score !== null ? `Name and columns, ${Math.round(t.score * 100)}%` : "—"}</td></tr>)}</tbody></table>
    <h3>Fields</h3>
    <table className={qc.table}><thead><tr><th>Field</th><th>Kind</th><th>Maps to</th><th>Used by</th></tr></thead>
      <tbody>{review.fields.map((f) => <tr key={`${f.kind}:${f.key}`}>
        <td>{f.key}</td><td>{f.kind === "MEASURE" ? "Measure" : "Column"}</td>
        <td><FieldSelect field={f} review={review} busy={busy} onPatch={onPatch} />{f.source === "user" && <span className={`${styles.muted} ml-2`}>your choice</span>}</td>
        <td className={styles.muted}>{f.used_by.join(", ")}</td></tr>)}</tbody></table>
    <h3>Pages</h3>
    {review.pages.map((page) => <div key={page.id} className={styles.pageReview}>
      <h4>{page.name}</h4>
      <p className={styles.muted}>Slicers: {page.filters.length ? page.filters.map((f) => `${f.label}${f.status === "READY" ? "" : " (not mapped)"}`).join(", ") : "none"}</p>
      <div className={styles.wireframe}>
        {page.visuals.map((v) => <div key={v.id} className={styles.wire} data-status={v.status}
          style={{ "--gx": v.grid.x + 1, "--gy": v.grid.y + 1, "--gw": v.grid.w, "--gh": v.grid.h } as React.CSSProperties}>
          <strong>{v.title}</strong>
          <span>{v.source_type}{v.kind ? ` → ${v.kind.replaceAll("_", " ").toLowerCase()}` : ""}</span>
          <QcTag value={STATUS_LABEL[v.status] ?? v.status} />
          {v.reason && <em>{v.reason}</em>}
          {v.skipped_fields?.length ? <em>Leaves out {v.skipped_fields.join(", ")}</em> : null}
          {v.ignored_filters?.map((i, n) => <em key={n}>{i.scope.toLowerCase()} filter not applied: {i.reason}</em>)}
        </div>)}
      </div>
    </div>)}
  </details>;
}
